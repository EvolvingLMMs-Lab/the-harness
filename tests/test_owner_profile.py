"""Tests for first-class global Owner profile (/api/me bio, /api/me/avatar, and agent persona sync)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zlib

from harness.host.server import HostServer
from harness.host.tasks import TaskHost


def _make_tiny_png() -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"\x00" + b"\x33\x99\xcc" * 2 + b"\x00" + b"\x33\x99\xcc" * 2
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def _http_req(
    base: str,
    token: str,
    method: str,
    path: str,
    body: dict | bytes | None = None,
    content_type: str | None = None,
) -> tuple[int, bytes, str]:
    headers = {"Authorization": f"Bearer {token}"}
    data: bytes | None = None
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = content_type or "application/json"
    elif isinstance(body, bytes):
        data = body
        headers["Content-Type"] = content_type or "image/png"
    req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return int(resp.status), resp.read(), str(resp.headers.get("Content-Type") or "")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(), str(exc.headers.get("Content-Type") or "")


class TestOwnerProfileManagement(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_owner_prof_")
        root = Path(self._tmp.name)
        self.data_dir = (root / "harness_data").resolve()
        self.home_dir = (root / "harness_home").resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self._prev_data = os.environ.get("HARNESS_DATA")
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.home_dir)

        self.host = TaskHost(self.data_dir)
        self.srv = HostServer(("127.0.0.1", 0), self.host)
        self.srv.start_background()
        self.port = int(self.srv.server_address[1])
        self.base = f"http://127.0.0.1:{self.port}"
        self.tok = self.srv.token
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        try:
            for service in reversed(list(self.srv.background.values())):
                try:
                    service.close()
                except Exception:
                    pass
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            if self._prev_data is None:
                os.environ.pop("HARNESS_DATA", None)
            else:
                os.environ["HARNESS_DATA"] = self._prev_data
            if self._prev_home is None:
                os.environ.pop("HARNESS_HOME", None)
            else:
                os.environ["HARNESS_HOME"] = self._prev_home
            self._tmp.cleanup()

    def test_patch_me_display_name_and_bio_syncs_globally_to_all_partners(self) -> None:
        from harness_agent.memory import state

        st, raw, _ = _http_req(
            self.base,
            self.tok,
            "PATCH",
            "/api/me",
            {"display_name": "林深", "bio": "独立开发者，偏爱简洁高效的沟通。"},
        )
        self.assertEqual(st, 200, raw)
        updated = json.loads(raw.decode("utf-8"))
        self.assertEqual(updated["display_name"], "林深")
        self.assertEqual(updated["bio"], "独立开发者，偏爱简洁高效的沟通。")

        # GET /api/me reflects persisted display_name and bio.
        st_get, raw_get, _ = _http_req(self.base, self.tok, "GET", "/api/me")
        self.assertEqual(st_get, 200)
        me_doc = json.loads(raw_get.decode("utf-8"))
        self.assertEqual(me_doc["display_name"], "林深")
        self.assertEqual(me_doc["bio"], "独立开发者，偏爱简洁高效的沟通。")

        # Global `.owner.json` is mirrored under HARNESS_HOME/agents/.owner.json.
        owner_json = self.home_dir / "agents" / ".owner.json"
        self.assertTrue(owner_json.is_file())
        mirrored = json.loads(owner_json.read_text(encoding="utf-8"))
        self.assertEqual(mirrored["owner_name"], "林深")
        self.assertEqual(mirrored["bio"], "独立开发者，偏爱简洁高效的沟通。")

        # Every partner (even freshly created with blank USER.md) sees the global owner profile in persona().
        st_p, raw_p, _ = _http_req(
            self.base,
            self.tok,
            "POST",
            "/api/partners",
            {"partner_id": "koko", "display_name": "Koko", "persona_summary": "冷静细致的伙伴"},
        )
        self.assertEqual(st_p, 201, raw_p)
        ident = state.Identity("koko", create=False)
        persona_prompt = ident.persona()
        self.assertIn("林深", persona_prompt)
        self.assertIn("独立开发者，偏爱简洁高效的沟通。", persona_prompt)

    def test_me_avatar_upload_get_and_delete_lifecycle(self) -> None:
        png = _make_tiny_png()
        # Initially 404 before upload
        st0, _, _ = _http_req(self.base, self.tok, "GET", "/api/me/avatar")
        self.assertEqual(st0, 404)

        # Reject invalid payload
        st_bad, _, _ = _http_req(self.base, self.tok, "PUT", "/api/me/avatar", b"not-an-image", "image/png")
        self.assertEqual(st_bad, 400)

        # Upload valid PNG
        st_put, raw_put, _ = _http_req(self.base, self.tok, "PUT", "/api/me/avatar", png, "image/png")
        self.assertEqual(st_put, 200, raw_put)
        put_doc = json.loads(raw_put.decode("utf-8"))
        self.assertTrue(put_doc["ok"])
        self.assertTrue(put_doc["url"].startswith("/api/me/avatar?v="))
        self.assertEqual(put_doc["profile"]["avatar"]["kind"], "asset")

        # Fetch avatar bytes
        st_get, got_bytes, ctype = _http_req(self.base, self.tok, "GET", "/api/me/avatar")
        self.assertEqual(st_get, 200)
        self.assertEqual(got_bytes, png)
        self.assertEqual(ctype, "image/png")

        # Delete avatar resets to kind=none
        st_del, raw_del, _ = _http_req(self.base, self.tok, "DELETE", "/api/me/avatar")
        self.assertEqual(st_del, 200, raw_del)
        del_doc = json.loads(raw_del.decode("utf-8"))
        self.assertEqual(del_doc["profile"]["avatar"]["kind"], "none")
        self.assertIsNone(del_doc["profile"]["avatar"]["url"])

        st_after, _, _ = _http_req(self.base, self.tok, "GET", "/api/me/avatar")
        self.assertEqual(st_after, 404)


if __name__ == "__main__":
    unittest.main()

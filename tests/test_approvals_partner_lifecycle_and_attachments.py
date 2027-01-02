"""Tests for Approvals unification, Partner lifecycle SSOT, and platform attachment download safety."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib

from harness.host.server import HostServer
from harness.host.tasks import TaskHost


def _make_png(rgb: tuple[int, int, int]) -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    pixel = bytes(rgb)
    raw = b"\x00" + pixel * 2 + b"\x00" + pixel * 2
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
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    req_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
    data: bytes | None = None
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif isinstance(body, bytes):
        data = body
        req_headers.setdefault("Content-Type", "application/octet-stream")
    req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return int(resp.status), resp.read(), hdrs
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): v for k, v in exc.headers.items()}
        return int(exc.code), exc.read(), hdrs


def _http_json(
    base: str,
    token: str,
    method: str,
    path: str,
    body: dict | None = None,
) -> tuple[int, dict]:
    st, raw, _ = _http_req(base, token, method, path, body)
    try:
        return st, json.loads(raw.decode("utf-8"))
    except ValueError:
        return st, {"raw": raw.decode("utf-8", errors="replace")}


class TestApprovalsPartnersAndAttachmentsSSOT(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_ssot_ap_")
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

    def _create_partner(self, partner_id: str, display_name: str = "") -> None:
        st, doc = _http_json(
            self.base,
            self.tok,
            "POST",
            "/api/partners",
            {"partner_id": partner_id, "display_name": display_name or partner_id},
        )
        self.assertEqual(st, 201, doc)

    # ── Approvals bridge ──

    def test_life_approval_mirrors_to_host_and_decide_unblocks_turn(self) -> None:
        self._create_partner("alice", "Alice")
        service = self.srv.background["agent"]
        life = service.life("alice")

        events: list[dict] = []
        unsub = self.srv.platform.events.subscribe(events.append)
        try:
            result_holder: dict[str, tuple[str, str]] = {}

            def _ask_worker() -> None:
                result_holder["res"] = life.approvals.ask(
                    "main",
                    "remove temporary build directory",
                    verb="rm",
                    place="workspace",
                    effect="delete",
                    timeout=10.0,
                )

            worker = threading.Thread(target=_ask_worker, daemon=True)
            worker.start()

            # Wait until mirrored approval appears in /api/approvals
            mirrored = None
            deadline = time.time() + 5.0
            while time.time() < deadline:
                st, payload = _http_json(self.base, self.tok, "GET", "/api/approvals?status=pending")
                self.assertEqual(st, 200, payload)
                items = payload.get("approvals") or []
                if items:
                    mirrored = items[0]
                    break
                time.sleep(0.03)

            self.assertIsNotNone(mirrored, "Life approval was not mirrored into /api/approvals")
            aid = mirrored["approval_id"]
            self.assertEqual(mirrored["requester_id"], "alice")
            self.assertEqual(mirrored["object_kind"], "place")
            self.assertEqual(mirrored["object_id"], "workspace")
            self.assertEqual(mirrored["request_payload"].get("identity"), "alice")
            self.assertEqual(mirrored["request_payload"].get("chat"), "main")
            self.assertTrue(
                any(e.get("type") == "approval.requested" and e.get("target", {}).get("id") == aid for e in events),
                f"expected approval.requested event for {aid}, got {events}",
            )

            # Decide via unified /api/approvals/{id}/decide -> Life turn unblocks immediately.
            st_dec, dec_doc = _http_json(
                self.base,
                self.tok,
                "POST",
                f"/api/approvals/{aid}/decide",
                {"decision": "approve", "reason": "go ahead", "remember_scope": "once"},
            )
            self.assertEqual(st_dec, 200, dec_doc)
            self.assertEqual(dec_doc["approval"]["status"], "approved")

            worker.join(timeout=3.0)
            self.assertFalse(worker.is_alive(), "Life.approvals.ask did not unblock after /api/approvals/{id}/decide")
            self.assertEqual(result_holder.get("res"), ("approved", "go ahead"))

            # Both stores stay in sync with no lingering pending rows.
            st_after, after_doc = _http_json(self.base, self.tok, "GET", "/api/approvals?status=pending")
            self.assertEqual(st_after, 200)
            self.assertEqual(after_doc["approvals"], [])
            self.assertEqual(life.approvals.pending(), [])
            self.assertTrue(
                any(e.get("type") == "approval.decided" and e.get("target", {}).get("id") == aid for e in events),
            )
        finally:
            unsub()

    def test_legacy_agent_approval_answer_syncs_host_store_and_emits_event(self) -> None:
        self._create_partner("arthur", "Arthur")
        service = self.srv.background["agent"]
        life = service.life("arthur")

        events: list[dict] = []
        unsub = self.srv.platform.events.subscribe(events.append)
        try:
            result_holder: dict[str, tuple[str, str]] = {}

            def _ask_worker() -> None:
                result_holder["res"] = life.approvals.ask(
                    "main",
                    "push branch",
                    verb="git.push",
                    place="repo",
                    effect="write",
                    timeout=10.0,
                )

            worker = threading.Thread(target=_ask_worker, daemon=True)
            worker.start()

            req_id = None
            deadline = time.time() + 5.0
            while time.time() < deadline:
                pending = life.approvals.pending()
                if pending:
                    req_id = pending[0]["id"]
                    if self.srv.approvals.get(req_id) is not None:
                        break
                time.sleep(0.03)
            self.assertIsNotNone(req_id)

            # Answer via legacy POST /api/agent/approvals
            st_ans, ans_doc = _http_json(
                self.base,
                self.tok,
                "POST",
                "/api/agent/approvals",
                {"identity": "arthur", "id": req_id, "accept": False, "reason": "not yet"},
            )
            self.assertEqual(st_ans, 200, ans_doc)
            self.assertEqual(ans_doc["state"], "rejected")

            worker.join(timeout=3.0)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result_holder.get("res"), ("rejected", "not yet"))

            # Counterpart in auth.sqlite3 is resolved and approval.decided was emitted.
            host_row = self.srv.approvals.get(req_id)
            self.assertIsNotNone(host_row)
            self.assertEqual(host_row["status"], "denied")
            self.assertEqual(host_row["decision_reason"], "not yet")
            self.assertTrue(
                any(e.get("type") == "approval.decided" and e.get("target", {}).get("id") == req_id for e in events),
            )
        finally:
            unsub()

    def test_life_approval_timeout_marks_host_store_expired(self) -> None:
        self._create_partner("aster", "Aster")
        service = self.srv.background["agent"]
        life = service.life("aster")

        events: list[dict] = []
        unsub = self.srv.platform.events.subscribe(events.append)
        try:
            state, _reason = life.approvals.ask(
                "main",
                "short-lived check",
                verb="run",
                effect="write",
                timeout=0.15,
            )
            self.assertEqual(state, "cancelled")
            last_id = life.approvals.rows[-1]["id"]
            host_row = self.srv.approvals.get(last_id)
            self.assertIsNotNone(host_row)
            self.assertEqual(host_row["status"], "expired")
            self.assertTrue(
                any(e.get("type") == "approval.expired" and e.get("target", {}).get("id") == last_id for e in events),
            )
        finally:
            unsub()

    # ── Partner lifecycle SSOT ──

    def test_delete_partner_stops_life_detaches_commons_and_deletes_disk_dir(self) -> None:
        self._create_partner("bob", "Bob")
        service = self.srv.background["agent"]
        life = service.life("bob")
        self.assertTrue(life.alive)
        self.assertTrue((self.home_dir / "agents" / "bob").is_dir())

        st, doc = _http_json(self.base, self.tok, "DELETE", "/api/partners/bob")
        self.assertEqual(st, 200, doc)
        self.assertTrue(doc["deleted"])

        self.assertFalse(life.alive)
        self.assertNotIn("bob", service.lives)
        self.assertFalse((self.home_dir / "agents" / "bob").exists())

        st_list, listed = _http_json(self.base, self.tok, "GET", "/api/partners")
        self.assertEqual(st_list, 200)
        self.assertFalse(any(p["partner_id"] == "bob" for p in listed["partners"]))

    def test_legacy_identity_delete_marks_partner_deleted_in_platform_db(self) -> None:
        self._create_partner("cara", "Cara")
        events: list[dict] = []
        unsub = self.srv.platform.events.subscribe(events.append)
        try:
            st, doc = _http_json(
                self.base,
                self.tok,
                "POST",
                "/api/agent/identity",
                {"action": "delete", "id": "cara"},
            )
            self.assertEqual(st, 200, doc)
            self.assertFalse((self.home_dir / "agents" / "cara").exists())

            with self.srv.platform.db.lock() as conn:
                row = conn.execute("SELECT status FROM partners WHERE partner_id = ?", ("cara",)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["status"], "deleted")

            st_list, listed = _http_json(self.base, self.tok, "GET", "/api/partners")
            self.assertEqual(st_list, 200)
            self.assertFalse(any(p["partner_id"] == "cara" for p in listed["partners"]))
            self.assertTrue(
                any(e.get("type") == "partner.deleted" and e.get("target", {}).get("id") == "cara" for e in events),
            )
        finally:
            unsub()

    def test_sync_from_disk_reconciles_deleted_folders_and_retired_json(self) -> None:
        from harness_agent.memory import state

        self._create_partner("dana", "Dana")
        self._create_partner("erin", "Erin")

        # Stop Dana's life and delete her directory directly on disk (simulating external deletion).
        service = self.srv.background["agent"]
        service.close_life("dana")
        state.rmtree_force(self.home_dir / "agents" / "dana")

        # Mark Erin as retired on disk via retired.json.
        (self.home_dir / "agents" / "erin" / "retired.json").write_text(
            json.dumps({"retired": True}) + "\n",
            encoding="utf-8",
        )

        st, listed = _http_json(self.base, self.tok, "GET", "/api/partners")
        self.assertEqual(st, 200, listed)
        by_id = {p["partner_id"]: p for p in listed["partners"]}
        self.assertNotIn("dana", by_id)
        self.assertIn("erin", by_id)
        self.assertEqual(by_id["erin"]["status"], "retired")
        self.assertTrue(by_id["erin"]["moved"])

        # Removing retired.json restores active status on sync_from_disk().
        (self.home_dir / "agents" / "erin" / "retired.json").unlink()
        st2, listed2 = _http_json(self.base, self.tok, "GET", "/api/partners")
        self.assertEqual(st2, 200)
        by_id2 = {p["partner_id"]: p for p in listed2["partners"]}
        self.assertEqual(by_id2["erin"]["status"], "active")
        self.assertFalse(by_id2["erin"]["moved"])

    def test_avatar_consistency_across_partners_and_agent_endpoints(self) -> None:
        self._create_partner("fiona", "Fiona")
        png1 = _make_png((20, 120, 220))
        png2 = _make_png((220, 60, 40))

        # 1. Upload via PUT /api/partners/{id}/avatar -> both routes serve png1 and disk avatar.png matches.
        st_put, raw_put, _ = _http_req(
            self.base,
            self.tok,
            "PUT",
            "/api/partners/fiona/avatar",
            png1,
            headers={"Content-Type": "image/png"},
        )
        self.assertEqual(st_put, 200, raw_put)
        self.assertEqual((self.home_dir / "agents" / "fiona" / "avatar.png").read_bytes(), png1)

        st_p1, bytes_p1, _ = _http_req(self.base, self.tok, "GET", "/api/partners/fiona/avatar")
        st_a1, bytes_a1, _ = _http_req(self.base, self.tok, "GET", "/api/agent/avatar?identity=fiona")
        self.assertEqual(st_p1, 200)
        self.assertEqual(st_a1, 200)
        self.assertEqual(bytes_p1, png1)
        self.assertEqual(bytes_a1, png1)

        # 2. Overwrite via legacy POST /api/agent/avatar -> both routes serve png2 (no stale cache masking).
        st_post, post_doc = _http_json(
            self.base,
            self.tok,
            "POST",
            "/api/agent/avatar",
            {"identity": "fiona", "avatar_png_b64": base64.b64encode(png2).decode("ascii")},
        )
        self.assertEqual(st_post, 200, post_doc)

        st_p2, bytes_p2, _ = _http_req(self.base, self.tok, "GET", "/api/partners/fiona/avatar")
        st_a2, bytes_a2, _ = _http_req(self.base, self.tok, "GET", "/api/agent/avatar?identity=fiona")
        self.assertEqual(st_p2, 200)
        self.assertEqual(st_a2, 200)
        self.assertEqual(bytes_p2, png2)
        self.assertEqual(bytes_a2, png2)

        # 3. Clear via legacy POST /api/agent/avatar {clear: true} -> both routes return 404.
        st_clr, clr_doc = _http_json(
            self.base,
            self.tok,
            "POST",
            "/api/agent/avatar",
            {"identity": "fiona", "clear": True},
        )
        self.assertEqual(st_clr, 200, clr_doc)
        st_p3, _, _ = _http_req(self.base, self.tok, "GET", "/api/partners/fiona/avatar")
        st_a3, _, _ = _http_req(self.base, self.tok, "GET", "/api/agent/avatar?identity=fiona")
        self.assertEqual(st_p3, 404)
        self.assertEqual(st_a3, 404)

    def test_appearance_mirrors_to_identity_json_and_refreshes_on_sync(self) -> None:
        self._create_partner("gina", "Gina")
        skin_v1 = {"palette": "cobalt", "seed": "abc123"}
        mounts_v1 = [{"slot": "head", "asset_id": "beret"}]

        st, doc = _http_json(
            self.base,
            self.tok,
            "PUT",
            "/api/partners/gina/appearance",
            {"appearance": {"iris_skin": skin_v1, "iris_mounts": mounts_v1, "theme": "neon"}},
        )
        self.assertEqual(st, 200, doc)

        ident_path = self.home_dir / "agents" / "gina" / "identity.json"
        ident_doc = json.loads(ident_path.read_text(encoding="utf-8"))
        self.assertEqual(ident_doc.get("iris_skin"), skin_v1)
        self.assertEqual(ident_doc.get("iris_mounts"), mounts_v1)

        # External edit to identity.json refreshes partners.appearance_json on sync_from_disk().
        skin_v2 = {"palette": "amber", "seed": "def456"}
        mounts_v2 = [{"slot": "eyes", "asset_id": "visor"}]
        ident_doc["iris_skin"] = skin_v2
        ident_doc["iris_mounts"] = mounts_v2
        ident_path.write_text(json.dumps(ident_doc, indent=2) + "\n", encoding="utf-8")

        st_get, got = _http_json(self.base, self.tok, "GET", "/api/partners/gina/appearance")
        self.assertEqual(st_get, 200, got)
        self.assertEqual(got["appearance"].get("iris_skin"), skin_v2)
        self.assertEqual(got["appearance"].get("iris_mounts"), mounts_v2)
        self.assertEqual(got["appearance"].get("theme"), "neon")

    def test_workspace_fallback_root_and_save_owner_profile_sync(self) -> None:
        from harness_agent.identity import presets as presets_mod

        self._create_partner("hank", "Hank")
        # Remove per-agent workspace subdir so fallback path is exercised.
        agent_ws = self.home_dir / "agents" / "hank" / "workspace"
        if agent_ws.is_dir():
            agent_ws.rmdir()
        home_fallback_ws = self.home_dir / "workspaces" / "hank"
        home_fallback_ws.mkdir(parents=True, exist_ok=True)
        wrong_data_ws = self.data_dir / "workspaces" / "hank"
        wrong_data_ws.mkdir(parents=True, exist_ok=True)

        resolved_ws = self.srv.platform.partners.workspace_dir("hank")
        self.assertEqual(resolved_ws.resolve(), home_fallback_ws.resolve())

        # Legacy save_owner_profile syncs back to auth.sqlite3 -> GET /api/me reflects it.
        presets_mod.save_owner_profile("Lin Yuan", bio="Builds unified harnesses")
        st_me, me_doc = _http_json(self.base, self.tok, "GET", "/api/me")
        self.assertEqual(st_me, 200, me_doc)
        self.assertEqual(me_doc["display_name"], "Lin Yuan")
        self.assertEqual(me_doc["bio"], "Builds unified harnesses")

        # Legacy POST /api/agent/identity with owner_name also syncs back to auth.sqlite3.
        st_id, id_doc = _http_json(
            self.base,
            self.tok,
            "POST",
            "/api/agent/identity",
            {"action": "use", "id": "hank", "owner_name": "Lin Deep"},
        )
        self.assertEqual(st_id, 200, id_doc)
        st_me2, me_doc2 = _http_json(self.base, self.tok, "GET", "/api/me")
        self.assertEqual(st_me2, 200, me_doc2)
        self.assertEqual(me_doc2["display_name"], "Lin Deep")

    # ── Platform attachment download safety ──

    def test_platform_attachment_download_safety_headers(self) -> None:
        cases = [
            (
                "evil.html",
                "text/html",
                b"<script>alert(1)</script>",
                "text/plain; charset=utf-8",
                True,
                "default-src 'none'; sandbox",
            ),
            (
                "spoof.html",
                "application/octet-stream",
                b"<html><body>hi</body></html>",
                "text/plain; charset=utf-8",
                True,
                "default-src 'none'; sandbox",
            ),
            (
                "run.js",
                "application/javascript",
                b"alert(1);",
                "text/plain; charset=utf-8",
                True,
                "default-src 'none'; sandbox",
            ),
            (
                "vector.svg",
                "image/svg+xml",
                b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
                "image/svg+xml",
                True,
                "default-src 'none'; sandbox",
            ),
            (
                "manual.pdf",
                "application/pdf",
                b"%PDF-1.4\n%%EOF\n",
                "application/pdf",
                False,
                "default-src 'none'; object-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'",
            ),
            (
                "pic.png",
                "image/png",
                _make_png((10, 20, 30)),
                "image/png",
                False,
                "default-src 'none'; sandbox",
            ),
        ]
        for filename, upload_mime, payload, expected_mime, expect_attachment, expected_csp in cases:
            with self.subTest(filename=filename, upload_mime=upload_mime):
                st_up, raw_up, _ = _http_req(
                    self.base,
                    self.tok,
                    "POST",
                    "/api/app/attachments",
                    payload,
                    headers={"Content-Type": upload_mime, "X-Filename": filename},
                )
                self.assertEqual(st_up, 201, raw_up)
                up_doc = json.loads(raw_up.decode("utf-8"))
                att_url = up_doc["url"]

                st_get, got_bytes, hdrs = _http_req(self.base, self.tok, "GET", att_url)
                self.assertEqual(st_get, 200)
                self.assertEqual(got_bytes, payload)
                self.assertEqual(hdrs.get("content-type"), expected_mime)
                self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
                self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
                self.assertEqual(hdrs.get("content-security-policy"), expected_csp)
                disp = hdrs.get("content-disposition") or ""
                if expect_attachment:
                    self.assertTrue(
                        disp.startswith("attachment; filename="),
                        f"expected Content-Disposition attachment for {filename}, got {disp!r}",
                    )
                else:
                    self.assertEqual(disp, "")


if __name__ == "__main__":
    unittest.main()

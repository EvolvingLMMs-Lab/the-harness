"""Tests for zero-default-bot blank startup and live partner birth."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from harness.host.server import HostServer
from harness.host.tasks import TaskHost


def _req(base: str, token: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return int(resp.status), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
        return int(exc.code), payload


class TestZeroDefaultBotAndBirth(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_zero_default_bot_")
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

    def test_blank_startup_and_identities_endpoint_do_not_create_default_bot(self) -> None:
        from harness_agent.memory import state

        self.assertEqual(state.identities(), [])
        self.assertFalse((self.home_dir / "agents" / "default").exists())

        st_ids, id_payload = _req(self.base, self.tok, "GET", "/api/agent/identities")
        self.assertEqual(st_ids, 200)
        self.assertEqual(id_payload, [])

        st_p, p_payload = _req(self.base, self.tok, "GET", "/api/partners")
        self.assertEqual(st_p, 200)
        self.assertEqual(p_payload.get("partners"), [])
        self.assertFalse((self.home_dir / "agents" / "default").exists())

    def test_creating_first_partner_materializes_starts_life_and_excludes_default_bot(self) -> None:
        st, created = _req(
            self.base,
            self.tok,
            "POST",
            "/api/partners",
            {
                "partner_id": "xiaoman",
                "display_name": "小满",
                "persona_summary": "冷静、清晰、擅长拆解复杂问题。",
            },
        )
        self.assertIn(st, (200, 201), created)
        self.assertEqual(created["partner"]["partner_id"], "xiaoman")
        self.assertTrue((self.home_dir / "agents" / "xiaoman" / "identity.json").is_file())
        self.assertFalse((self.home_dir / "agents" / "default").exists())

        agent_service = self.srv.background.get("agent")
        self.assertIsNotNone(agent_service)
        self.assertIn("xiaoman", agent_service.lives)

        st_ids, id_payload = _req(self.base, self.tok, "GET", "/api/agent/identities")
        self.assertEqual(st_ids, 200)
        ids = [row["id"] for row in id_payload]
        self.assertEqual(ids, ["xiaoman"])


if __name__ == "__main__":
    unittest.main()

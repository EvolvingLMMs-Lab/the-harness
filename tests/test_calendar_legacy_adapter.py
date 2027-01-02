"""Integration tests for /api/agent/calendar platform delegation (planned flag, edit, delete, restore, agenda)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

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
        return int(exc.code), json.loads(raw) if raw else {}


class TestCalendarLegacyAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_env = {k: os.environ.get(k) for k in ("HARNESS_DATA", "HARNESS_HOME")}
        data_dir = Path(self._tmp.name) / "data"
        home_dir = Path(self._tmp.name) / "home"
        data_dir.mkdir(parents=True, exist_ok=True)
        home_dir.mkdir(parents=True, exist_ok=True)
        os.environ["HARNESS_DATA"] = str(data_dir)
        os.environ["HARNESS_HOME"] = str(home_dir)

        self.token = "cal_adapter_test_token"
        self.server = HostServer(("127.0.0.1", 0), TaskHost(), token=self.token)
        self.server.start_background()
        port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        try:
            for service in reversed(list(self.server.background.values())):
                try:
                    service.close()
                except Exception:
                    pass
            self.server.shutdown()
            self.server.server_close()
            self._thread.join(timeout=5)
        finally:
            for k, v in self._orig_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            self._tmp.cleanup()

    def test_add_list_update_remove_restore_preserve_planned_and_repeat(self) -> None:
        st, created_partner = _req(self.base, self.token, "POST", "/api/partners", {"name": "小满"})
        self.assertEqual(st, 201, created_partner)
        pid = created_partner["partner"]["partner_id"]

        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        start_ts = (now + timedelta(hours=1)).timestamp()
        end_ts = (now + timedelta(hours=2)).timestamp()
        q_from = (now - timedelta(days=7)).isoformat().replace("+00:00", "Z")
        q_to = (now + timedelta(days=60)).isoformat().replace("+00:00", "Z")

        st, added = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "add",
            "title": "下午茶复盘",
            "at": start_ts,
            "until": end_ts,
            "repeat": "daily",
            "note": "同步本周进展",
            "from": q_from,
            "to": q_to,
        })
        self.assertEqual(st, 200, added)
        ev = added["result"]
        self.assertTrue(ev["planned"])
        self.assertEqual(ev["by"], "owner")
        self.assertEqual(ev["kind"], "task")
        self.assertEqual(ev["repeat"], "daily")
        self.assertTrue(ev["has_end"])
        self.assertEqual(ev["note"], "同步本周进展")
        eid = ev["id"]

        # Agenda range query must return the planned event so Schedule view renders it.
        st, listed = _req(self.base, self.token, "GET", f"/api/agent/calendar?identity={pid}&from={q_from}&to={q_to}")
        self.assertEqual(st, 200, listed)
        matching = [row for row in listed["entries"] if row["id"] == eid]
        self.assertTrue(matching, "created event must appear in Agenda [-7d, +60d] query")
        self.assertTrue(matching[0]["planned"])
        self.assertEqual(matching[0]["repeat"], "daily")

        # Update title and clear repeat.
        st, updated = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "update",
            "id": eid,
            "title": "晚间复盘",
            "repeat": None,
            "note": "改到晚上",
            "from": q_from,
            "to": q_to,
        })
        self.assertEqual(st, 200, updated)
        self.assertEqual(updated["result"]["title"], "晚间复盘")
        self.assertIsNone(updated["result"]["repeat"])
        self.assertTrue(updated["result"]["planned"])
        self.assertEqual(updated["result"]["note"], "改到晚上")

        # Remove (soft delete) hides event from entries.
        st, removed = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "remove",
            "id": eid,
            "from": q_from,
            "to": q_to,
        })
        self.assertEqual(st, 200, removed)
        self.assertFalse(any(row["id"] == eid for row in removed["entries"]))

        # Restore (Undo) brings event back with planned=True.
        st, restored = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "restore",
            "id": eid,
            "from": q_from,
            "to": q_to,
        })
        self.assertEqual(st, 200, restored)
        self.assertTrue(any(row["id"] == eid and row["planned"] for row in restored["entries"]))


if __name__ == "__main__":
    unittest.main()

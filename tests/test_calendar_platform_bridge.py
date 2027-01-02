"""Integration and unit tests for the Calendar platform bridge (Life <-> platform.calendar)."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import threading
import time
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


def _wait_for(predicate, timeout: float = 5.0, interval: float = 0.03) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class TestCalendarPlatformBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._orig_env = {k: os.environ.get(k) for k in ("HARNESS_DATA", "HARNESS_HOME")}
        self.data_dir = Path(self._tmp.name) / "data"
        self.home_dir = Path(self._tmp.name) / "home"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.home_dir)

        self.token = "cal_bridge_test_token"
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

    def _create_partner(self, name: str = "Astra") -> tuple[str, object]:
        st, created = _req(self.base, self.token, "POST", "/api/partners", {"name": name})
        self.assertEqual(st, 201, created)
        pid = created["partner"]["partner_id"]
        service = self.server.background["agent"]
        life = service.life(pid)
        return pid, life

    def test_ui_events_visible_in_agent_context_and_trigger_calendar_due_wakeup(self) -> None:
        from test_agent_life import Recorder

        pid, life = self._create_partner("Astra")
        base_now = time.time() + 10.0
        clock_now = [base_now]
        life.clock = lambda: clock_now[0]
        life.runner_factory = None
        life.model_ready_fn = lambda *_a, **_k: True
        life.model_factory = lambda: Recorder([
            '<python>\nlife.send("Triggered from Calendar UI!")\n</python>',
            "<done>handled calendar reminder</done>",
        ])

        start_ts = base_now + 120.0
        end_ts = start_ts + 1800.0
        st, added = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "add",
            "title": "UI Sprint Review",
            "at": start_ts,
            "until": end_ts,
            "kind": "reminder",
            "note": "Check PR status",
        })
        self.assertEqual(st, 200, added)
        eid = added["result"]["id"]
        self.assertEqual(added["result"]["kind"], "reminder")
        self.assertEqual(added["result"]["by"], "owner")

        # Immediately visible to Life's calendar entries, life.calendar(op="list"), prompt context, and Blackboard slot_snapshot.
        self.assertTrue(any(e["id"] == eid and e["title"] == "UI Sprint Review" for e in life.calendar.entries))
        listed = life._calendar_action("main", {"op": "list", "days": 7})
        self.assertTrue(any(e["id"] == eid and e["title"] == "UI Sprint Review" for e in listed["entries"]))
        ctx_text = life._resolve_context_provider("calendar", "main")
        self.assertIn("UI Sprint Review", ctx_text)
        notes_text = life._calendar_notes("main")
        self.assertIn("UI Sprint Review", notes_text)

        snap_active = life.calendar.slot_snapshot(start_ts + 60.0)
        self.assertTrue(snap_active["calendar_active_block"])
        self.assertEqual(snap_active["active_block"]["id"], eid)

        # Next calendar due clock includes the UI-created event.
        self.assertEqual(life._next_calendar_due(base_now), start_ts)

        # Advancing clock past start_ts triggers _calendar_due once and records completion in platform.sqlite3.
        clock_now[0] = start_ts + 5.0
        life.inbox.put(("tick",))
        self.assertTrue(
            _wait_for(lambda: any(r.get("event") == "reply" and "Triggered from Calendar UI!" in str(r.get("text")) for r in life.chats.read("main"))),
            "UI-created calendar event failed to wake the agent on time",
        )
        self.assertTrue(
            _wait_for(lambda: (self.server.platform.calendar.get_owner_event(pid, eid) or {}).get("metadata", {}).get("completed_at") is not None),
            "Wakeup completion metadata was not written back to platform.calendar",
        )
        # Polling _calendar_due again must NOT double-fire.
        self.assertEqual(life.calendar.peek_due(clock_now[0] + 10.0), [])

        # UI GET reflects the recorded outcome from platform.sqlite3.
        q_from = datetime.fromtimestamp(start_ts - 3600).isoformat()
        q_to = datetime.fromtimestamp(end_ts + 3600).isoformat()
        st, ui_after = _req(self.base, self.token, "GET", f"/api/agent/calendar?identity={pid}&from={q_from}&to={q_to}")
        self.assertEqual(st, 200, ui_after)
        matched = [row for row in ui_after["entries"] if row["id"] == eid]
        self.assertEqual(len(matched), 1)
        self.assertIsNotNone(matched[0].get("completed_at"))
        self.assertIn("Triggered from Calendar UI!", str(matched[0].get("outcome") or ""))

    def test_ui_edit_and_delete_reschedule_and_cancel_agent_wakeups(self) -> None:
        pid, life = self._create_partner("Opus")
        base_now = time.time() + 10.0
        clock_now = [base_now]
        life.clock = lambda: clock_now[0]

        t1 = base_now + 300.0
        t2 = base_now + 900.0
        st, added = _req(self.base, self.token, "POST", "/api/calendar/events", {
            "owner_id": pid,
            "title": "Deploy Check",
            "start": t1,
            "end": t1 + 1800.0,
        })
        self.assertEqual(st, 201, added)
        eid = added["event"]["event_id"]

        # Wait briefly for EventBus -> _external_look re-arm to plan t1.
        self.assertTrue(_wait_for(lambda: life._loop_planned_wake is not None and abs(life._loop_planned_wake - t1) < 1.0))

        # Reschedule via Calendar UI to t2: old time t1 must no longer be due; t2 must be planned.
        st, upd = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "update",
            "id": eid,
            "at": t2,
            "until": t2 + 1800.0,
        })
        self.assertEqual(st, 200, upd)
        self.assertEqual(life.calendar.peek_due(t1 + 10.0), [])
        self.assertEqual([r["id"] for r in life.calendar.peek_due(t2 + 10.0)], [eid])

        # Delete via Calendar UI: removed immediately from agent view and never due.
        st, deleted = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "remove",
            "id": eid,
        })
        self.assertEqual(st, 200, deleted)
        self.assertEqual(life.calendar.peek_due(t2 + 10.0), [])
        self.assertFalse(any(e["id"] == eid for e in life.calendar.entries))

    def test_agent_calendar_tool_persists_to_platform_and_shows_in_ui(self) -> None:
        pid, life = self._create_partner("Neon")
        base_now = time.time() + 10.0
        life.clock = lambda: base_now
        start_ts = base_now + 600.0
        end_ts = start_ts + 1800.0

        # Agent adds a plan via life.calendar tool.
        res = life._calendar_action("main", {
            "op": "add",
            "title": "Deep codebase review",
            "at": start_ts,
            "until": end_ts,
            "kind": "plan",
            "mine": True,
            "note": "focus on bridge tests",
        })
        self.assertIn("added", res, res)
        eid = res["added"]["id"]
        self.assertEqual(res["added"]["by"], "agent")
        self.assertEqual(res["added"]["kind"], "plan")

        # Immediately persisted in platform.sqlite3 and visible in /api/calendar/events and /api/agent/calendar.
        plat_ev = self.server.platform.calendar.get_owner_event(pid, eid)
        self.assertIsNotNone(plat_ev)
        self.assertEqual(plat_ev["title"], "Deep codebase review")

        q_from = datetime.fromtimestamp(start_ts - 3600).isoformat()
        q_to = datetime.fromtimestamp(end_ts + 3600).isoformat()
        st, ui_list = _req(self.base, self.token, "GET", f"/api/agent/calendar?identity={pid}&from={q_from}&to={q_to}")
        self.assertEqual(st, 200, ui_list)
        matched = [row for row in ui_list["entries"] if row["id"] == eid]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["title"], "Deep codebase review")
        self.assertEqual(matched[0]["by"], "agent")
        self.assertEqual(matched[0]["kind"], "plan")

        # Agent updates its own entry -> reflected in UI immediately.
        upd = life._calendar_action("main", {
            "op": "update",
            "id": eid,
            "title": "Deep codebase review v2",
            "outcome": "reviewed all modules",
        })
        self.assertIn("updated", upd, upd)
        st, ui_list2 = _req(self.base, self.token, "GET", f"/api/agent/calendar?identity={pid}&from={q_from}&to={q_to}")
        matched2 = [row for row in ui_list2["entries"] if row["id"] == eid]
        self.assertEqual(matched2[0]["title"], "Deep codebase review v2")
        self.assertEqual(matched2[0]["outcome"], "reviewed all modules")

        # Owner removes agent's plan via Calendar UI -> agent remembers it in private memory and platform soft-deletes it.
        st, rem = _req(self.base, self.token, "POST", "/api/agent/calendar", {
            "identity": pid,
            "action": "remove",
            "id": eid,
        })
        self.assertEqual(st, 200, rem)
        self.assertIsNone(self.server.platform.calendar.get_owner_event(pid, eid))
        mem_entries = life.identity.memory()["entries"]
        self.assertTrue(
            any("Deep codebase review v2" in e["text"] and e["scope"] == "private" for e in mem_entries.values()),
            "Owner removing an agent-planned event via UI must be remembered by the agent",
        )

    def test_standalone_fallback_without_platform_uses_calendar_json(self) -> None:
        from harness_agent.memory.state import Identity
        from harness_agent.runtime.life import Life

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ident = Identity("solo", root=Path(tmp) / "agents", create=True)
            now = [datetime(2026, 12, 10, 9, 0).timestamp()]
            life = Life(ident, clock=lambda: now[0])
            self.assertIsNone(life.platform)
            added = life.calendar.add("Local task", now[0] + 600, until=now[0] + 1200, by="owner")
            self.assertTrue((ident.directory / "calendar.json").is_file())
            self.assertEqual([e["id"] for e in life.calendar.entries], [added["id"]])
            self.assertEqual([r["id"] for r in life.calendar.peek_due(now[0] + 650)], [added["id"]])
            life.calendar.mark_due(added["id"], now[0] + 650)
            self.assertEqual(life.calendar.peek_due(now[0] + 700), [])
            life.calendar.remove(added["id"], by="owner")
            self.assertEqual(life.calendar.entries, [])
            restored = life.calendar.restore(added["id"])
            self.assertEqual(restored["id"], added["id"])
            life.close()


if __name__ == "__main__":
    unittest.main()

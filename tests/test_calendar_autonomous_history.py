from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness.sdk import PERMISSIONS, Principal
from harness_agent import host as agent_host
from harness_agent.memory import state
from harness_agent.places.calendar import Calendar
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import Life


class _DummyLife:
    def __init__(self, ident, *, now: float):
        self.identity = ident
        self.chats = Chats(ident)
        self._now = now
        self.paused = False
        self.paused_own = False
        self.asleep_since = None
        self.current = {}
        self.calendar = Calendar(self)

    def clock(self) -> float:
        return self._now


class TestCalendarAutonomousHistory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="harness-cal-hist-")
        root = Path(self._tmp.name)
        self.home = root / "home"
        self.data = root / "data"
        self.home.mkdir(parents=True, exist_ok=True)
        self.data.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(
            os.environ,
            {"HARNESS_HOME": str(self.home), "HARNESS_DATA": str(self.data)},
            clear=False,
        )
        self._env.start()
        self.admin = Principal(
            participant_id="owner",
            display_name="Owner",
            permissions=frozenset(PERMISSIONS),
            token_id="test",
        )

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_host_calendar_merges_planned_events_with_autonomous_history(self) -> None:
        ident = state.create("neon", display="Neon")
        now = 1798860600.0
        life = _DummyLife(ident, now=now)
        try:
            life.calendar.log(
                kind="turn",
                who="own",
                title="periodic idle check for main",
                start=now - 300,
                end=now - 240,
                chat="main",
                outcome="done",
                note="Researched complexity theory notes",
            )
            planned_ev = {
                "id": "ev_planned_1",
                "title": "Planned standup",
                "start": now + 600,
                "end": now + 1800,
                "created_by": "owner",
                "notes": "",
                "kind": "task",
                "rrule": None,
            }
            fake_cal = SimpleNamespace(list_events=lambda *a, **kw: {"items": [planned_ev]})
            server = SimpleNamespace(
                platform=SimpleNamespace(calendar=fake_cal),
                background={"agent": SimpleNamespace(life=lambda pid: life)},
                bootstrap_admin_id=self.admin.participant_id,
            )
            res = agent_host.calendar(server, {"identity": "neon", "from": now - 3600, "to": now + 3600})
            titles = [e["title"] for e in res["entries"]]
            self.assertIn("Planned standup", titles)
            self.assertIn("periodic idle check for main", titles)
            self.assertEqual(len(res["done"]), 1)
            self.assertEqual(res["done"][0]["title"], "periodic idle check for main")
            self.assertFalse(res["paused_own"])
            self.assertFalse(res["asleep"])
        finally:
            life.chats.close()

    def test_silent_substantive_autonomous_turn_is_logged_to_calendar(self) -> None:
        ident = state.create("neon", display="Neon")
        now = 1798860500.0
        life = _DummyLife(ident, now=now)
        try:
            started = now - 60.0
            life.chats.record("main", "task_step", time=started + 10, kind="skill", label="web_search")
            life.chats.record("main", "done", time=now - 1.0, note="Saved research notes to workspace/notes/complexity.md")
            job = SimpleNamespace(kind="own", data={"why": ["continuing my train of thought"]})
            Life._logged(life, "main", job, started, {})

            rows = life.calendar.happened(started - 10, now + 10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["who"], "own")
            self.assertEqual(rows[0]["outcome"], "done")
            self.assertIn("complexity.md", rows[0]["note"])
        finally:
            life.chats.close()


if __name__ == "__main__":
    unittest.main()

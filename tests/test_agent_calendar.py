"""The stretch of the calendar that is shown."""
import os
import tempfile
import time
from datetime import datetime, timedelta
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)


class CalendarTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def test_default_week_ends_at_local_midnight_across_clock_changes(self):
        from types import SimpleNamespace

        from harness_agent.runtime.life_calendar import LifeCalendar

        if not hasattr(time, "tzset"):
            self.skipTest("requires time.tzset")
        self.addCleanup(time.tzset)
        with mock.patch.dict(os.environ, {"TZ": "EST5EDT,M3.2.0,M11.1.0"}):
            time.tzset()
            for monday in (datetime(2026, 3, 2), datetime(2026, 10, 26)):
                with self.subTest(monday=monday):
                    following = monday + timedelta(days=7)
                    rows = [{"id": title, "title": title, "at": at.timestamp(), "until": None, "kind": "task", "repeat": None, "by": "owner",
                             "chat": "main", "note": "", "done": None}
                            for title, at in (("Sunday", following - timedelta(minutes=30)), ("Monday", following))]
                    life = SimpleNamespace(activity=SimpleNamespace(shown=lambda *a: []), clock=monday.timestamp, paused_own=False,
                                           _world_onward=None)
                    calendar = LifeCalendar(life)
                    calendar._rows = rows
                    week = calendar.week()
                    self.assertEqual(week["start"], monday.timestamp())
                    self.assertEqual(week["end"], following.timestamp())
                    self.assertEqual([row["title"] for row in week["entries"]], ["Sunday"])
                    before = calendar.slot_snapshot((following - timedelta(minutes=45)).timestamp())
                    self.assertEqual(before["upcoming_blocks_today"], 1)
                    self.assertEqual(before["free_slot_minutes"], 15)
                    after = calendar.slot_snapshot((following - timedelta(minutes=15)).timestamp())
                    self.assertEqual(after["upcoming_blocks_today"], 0)
                    self.assertEqual(after["free_slot_minutes"], 15)

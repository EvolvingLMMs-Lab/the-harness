"""A calendar entry that repeats keeps its local time across daylight-saving changes: a daily 09:00 is at 09:00 on the day after the
clocks move, not at 08:00 or 10:00, both when it comes due (`harness_agent.app.calendar`) and where it is shown
(`harness_agent.runtime.life_calendar`)."""
import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness_agent.app.calendar import _around
from harness_agent.runtime.life_calendar import LifeCalendar, _times, seconds

# US Eastern: clocks go forward 2026-03-08 02:00 and back 2026-11-01 02:00.
EASTERN = "EST5EDT,M3.2.0,M11.1.0"


class RepeatLocalTimeTests(TestCase):
    def setUp(self):
        if not hasattr(time, "tzset"):
            self.skipTest("requires time.tzset")
        self.addCleanup(time.tzset)
        env = mock.patch.dict(os.environ, {"TZ": EASTERN})
        env.start()
        self.addCleanup(env.stop)
        time.tzset()

    def local(self, at):
        return datetime.fromtimestamp(at)

    def last(self, first, repeat, when):
        return self.local(_around(first.timestamp(), repeat, when.timestamp())[0])

    def test_daily_and_weekly_repeats_keep_local_time_across_both_changes(self):
        cases = [
            ("daily", datetime(2026, 3, 6, 9), datetime(2026, 3, 9, 12), datetime(2026, 3, 9, 9)),
            ("daily", datetime(2026, 10, 30, 9), datetime(2026, 11, 2, 12), datetime(2026, 11, 2, 9)),
            ("weekly", datetime(2026, 3, 2, 9), datetime(2026, 3, 9, 12), datetime(2026, 3, 9, 9)),
            ("weekly", datetime(2026, 10, 26, 9), datetime(2026, 11, 2, 12), datetime(2026, 11, 2, 9)),
        ]
        for repeat, first, when, expected in cases:
            with self.subTest(repeat=repeat, first=first):
                self.assertEqual(self.last(first, repeat, when), expected)
                # Just before that time, the last one is still the one before it, and that one is the next.
                before, following = _around(first.timestamp(), repeat, (expected - timedelta(minutes=30)).timestamp())
                self.assertLess(before, expected.timestamp())
                self.assertEqual((self.local(before).time(), self.local(following)), (first.time(), expected))

    def test_a_week_has_repeats_at_their_local_time(self):
        now = datetime(2026, 3, 9, 8, 30)
        first = datetime(2026, 3, 5, 9)
        calendar = LifeCalendar(SimpleNamespace(clock=now.timestamp, paused=False, activity=SimpleNamespace(shown=lambda *a: [])))
        calendar._rows = [{"id": "1", "title": "stand-up", "at": first.timestamp(), "until": first.timestamp() + 900, "kind": "task",
                           "repeat": "daily", "by": "owner", "chat": "main", "note": "", "done": None}]
        week = calendar.week(start=datetime(2026, 3, 5).timestamp(), end=datetime(2026, 3, 12).timestamp())
        starts = [self.local(row["start"]) for row in week["entries"]]
        self.assertEqual([at.date().day for at in starts], [5, 6, 7, 8, 9, 10, 11])
        self.assertEqual({at.time() for at in starts}, {datetime(2026, 1, 1, 9).time()})

    def test_a_week_from_a_given_start_ends_at_the_same_local_time(self):
        for monday in (datetime(2027, 3, 8), datetime(2027, 11, 1)):  # the clocks change on the Sunday of each
            with self.subTest(monday=monday):
                following = monday + timedelta(days=7)
                calendar = LifeCalendar(SimpleNamespace(clock=monday.timestamp, paused=False, activity=SimpleNamespace(shown=lambda *a: [])))
                calendar._rows = [{"id": title, "title": title, "at": at.timestamp(), "until": None, "kind": "task", "repeat": None,
                                   "by": "owner", "chat": "main", "note": "", "done": None}
                                  for title, at in (("Sunday", following - timedelta(minutes=45)), ("Monday", following + timedelta(minutes=15)))]
                week = calendar.week(start=monday.isoformat())
                self.assertEqual(week["end"], following.timestamp())
                self.assertEqual([row["title"] for row in week["entries"]], ["Sunday"])
                self.assertEqual(week, calendar.week(start=monday.isoformat(), end=following.isoformat()))

    def test_a_week_from_one_of_the_last_days_there_are_is_seven_days_long(self):
        for start in (datetime(9999, 12, 25), datetime(9999, 12, 30), datetime(9999, 12, 31, 23, 59)):
            with self.subTest(start=start):
                saved = datetime(9999, 12, 31, 23, 59, 30)
                calendar = LifeCalendar(SimpleNamespace(clock=datetime(2027, 1, 4).timestamp, paused=False, activity=SimpleNamespace(shown=lambda *a: [])))
                calendar._rows = [{"id": 1, "title": "last", "at": saved.timestamp(), "until": None, "kind": "task", "repeat": None,
                                   "by": "owner", "chat": "main", "note": "", "done": None}]
                week = calendar.week(start=start.isoformat())
                self.assertEqual(week["end"], start.timestamp() + 7 * 86400)
                self.assertEqual([row["title"] for row in week["entries"]], ["last"])

    def test_a_week_of_the_last_days_there_are_has_the_repeats_that_are_in_it_and_no_more(self):
        def row(id, first):
            return {"id": id, "title": id, "at": first.timestamp(), "until": first.timestamp() + 3600, "kind": "task", "repeat": "daily",
                    "by": "owner", "chat": "main", "note": "", "done": None}

        calendar = LifeCalendar(SimpleNamespace(clock=datetime(2027, 1, 4).timestamp, paused=False, activity=SimpleNamespace(shown=lambda *a: [])))
        calendar._rows = [row("early", datetime(2030, 7, 1, 10)), row("late", datetime(9999, 12, 29, 10)),
                          {**row("weekly", datetime(9999, 12, 20, 10)), "repeat": "weekly"}]
        week = calendar.week(start=datetime(9999, 12, 27).isoformat())  # the days after the last one are no days of a repeat
        shown = [(entry["title"], self.local(entry["start"])) for entry in week["entries"]]
        self.assertEqual(shown, [("early", datetime(9999, 12, 27, 10)), ("weekly", datetime(9999, 12, 27, 10)), ("early", datetime(9999, 12, 28, 10))]
                         + [(title, datetime(9999, 12, day, 10)) for day in (29, 30, 31) for title in ("early", "late")])

    def test_tomorrow_at_a_time_is_the_next_local_date(self):
        for now, expected in ((datetime(2026, 3, 7, 10), datetime(2026, 3, 8, 9)),
                              (datetime(2026, 10, 31, 10), datetime(2026, 11, 1, 9))):
            with self.subTest(now=now):
                self.assertEqual(self.local(seconds("09:00", now.timestamp())), expected)

    def test_a_time_skipped_by_the_change_comes_just_after_it_that_day_only(self):
        first = datetime(2026, 3, 6, 2, 30)
        self.assertEqual(self.last(first, "daily", datetime(2026, 3, 8, 12)), datetime(2026, 3, 8, 3, 30))
        self.assertEqual(self.last(first, "daily", datetime(2026, 3, 9, 12)), datetime(2026, 3, 9, 2, 30))

    def test_one_that_came_due_late_does_not_swallow_the_next(self):
        # The computer was off until the next morning, 30 minutes before the next time.
        last, following = _around(datetime(2026, 10, 30, 9).timestamp(), "daily", datetime(2026, 11, 2, 8, 30).timestamp())
        self.assertEqual((self.local(last), self.local(following)), (datetime(2026, 11, 1, 9), datetime(2026, 11, 2, 9)))

    def test_a_first_time_in_the_repeated_fall_back_hour_keeps_which_one_it_was(self):
        second = datetime(2026, 11, 1, 1, 30, fold=1).timestamp()   # 01:30 EST, the second one
        self.assertEqual(second - datetime(2026, 11, 1, 1, 30).timestamp(), 3600)
        self.assertEqual(_around(second, "daily", second + 1)[0], second)
        starts = _times({"at": second, "repeat": "daily"}, datetime(2026, 11, 1).timestamp(), datetime(2026, 11, 3).timestamp())
        self.assertEqual(starts[0], second)
        self.assertEqual(self.local(starts[1]), datetime(2026, 11, 2, 1, 30))

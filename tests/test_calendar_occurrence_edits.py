"""What the calendar route does with one occurrence of an entry that repeats, and with a request it refuses: the times a
frontend gives are those of the occurrence it shows, and a request that is refused changes nothing."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

from test_life_exchange import ExchangeCase

from harness.sdk import Problem
from harness_agent import host
from harness_agent.runtime.life_calendar import CALENDAR


def day(first: float, n: int) -> float:
    return (datetime.fromtimestamp(first) + timedelta(days=n)).timestamp()


class OccurrenceCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        # 09:00 three days from now, and the four days from then that the frontend shows
        self.first = (datetime.fromtimestamp(time.time()).replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=3)).timestamp()
        self.second = day(self.first, 1)
        self.stretch = {"from": self.first - 3600, "to": day(self.first, 4) - 7200}

    def ask(self, **body):
        return json.loads(json.dumps(host.api["calendar"](self.server, {"identity": "ada", **self.stretch, **body})))

    def daily(self):
        return self.ask(action="add", title="stand-up", kind="task", at=self.first, until=self.first + 3600, repeat="daily", note="kiwi")["result"]["id"]

    def shown(self, answer, entry):
        return [(row["start"], (row["end"] - row["start"]) / 60) for row in answer["entries"] if row["id"] == entry]

    def hours(self, minutes=60, first=None):
        return [(day(self.first if first is None else first, n), minutes) for n in range(4)]


class OccurrenceTests(OccurrenceCase):
    def test_the_start_of_an_occurrence_is_not_a_new_start(self):
        """Undo of a change of the title gives every field back, with the times of the occurrence that was edited."""
        path = self.daily()
        self.ask(action="update", id=path, title="edited")
        undone = self.ask(action="update", id=path, title="stand-up", kind="task", at=self.second, until=self.second + 3600, repeat="daily", note="kiwi")
        self.assertEqual(self.shown(undone, path), self.hours())
        entry = self.content(self.ada, path)
        self.assertEqual((entry["text"], entry["time"], entry["lasts"]), ("stand-up\nkiwi", self.first, 3600))

    def test_an_end_alone_is_the_end_of_the_occurrence_it_follows(self):
        path = self.daily()
        longer = self.ask(action="update", id=path, until=self.second + 5400)
        self.assertEqual(self.shown(longer, path), self.hours(90))
        self.assertEqual(self.content(self.ada, path)["time"], self.first)
        # of the first one too, and at a time of day
        self.assertEqual(self.shown(self.ask(action="update", id=path, until=self.first + 1800), path), self.hours(30))
        self.assertEqual(self.shown(self.ask(action="update", id=path, until="10:15"), path), self.hours(75))

    def test_an_end_with_the_start_of_its_occurrence(self):
        path = self.daily()
        longer = self.ask(action="update", id=path, at=self.second, until=self.second + 5400)
        self.assertEqual(self.shown(longer, path), self.hours(90))
        self.assertEqual(self.content(self.ada, path)["time"], self.first)

    def test_a_new_start_counts_from_that_occurrence_on_and_the_end_given_is_its_end(self):
        path = self.daily()
        later = self.ask(action="update", id=path, at=self.second + 900, until=self.second + 3600)
        self.assertEqual(self.shown(later, path), self.hours(45, self.second + 900)[:3])

    def test_an_end_that_is_no_end_of_an_occurrence(self):
        path = self.daily()
        before = self.content(self.ada, path)
        for until in (self.first, self.second, self.first - 60):
            with self.subTest(until=until), self.assertRaises(Problem) as refused:
                self.ask(action="update", id=path, until=until)
            self.assertIn(refused.exception.code, ("calendar_time", "calendar_refused"))
        self.assertEqual(self.content(self.ada, path), before)

    def test_an_entry_that_does_not_repeat_is_as_it_was(self):
        path = self.ask(action="add", title="once", at=self.first, until=self.first + 3600)["result"]["id"]
        long = (self.second + 1800 - self.first) / 60
        self.assertEqual(self.shown(self.ask(action="update", id=path, until=self.second + 1800), path), [(self.first, long)])
        self.assertEqual(self.shown(self.ask(action="update", id=path, at=self.second), path), [(self.second, long)])


class RefusedTests(OccurrenceCase):
    def test_a_stretch_that_cannot_be_read_changes_nothing(self):
        path = self.daily()
        before = self.content(self.ada, path)
        for body in ({"action": "add", "title": "partial", "at": self.first}, {"action": "update", "id": path, "title": "partial"},
                     {"action": "remove", "id": path}):
            for stretch in ({"from": "oops"}, {"to": "oops"}):
                with self.subTest(body=body, stretch=stretch), self.assertRaises(ValueError):
                    self.ask(**body, **stretch)
        self.assertEqual((self.names(self.ada, CALENDAR), self.content(self.ada, path)), (["1"], before))

    def test_a_repeat_that_is_no_text_is_refused_as_any_other(self):
        path = self.daily()
        for body in ({"action": "add", "title": "day", "at": self.first, "repeat": ["daily"]},
                     {"action": "add", "title": "day", "at": self.first, "repeat": {"every": "day"}},
                     {"action": "update", "id": path, "repeat": 1}):
            with self.subTest(body), self.assertRaises(Problem) as refused:
                self.ask(**body)
            self.assertEqual(refused.exception.code, "calendar_repeat")
        self.assertEqual(self.names(self.ada, CALENDAR), ["1"])

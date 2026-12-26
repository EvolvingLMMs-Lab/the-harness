"""The calendar of the App (harness_agent.app.calendar): entries that come due by a clock event and by nothing else, made
by an object of the world or a participant outside with the same program, and read by a range of time."""

from __future__ import annotations

import ast
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import calendar, exchanged
from harness_agent.app.calendar import CHANGE, CREATE, REMOVE
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, Event, WorldError
from test_agent_app import AppCase
from test_agent_app_chat import comes_twice, gave
from test_world_objects import execute
from test_world_programs import CALL, source

ADA = {"platform": "mail", "account": "ada"}
CALENDAR = "/App/calendar"
DAY = 86400
NINE = datetime(2026, 6, 1, 9).timestamp()  # a Monday; no zone changes its clock in the days that follow


def day(n, hour=9):
    return datetime(2026, 6, 1 + n, hour).timestamp()


class CalendarCase(AppCase):
    COMPONENTS = (calendar.CALENDAR,)  # alone, so that the only waits for the clock are those of its entries

    def setUp(self):
        super().setUp()
        self.agent = self.add("caller", {"programs": {"call": CALL}})

    def begin(self, time=NINE - 100):
        self.w.begin()
        self.clock(time)

    def clock(self, time):
        """The numbers and paths of what the clock event had executed."""
        before = self.last()
        self.w.event_occurred(CLOCK_EVENT, time)
        found = list(self.w.executions(before))
        self.assertTrue(all((record.cause, record.program) == (Event(CLOCK_EVENT), "come_due") for record in found))
        return [record.path for record in found]

    def comes(self, kind, content=None, entry=None, participant=ADA):
        self.external("calendar", kind, participant=participant, content=content, object=entry)

    def ask(self, program, path=CALENDAR, **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def create(self, text="tea", time=NINE, **given):
        return self.ask("create", text=text, time=time, **given)

    def entry(self, path=f"{CALENDAR}/1"):
        return self.ask("read", path)

    def times(self, **asked):
        found = self.ask("read", **asked)
        return [(entry["text"], entry["at"]) for entry in found["entries"]], found["after"]


class ComingDueTests(CalendarCase):
    def test_the_app_contains_the_calendar(self):
        self.assertIn("calendar", self.names("/App"))
        self.assertLessEqual({"create", "change", "remove", "read"}, set(self.w.programs(self.w.resolve(CALENDAR))))
        self.assertEqual(self.names(CALENDAR), [])
        self.assertIsNone(self.w.earliest_awaited_time())

    def test_an_entry_comes_due_once_when_the_clock_reaches_its_time(self):
        self.begin()
        path = self.create()
        self.assertEqual((path, self.names(CALENDAR)), (f"{CALENDAR}/1", ["1"]))
        self.assertEqual(self.entry(), {"text": "tea", "time": NINE, "repeat": None, "creator": {"object": "/caller"},
                                        "created": NINE - 100, "state": "planned", "due": None, "next": NINE})
        self.assertEqual(self.w.earliest_awaited_time(), NINE)
        self.assertEqual(self.clock(NINE - 1), [])
        self.assertEqual(self.entry()["state"], "planned")
        self.assertEqual(self.clock(NINE), [path])
        self.assertEqual(self.w.content(self.w.resolve(path)).get("waits"), None)
        entry = self.entry()
        self.assertEqual((entry["state"], entry["due"], entry["next"]), ("due", NINE, None))
        self.assertIsNone(self.w.earliest_awaited_time())
        self.assertEqual((self.clock(NINE), self.clock(NINE + DAY)), ([], []))

    def test_an_entry_that_repeats_comes_due_each_time(self):
        self.begin()
        path = self.create(repeat="daily")
        weekly = self.create("report", NINE, repeat="weekly")
        for n in range(7):
            self.assertEqual(self.w.earliest_awaited_time(), day(n))
            self.assertEqual(self.clock(day(n) - 1), [])
            self.assertEqual(self.clock(day(n)), [path] if n else [path, weekly])
            self.assertEqual((self.entry()["state"], self.entry()["due"], self.entry()["next"]), ("due", day(n), day(n + 1)))
        self.assertEqual(self.clock(day(7) + 5), [path, weekly])
        self.assertEqual(self.entry(weekly)["next"], day(14))

    def test_a_clock_that_passed_several_times_has_an_entry_come_due_once(self):
        self.begin()
        path = self.create(repeat="daily")
        self.assertEqual(self.clock(day(4, 12)), [path])
        self.assertEqual((self.entry()["due"], self.entry()["next"]), (day(4), day(5)))

    def test_a_time_that_is_over_comes_due_with_the_next_clock_event(self):
        self.begin(day(3, 12))
        once, daily = self.create(), self.create(repeat="daily")
        self.assertEqual(self.clock(day(3, 13)), [once, daily])
        self.assertEqual((self.entry(daily)["due"], self.w.earliest_awaited_time()), (day(3), day(4)))

    def test_only_a_clock_event_has_an_entry_come_due(self):
        self.begin()
        self.create(repeat="daily")
        still = self.disk()
        self.w.begin()
        self.w.earliest_awaited_time(), self.names(CALENDAR), self.content(f"{CALENDAR}/1")
        self.assertEqual(self.disk(), still)
        text = Path(calendar.__file__).read_text(encoding="utf-8")
        imported = {name.name for node in ast.walk(ast.parse(text)) if isinstance(node, (ast.Import, ast.ImportFrom)) for name in node.names}
        self.assertFalse(imported & {"time", "threading", "asyncio", "sched", "signal", "Thread", "Timer", "sleep"}, imported)
        self.assertIsNone(re.search(r"\.now\(|utcnow|today\(|sleep|time\.time|monotonic|Timer|Thread", text))

    def test_the_world_is_opened_again(self):
        self.begin()
        daily, once = self.create(repeat="daily"), self.create("call", day(1, 10))
        self.clock(NINE)
        entries = [self.entry(daily), self.entry(once)]
        self.open()
        self.w.begin()
        self.assertEqual([self.entry(daily), self.entry(once)], entries)
        self.assertEqual(self.w.earliest_awaited_time(), day(1))
        self.assertEqual(self.clock(day(1, 10)), [daily, once])
        self.assertEqual(self.entry(once)["state"], "due")

    def test_a_time_that_repeats_keeps_its_time_of_day(self):
        for month in range(1, 13):
            first = datetime(2026, month, 1, 9)
            at = first.timestamp()
            for n in range(1, 40):
                last, at = calendar._around(first.timestamp(), "daily", at)
                self.assertEqual((datetime.fromtimestamp(at).hour, datetime.fromtimestamp(at).toordinal()), (9, first.toordinal() + n))
                self.assertEqual(calendar._around(first.timestamp(), "daily", at - 1), (last, at))


class ChangingTests(CalendarCase):
    def test_another_time_is_waited_for_in_place_of_the_former(self):
        self.begin()
        path = self.create()
        self.ask("change", entry=path, time=day(2))
        self.assertEqual(self.w.earliest_awaited_time(), day(2))
        self.assertEqual(self.clock(day(1)), [])
        self.ask("change", entry=path, time=day(1, 12), text="coffee")
        self.assertEqual(self.clock(day(1, 12)), [path])
        self.assertEqual((self.entry()["text"], self.entry()["state"]), ("coffee", "due"))
        self.ask("change", entry=path, time=day(3))  # planned again
        self.assertEqual((self.entry()["state"], self.entry()["due"], self.entry()["next"]), ("planned", None, day(3)))
        self.assertEqual(self.clock(day(3)), [path])

    def test_what_is_not_changed_stays(self):
        self.begin()
        path = self.create(repeat="daily")
        self.clock(NINE)
        before = self.entry()
        self.ask("change", entry=path, text="coffee", time=NINE)
        self.assertEqual(self.entry(), before | {"text": "coffee"})
        self.ask("change", entry=path, repeat="weekly")
        self.assertEqual(self.entry(), before | {"text": "coffee", "repeat": "weekly", "next": day(7)})
        self.ask("change", entry=path, repeat=None)
        self.assertEqual((self.entry()["next"], self.w.earliest_awaited_time()), (None, None))
        self.clock(day(3, 12))
        self.ask("change", entry=path, repeat="daily")
        self.assertEqual((self.entry()["state"], self.entry()["next"]), ("due", day(4)))

    def test_what_an_entry_can_have_besides(self):
        self.begin()
        path = self.create(lasts=1800, kind="reminder")
        self.assertEqual((self.entry()["lasts"], self.entry()["kind"]), (1800, "reminder"))
        self.ask("change", entry=path, time=day(1), text="coffee")
        self.assertEqual((self.entry()["lasts"], self.entry()["next"]), (1800, day(1)))
        self.ask("change", entry=path, lasts=None, kind=None)
        self.assertEqual({"lasts", "kind"} & set(self.entry()), set())
        was = self.entry()
        self.assertEqual(self.ask("remove", entry=path), was)
        for wrong in ({"lasts": 0}, {"lasts": -1}, {"lasts": "1"}, {"kind": ""}, {"kind": 3}, {"kind": "x" * 41}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.create(**wrong)

    def test_a_time_can_be_given_as_local_time(self):
        self.begin()
        path = self.create(time="2026-06-02T09:00")
        self.assertEqual(self.entry()["time"], day(1))
        self.ask("change", entry=path, time="2026-06-03T09:00")
        self.assertEqual((self.entry()["time"], self.w.earliest_awaited_time()), (day(2), day(2)))
        self.assertEqual(self.times(**{"from": "2026-06-03T09:00", "until": "2026-06-04"}), ([("tea", day(2))], None))
        self.assertEqual(self.times(until="2026-06-03T09:00"), ([], None))

    def test_a_removed_entry_is_not_waited_for(self):
        self.begin()
        first, second = self.create(repeat="daily"), self.create("call", day(1))
        self.ask("remove", entry=first)
        self.assertEqual((self.w.earliest_awaited_time(), self.names(CALENDAR)), (day(1), ["2"]))
        self.assertEqual(self.times(), ([("call", day(1))], None))
        self.assertEqual(self.clock(NINE), [])
        self.ask("remove", entry=second)
        self.assertIsNone(self.w.earliest_awaited_time())
        self.assertEqual(self.create(), f"{CALENDAR}/3")  # a number is given once

    def test_what_is_not_right_changes_nothing(self):
        self.begin()
        path = self.create()
        tea = {"text": "tea", "time": NINE}
        for program, given in (
                ("create", {}), ("create", {"text": "tea"}), ("create", {"time": NINE}), ("create", tea | {"text": " "}),
                ("create", tea | {"text": 1}), ("create", tea | {"time": "09:00"}), ("create", tea | {"time": True}),
                ("create", tea | {"repeat": "hourly"}), ("create", tea | {"repeat": ["daily"]}), ("create", tea | {"state": "due"}),
                ("create", tea | {"time": NINE * 1000, "repeat": "daily"}), ("change", {"entry": path}), ("change", tea),
                ("change", {"entry": f"{CALENDAR}/2", "text": "x"}), ("change", {"entry": CALENDAR, "text": "x"}),
                ("change", {"entry": "/caller", "text": "x"}), ("change", {"entry": path, "time": None}), ("remove", {}),
                ("remove", {"entry": f"{CALENDAR}/2"}), ("remove", {"entry": "/App/chat"}), ("remove", {"entry": path, "text": "x"})):
            still = self.disk()
            with self.subTest(f"{program} {given}"), self.assertRaises(WorldError):
                self.ask(program, **given)
            self.assertEqual(self.disk(), still)


class ParticipantTests(CalendarCase):
    def test_a_participant_creates_changes_and_removes_with_the_same_programs(self):
        self.begin()
        self.create()
        before = self.last()
        self.comes(CREATE, {"text": "lunch", "time": day(1), "repeat": "daily"})
        path = f"{CALENDAR}/2"
        self.assertEqual(self.steps(before), [("/App", "receive"), (CALENDAR, "receive"), (CALENDAR, "create"), (path, "plan")])
        self.assertEqual(self.entry(path), {"participant": ADA, "text": "lunch", "time": day(1), "repeat": "daily", "creator": ADA, "created": NINE - 100,
                                            "state": "planned", "due": None, "next": day(1)})
        self.assertEqual(self.w.earliest_awaited_time(), NINE)
        self.comes(CHANGE, {"time": NINE - 10}, path)
        self.assertEqual((self.clock(NINE - 10), self.entry(path)["creator"]), ([path], ADA))
        self.comes(CHANGE, {"text": "supper"}, f"{CALENDAR}/1")  # which an object of the world created
        self.assertEqual((self.entry()["text"], self.entry()["creator"]), ("supper", {"object": "/caller"}))
        self.comes(REMOVE, None, path)
        self.assertEqual((self.names(CALENDAR), self.w.earliest_awaited_time(), self.sent), (["1"], NINE, []))

    def test_every_participant_is_handled_alike(self):
        self.begin()
        runs = []
        for participant in ({"platform": "app", "account": "owner"}, {"platform": "app", "account": "agent"}):
            before, path = self.last(), f"{CALENDAR}/{len(runs) + 1}"
            self.comes(CREATE, {"text": "tea", "time": NINE}, participant=participant)
            self.comes(CHANGE, {"text": "coffee"}, path, participant)
            self.assertEqual(self.entry(path)["creator"], participant)
            told = str([(record.number - before, type(record.cause).__name__, record.path, record.program, record.arguments, record.result,
                         [(change.how, change.path) for change in record.changed]) for record in self.w.executions(before)])
            runs.append(told.replace(participant["account"], "WHO").replace(path, "ENTRY"))
        self.assertEqual(*runs)
        self.assertIn("WHO", runs[0])

    def test_an_entry_that_comes_in_twice_is_created_once(self):
        self.begin()
        tea = {"text": "tea", "time": NINE}
        path = comes_twice(self, "calendar", CREATE, participant=ADA, content=tea)
        self.assertEqual((path, self.names(CALENDAR), self.times()), (f"{CALENDAR}/1", ["1"], ([("tea", NINE)], None)))
        self.comes(CREATE, tea)
        self.comes(CREATE, tea)
        self.assertEqual(self.names(CALENDAR), ["1", "2", "3"])
        self.ask("remove", entry=path)
        again = lambda: self.external("calendar", CREATE, participant=ADA, content=tea, id="e1")
        self.assertEqual(gave(self, "calendar", again), [{"kind": CREATE, "object": None}])  # it stays removed
        self.assertEqual(self.names(CALENDAR), ["2", "3"])

    def test_the_calendar_says_what_happened(self):
        self.begin()
        path = f"{CALENDAR}/1"
        for kind, content in ((CREATE, {"text": "tea", "time": NINE}), (CHANGE, {"text": "coffee"}), (REMOVE, None)):
            entry = None if kind == CREATE else path
            self.assertEqual(gave(self, "calendar", lambda: self.comes(kind, content, entry)), [{"kind": kind, "object": path}])
            self.assertEqual(self.names(CALENDAR), [] if kind == REMOVE else ["1"])

    def test_a_creator_cannot_be_forged(self):
        self.begin()
        for name in ("creator", "participant"):
            with self.subTest(name):
                still = self.disk()
                with self.assertRaisesRegex(WorldError, name):
                    self.create(**{name: ADA})
                self.assertEqual(self.disk(), still)
        self.refused(exchanged("calendar", CREATE, participant=ADA, content={"text": "tea", "time": NINE, "creator": {"object": "/Agent"}}))
        self.comes(CREATE, {"text": "tea", "time": NINE, "participant": {"platform": "mail", "account": "bob"}})
        self.assertEqual(self.entry()["creator"], ADA)

    def test_what_the_calendar_does_not_know_is_refused(self):
        self.begin()
        path, tea = self.create(), {"text": "tea", "time": NINE}
        for value in (exchanged("calendar", "poke", participant=ADA), exchanged("calendar", "read", participant=ADA, content={}),
                      exchanged("calendar", CREATE, content=tea), exchanged("calendar", CREATE, participant=ADA), {"component": "calendar"},
                      exchanged("calendar", CREATE, participant="ada", content=tea), exchanged("calendar", CREATE, participant=ADA, content="tea"),
                      exchanged("calendar", CHANGE, participant=ADA, content=tea), exchanged("calendar", REMOVE, participant=ADA),
                      exchanged("calendar", CHANGE, participant=ADA, content=tea, object=f"{CALENDAR}/2"),
                      exchanged("calendar", REMOVE, participant=ADA, object="/caller"), exchanged("calendar", REMOVE, object=path),
                      exchanged("calendar", "sent", object=path)):
            with self.subTest(value):
                self.refused(value)


class PermissionTests(CalendarCase):
    def test_only_the_programs_of_the_calendar_change_it(self):
        self.begin()
        path = self.create()
        value = exchanged("calendar", CREATE, participant=ADA, content={"text": "forged", "time": NINE})
        for at, program, given in ((CALENDAR, "receive", value), ("/App", "receive", {"event": EXTERNAL_EVENT, "value": value}),
                                   (path, "plan", {"text": "forged"}), (path, "come_due", {"value": NINE})):
            still = self.disk()
            with self.subTest(f"{at} {program}"), self.assertRaisesRegex(WorldError, "does not let"):
                self.ask(program, at, **given)
            self.assertEqual(self.disk(), still)

    def test_source_of_another_object_cannot_change_it(self):
        attempts = [text.replace("PATH", repr(path)) for path in (CALENDAR, f"{CALENDAR}/1") for text in (
            "me.change(PATH, {})", "me.content(PATH)['state'] = 'due'", "me.remove(PATH)", "me.create(PATH + '/9', {})",
            "me.create_at_top_level(PATH[1:] + '/9', {})", "me._world._change(PATH, {})", "me.id(PATH).change({})",
            "me.cancel_wait('clock event', PATH, 1)", "me.wait('clock event', PATH, 1)",
            "for step in PATH.split('/')[1:]:\n    me.move(step)\nme.remove('1')")]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts)}})
        self.begin()
        self.create()
        for number, text in enumerate(attempts):
            still = self.disk()
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
            self.assertEqual(self.disk(), still)


class ReadingTests(CalendarCase):
    def test_entries_are_read_by_range_and_part(self):
        self.begin()
        for text, n in (("c", 2), ("a", 0), ("d", 3), ("b", 1), ("e", 3)):
            self.create(text, day(n))
        a, b, c, d, e = everything = [("a", day(0)), ("b", day(1)), ("c", day(2)), ("d", day(3)), ("e", day(3))]
        self.assertEqual(self.times(), (everything, None))
        self.assertEqual(self.times(**{"from": day(1)}), ([b, c, d, e], None))
        self.assertEqual(self.times(**{"from": day(1), "until": day(3)}), ([b, c], None))
        self.assertEqual(self.times(until=day(0)), ([], None))
        found, after = self.times(limit=2)
        self.assertEqual(found, [a, b])
        found, after = self.times(limit=2, after=after)
        self.assertEqual(found, [c, d])
        self.assertEqual(self.times(limit=2, after=after), ([e], None))  # of the same time as the one before
        self.assertEqual(self.times(limit=5), (everything, None))
        first = self.ask("read", limit=1)["entries"][0]
        self.assertEqual(first, {"entry": f"{CALENDAR}/2", "at": day(0)} | self.entry(f"{CALENDAR}/2"))
        for wrong in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"from": "1"}, {"until": "1"}, {"after": 3}, {"after": ["a", 1]}, {"since": 3}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.times(**wrong)

    def test_an_entry_that_repeats_is_read_at_its_first_time_in_the_range(self):
        self.begin()
        self.create("daily", day(0), repeat="daily")
        self.create("weekly", day(1), repeat="weekly")
        self.assertEqual(self.times(**{"from": day(3), "until": day(5)}), ([("daily", day(3))], None))
        self.assertEqual(self.times(**{"from": day(8, 0), "until": day(9)}), ([("daily", day(8)), ("weekly", day(8))], None))
        self.ask("change", entry=f"{CALENDAR}/1", time=day(4), repeat=None)
        self.assertEqual(self.times(**{"from": day(4)}), ([("daily", day(4)), ("weekly", day(8))], None))
        self.assertEqual(self.times(**{"from": day(5), "until": day(8)}), ([], None))

    def test_a_few_of_thousands_of_entries_are_read_without_the_others(self):
        self.begin()
        self.create("1", 0)
        at = self.w.resolve(CALENDAR)
        with mock.patch("os.fsync"), self.w._changing():
            self.store.change(at.key, self.w.content(at) | {"last": 5000, "entries": {str(n): [n * 10, None] for n in range(1, 5001)}})
            for n in range(2, 5001):
                self.store.create(self.w._container_key(at)[1], str(n), calendar._entry(
                    {"text": str(n), "time": n * 10, "repeat": None, "creator": ADA, "created": 0}, at.id))
        read, content, before = [], self.store.content, self.last()
        with mock.patch.object(self.store, "content", lambda key: read.append(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every entry")):
            self.assertEqual(self.times(limit=2, **{"from": 30000}), ([("3000", 30000), ("3001", 30010)], [30010, 3001]))
        self.assertLess(len(set(read)), 10)
        self.assertLess(self.last() - before, 10)


if __name__ == "__main__":
    unittest.main()

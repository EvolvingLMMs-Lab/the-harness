"""Startup and events in one agent's world (harness_agent.world): a program is executed when the world begins with
its object, when an event the object waits for occurs, or when another program calls it, and never otherwise."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.world import (CLOCK_EVENT, EVENTS, EXTERNAL_EVENT, SIGNAL, Call, Event, NoSuchProgram,
                                 Refused, Startup, WorkDirectory, World, WorldError)
from test_world_objects import everything, execute
from test_world_programs import CALL, PUT, ProgramCase, having, source

WORLD = REPO / "packages" / "agent" / "harness_agent" / "world"
NOTE = source("me.change(me.content() | {'seen': me.content().get('seen', []) + [a]})\nreturn a.get('value')")
WAIT = source("me.wait(a['event'], a.get('program', 'note'), a.get('time'))")
CANCEL = source("me.cancel_wait(a['event'], a.get('program', 'note'), a.get('time'))")
WAITING = having(note=NOTE, wait=WAIT, cancel=CANCEL, call=CALL, put=PUT, move=source("return me.move(a['step'])"))


def starting(body, **options):
    """An object whose program `go` is executed when the world begins."""
    return having(fields={"startup": "go"}, go=source(body), **options)


def noting(*waits, **sources):
    """An object that at its startup begins to wait, each time for `note` to be executed."""
    return starting("\n".join(f"me.wait({', '.join(map(repr, wait))})" for wait in waits), note=NOTE, **sources)


class EventCase(ProgramCase):
    def begun(self, **objects):
        """The world has begun with these objects; external events enter at the first."""
        made = self.begin(**objects)
        with self.w.initial_state() as state:
            state.external_events_enter_at(made[0])
        self.w.begin()
        return made

    def seen(self, obj):
        return [arguments["value"] for arguments in self.w.content(obj).get("seen", [])]

    def causes(self, after=0):
        return [(record.path, record.program, record.cause) for record in self.w.executions(after)]

    def reopen(self):
        self.w.close()
        self.w = self.world(top_level={"work": WorkDirectory(self.dir)})


class StartupTests(EventCase):
    def test_each_initial_object_is_started_once(self):
        count = source("me.change(me.content() | {'n': me.content().get('n', 0) + 1})")
        a, plain = self.begin(a=having(fields={"startup": "count"}, count=count), plain=having(count=count))
        with self.w.initial_state() as state:
            inner = state.create(plain, "inner", having(fields={"startup": "count"}, count=count))
        self.assertEqual(self.records(), [])
        self.w.begin()
        started = [("/a", "count", Startup()), ("/plain/inner", "count", Startup())]
        self.assertEqual(self.causes(), started)
        self.assertEqual([self.w.content(obj).get("n") for obj in (a, inner, plain)], [1, 1, None])
        self.reopen()  # with this the log of SQLite is over
        still = self.disk()
        self.w.begin()
        self.reopen()
        self.w.begin()
        self.assertEqual((self.causes(), self.disk()), (started, still))
        with self.assertRaises(Refused), self.w.initial_state():
            self.fail("the world has begun")

    def test_an_object_created_later_is_not_an_initial_object(self):
        self.begun(a=starting("me.create('n', {'startup': 'go', 'programs': me.content()['programs']})"))
        self.reopen()
        self.w.begin()
        self.assertEqual(self.causes(), [("/a", "go", Startup())])

    def test_a_startup_that_fails_keeps_no_other_from_being_executed(self):
        with self.assertLogs("harness_agent.world", "WARNING") as logs:
            a, bad, missing, last = self.begun(
                a=starting("me.change(me.content() | {'x': 1})"), bad=starting("me.change({'x': 1})\n1 / 0"),
                missing={"startup": "none"}, last=starting("me.change(me.content() | {'x': 1})"))
        self.assertEqual(len(logs.output), 2)
        self.assertEqual([self.w.content(obj).get("x") for obj in (a, bad, missing, last)], [1, None, None, 1])
        # What changed nothing but failed is recorded as well: nothing is changed by it, as it takes no wait away.
        self.assertEqual([(one.path, one.cause, [change.path for change in one.changed], one.failure) for one in self.records()], [
            ("/a", Startup(), ["/a"], None), ("/bad", Startup(), [], "'go' of '/bad': ZeroDivisionError: division by zero"),
            ("/missing", Startup(), [], "'/missing' has no program 'none'"), ("/last", Startup(), ["/last"], None)])
        self.reopen()  # with this the log of SQLite is over
        still = self.disk()
        self.reopen()
        self.w.begin()
        self.assertEqual((len(self.records()), self.disk()), (4, still))

    def test_a_startup_of_an_object_that_is_gone_has_no_record(self):
        with self.assertLogs("harness_agent.world", "WARNING"):
            self.begun(a=starting("me.call('/b', 'leave')"), b=starting("pass", leave=source("me.remove()")))
        self.assertEqual([(path, program) for path, program, _ in self.causes()], [("/a", "go"), ("/b", "leave")])
        self.assertEqual(self.w._own.startups_left(), [])

    def test_startups_cut_short_are_executed_when_the_world_is_opened_again(self):
        self.begin(**{name: starting("me.change(me.content() | {'x': 1})") for name in "abc"})
        whole, done = World._execute_programs, []

        def dying(*given):
            if done:
                raise KeyboardInterrupt
            done.append(whole(*given))

        with mock.patch.object(World, "_execute_programs", dying), self.assertRaises(KeyboardInterrupt):
            self.w.begin()
        self.assertEqual([path for path, *_ in self.causes()], ["/a"])
        self.reopen()
        self.w.begin()
        self.assertEqual([path for path, *_ in self.causes()], ["/a", "/b", "/c"])

    def test_two_openings_of_one_world_begin_it_once(self):
        self.begin(a=starting("me.change(me.content() | {'x': 1})"))
        other, read = self.world(top_level={"work": WorkDirectory(self.dir)}), self.w._own.begun

        def late():
            """What this opening read before the other one began the world."""
            self.w._own.begun = read
            before = read()
            other.begin()
            return before

        self.w._own.begun = late
        self.w.begin()
        self.assertEqual(self.causes(), [("/a", "go", Startup())])

    def test_nothing_is_executed_before_the_world_begins(self):
        [a] = self.begin(a=noting((EXTERNAL_EVENT, "note")))
        still = self.disk()
        with self.assertRaisesRegex(Refused, "not begun"):
            self.w.event_occurred(EXTERNAL_EVENT)
        with self.assertRaisesRegex(Refused, "not begun"):
            self.w._execute_programs(Startup(), [(a, "go", lambda: None)], {})
        self.assertEqual((self.disk(), self.records()), (still, []))

    def test_what_an_initial_object_can_say(self):
        with self.w.initial_state() as state:
            for wrong in (3, ["go"], True):
                with self.assertRaises(Refused):
                    state.create(None, "n", {"startup": wrong})
            with self.assertRaises(Refused):
                state.create(None, "n", {"waits": [{"event": EXTERNAL_EVENT, "program": "go"}]})


class WaitTests(EventCase):
    def test_a_program_is_executed_when_what_its_object_waits_for_occurs(self):
        a, idle = self.begun(a=WAITING, idle=WAITING)
        self.w.event_occurred(EXTERNAL_EVENT, "early")
        self.assertEqual(self.records(), [])
        execute(self.w, a, "wait", {"event": EXTERNAL_EVENT})
        self.assertEqual(self.w.content(a)["waits"], [{"event": EXTERNAL_EVENT, "program": "note"}])
        self.assertEqual([change.path for change in self.records()[-1].changed], ["/a"])
        self.w.event_occurred(CLOCK_EVENT, 10 ** 9)
        self.assertEqual(len(self.records()), 1)
        for value in ({"text": "hi", "list": [1, None]}, None):
            self.w.event_occurred(EXTERNAL_EVENT, value)
            record = self.records()[-1]
            self.assertEqual((record.object, record.program, record.cause, record.arguments),
                             (a, "note", Event(EXTERNAL_EVENT), {"event": EXTERNAL_EVENT, "value": value}))
        self.assertEqual(len(self.records()), 3)
        self.assertEqual(self.w.content(idle), WAITING | {"permissions": {"*": {"*": True}}})
        execute(self.w, a, "cancel", {"event": EXTERNAL_EVENT})
        self.w.event_occurred(EXTERNAL_EVENT, "late")
        self.assertEqual(len(self.records()), 4)
        self.assertNotIn("waits", self.w.content(a))

    def test_there_are_three_events_and_each_is_waited_for_in_its_own_way(self):
        self.assertEqual(EVENTS, ("external event", "clock event", "signal"))
        [a] = self.begun(a=WAITING)
        for event in ("tick", "external", "", None, 3, ["signal"], "Signal"):
            self.refused(WorldError, a, "wait", {"event": event}, "there is no event")
            with self.assertRaises(Refused):
                self.w.event_occurred(event)
        for time in (None, "5", True, [5]):
            self.refused(WorldError, a, "wait", {"event": CLOCK_EVENT, "time": time}, "finite number")
        for event in (EXTERNAL_EVENT, SIGNAL):
            self.refused(WorldError, a, "wait", {"event": event, "time": 5}, "only a clock event")
        for program in ("none", "waits", None):
            self.refused(NoSuchProgram, a, "call", {"path": "/a", "program": program})
            self.refused(WorldError, a, "wait", {"event": SIGNAL, "program": program}, "no program")
        self.refused(WorldError, a, "cancel", {"event": SIGNAL}, "does not wait")
        for wrong in (lambda: World.event_occurred(self.w, CLOCK_EVENT, 1), lambda: self.w.event_occurred(CLOCK_EVENT, float("nan")),
                      lambda: self.w.event_occurred(SIGNAL), lambda: self.w.event_occurred(SIGNAL, {"object": {"id": a.id, "path": "/a"}}),
                      lambda: self.w.event_occurred(EXTERNAL_EVENT, object())):
            with self.assertRaises(Refused):
                wrong()
            self.world_clock.now = 0
        self.assertEqual(self.records(), [])

    def test_waiting_twice_for_the_same_is_waiting_once(self):
        [a] = self.begun(a=noting((SIGNAL, "note"), (SIGNAL, "note"), (CLOCK_EVENT, "note", 5), (CLOCK_EVENT, "note", 5.0)))
        self.assertEqual(len(self.w.content(a)["waits"]), 2)
        (self.dir / "new").write_bytes(b"")
        self.w.event_occurred(CLOCK_EVENT, 5)
        signal, time = self.seen(a)
        self.assertEqual((signal["object"]["path"], time), ("/new", 5))

    def test_only_its_own_programs_make_an_object_wait(self):
        waits = "[{'event': 'signal', 'program': 'note'}]"
        attempts = [
            "me.wait('/b', 'signal', 'note')", "me.wait('signal', '/b/note')", "me.wait('signal', '../b')",
            "me.cancel_wait('external event', 'note')", "me.cancel_wait('/b', 'external event', 'note')",
            "me.waits('/b')", "me.id('/b').wait('signal', 'note')", "me.b.wait('signal', 'note')",
            "me.call('/b', 'wait_for', {})", "me.call('/b', 'cancel_wait', {'event': 'external event', 'program': 'note'})",
            "me.call('/b', 'change', {'waits': []})", "me.call('/b', 'put', {'field': 'waits', 'value': []})",
            f"me.call('/b', 'put', {{'field': 'waits', 'value': {waits}}})", f"me.create('n', {{'waits': {waits}}})",
            f"me.create_at_top_level('n', {{'waits': {waits}}})", f"me.change(me.content() | {{'waits': {waits}}})",
            "me._world._wait('/b', {})", "me._execution.object = 1", "me.wait.__self__", "me._tree._world.event_occurred('signal')",
            "me.event_occurred('external event')", "me.begin()",
        ]
        _, b = self.begun(a=having(call=CALL, note=NOTE, **{f"p{n}": source(text) for n, text in enumerate(attempts)}),
                          b=noting((EXTERNAL_EVENT, "note"), put=PUT, wait_here=WAIT))
        a, before = self.w.resolve("/a"), self.w.content(b)
        for number, text in enumerate(attempts):
            with self.subTest(text):
                self.refused(WorldError, a, f"p{number}")
        self.assertEqual(self.w.content(b), before)
        execute(self.w, a, "call", {"path": "/b", "program": "wait_here", "with": {"event": SIGNAL}})
        self.assertEqual([wait["event"] for wait in self.w.content(b)["waits"]], [EXTERNAL_EVENT, SIGNAL])
        self.assertNotIn("waits", self.w.content(a))

    def test_a_program_that_replaces_its_content_keeps_what_the_object_waits_for(self):
        [a] = self.begun(a=noting((CLOCK_EVENT, "note", 1), forget=source("me.change({'x': 1})"), put=PUT))
        self.refused(WorldError, a, "forget", None, "keep the field 'waits'")
        execute(self.w, a, "put", {"field": "waits", "value": [{"event": CLOCK_EVENT, "program": "note", "time": True}]})
        self.assertIs(type(self.w.content(a)["waits"][0]["time"]), int)

    def test_a_file_waits_like_any_object(self):
        class Waiting(WorkDirectory):
            FILE_PROGRAMS = WorkDirectory.FILE_PROGRAMS | {"wait": lambda me, a: me.wait(CLOCK_EVENT, "read", 3)}

        world = self.world("files", top_level={"work": Waiting(self.dir)})
        note = world.resolve("/notes.txt")
        execute(world, note, "wait")
        self.assertEqual(world.earliest_awaited_time(), 3)
        world.event_occurred(CLOCK_EVENT, 3)
        world.event_occurred(CLOCK_EVENT, 4)
        self.assertEqual([(one.object, one.program, one.cause) for one in world.executions()][1:], [(note, "read", Event(CLOCK_EVENT))])

    def test_waits_are_there_when_the_world_is_opened_again(self):
        a, b = self.begun(a=noting((EXTERNAL_EVENT, "note"), (CLOCK_EVENT, "note", 7)), b=noting((SIGNAL, "note")))
        kept = self.w.content(a), self.w.content(b)
        self.reopen()
        self.w.begin()
        self.assertEqual((self.w.content(a), self.w.content(b)), kept)
        self.assertEqual(self.w.earliest_awaited_time(), 7)
        self.w.event_occurred(EXTERNAL_EVENT, "e")
        self.w.event_occurred(CLOCK_EVENT, 8)
        (self.dir / "new").write_bytes(b"")
        self.w.event_occurred(CLOCK_EVENT, 9)
        self.assertEqual((self.seen(a), [value["object"]["path"] for value in self.seen(b)]), (["e", 8], ["/new"]))


class ClockTests(EventCase):
    def test_a_time_is_reached_once(self):
        a, b = self.begun(a=noting((CLOCK_EVENT, "note", 10), (CLOCK_EVENT, "note", 20.5)), b=WAITING)
        self.assertEqual(self.w.earliest_awaited_time(), 10)
        execute(self.w, b, "wait", {"event": CLOCK_EVENT, "time": -3})
        self.assertEqual(self.w.earliest_awaited_time(), -3)
        self.w.event_occurred(CLOCK_EVENT, 9.99)
        self.assertEqual((self.seen(a), self.seen(b)), ([], [9.99]))
        self.assertEqual(self.w.earliest_awaited_time(), 10)
        for now, seen, earliest in ((10, [10], 20.5), (10, [10], 20.5), (11, [10], 20.5), (99, [10, 99], None),
                                    (100, [10, 99], None)):
            self.w.event_occurred(CLOCK_EVENT, now)
            self.assertEqual((self.seen(a), self.w.earliest_awaited_time()), (seen, earliest))
        self.assertEqual(self.seen(b), [9.99])
        self.assertNotIn("waits", self.w.content(a))

    def test_an_object_waits_again_by_its_own_program(self):
        [a] = self.begun(a=starting("me.wait('clock event', 'tick', 1)", tick=source("""
            me.change(me.content() | {'n': me.content().get('n', 0) + 1})
            me.wait('clock event', 'tick', a['value'])
        """)))
        for now in (1, 2, 3):  # what it waits for anew is long past, and still only the next event reaches it
            self.w.event_occurred(CLOCK_EVENT, now)
            self.assertEqual((self.w.content(a)["n"], self.w.earliest_awaited_time()), (now, now))

    def test_a_wait_with_an_interval_is_for_one_time_after_another(self):
        """The wait stays as it is, whether or not the program failed, and says when each of them is. Several that are past are one."""
        bad = source("me.change(me.content() | {'x': 1})\nif a['value'] < 40: 1 / 0")
        waits = [{"event": CLOCK_EVENT, "program": "bad", "time": 5, "every": 10}]
        [a] = self.begun(a=starting("me.wait('clock event', 'bad', 5, every=10)", bad=bad,
                                    cancel=source("me.cancel_wait('clock event', 'bad', a['time'], every=a.get('every'))")))
        self.assertEqual(self.w.earliest_awaited_time(), 5)
        for now, failed, following in ((5, True, 15), (18, True, 25), (28, True, 35), (99, False, 105), (109, False, 115)):
            count = len(self.records())
            with (self.assertLogs if failed else self.assertNoLogs)("harness_agent.world", "WARNING"):
                self.w.event_occurred(CLOCK_EVENT, now)
            [record] = self.records()[count:]
            self.assertEqual((record.cause, record.failure is not None, record.arguments["value"]), (Event(CLOCK_EVENT), failed, now))
            self.assertEqual([(change.how, change.path) for change in record.changed], [("changed", "/a")] if now == 99 else [])  # after that it is so already
            self.assertEqual((self.w.content(a)["waits"], "x" in self.w.content(a), self.w.earliest_awaited_time()), (waits, not failed, following))
            still = self.disk()
            self.w.event_occurred(CLOCK_EVENT, now)
            self.assertEqual(self.disk(), still)
            self.reopen()
            self.assertEqual(self.w.earliest_awaited_time(), following)
        self.refused(WorldError, a, "cancel", {"time": 5}, "does not wait")
        execute(self.w, a, "cancel", {"time": 5, "every": 10})
        self.assertIsNone(self.w.earliest_awaited_time())

    def test_an_execution_at_an_interval_that_changes_nothing_writes_nothing(self):
        looks = source("if me.content().get('n') == a['value']: me.change(me.content() | {'found': a['value']})")
        [a] = self.begun(a=starting("me.wait('clock event', 'look', 10, every=10)", look=looks, put=PUT))
        still = self.disk()
        for now, following in ((10, 20), (20, 30), (57, 60)):
            occurred = self.w.event_occurred(CLOCK_EVENT, now)
            self.assertEqual((occurred.executions, self.w.earliest_awaited_time(), self.disk()), ((), following, still))
        execute(self.w, a, "put", {"field": "n", "value": 60})
        self.w.event_occurred(CLOCK_EVENT, 60)
        self.assertEqual((self.w.content(a)["found"], self.records()[-1].program), (60, "look"))

    def test_one_that_goes_on_after_a_call_that_failed_is_executed_as_any_other(self):
        tries = source("try:\n    me.call('/b', a_program, {'field': 'x', 'value': 1})\nexcept Exception:\n    pass".replace("a_program", "me.content()['asks']"))
        for asks, x in (("put", 1), ("nothing", None)):
            with self.subTest(asks):
                self.w = self.world(asks)
                a, b = self.begun(a=starting("me.wait('clock event', 'try', 1, every=1)", **{"try": tries}) | {"asks": asks}, b=having(put=PUT))
                count = len(self.records())
                self.w.event_occurred(CLOCK_EVENT, 1)
                self.assertEqual((self.w.content(b).get("x"), len(self.records()) > count), (x, True))

    def test_two_waits_that_come_to_the_same_time_are_two(self):
        [a] = self.begun(a=starting("me.wait('clock event', 'note', 1, every=10)\nme.wait('clock event', 'note', 2, every=10)", note=NOTE))
        self.w.event_occurred(CLOCK_EVENT, 3)
        self.assertEqual((self.seen(a), self.w.content(a)["waits"]), ([3, 3], [{"event": CLOCK_EVENT, "program": "note", "time": time, "every": 10} for time in (1, 2)]))
        self.w.event_occurred(CLOCK_EVENT, 11)
        self.assertEqual((self.seen(a), self.w.earliest_awaited_time()), ([3, 3, 11], 12))

    def test_only_a_clock_event_has_an_interval_and_it_is_more_than_0(self):
        [a] = self.begun(a=having(note=NOTE, wait=source("me.wait(a['event'], 'note', a.get('time'), every=a['every'])")))
        for every in (0, -1, 0.0, True, "5", [5]):
            self.refused(WorldError, a, "wait", {"event": CLOCK_EVENT, "time": 5, "every": every}, "interval")
        self.refused(WorldError, a, "wait", {"event": CLOCK_EVENT, "every": 5}, "finite number")
        for event in (EXTERNAL_EVENT, SIGNAL):
            self.refused(WorldError, a, "wait", {"event": event, "every": 5}, "only a clock event")
        self.assertEqual(self.records(), [])

    def test_the_world_looks_at_its_clock_when_it_is_told_to(self):
        a, b = self.begun(a=noting((CLOCK_EVENT, "note", 5), (CLOCK_EVENT, "note", 10)), b=noting((CLOCK_EVENT, "note", 10.5)))
        self.world_clock.now, still = 10, self.disk()
        self.assertEqual((self.w.time(), self.seen(a), self.disk()), (10, [], still))  # nothing is executed by itself
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual((self.seen(a), self.seen(b), self.w.earliest_awaited_time()), ([10, 10], [], 10.5))
        still = self.disk()
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual(self.disk(), still)

    def test_a_time_is_past_even_if_the_program_fails(self):
        """The execution that fails has a record, and that it took the wait away is what it changed."""
        gone = source("me.change({'programs': {}, 'waits': me.content()['waits']})")
        for name, sources, failure in (
                ("fails", {"bad": source("me.change(me.content() | {'x': 1})\n1 / 0")}, "'bad' of '/a': ZeroDivisionError: division by zero"),
                ("calls first", {"bad": source("me.call('/b', 'put', {'field': 'x', 'value': 1})\n1 / 0")},
                 "'bad' of '/a': ZeroDivisionError: division by zero"),
                ("is gone", {"bad": source("pass"), "forget": gone}, "'/a' has no program 'bad'")):
            with self.subTest(name):
                self.w = self.world(name)
                a, b = self.begun(a=starting("me.wait('clock event', 'bad', 1)", **sources), b=having(put=PUT))
                if "forget" in sources:
                    execute(self.w, a, "forget")
                before, other, count = self.w.content(a), self.w.content(b), len(self.records())
                with self.assertLogs("harness_agent.world", "WARNING"):
                    occurred = self.w.event_occurred(CLOCK_EVENT, 1)
                self.assertEqual((self.w.content(a), self.w.content(b)), ({key: value for key, value in before.items() if key != "waits"}, other))
                self.assertIsNone(self.w.earliest_awaited_time())
                [record] = self.records()[count:]
                self.assertEqual((record.cause, record.object, record.path, record.program, record.arguments, record.failure, record.time, record.ended),
                                 (Event(CLOCK_EVENT), a, "/a", "bad", {"event": CLOCK_EVENT, "value": 1}, failure, 1, 1))
                self.assertEqual([(change.how, change.object, change.path) for change in record.changed], [("changed", a, "/a")])
                self.assertEqual((occurred.executions, record.number), ((record.number,), count + 1))
                still = self.disk()
                self.w.event_occurred(CLOCK_EVENT, 2)
                self.assertEqual((self.disk(), len(self.records())), (still, count + 1))

    def test_what_takes_a_wait_away_has_changed_the_object(self):
        [a] = self.begun(a=starting("me.wait('clock event', 'idle', 1)", idle=source("pass")))
        self.w.event_occurred(CLOCK_EVENT, 1)
        record = self.records()[-1]
        self.assertEqual((record.program, record.failure, [(change.how, change.object) for change in record.changed]), ("idle", None, [("changed", a)]))

    def test_a_wait_that_is_over_before_its_turn_has_no_record(self):
        wait = "me.wait('clock event', 'note', 1)"
        self.begun(first=starting("me.wait('clock event', 'go_first', 1)", go_first=source(
                       "me.call('/cancelled', 'cancel', {'event': 'clock event', 'time': 1})\nme.call('/gone', 'leave')")),
                   cancelled=starting(wait, note=NOTE, cancel=CANCEL), gone=starting(wait, note=NOTE, leave=source("me.remove()")))
        after = len(self.records())
        self.w.event_occurred(CLOCK_EVENT, 1)
        self.assertEqual([(path, program) for path, program, _ in self.causes(after)], [("/first", "go_first"), ("/cancelled", "cancel"), ("/gone", "leave")])


class SeveralExecutionsTests(EventCase):
    def test_one_that_fails_leaves_the_others_as_they_are(self):
        bad = source("me.change(me.content() | {'seen': [a]})\nme.call('/b', 'put', {'field': 'x', 'value': 1})\n1 / 0")
        a, bad, b = self.begun(a=noting((EXTERNAL_EVENT, "note")),
                               bad=starting("me.wait('external event', 'bad')", bad=bad),
                               b=noting((EXTERNAL_EVENT, "note"), put=PUT))
        before = self.w.content(bad)
        with self.assertLogs("harness_agent.world", "WARNING") as logs:
            self.w.event_occurred(EXTERNAL_EVENT, "e")
        self.assertIn("ZeroDivisionError", logs.output[0])
        self.assertEqual((self.seen(a), self.seen(b)), (["e"], ["e"]))
        self.assertEqual(self.w.content(bad), before)
        self.assertNotIn("x", self.w.content(b))
        self.assertEqual([(one.path, one.program, one.cause, one.failure) for one in self.w.executions(3)], [
            ("/a", "note", Event(EXTERNAL_EVENT), None), ("/bad", "bad", Event(EXTERNAL_EVENT), "'bad' of '/bad': ZeroDivisionError: division by zero"),
            ("/b", "note", Event(EXTERNAL_EVENT), None)])

    def test_who_is_reached_is_settled_when_the_event_occurs(self):
        first = source("""
            me.call('/gone', 'leave')
            me.call('/cancelled', 'cancel', {'event': 'external event'})
            me.call('/moved', 'move', {'step': 'first'})
            me.call('/new', 'wait', {'event': 'external event'})
            return 1
        """)
        self.begun(first=starting("me.wait('external event', 'first')", first=first),
                   gone=noting((EXTERNAL_EVENT, "note"), leave=source("me.remove()")),
                   cancelled=noting((EXTERNAL_EVENT, "note"), cancel=CANCEL),
                   moved=noting((EXTERNAL_EVENT, "note"), move=source("me.move(a['step'])")), new=WAITING)
        after = len(self.records())
        self.w.event_occurred(EXTERNAL_EVENT)
        reached = [path for path, _, cause in self.causes(after) if cause == Event(EXTERNAL_EVENT)]
        self.assertEqual(reached, ["/first", "/moved"])

    def test_a_program_executed_for_an_event_can_do_what_others_can(self):
        attempts = {"other": "me.call('/closed', 'note')", "entry": "me.event_occurred('signal')", "out": "me.create('../n')"}
        self.begun(app=noting((EXTERNAL_EVENT, "note")), closed=having({"note": {"*": False}}, note=NOTE),
                   **{name: starting("me.wait('external event', 'try_it')", try_it=source(text))
                      for name, text in attempts.items()})
        contents = lambda: {path: self.w.content(obj) for path, obj in everything(self.w).items() if path != "/app"}
        still = contents()
        with self.assertLogs("harness_agent.world", "WARNING") as logs:
            self.w.event_occurred(EXTERNAL_EVENT, "e")
        self.assertEqual(len(logs.output), len(attempts))
        self.assertEqual(contents(), still)


class FailedTests(EventCase):
    """An execution for an external event or a signal that fails has a record, as one for a clock event or a startup has."""

    APP = starting("me.wait('external event', 'note')", note=source("return 1"))
    MAKER = having(make=source("me.create_at_top_level('new')"))
    READ = source("return me.executions(me.path(), failed=True)")

    def contents(self):
        return {path: self.w.content(obj) for path, obj in everything(self.w).items()}

    def occur(self, event):
        """The event occurs once. Gives the records of the object `/a` that are there with it."""
        count = len(self.records())
        if event == SIGNAL:
            execute(self.w, self.w.resolve("/maker"), "make")
        else:
            self.w.event_occurred(event, "e")
        return [one for one in self.records()[count:] if one.path == "/a"]

    def test_the_record_says_what_failed_and_why_and_that_nothing_changed(self):
        gone = source("me.change({'programs': {'read': me.content()['programs']['read']}, 'waits': me.content()['waits']})")
        no = "'react' of '/a': ZeroDivisionError: division by zero"
        for number, (event, (sources, failure)) in enumerate((event, one) for event in (EXTERNAL_EVENT, SIGNAL) for one in (
                ({"react": source("me.change(me.content() | {'x': 1})\nme.create('n')\nme.call('/b', 'put', {'field': 'x', 'value': 1})\n1 / 0")}, no),
                ({"react": source("pass"), "forget": gone}, "'/a' has no program 'react'"))):
            with self.subTest(event=event, failure=failure):
                self.w = self.world(f"w{number}")
                _, a, b, _ = self.begun(app=self.APP, a=starting(f"me.wait({event!r}, 'react')", read=self.READ, **sources), b=having(put=PUT), maker=self.MAKER)
                if "forget" in sources:
                    execute(self.w, a, "forget")
                self.world_clock.now, before = 7, self.contents()
                with self.assertLogs("harness_agent.world", "WARNING"):
                    [record] = self.occur(event)
                self.assertEqual((record.cause, record.object, record.program, record.failure, record.changed, record.result, record.time, record.ended),
                                 (Event(event), a, "react", failure, [], None, 7, 7))
                self.assertEqual(record.arguments["event"], event)
                self.assertEqual({path: content for path, content in self.contents().items() if path != "/new"}, before)
                still = self.disk()
                self.w.event_occurred(CLOCK_EVENT, 8)
                self.w.close()
                self.w = self.world(f"w{number}")
                self.w.begin()
                self.assertEqual(self.disk(), still)
                [read] = execute(self.w, a, "read")
                self.assertEqual((read["number"], read["cause"], read["failure"]), (record.number, {"kind": event}, failure))

    def test_the_object_goes_on_waiting(self):
        for number, event in enumerate((EXTERNAL_EVENT, SIGNAL)):
            with self.subTest(event):
                self.w = self.world(f"w{number}")
                self.begun(app=self.APP, a=starting(f"me.wait({event!r}, 'react')", react=source("1 / 0")),
                           maker=having(make=source("me.create_at_top_level('new' + str(len(me.executions())))")))
                for _ in range(2):
                    with self.assertLogs("harness_agent.world", "WARNING"):
                        self.assertEqual(len(self.occur(event)), 1)

    def test_what_is_not_executed_has_no_record(self):
        for number, event in enumerate((EXTERNAL_EVENT, SIGNAL)):
            wait = f"me.wait({event!r}, 'react')"
            with self.subTest(event):
                self.w = self.world(f"w{number}")
                self.begun(app=self.APP, first=starting(f"me.wait({event!r}, 'go_first')", go_first=source(
                               f"me.call('/a', 'cancel', {{'event': {event!r}, 'program': 'react'}})\nme.call('/gone', 'leave')")),
                           a=starting(wait, react=source("1 / 0"), cancel=CANCEL), gone=starting(wait, react=source("1 / 0"), leave=source("me.remove()")),
                           idle=having(react=source("1 / 0")), maker=self.MAKER)
                count = len(self.records())
                self.occur(event)
                found = [(one.path, one.program, one.failure) for one in self.records()[count:] if one.path not in ("/app", "/maker")]
                self.assertEqual(found, [("/first", "go_first", None), ("/a", "cancel", None), ("/gone", "leave", None)])


class NothingElseTests(EventCase):
    def test_every_execution_has_one_of_three_causes(self):
        relay = source("""
            me.call('/log', 'note', a)
            me.wait('clock event', 'relay', me.content().get('next', 0) + 10)
            me.change(me.content() | {'next': me.content().get('next', 0) + 10})
            return a.get('value')
        """)
        self.begun(a=starting("me.wait('external event', 'relay')\nme.call(me.path(), 'relay', {})", relay=relay),
                   log=having(note=NOTE), quiet=having(note=NOTE),
                   b=noting((SIGNAL, "note"), (CLOCK_EVENT, "note", 15)),
                   walker=starting("me.wait('signal', 'walk')", walk=source(
                       "if me.location() == '/':\n    me.move('log')\n    me.call('/src', 'create', {'name': 'f'})")))
        for event, value in ((EXTERNAL_EVENT, 1), (CLOCK_EVENT, 12), (CLOCK_EVENT, 13), (CLOCK_EVENT, 40), (EXTERNAL_EVENT, 4)):
            if value == 13:
                (self.dir / "new").write_bytes(b"")
            self.w.event_occurred(event, value)
        records = {record.number: record for record in self.records()}
        self.assertGreater(len(records), 15)
        kinds = set()
        for number, record in records.items():
            cause = record.cause
            kinds.add(cause.kind if isinstance(cause, Event) else type(cause))
            if isinstance(cause, Call):
                caller = records[cause.number]
                self.assertLess(caller.number, number)
                self.assertEqual((caller.object, caller.path, caller.program), (cause.object, cause.path, cause.program))
            elif isinstance(cause, Event):
                self.assertEqual(record.arguments["event"], cause.kind)
            else:
                self.assertEqual((cause, record.program), (Startup(), "go"))
        self.assertEqual(kinds, {Startup, Call, *EVENTS})
        self.reopen()
        self.assertEqual({record.number: record for record in self.records()}, records)

    def test_whatever_changed_is_in_the_record_of_an_execution(self):
        programs = {"nothing": "pass", "itself": "me.change(me.content() | {'x': 1})", "another": "me.call('/b', 'put', {'field': 'x', 'value': 1})",
                    "waits again": "me.wait('clock event', 'react', 99)"}
        programs |= {f"{name}, and fails": f"{text}\n1 / 0" for name, text in programs.items()}
        for number, (event, (name, text)) in enumerate((event, one) for event in EVENTS for one in programs.items()):
            with self.subTest(event=event, program=name):
                self.w = self.world(f"w{number}")
                time = ", 1" if event == CLOCK_EVENT else ""
                self.begun(app=starting("me.wait('external event', 'note')", note=source("return 1")),
                           a=starting(f"me.wait({event!r}, 'react'{time})", react=source(text)), b=having(put=PUT),
                           maker=having(make=source("me.create_at_top_level('new')")))
                contents = lambda: {path: self.w.content(obj) for path, obj in everything(self.w).items()}
                before, count = contents(), len(self.records())
                if event == SIGNAL:
                    execute(self.w, self.w.resolve("/maker"), "make")
                else:
                    self.w.event_occurred(event, *([1] if event == CLOCK_EVENT else []))
                after, records = contents(), self.records()[count:]
                differ = {path for path in before | after if before.get(path) != after.get(path)}
                self.assertEqual({change.path for one in records for change in one.changed}, differ)
                self.assertEqual("/a" in differ, event == CLOCK_EVENT or name in ("itself", "waits again"))
                self.assertEqual([one.failure is None for one in records if one.program == "react"], ["fails" not in name])
                still = self.disk()
                self.w.event_occurred(CLOCK_EVENT, 2)
                self.assertEqual(self.disk(), still)

    def test_the_object_whose_location_is_removed_did_not_change(self):
        _, a = self.begun(box=having(make=source("me.create('in')"), leave=source("me.remove('in')")), a=having(move=source("return me.move(a['step'])")))
        box = self.w.resolve("/box")
        execute(self.w, box, "make")
        for step in ("box", "in"):
            execute(self.w, a, "move", {"step": step})
        contents = lambda: {path: self.w.content(obj) for path, obj in everything(self.w).items()}
        before, count = contents(), len(self.records())
        execute(self.w, box, "leave")
        self.assertEqual(contents(), {path: content for path, content in before.items() if path != "/box/in"})
        [record] = self.records()[count:]
        self.assertEqual((record.path, record.program, [(one.how, one.path) for one in record.changed]), ("/box", "leave", [("removed", "/box/in")]))
        self.assertIsNone(self.w.location(a))

    def test_without_an_event_nothing_changes(self):
        [a] = self.begun(a=noting((EXTERNAL_EVENT, "note"), (CLOCK_EVENT, "note", 0)))
        self.reopen()  # with this the log of SQLite is over
        still, count = self.disk(), len(self.records())
        for _ in range(3):
            self.w.earliest_awaited_time(), self.w.content(a), self.w.begin()
            self.reopen()
        self.assertEqual((self.disk(), len(self.records())), (still, count))

    def test_the_module_has_no_thread_timer_or_sleep_and_reads_no_time_of_the_system(self):
        outside = {"asyncio", "concurrent", "multiprocessing", "sched", "select", "selectors", "signal", "subprocess", "time",
                   "datetime"}
        for file in sorted(WORLD.glob("*.py")):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                    self.assertFalse({name.partition(".")[0] for name in names} & outside, file.name)
                    self.assertFalse(isinstance(node, ast.ImportFrom) and node.module == "threading", file.name)
                elif isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, ("sleep", "Timer", "Thread", "getmtime", "st_mtime", "st_mtime_ns"), file.name)
                    if isinstance(node.value, ast.Name) and node.value.id == "threading":
                        self.assertIn(node.attr, ("RLock", "Condition"), file.name)  # held while the storage is read or changed; who closes waits for whoever reads

    def test_nothing_outside_the_module_executes_a_program_itself(self):
        inside = ("packages/agent/harness_agent/world/", "tests/")
        listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.py"], cwd=REPO,
                                capture_output=True, check=True).stdout.decode().split("\0")
        outside = [name for name in listed if name and not name.startswith(inside) and (REPO / name).is_file()]
        self.assertGreater(len(outside), 100)
        inner = re.compile(r"\b(_execute_programs|_awaken|ExecutionTree)\b")
        self.assertEqual([name for name in outside if inner.search((REPO / name).read_text(encoding="utf-8", errors="replace"))], [])
        self.assertFalse(hasattr(World, "execute"))

    def test_many_objects_are_not_read_to_find_those_that_wait(self):
        with self.w.initial_state() as state:
            box = state.create(None, "box")
            for number in range(1000):
                state.create(box, f"n{number}", {"text": "x"})
            state.create(box, "last", noting((SIGNAL, "note")))
            state.external_events_enter_at(box)
        self.w.begin()
        asked = []
        self.w._own._db.set_trace_callback(asked.append)
        self.w.event_occurred(EXTERNAL_EVENT)
        self.w.earliest_awaited_time()
        self.w._own._db.set_trace_callback(None)
        self.assertLess(len(asked), 60)  # some for each directory on the disk, and none for an object in the box
        plan = self.w._own._db.execute("EXPLAIN QUERY PLAN SELECT id FROM objects WHERE waits = 1 AND id > 0 ORDER BY id")
        self.assertIn("waiting", str(plan.fetchall()))


if __name__ == "__main__":
    unittest.main()

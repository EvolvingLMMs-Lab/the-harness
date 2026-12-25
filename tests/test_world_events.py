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

from harness_agent.world import (CLOCK_EVENT, EVENTS, EXTERNAL_EVENT, SIGNAL, Call, Event, NoSuchObject,
                                 NoSuchProgram, Refused, Startup, WorkDirectory, World, WorldError)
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
        self.assertEqual([path for path, *_ in self.causes()], ["/a", "/last"])
        self.reopen()
        self.w.begin()
        self.assertEqual(len(self.records()), 2)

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
        self.w.event_occurred(SIGNAL, "s", location=None)
        self.assertEqual(len(self.records()), 1)
        for value in ({"text": "hi", "list": [1, None]}, None):
            self.w.event_occurred(EXTERNAL_EVENT, value)
            record = self.records()[-1]
            self.assertEqual((record.object, record.program, record.cause, record.arguments),
                             (a, "note", Event(EXTERNAL_EVENT), {"event": EXTERNAL_EVENT, "value": value}))
        self.assertEqual(len(self.records()), 3)
        self.assertEqual(self.w.content(idle), WAITING)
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
            self.refused(NoSuchProgram, a, "call", {"path": ".", "program": program})
            self.refused(WorldError, a, "wait", {"event": SIGNAL, "program": program}, "no program")
        self.refused(WorldError, a, "cancel", {"event": SIGNAL}, "does not wait")
        for wrong in (lambda: World.event_occurred(self.w, CLOCK_EVENT, 1), lambda: self.w.event_occurred(CLOCK_EVENT, float("nan")),
                      lambda: self.w.event_occurred(SIGNAL), lambda: self.w.event_occurred(EXTERNAL_EVENT, location=a),
                      lambda: self.w.event_occurred(CLOCK_EVENT, 1, location=None),
                      lambda: self.w.event_occurred(EXTERNAL_EVENT, object())):
            with self.assertRaises(Refused):
                wrong()
            self.world_clock.now = 0
        self.assertEqual(self.records(), [])

    def test_waiting_twice_for_the_same_is_waiting_once(self):
        [a] = self.begun(a=noting((SIGNAL, "note"), (SIGNAL, "note"), (CLOCK_EVENT, "note", 5), (CLOCK_EVENT, "note", 5.0)))
        self.assertEqual(len(self.w.content(a)["waits"]), 2)
        self.w.event_occurred(SIGNAL, location=None)
        self.w.event_occurred(CLOCK_EVENT, 5)
        self.assertEqual(self.seen(a), [None, 5])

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

    def test_a_file_waits_for_nothing(self):
        class Waiting(WorkDirectory):
            FILE_PROGRAMS = WorkDirectory.FILE_PROGRAMS | {"wait": lambda me, a: me.wait(EXTERNAL_EVENT, "read")}

        world = self.world("files", top_level={"work": Waiting(self.dir)})
        with self.assertRaises(WorldError):
            execute(world, world.resolve("/notes.txt"), "wait")
        world.event_occurred(SIGNAL, location=None)
        self.assertEqual(list(world.executions()), [])

    def test_waits_are_there_when_the_world_is_opened_again(self):
        a, b = self.begun(a=noting((EXTERNAL_EVENT, "note"), (CLOCK_EVENT, "note", 7)), b=noting((SIGNAL, "note")))
        kept = self.w.content(a), self.w.content(b)
        self.reopen()
        self.w.begin()
        self.assertEqual((self.w.content(a), self.w.content(b)), kept)
        self.assertEqual(self.w.earliest_awaited_time(), 7)
        self.w.event_occurred(EXTERNAL_EVENT, "e")
        self.w.event_occurred(CLOCK_EVENT, 8)
        self.w.event_occurred(SIGNAL, "s", location=None)
        self.assertEqual((self.seen(a), self.seen(b)), (["e", 8], ["s"]))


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
        [a] = self.begun(a=starting("me.wait('clock event', 'bad', 1)", bad=source("me.change(me.content() | {'x': 1})\n1 / 0")))
        with self.assertLogs("harness_agent.world", "WARNING"):
            self.w.event_occurred(CLOCK_EVENT, 1)
        self.assertEqual((self.w.content(a).get("x"), self.w.earliest_awaited_time(), len(self.records())), (None, None, 1))
        self.w.event_occurred(CLOCK_EVENT, 2)
        self.assertEqual(len(self.records()), 1)


class SignalTests(EventCase):
    def test_a_signal_reaches_the_objects_whose_current_location_it_arrives_at(self):
        a, b, c, here = self.begun(a=WAITING, b=WAITING, c=WAITING, here=None)
        for obj in (a, b):
            execute(self.w, obj, "wait", {"event": SIGNAL})
        for obj in (a, c):
            execute(self.w, obj, "move", {"step": "here"})
        self.w.event_occurred(SIGNAL, 1, location=here)
        self.assertEqual([self.seen(obj) for obj in (a, b, c)], [[1], [], []])
        self.assertEqual(self.records()[-1].cause, Event(SIGNAL))
        self.w.event_occurred(SIGNAL, 2, location=None)
        self.assertEqual([self.seen(obj) for obj in (a, b, c)], [[1], [2], []])
        execute(self.w, b, "move", {"step": "here"})
        execute(self.w, a, "move", {"step": ".."})
        self.w.event_occurred(SIGNAL, 3, location=here)
        self.w.event_occurred(SIGNAL, 4, location=a)  # where it is contained, and what it contains, is not where it is
        self.assertEqual([self.seen(obj) for obj in (a, b, c)], [[1], [2, 3], []])

    def test_a_signal_arrives_at_a_location_that_exists(self):
        box, _ = self.begun(box=having(drop=source("me.remove('n')"), make=source("me.create('n')")),
                            a=noting((SIGNAL, "note")))
        execute(self.w, box, "make")
        gone = self.w.resolve("/box/n")
        execute(self.w, box, "drop")
        with self.assertRaises(NoSuchObject):
            self.w.event_occurred(SIGNAL, location=gone)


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
        self.assertEqual(self.causes(after=3), [("/a", "note", Event(EXTERNAL_EVENT)), ("/b", "note", Event(EXTERNAL_EVENT))])

    def test_who_is_reached_is_settled_when_the_event_occurs(self):
        first = source("""
            me.call('/gone', 'leave')
            me.call('/cancelled', 'cancel', {'event': 'signal'})
            me.call('/moved', 'move', {'step': 'first'})
            me.call('/new', 'wait', {'event': 'signal'})
        """)
        self.begun(first=starting("me.wait('signal', 'first')", first=first),
                   gone=noting((SIGNAL, "note"), leave=source("me.remove()")),
                   cancelled=noting((SIGNAL, "note"), cancel=CANCEL),
                   moved=noting((SIGNAL, "note"), move=source("me.move(a['step'])")), new=WAITING)
        after = len(self.records())
        self.w.event_occurred(SIGNAL, location=None)
        reached = [path for path, _, cause in self.causes(after) if cause == Event(SIGNAL)]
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


class NothingElseTests(EventCase):
    def test_every_execution_has_one_of_three_causes(self):
        relay = source("""
            me.call('/log', 'note', a)
            me.wait('clock event', 'relay', me.content().get('next', 0) + 10)
            me.change(me.content() | {'next': me.content().get('next', 0) + 10})
            return a.get('value')
        """)
        self.begun(a=starting("me.wait('external event', 'relay')\nme.call('.', 'relay', {})", relay=relay),
                   log=having(note=NOTE), quiet=having(note=NOTE),
                   b=noting((SIGNAL, "note"), (CLOCK_EVENT, "note", 15)),
                   walker=starting("me.wait('signal', 'walk')", walk=source("me.move('log')\nme.call('/src', 'create', {'name': 'f'})")))
        log = self.w.resolve("/log")
        for event, value, where in ((EXTERNAL_EVENT, 1, {}), (CLOCK_EVENT, 12, {}), (SIGNAL, 2, {"location": None}),
                                    (SIGNAL, 3, {"location": log}), (CLOCK_EVENT, 40, {}), (EXTERNAL_EVENT, 4, {})):
            if value == 3:  # there is a file already
                with self.assertLogs("harness_agent.world", "WARNING"):
                    self.w.event_occurred(event, value, **where)
            else:
                self.w.event_occurred(event, value, **where)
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

    def test_without_an_event_nothing_changes(self):
        [a] = self.begun(a=noting((EXTERNAL_EVENT, "note"), (CLOCK_EVENT, "note", 0)))
        still, count = self.disk(), len(self.records())
        for _ in range(3):
            self.w.earliest_awaited_time(), self.w.content(a), self.w.begin()
            self.reopen()
        self.w.event_occurred(SIGNAL, location=a)  # reaches no one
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
                        self.assertEqual(node.attr, "RLock", file.name)  # held while the storage is read or changed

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
        self.assertLess(len(asked), 20)
        plan = self.w._own._db.execute("EXPLAIN QUERY PLAN SELECT id FROM objects WHERE waits = 1 AND id > 0 ORDER BY id")
        self.assertIn("waiting", str(plan.fetchall()))


if __name__ == "__main__":
    unittest.main()

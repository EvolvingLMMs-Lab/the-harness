"""An execution in one agent's world (harness_agent.world) that goes on after its program returned: what it does takes
effect step by step, others are executed meanwhile, and it has one record until it is ended."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.world import (CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Call, Event, Failed, NoSuchObject, NoSuchProgram,
                                 Refused, Startup, UnfinishedExecution, WorldError)
from test_world_app import Shelf
from test_world_events import EventCase, noting, starting
from test_world_objects import execute
from test_world_programs import CALL, PUT, having, source


def go_on(me, arguments):
    me.change(me.content() | {"began": True})
    me.go_on({"given": arguments.get("value"), "bytes": b"\x00"})
    return "at once"


def fail_later(me, arguments):
    me.go_on("never")
    raise ValueError("no")


def go_on_twice(me, arguments):
    me.go_on(1)
    me.go_on(2)


NATIVES = {"go_on": go_on, "fail_later": fail_later, "go_on_twice": go_on_twice}
LOG = having({"*": {"*": True}, "secret": {"*": False}}, {"n": 0},
             add=source("n = me.content()['n'] + 1\nme.change(me.content() | {'n': n, 'by': me.caller()})\nreturn n"),
             bad=source("me.change({})\n1 / 0"), secret=source("return 1"),
             slow=source("me.call('/worker', 'go_on', {'value': 'called'})\nreturn 2"))


class UnfinishedCase(EventCase):
    """`/worker` comes with programs that go on. It waits for the signal of `/bell`, which arrives with each move of that."""

    def setUp(self):
        super().setUp()
        self.said = None  # when the bell was rung for the last time
        natives = NATIVES | {"rung": lambda me, arguments: go_on(me, {"value": self.said})}
        self.top = Shelf({"worker": starting("me.wait('signal', 'rung', object='/bell')", call=CALL, put=PUT)}, {"worker": natives})
        self.taken = []
        self.w = self.opened()
        with self.w.initial_state() as state:
            state.external_events_enter_at(state.create(None, "app", noting((EXTERNAL_EVENT, "note"))))
            self.log = state.create(None, "log", LOG)
            self.clocked = state.create(None, "clocked", noting((CLOCK_EVENT, "note", 50), (EXTERNAL_EVENT, "note")))
            self.source = state.create(None, "source", having(go=source("me.go_on(1)"), call=CALL))
            self.bell = state.create(None, "bell", having(move=source("me.move('log' if me.location() == '/' else '..')")))
        self.w.begin()
        self.worker = self.w.resolve("/worker")

    def opened(self, **options):
        return self.world("unfinished", top_level={"top": self.top}, **{"go_on": self.taken.append} | options)

    def reopened(self, **options):
        self.w.close()
        self.w = self.opened(**options)

    def ring(self, value="s"):
        self.said = value
        execute(self.w, self.bell, "move")
        self.w.begin()  # hands over what goes on
        return self.taken[-1] if self.taken else None

    def record(self, number):
        [record] = self.w.executions(number - 1, limit=1)
        return record

    def disk(self):
        return {file.name: file.read_bytes() for file in (self.base / "unfinished").rglob("*") if file.is_file() and not file.name.endswith("-shm")} | {"top": dict(self.top.rows)}

    def elsewhere(self, what):
        """What another thread gets, which waits for no one."""
        got = []
        other = threading.Thread(target=lambda: got.append(what()), daemon=True)
        other.start()
        other.join(20)
        self.assertFalse(other.is_alive())
        return got[0]


class StepTests(UnfinishedCase):
    def test_each_step_has_taken_effect_before_the_next(self):
        execution = self.ring("go")
        self.assertIsInstance(execution, UnfinishedExecution)
        self.assertEqual((execution.object, execution.value), (self.worker, {"given": "go", "bytes": b"\x00"}))
        self.assertTrue(self.w.content(self.worker)["began"])
        for n in (1, 2, 3):
            self.assertEqual(execution.call("/log", "add"), n)
            self.assertEqual(self.elsewhere(lambda: self.w.content(self.log)["n"]), n)
        self.assertEqual([(record.path, record.program, record.caller, record.cause) for record in self.w.executions(execution.number)],
                         [("/log", "add", self.worker, Call(execution.number, self.worker, "/worker", "rung"))] * 3)
        self.assertEqual(self.w.content(self.log)["by"], {"id": self.worker.id, "path": "/worker"})

    def test_what_a_program_can_do_its_execution_can_do_later(self):
        execution = self.ring()
        self.world_clock.now = 7
        for x in (1, 2):
            execution.change(execution.content() | {"x": x})
        made, top = execution.create("n", {"text": "in"}), execution.create_at_top_level("t")
        self.assertEqual((execution.id("/worker/n"), execution.id("/t"), execution.path(f"{execution.path()}/n")), (made, top, "/worker/n"))
        self.assertEqual((execution.move("log"), execution.location(), execution.time(), execution.caller()), ("/log", "/log", 7, None))
        execution.wait(CLOCK_EVENT, "put", 9)
        self.assertEqual(self.w.earliest_awaited_time(), 9)
        execution.cancel_wait(CLOCK_EVENT, "put", 9)
        self.assertEqual(self.w.earliest_awaited_time(), 50)
        execution.remove("n")
        self.assertEqual((execution.components(), execution.components("/log"), execution.programs("/log")[:2]), ([], [], ["add", "bad"]))
        self.assertEqual(execution.adjacent_objects(), [])
        self.assertIn(execution.number, [one["number"] for one in execution.executions(limit=2, latest_first=True)])
        self.assertEqual(self.w.content(self.worker)["x"], 2)
        self.assertEqual([(change.how, change.path) for change in self.record(execution.number).changed],
                         [("changed", "/worker"), ("created", "/worker/n"), ("created", "/t"), ("removed", "/worker/n")])
        with self.assertRaisesRegex(Refused, "cannot send"):
            execution.send("out")
        with self.assertRaisesRegex(WorldError, "waits"):
            execution.change(execution.content() | {"waits": []})

    def test_a_content_is_revised_in_one_step(self):
        execution = self.ring()
        self.assertIs(execution.world, self.w)
        execution.move("log")
        others = [threading.Thread(target=lambda: [execution.revise(lambda content: content | {"n": content.get("n", 0) + 1}) for _ in range(5)])
                  for _ in range(3)]
        for thread in others:
            thread.start()
        for thread in others:
            thread.join(20)
        self.assertEqual((self.w.content(self.worker)["n"], execution.location()), (15, "/log"))
        still = self.disk()
        with self.assertRaises(ZeroDivisionError):
            execution.revise(lambda content: 1 / 0)
        self.assertEqual(self.disk(), still)

    def test_events_occur_meanwhile(self):
        execution = self.ring()
        execution.call("/log", "add")
        occurred = self.elsewhere(lambda: self.w.event_occurred(EXTERNAL_EVENT, "hi"))
        self.assertEqual((occurred.entered, len(occurred.executions), self.seen(self.clocked)), (True, 2, ["hi"]))
        self.elsewhere(lambda: self.w.event_occurred(CLOCK_EVENT, 60))
        self.assertEqual(self.seen(self.clocked), ["hi", 60])
        self.assertEqual(execution.call("/log", "add"), 2)
        self.assertIsNone(self.record(execution.number).ended)

    def test_events_occur_while_the_code_outside_does_it_all_before_it_returns(self):
        def take(execution):
            execution.call("/log", "add")
            entered.append(self.elsewhere(lambda: self.w.event_occurred(EXTERNAL_EVENT, "hi")).entered)
            self.elsewhere(lambda: self.w.event_occurred(CLOCK_EVENT, 60))
            if execution.value["given"] == "first":  # another one of the same object, which is handed over inside this
                self.ring("second")
            execution.end(execution.value["given"])

        entered = []
        self.reopened(go_on=take)
        self.ring("first")
        self.assertEqual((entered, self.w.content(self.log)["n"], self.w.unfinished()), ([True, True], 2, []))
        self.assertEqual([record.result for record in self.w.executions(program="rung")], ["first", "second"])

    def test_a_step_that_is_refused_or_fails_changes_nothing_and_the_execution_goes_on(self):
        execution = self.ring()
        still = self.disk()
        for kind, path, program, saying in ((Refused, "/log", "secret", "does not let '/worker' call 'secret'"),
                                            (Failed, "/log", "bad", "ZeroDivisionError"), (NoSuchObject, "/none", "add", "no object"),
                                            (NoSuchProgram, "/log", "none", "no program"), (WorldError, None, "add", "path")):
            with self.subTest(program, path=path), self.assertRaisesRegex(kind, saying):
                execution.call(path, program)
            self.assertEqual(self.disk(), still)
        for wrong in (lambda: execution.remove("none"), lambda: execution.move("none"), lambda: execution.change({"x": object()}),
                      lambda: execution.wait("never", "put"), lambda: execution.create("n", {"waits": []}), lambda: execution.content(1)):
            with self.assertRaises(WorldError):
                wrong()
        self.assertEqual(self.disk(), still)
        self.assertEqual(execution.call("/log", "add"), 1)

    def test_two_executions_of_one_object_go_on_side_by_side(self):
        one, two = self.ring("one"), self.ring("two")
        for _ in range(2):
            one.call("/log", "add"), two.call("/log", "add")
        two.end("done")
        self.assertEqual(one.call("/log", "add"), 5)
        with self.assertRaisesRegex(Refused, "ended"):
            two.call("/log", "add")
        self.assertEqual([record.cause.number for record in self.w.executions(object=self.log)],
                         [one.number, two.number, one.number, two.number, one.number])
        self.assertEqual([left.number for left in self.w.unfinished()], [one.number])

    def test_a_program_that_is_called_can_go_on_and_its_caller_does_not_wait(self):
        execution = self.ring()
        self.assertEqual(execution.call("/log", "slow"), 2)
        inner = self.taken[-1]
        self.assertEqual((inner.value["given"], inner.caller()["path"], inner.record.result), ("called", "/log", "at once"))
        self.assertIsNotNone(self.record(inner.number - 1).ended)
        inner.end()
        self.assertEqual(self.record(inner.number).result, "at once")


class EndTests(UnfinishedCase):
    def test_the_record_says_when_it_ended_and_with_what(self):
        execution = self.ring()
        record = self.record(execution.number)
        self.assertEqual((record.cause, record.time, record.ended, record.result), (Event(SIGNAL), 0, None, "at once"))
        self.world_clock.now = 33
        execution.end({"done": True})
        still, record = self.disk(), self.record(execution.number)
        self.assertEqual((record.time, record.ended, record.result), (0, 33, {"done": True}))
        for what in (lambda: execution.call("/log", "add"), execution.content, execution.time, lambda: execution.change({}),
                     lambda: execution.end("again"), lambda: execution.wait(SIGNAL, "put")):
            with self.assertRaisesRegex(Refused, "ended"):
                what()
        self.assertEqual(self.disk(), still)
        self.assertTrue(all(record.ended is not None for record in self.records()))

    def test_one_can_end_in_failure_and_what_it_did_holds(self):
        execution = self.ring()
        execution.call("/log", "add")
        execution.end(failed="it broke off")
        record = self.record(execution.number)
        self.assertEqual((record.failure, record.failed_later, record.told()["failed_later"], record.result), (None, "it broke off", "it broke off", "at once"))
        self.assertEqual((self.w.content(self.log)["n"], self.w.unfinished()), (1, []))

        def take(called):
            self.taken.append(called)
            called.end("half", failed="not all of it")

        caller = self.ring()
        self.w._go_on = take
        with self.assertRaisesRegex(Failed, "^not all of it$"):
            caller.call_to_its_end("/worker", "go_on")
        self.assertEqual(self.record(self.taken[-1].number).result, "half")
        self.assertEqual(caller.call("/log", "add"), 2)  # whoever called goes on

    def test_one_that_did_not_end_goes_on_when_the_world_is_opened_again(self):
        given = {"given": "x" * 30_000, "bytes": b"\x00"}
        execution = self.ring(given["given"])
        execution.create("before")
        self.assertEqual(execution.call("/log", "add"), 1)
        self.reopened()
        [left] = self.w.unfinished()
        self.assertEqual((left.number, left.value, left.object, left.handed_over), (execution.number, given, self.worker, True))
        self.w.begin()
        self.assertEqual(len(self.taken), 1)  # it was taken, and nobody is given it again
        left.create("after")
        self.assertEqual((left.call("/log", "add"), left.components()), (2, ["before", "after"]))
        self.world_clock.now = 5
        left.end("over")
        self.assertEqual([record.cause for record in self.w.executions(object=self.log)],
                         [Call(execution.number, self.worker, "/worker", "rung")] * 2)
        record = self.record(left.number)
        self.assertEqual((self.w.unfinished(), record.result, record.ended), ([], "over", 5))
        self.assertEqual([change.path for change in record.changed], ["/worker", "/worker/before", "/worker/after"])
        self.reopened()
        self.assertEqual((self.w.unfinished(), self.record(left.number)), ([], record))

    def test_one_that_began_with_the_world_does_all_that_its_object_does(self):
        top = Shelf({"one": {"startup": "go_on"}}, {"one": NATIVES})
        open_it = lambda: self.world("startup", top_level={"top": top}, go_on=self.taken.append)
        w = open_it()
        with w.initial_state() as state:
            state.create(None, "log", LOG)
        w.begin()
        for n in range(1, 4):
            [execution] = w.unfinished()
            self.assertEqual((execution.record.cause, execution.call("/log", "add")), (Startup(), n))
            w.close()
            w = open_it()
            w.begin()
        self.assertEqual(len(self.taken), 1)

    def test_a_step_does_not_cost_more_after_many(self):
        execution = self.ring()
        for n in range(300):
            execution.create(f"n{n}")
        size = self.w._own._db.execute("SELECT length(record) FROM executions WHERE number = ?", (execution.number,)).fetchone()[0]
        self.assertLess(size, 1000)
        self.assertEqual(len(self.record(execution.number).changed), 301)

    def test_one_that_nobody_took_is_handed_over_when_the_world_is_opened_again(self):
        self.reopened(go_on=None)
        self.ring("kept")
        self.assertEqual([left.handed_over for left in self.w.unfinished()], [False])
        self.reopened()
        self.assertEqual(self.taken, [])
        self.w.begin()
        self.w.begin()
        self.assertEqual([execution.value["given"] for execution in self.taken], ["kept"])
        self.assertEqual([left.handed_over for left in self.w.unfinished()], [True])

    def test_an_error_of_the_code_outside_breaks_nothing(self):
        def broken(execution):
            execution.call("/log", "add")
            raise RuntimeError("outside")

        self.reopened(go_on=broken)
        with self.assertLogs("harness_agent.world", "ERROR") as logs:
            self.ring()
        self.assertIn("outside", logs.output[0])
        self.assertTrue(self.w.event_occurred(EXTERNAL_EVENT, "hi").entered)
        self.w.event_occurred(CLOCK_EVENT, 60)
        self.assertEqual(self.seen(self.clocked), ["hi", 60])
        [left] = self.w.unfinished()
        self.assertEqual((left.handed_over, left.call("/log", "add")), (False, 2))
        self.reopened()
        self.w.begin()
        self.assertEqual([execution.number for execution in self.taken], [left.number])

    def test_the_object_can_be_gone_before_the_end(self):
        execution = self.ring()
        self.top.natives["worker"]["leave"] = lambda me, a: me.remove()
        execute(self.w, self.worker, "leave")
        for what in (lambda: execution.create_at_top_level("n"), execution.content, lambda: execution.call("/log", "add")):
            with self.assertRaises(NoSuchObject):
                what()
        execution.end()
        self.assertEqual(self.w.unfinished(), [])


class WhoCanTests(UnfinishedCase):
    def test_source_cannot_go_on(self):
        still = self.disk()
        with self.assertRaisesRegex(Failed, "has no attribute 'go_on'"):
            execute(self.w, self.source, "go")
        self.assertEqual((self.disk(), self.w.unfinished()), (still, []))

    def test_one_that_fails_does_not_go_on(self):
        for program, saying in (("fail_later", "no"), ("go_on_twice", "goes on already")):
            with self.assertRaisesRegex(WorldError, saying):
                execute(self.w, self.worker, program)
        self.assertEqual((self.taken, self.w.unfinished()), ([], []))

    def test_where_a_program_can_send_its_execution_can_later(self):
        sent = []
        w = self.world("sends", top_level={"top": Shelf({"app": {"startup": "go_on"}}, {"app": NATIVES})}, go_on=self.taken.append,
                       send=lambda number, value: sent.append((number, value)))
        with w.initial_state() as state:
            state.external_events_enter_at(w.resolve("/app"))
        w.begin()
        self.taken[0].send("one")
        self.assertEqual(sent, [(1, "one")])


# Ends the process while the code outside has not returned yet: `sys.argv` is the folder and what it was given then.
DYING = """
import os, sys
from harness_agent.app import ObjectStore
from harness_agent.world import World

def go(me, arguments):
    me.send("first")
    me.send("second")
    me.go_on("work")

folder, last = sys.argv[1:]

def send(number, value):
    print("sent", number, value, flush=True)
    if value == last:
        os._exit(7)

def go_on(execution):
    print("goes on", execution.number, execution.value, flush=True)
    if execution.value == last:
        os._exit(7)

world = World(folder, clock=lambda: 0, attached={"app": ObjectStore(folder + "/app.db", {"go": go})}, send=send, go_on=go_on)
if not world.begun():
    with world.initial_state() as state:
        app = state.create(None, "app")
        state.attach(app, "app")
        state.external_events_enter_at(app)
        state.create(app, "part", {"startup": "go", "programs": {"go": {"native": "go"}}})
world.begin()
print("left", [(left.number, left.handed_over) for left in world.unfinished()])
"""


class CrashTests(EventCase):
    def test_what_a_crash_kept_from_being_taken_is_handed_over_again_with_the_same_number(self):
        def run(last):
            done = subprocess.run([sys.executable, "-c", DYING, str(self.base / "crash"), last], capture_output=True, text=True, timeout=60,
                                  env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)})
            self.assertEqual(done.returncode, 7 if last else 0, done.stderr)
            return done.stdout.splitlines()

        self.assertEqual(run("first"), ["sent 1 first"])
        self.assertEqual(run("second"), ["sent 1 first", "sent 2 second"])
        self.assertEqual(run("work"), ["sent 2 second", "goes on 1 work"])
        self.assertEqual(run(""), ["goes on 1 work", "left [(1, True)]"])
        self.assertEqual(run(""), ["left [(1, True)]"])


if __name__ == "__main__":
    unittest.main()

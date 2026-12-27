"""A call that is refused or fails in one agent's world (harness_agent.world): the program that made it has the reason and can go on, nothing of what
failed is left but its record, and on the disk there is all of the change or nothing."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import ObjectStore
from harness_agent.world import EXTERNAL_EVENT, SIGNAL, Failed, Refused, WorkDirectory, World, WorldError
from test_world_events import NOTE, EventCase
from test_world_objects import everything, execute
from test_world_programs import CALL, PUT, having, source

# Writes `before`, makes the call, and writes `after` and what the call gave or why it failed.
TRY = source("""
    me.change(me.content() | {'before': True})
    try:
        got = me.call(a['path'], a['program'], a.get('with'))
    except Exception as err:
        got = 'failed: ' + str(err)
    me.change(me.content() | {'after': True, 'got': got})
    return got
""")
GO = source("me.change(me.content() | {'x': 1})\nreturn me.call(a['path'], a['program'], a.get('with'))")
BAD = source("me.change(me.content() | {'x': 1})\n1 / 0")
SHUT = {"*": {"*": True}, "shut": {"*": False}}
DIVIDED = "'bad' of '/{}': ZeroDivisionError: division by zero"


def leave_much(me, arguments):
    me.change(me.content() | {"x": 1})
    me.create("in")
    me.go_on("never")
    me.call("/log", "note", {"value": "lost"})
    if arguments.get("fail", True):
        raise ValueError("no")


NATIVES = {"much": leave_much, "send": lambda me, arguments: me.send(arguments["value"]), "die": lambda me, arguments: os._exit(9)}


class FailedCallCase(EventCase):
    def setUp(self):
        super().setUp()
        self.w.close()
        self.sent, self.taken = [], []
        self.open()
        native = lambda *names: {name: {"native": name} for name in names}
        with self.w.initial_state() as state:
            app = state.create(None, "app", having(call=CALL))
            state.attach(app, "store")
            state.external_events_enter_at(app)
            state.create(app, "part", {"programs": {"try": TRY, "put": PUT, "make": source("return me.create(a['name'])"), "bad": BAD} | native(*NATIVES)})
            state.create(None, "log", having(note=NOTE))
            for name in "abc":
                state.create(None, name, having(SHUT, {"try": 0}, **{"try": TRY}, go=GO, bad=BAD, call=CALL, shut=source("return 1"),
                                                ok=source("me.change(me.content() | {'ok': True})\nreturn 7")))
        self.w.begin()

    def open(self):
        self.store = ObjectStore(self.base / "world" / "app.db", NATIVES)
        self.addCleanup(self.store.close)
        self.w = self.world(top_level={"work": WorkDirectory(self.dir)}, attached={"store": self.store}, go_on=self.taken.append,
                            send=lambda number, value: self.sent.append(value))

    def reopen(self):
        self.w.close()
        self.store.close()
        self.open()

    def tried(self, by, path, program, /, **arguments):
        return execute(self.w, self.w.resolve(by), "try", {"path": path, "program": program, "with": arguments})

    def give(self, path, **programs):
        """Give an object more programs, as a step outside of what is examined."""
        obj = self.w.resolve(path)
        with self.w._changing():
            content = self.w.content(obj)
            self.w._change(obj, content | {"programs": content["programs"] | programs})

    def fields(self, path):
        return {name: value for name, value in self.w.content(self.w.resolve(path)).items() if name in ("before", "after", "x", "ok", "got", "seen")}

    def told(self):
        return [(one.path, one.program, one.failure, [change.path for change in one.changed], one.failed_calls) for one in self.records()]


class GoesOnTests(FailedCallCase):
    def test_a_program_goes_on_after_a_call_that_is_refused(self):
        why = "'/b' does not let '/a' call 'shut'"
        self.assertEqual(self.tried("/a", "/b", "shut"), "failed: " + why)
        for _ in range(2):
            self.assertEqual(self.fields("/a"), {"before": True, "after": True, "got": "failed: " + why})
            failed = [{"path": "/b", "program": "shut", "reason": why, "number": 2}]
            self.assertEqual(self.told(), [("/a", "try", None, ["/a", "/a"], failed), ("/b", "shut", why, [], [])])
            self.assertTrue(all(one.ended is not None for one in self.records()))
            self.reopen()

    def test_what_the_failed_program_did_is_not_there(self):
        why = DIVIDED.format("b")
        self.assertEqual(self.tried("/a", "/b", "bad"), "failed: " + why)
        self.assertEqual((self.fields("/b"), self.fields("/a")["after"]), ({}, True))
        self.assertEqual([(one[2], one[3]) for one in self.told()], [(None, ["/a", "/a"]), (why, [])])

    def test_one_that_does_not_catch_it_fails_with_the_same_reason(self):
        why = DIVIDED.format("c")
        self.refused(Failed, self.w.resolve("/b"), "go", {"path": "/c", "program": "bad"}, f"^{why}$")
        self.assertEqual(self.tried("/a", "/b", "go", path="/c", program="bad"), "failed: " + why)
        self.assertEqual((self.fields("/b"), self.fields("/c")), ({}, {}))
        self.assertEqual([(path, failure) for path, _, failure, *_ in self.told()], [("/a", None), ("/b", why), ("/c", why)])

    def test_of_three_the_second_goes_on(self):
        why = DIVIDED.format("c")
        execute(self.w, self.w.resolve("/a"), "go", {"path": "/b", "program": "try", "with": {"path": "/c", "program": "bad"}})
        self.assertEqual((self.fields("/a"), self.fields("/b"), self.fields("/c")),
                         ({"x": 1}, {"before": True, "after": True, "got": "failed: " + why}, {}))
        self.assertEqual([(path, failure) for path, _, failure, *_ in self.told()], [("/a", None), ("/b", None), ("/c", why)])

    def test_what_a_failed_program_had_called_is_not_there_either(self):
        self.assertIn("failed: 'much' of '/app/part': ValueError: no", self.tried("/a", "/app/part", "much"))
        self.assertEqual((self.fields("/log"), self.fields("/app/part"), list(self.w.components(self.w.resolve("/app/part")))), ({}, {}, []))
        self.assertEqual((self.w.unfinished(), self.taken), ([], []))
        self.assertEqual([(path, failure and failure.partition(":")[0], changed) for path, _, failure, changed, _ in self.told()],
                         [("/a", None, ["/a", "/a"]), ("/app/part", "'much' of '/app/part'", []), ("/log", "undone, as what called it failed", [])])
        self.assertEqual([one.number for one in self.w.executions(failed=True)], [2, 3])
        self.assertEqual([one.number for one in self.w.executions(failed=False)], [1])

    def test_nothing_that_failed_is_sent(self):
        both = source("""
            for value in ('one', 'two', 'three'):
                try:
                    me.call('/b', 'after', {'value': value})
                except ValueError:
                    pass
        """)
        self.give("/b", after=source("me.call('/app/part', 'send', a)\nif a['value'] == 'two':\n    1 / 0"))
        self.give("/a", both=both)
        execute(self.w, self.w.resolve("/a"), "both")
        self.assertEqual(self.sent, ["one", "three"])

    def test_a_call_that_leads_nowhere_is_in_the_record_of_the_one_that_made_it(self):
        self.assertIn("no object '/none'", self.tried("/a", "/none", "go"))
        self.assertIn("a path is text", self.tried("/a", 5, "go"))
        self.assertIn("has no program 'none'", self.tried("/a", "/b", "none"))
        self.assertIn("has no program ['x']", self.tried("/a", "/b", ["x"]))
        self.assertEqual([(one["path"], one["program"], one["number"]) for *_, calls in self.told() for one in calls],
                         [("/none", "go", None), ("<int>", "go", None), ("/b", "none", 4), ("/b", "<list>", None)])

    def test_the_reason_can_be_any_value_that_was_raised(self):
        self.give("/b", huge=source("raise ValueError(2 ** 16000)"), long=source("raise ValueError('x' * 90000)"))
        self.assertIn("'huge' of '/b': ValueError", self.tried("/a", "/b", "huge"))
        self.assertEqual(len(self.tried("/a", "/b", "long")), 90000 + len("failed: 'long' of '/b': ValueError: "))
        self.assertLess(len(self.records()[-1].failure), 2100)

    def test_a_program_that_goes_on_can_fail_for_another_reason(self):
        self.give("/a", other=source("try:\n    me.call('/b', 'bad')\nexcept Exception:\n    raise KeyError('mine')"),
                      two=source("me.call('/b', 'ok')\ntry:\n    me.call('/b', 'bad')\nfinally:\n    return 'on'"))
        self.refused(Failed, self.w.resolve("/a"), "other", None, "'other' of '/a': KeyError: 'mine'")
        self.assertEqual((execute(self.w, self.w.resolve("/a"), "two"), self.fields("/b")), ("on", {"ok": True}))

    def test_what_an_object_does_to_itself_and_cannot_ends_it_whatever_it_catches(self):
        self.give("/a", wrong=source("""
            me.change(me.content() | {'x': 1})
            try:
                me.remove('none')
            except Exception:
                pass
            finally:
                return 'on'
        """))
        self.refused(WorldError, self.w.resolve("/a"), "wrong", None, "contains no 'none'")
        self.assertIn("contains no 'none'", self.tried("/b", "/a", "wrong"))
        self.assertEqual((self.fields("/a"), self.fields("/b")["after"]), ({}, True))

    def test_the_steps_of_what_failed_count(self):
        self.give("/b", loop=source("while True:\n    pass"))
        self.give("/a", more=source("try:\n    me.call('/b', 'loop')\nexcept Exception:\n    for one in [1]:\n        pass"))
        self.assertIn("more than", self.tried("/a", "/b", "loop"))
        self.refused(Failed, self.w.resolve("/a"), "more", None, "more than")

    def test_a_program_reads_which_calls_failed(self):
        self.give("/a", look=source("return me.executions('/b', failed=a['failed'])"))
        self.tried("/a", "/b", "bad"), self.tried("/a", "/b", "ok")
        look = lambda failed: [(one["program"], one["failure"]) for one in execute(self.w, self.w.resolve("/a"), "look", {"failed": failed})]
        self.assertEqual((look(True), look(False)), ([("bad", DIVIDED.format("b"))], [("ok", None)]))
        self.assertEqual(look(None), look(True) + look(False))

    def test_the_model_calls_as_before(self):
        """A call of an execution that goes on, as the model asks for it in a wake, has no program that could go on: none of it is recorded."""
        execute(self.w, self.w.resolve("/app/part"), "much", {"fail": False})
        self.w.begin()
        [execution] = self.taken
        still = len(self.records())
        for kind, program in ((Refused, "shut"), (Failed, "bad")):
            with self.assertRaises(kind):
                execution.call("/a", program)
        self.assertEqual((len(self.records()), execution.call("/a", "ok")), (still, 7))


class StorageTests(FailedCallCase):
    MUCH = source("""
        me.change(me.content() | {'x': 2})
        me.create('n')
        me.create_at_top_level('t')
        me.create_at_top_level('new', {'data': 'new'.encode()})
        me.call('/notes.txt', 'write', {'data': 'changed'.encode()})
        me.call('/src', 'create', {'name': 'dir'})
        me.call('/src/dir', 'create', {'name': 'f', 'data': 'x'.encode()})
        me.call('/src/dir', 'remove')
        me.call('/src', 'remove')
        me.create_at_top_level('src', {'data': 'a file now'.encode()})
        me.call('/app/part', 'put', {'field': 'x', 'value': 2})
        me.call('/app/part', 'make', {'name': 'n'})
        me.wait('signal', 'ok')
        me.move('b')
        return [me.strength('/t'), me.received('/new')]
    """)

    def setUp(self):
        super().setUp()
        self.give("/b", much=self.MUCH, all=source("me.call(me.path(), 'much')\nme.remove('n')\n1 / 0"))

    def state(self):
        files = {str(file.relative_to(self.dir)): file.read_bytes() if file.is_file() else None for file in sorted(self.dir.rglob("*"))
                 if file.name != WorkDirectory.HELD}
        return files, {path: (obj, self.w.content(obj), self.w.strength(obj), self.w.path(self.w.location(obj)))
                       for path, obj in everything(self.w).items() if path != "/a"}

    def test_all_storage_is_as_it_was_before_the_call(self):
        before = self.state()
        self.assertIn("ZeroDivisionError", self.tried("/a", "/b", "all"))
        for _ in range(2):
            self.assertEqual(self.state(), before)
            self.assertFalse((self.dir / WorkDirectory.HELD).exists() or (self.base / "world" / "undo").exists())
            self.assertEqual(self.w.earliest_awaited_time(), None)
            self.reopen()
        self.assertEqual(self.tried("/a", "/b", "much").__class__, list)  # it can be done yet
        self.assertEqual((self.dir / "src").read_bytes(), b"a file now")
        self.assertTrue({"/t", "/b/n", "/app/part/n", "/new"} <= set(everything(self.w)))

    def test_what_was_done_before_and_after_a_call_in_the_same_storage_holds(self):
        self.give("/a", all=source("""
            me.create_at_top_level('first', {'data': '1'.encode()})
            me.call('/app/part', 'make', {'name': 'first'})
            me.call('/notes.txt', 'write', {'text': 'first'})
            try:
                me.call('/b', 'all')
            except Exception:
                pass
            me.create_at_top_level('last', {'data': me.call('/notes.txt', 'read')})
            me.call('/app/part', 'make', {'name': 'last'})
            return [me.strength('/first'), me.strength('/app/part/first'), me.strength('/app/part/last')]
        """))
        found = execute(self.w, self.w.resolve("/a"), "all")
        for _ in range(2):
            self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["first", "last", "notes.txt", "src"])
            self.assertEqual((self.dir / "last").read_bytes(), b"first")
            self.assertEqual([name for name, _ in self.w.components(self.w.resolve("/app/part"))], ["first", "last"])
            self.assertEqual([self.w.strength(self.w.resolve(path)) for path in ("/first", "/app/part/first", "/app/part/last")], found)
            self.reopen()

    def test_the_signal_of_what_was_undone_does_not_arrive(self):
        self.give("/log", listen=source(f"me.wait({SIGNAL!r}, 'note')"))
        execute(self.w, self.w.resolve("/log"), "listen")
        self.tried("/a", "/b", "all")
        self.assertEqual(self.fields("/log"), {})
        self.tried("/a", "/b", "much")
        self.assertIn("/t", [one["value"]["object"]["path"] for one in self.fields("/log")["seen"]])

    def test_the_id_of_an_object_that_was_undone_is_given_to_no_other(self):
        self.give("/b", child=source("""
            made = me.create('n', {'programs': {'ok': 'def run(me, a): return 1'}})
            me.call(me.path() + '/n', 'ok')
            me.call('/app/part', 'make', {'name': 'n'})
            1 / 0
        """))
        self.tried("/a", "/b", "child")
        undone = {one.object.id for one in self.w.executions(program="ok")} | {one.result for one in self.w.executions(program="make")}
        self.assertEqual(len(undone), 2)
        self.reopen()
        execute(self.w, self.w.resolve("/b"), "much")
        self.assertFalse(undone & {self.w.resolve(path).id for path in ("/b/n", "/t", "/app/part/n")})
        self.assertEqual([one.program for one in self.w.executions(object=self.w.resolve("/b/n"))], [])

    def test_if_it_cannot_be_taken_back_nothing_of_the_change_is_there(self):
        before = self.state()
        with mock.patch.object(WorkDirectory, "rollback_to", side_effect=OSError("in use")):
            self.refused(Failed, self.w.resolve("/a"), "try", {"path": "/b", "program": "all"}, "in use")
        self.assertEqual((self.state(), self.fields("/a")), (before, {}))


# Does in one change what `StorageTests` does, and ends the process: `sys.argv` is the folder, the work directory, and when.
DYING = """
import os, sys
from harness_agent.app import ObjectStore
from harness_agent.world import EXTERNAL_EVENT, Event, WorkDirectory, World
from test_world_failed_calls import NATIVES
folder, files, moment = sys.argv[1:]

class Dying(ObjectStore):
    def commit(self):
        os._exit(9)

store = (Dying if moment == "decided" else ObjectStore)(folder + "/app.db", NATIVES)
world = World(folder, clock=lambda: 0, top_level={"work": WorkDirectory(files)}, attached={"store": store})
world._execute_programs(Event(EXTERNAL_EVENT), [(world.resolve("/a"), "all", lambda: None)], {"die": moment == "inside"})
"""


class CrashTests(FailedCallCase):
    def setUp(self):
        super().setUp()
        self.give("/b", much=StorageTests.MUCH, all=source("me.call(me.path(), 'much')\n1 / 0"))
        self.give("/a", all=source("""
            me.change(me.content() | {'x': 1})
            me.call('/app/part', 'make', {'name': 'first'})
            try:
                me.call('/b', 'all')
            except Exception:
                me.change(me.content() | {'got': 'caught'})
            me.call('/app/part', 'make', {'name': 'last'})
            me.create_at_top_level('last', {'data': '1'.encode()})
            if a['die']:
                me.call('/app/part', 'die')
        """))

    def die(self, moment):
        self.w.close()
        self.store.close()
        died = subprocess.run([sys.executable, "-c", DYING, str(self.base / "world"), str(self.dir), moment], capture_output=True, text=True,
                              timeout=60, env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)})
        self.assertEqual(died.returncode, 9, died.stderr)
        self.open()

    def test_a_crash_after_the_failure_was_caught_leaves_nothing_of_the_change(self):
        before, files = {path: self.w.content(obj) for path, obj in everything(self.w).items()}, sorted(self.dir.rglob("*"))
        self.die("inside")
        self.assertEqual({path: self.w.content(obj) for path, obj in everything(self.w).items()}, before)
        self.assertEqual((sorted(self.dir.rglob("*")), self.records()), (files, []))

    def test_a_crash_after_the_world_has_decided_leaves_all_of_it(self):
        self.die("decided")
        self.assertEqual((self.fields("/a"), self.fields("/b"), self.fields("/app/part")), ({"x": 1, "got": "caught"}, {}, {}))
        part = self.w.resolve("/app/part")
        self.assertEqual([name for name, _ in self.w.components(part)], ["first", "last"])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["last", "notes.txt", "src"])
        for obj in (part, *(obj for _, obj in self.w.components(part))):
            self.assertGreater(self.w.strength(obj), 0)  # the world knows it by the same id


if __name__ == "__main__":
    unittest.main()

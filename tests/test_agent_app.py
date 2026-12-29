"""The App of an agent's world (harness_agent.app) without its components: the initial objects, external events that go
to one component, a component that is only registered, and the storage behind the App."""

from __future__ import annotations

import ast
import hashlib
import os
import sqlite3
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import (AGENT, AGENT_STORAGE, ANYONE, APP, COMPONENTS, NOBODY, SENT, STORAGE, Component, InitialAgent, ObjectStore,
                               create_initial_objects, exchanged, having, native, natives, only, participant_name)
from harness_agent.app import component
from harness_agent.app.component import last_of, limit_in, only_these, text_in, whole_number
from harness_agent.app.participants import ONLY
from harness_agent.app.tasks import TASKS
from harness_agent.memory.state import Identity
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, Occurred, Refused, WorldError, open_world
from test_world_objects import WorldCase, everything, execute
from test_world_programs import CALL, source


def note(me, value):
    me.create(value["content"]["name"], {"text": value["content"]["text"]})
    me.change(me.content() | {"last": value})
    told = {"note": {"object": f"{me.path()}/{value['content']['name']}"}, "lost": {"object": None, "more": [1]}}.get(value["kind"])
    return None if told is None else {"kind": value["kind"]} | told


def tell(me, arguments):
    me.send(exchanged("board", "told", content=arguments))


# A component that exists only here.
BOARD = Component("board", lambda app: {"n": 1, "startup": "start"} | having(
    start=(source("me.create('first')"), NOBODY), receive=(native("board.receive"), only(app)), tell=(native("board.tell"), ANYONE),
    missing=(native("board.missing"), ANYONE)), "receive", {"board.receive": note, "board.tell": tell})


OWNER = {"platform": "mail", "account": "owner"}  # whose consent counts

# For the tests of what one component does: until the introduction is over the tasks look at whatever happens in the world, which is an execution each time.
ALONE = tuple(component for component in COMPONENTS if component is not TASKS)


class AppCase(WorldCase):
    COMPONENTS = COMPONENTS

    def setUp(self):
        super().setUp()
        self.sent = []
        self.w = None
        self.open()
        create_initial_objects(self.w, self.COMPONENTS, consenting=[OWNER])

    def open(self, send=None):
        """Open the world, again if it is open."""
        if self.w is not None:
            self.w.close()
            self.store.close()
        self.store = ObjectStore(self.base / "world" / "app.db", natives(self.COMPONENTS))
        self.addCleanup(self.store.close)
        self.w = self.world(attached={STORAGE: self.store}, send=send or (lambda number, value: self.sent.append(value)))

    def add(self, name, content):
        """One more object of the top level, before the world begins."""
        with self.w.initial_state() as state:
            return state.create(None, name, content)

    def external(self, *shape, **fields):
        self.w.event_occurred(EXTERNAL_EVENT, exchanged(*shape, **fields))

    def refused(self, value):
        """An external event with this value changes no object and no file outside the storage. That the App refused it is all that is recorded."""
        def there():
            return {path: self.w.content(obj) for path, obj in everything(self.w).items()}, {file: of for file, of in self.disk().items() if ".db" not in Path(file).name}

        still, last = there(), max((one.number for one in self.w.executions(latest_first=True, limit=1)), default=0)
        with self.assertLogs("harness_agent.world", "WARNING"):
            occurred = self.w.event_occurred(EXTERNAL_EVENT, value)
        self.assertEqual((occurred.entered, occurred.executions, bool(occurred.reason)), (False, (last + 1,), True))
        self.assertEqual(there(), still)
        [record] = self.w.executions(last)
        self.assertEqual((record.path, " ".join(record.failure.split()), record.changed), ("/App", occurred.reason, []))

    def disk(self):
        """Every byte of the world, but not where SQLite notes who reads."""
        return {str(file): hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else None
                for file in sorted((self.base / "world").rglob("*")) if not file.name.endswith("-shm")}

    def content(self, path):
        return self.w.content(self.w.resolve(path))

    def names(self, path=None):
        return [name for name, _ in self.w.components(path and self.w.resolve(path))]

    def steps(self, after=0):
        """What was executed, without what only asked of which participant an object is (`participants`)."""
        return [(record.path, record.program) for record in self.w.executions(after) if record.arguments != {ONLY: True}]

    def last(self):
        return max((record.number for record in self.w.executions()), default=0)


class InitialStateTests(AppCase):
    def test_the_top_level_holds_the_app_and_the_agent(self):
        self.assertEqual(self.names(), [APP, AGENT])
        self.assertEqual(self.names("/App"), [component.name for component in COMPONENTS])
        self.assertEqual(self.w.content(self.w.resolve("/Agent")), {"permissions": {"*": {"*": True}}})
        self.assertEqual(self.w._entrance(), self.w.resolve("/App"))
        create_initial_objects(self.w)  # there already
        self.w.begin()
        there, steps = everything(self.w), self.steps()
        self.assertEqual(steps[0], ("/App", "start"))
        self.open()
        create_initial_objects(self.w)
        self.w.begin()
        self.assertEqual((everything(self.w), self.steps()), (there, steps))

    def test_the_world_of_an_identity(self):
        identity = Identity("ada", root=self.base / "agents")
        (identity.world_directory / "App").write_bytes(b"a file")
        store = ObjectStore(identity.world_storage / "app.db", natives())
        self.addCleanup(store.close)
        with open_world(identity, clock=self.world_clock, attached={STORAGE: store}) as world:
            with self.assertRaisesRegex(Refused, "taken"):
                create_initial_objects(world)
            (identity.world_directory / "App").unlink()
            create_initial_objects(world)
            self.assertEqual([name for name, _ in world.components()], [APP, AGENT])

    def test_an_event_for_no_component_is_refused(self):
        self.w.begin()
        for value in (None, "hi", {}, {"component": None}, exchanged("none", "message"), {"component": ["board"]},
                      {"component": "../Agent"}):
            with self.subTest(value):
                self.refused(value)

    def test_no_object_calls_the_programs_of_the_app(self):
        agent = self.add("caller", {"programs": {"call": CALL}})
        self.w.begin()
        for program in ("start", "receive"):
            still = self.disk()
            with self.assertRaisesRegex(Refused, "does not let"):
                execute(self.w, agent, "call", {"path": "/App", "program": program, "with": {"value": exchanged("board", "note")}})
            self.assertEqual(self.disk(), still)

    def test_the_name_of_a_participant(self):
        name = lambda platform, account: participant_name({"platform": platform, "account": account})
        self.assertEqual(name("mail", "ada@example.com"), "mail:ada@example.com")
        self.assertEqual(name("微信", "陆离"), "微信:陆离")
        self.assertEqual(name("a", "x/../%2F:y"), "a:x%2F..%2F%252F%3Ay")
        self.assertEqual(len({name("a:b", "c"), name("a", "b:c"), name("a%3Ab", "c"), name("a", "b%3Ac"), name("a", "b/c")}), 5)
        for wrong in (None, "ada", {}, {"platform": "a"}, {"platform": "a", "account": ""}, {"platform": "a", "account": 7},
                      {"platform": "a", "account": "b", "more": 1}):
            with self.assertRaises(ValueError):
                participant_name(wrong)


class OneMoreComponentTests(AppCase):
    COMPONENTS = (*ALONE, BOARD)

    def test_a_component_is_added_by_registering_it(self):
        agent = self.add("caller", {"programs": {"call": CALL}})
        self.w.begin()
        self.assertEqual(self.names("/App")[-1], "board")
        self.assertEqual(self.names("/App/board"), ["first"])
        self.assertEqual(self.w.programs(self.w.resolve("/App/board")), ["start", "receive", "tell"])
        before = self.last()
        self.external("board", "note", content={"name": "n", "text": "hi"})
        self.assertEqual(self.content("/App/board/n"), {"text": "hi", "permissions": {"*": {"*": True}}})
        self.assertEqual(self.steps(before), [("/App", "receive"), ("/App/board", "receive")])
        execute(self.w, agent, "call", {"path": "/App/board", "program": "tell", "with": {"a": 1}})
        self.assertEqual(self.sent, [{"component": "board", "kind": "told", "participant": None, "content": {"a": 1}, "object": None}])
        with self.assertRaisesRegex(Refused, "does not let"):
            execute(self.w, agent, "call", {"path": "/App/board", "program": "receive", "with": {}})
        self.refused(exchanged("board", "note", content={"name": "n", "text": "taken"}))

    def test_what_happened_in_a_component_reaches_the_programs_that_wait(self):
        waits = {"startup": "start", "programs": {"start": source("me.wait('external event', 'note')"),
                                                  "note": source("me.change(me.content() | {'told': a['value']})")}}
        agent = self.add("waiter", waits)
        self.w.begin()
        before = self.last()
        self.assertEqual(self.w.event_occurred(EXTERNAL_EVENT, exchanged("board", "note", content={"name": "n", "text": "hi"})),
                         Occurred(True, None, (before + 1, before + 2, before + 3)))
        self.assertEqual(self.w.content(agent)["told"], {"component": "board", "kind": "note", "object": "/App/board/n"})
        self.assertEqual(self.steps(before), [("/App", "receive"), ("/App/board", "receive"), ("/waiter", "note")])
        self.external("board", "lost", content={"name": "l", "text": "hi"})
        self.assertEqual(self.w.content(agent)["told"], {"component": "board", "kind": "lost", "object": None, "more": [1]})
        self.external("board", "quiet", content={"name": "m", "text": "hi"})  # the component has nothing to tell of it
        self.assertEqual((self.names("/App/board")[-1], self.last()), ("m", before + 8))

    def test_a_native_program_has_the_name_of_its_component(self):
        with self.assertRaisesRegex(ValueError, "board"):
            natives([Component("chat", BOARD.content, "receive", BOARD.natives)])


def agent_start(me, arguments):
    me.wait(EXTERNAL_EVENT, "take")
    me.wait(CLOCK_EVENT, "take", 50)
    me.go_on("begun")


def agent_take(me, arguments):
    me.change(me.content() | {"seen": me.content()["seen"] + [arguments["value"]]})


class ComponentHelpersTests(unittest.TestCase):
    """What the components have in common is there once (harness_agent.app.component)."""

    def test_the_last_of_what_an_object_holds(self):
        things = [(str(number), {"time": number}) for number in range(5, 0, -1)]
        asked = []

        def given():
            for one in things:
                asked.append(one[0])
                yield one

        times = lambda found: ([one["time"] for one in found[0]], found[1])
        self.assertEqual((times(last_of(given(), 2)), asked), (([4, 5], "4"), ["5", "4", "3"]))  # no more is read than is needed
        self.assertEqual(times(last_of(things[2:], 3)), ([1, 2, 3], None))
        self.assertEqual(times(last_of(things, 5, since=3)), ([4, 5], None))
        self.assertEqual(times(last_of(things, 1, since=3)), ([5], "5"))
        self.assertEqual(last_of([], 5), ([], None))
        with self.assertRaisesRegex(ValueError, "since is a time"):
            last_of(things, 5, since="yesterday")

    def test_what_the_arguments_hold(self):
        only_these({"a": 1}, "a", "b")
        self.assertEqual((text_in({"a": " x"}, "a"), text_in({"a": ""}, "a", empty=True)), (" x", ""))
        self.assertEqual((whole_number({}, "n", 3), whole_number({"n": 4}, "n"), limit_in({}, 5, 9)), (3, 4, 5))
        for refused, why in ((lambda: only_these({"a": 1, "c": 2}, "a", "b"), "what can be given is a, b, not c"), (lambda: only_these([], "a"), "named fields"),
                             (lambda: text_in({"a": " "}, "a"), "not empty"), (lambda: text_in({}, "a"), "is text"), (lambda: whole_number({"n": True}, "n"), "is a number"),
                             (lambda: limit_in({"limit": 10}, 5, 9), "from 1 to 9"), (lambda: limit_in({"limit": 0}, 5, 9), "from 1 to 9")):
            with self.assertRaisesRegex(ValueError, why):
                refused()

    def test_no_component_has_one_of_its_own(self):
        app = Path(component.__file__).parent
        functions = {file.relative_to(app).as_posix(): [node for node in ast.parse(file.read_text(encoding="utf-8")).body if isinstance(node, ast.FunctionDef)]
                     for file in app.rglob("*.py")}
        shared = {one.name for one in functions.pop("component.py")}
        self.assertGreaterEqual(shared, {"last_of", "asked", "contained", "component_name", "only_these", "text_in", "whole_number", "limit_in"})
        for file, found in functions.items():
            self.assertFalse({one.name.lstrip("_") for one in found} & shared, file)
            for one in found:  # who pages or takes a caller for a participant does it by these
                text = ast.unparse(one)
                self.assertNotIn("since is a time", text, f"{file}: {one.name}")
                self.assertFalse("me.caller()" in text and ".pop('participant')" in text, f"{file}: {one.name}")


class AgentTests(AppCase):
    COMPONENTS = (BOARD,)
    AGENT = InitialAgent(lambda app: {"seen": [], "startup": "start"} | having(
        start=(native("Agent.start"), NOBODY), take=(native("Agent.take"), only(app))), {"Agent.start": agent_start, "Agent.take": agent_take})

    def setUp(self):
        super().setUp()
        self.w.close()
        self.taken = []
        self.w = self.opened()
        create_initial_objects(self.w, self.COMPONENTS, self.AGENT)

    def opened(self):
        stores = [ObjectStore(self.base / "with" / f"{name}.db", natives(given)) for name, given in (("app", self.COMPONENTS), ("agent", [self.AGENT]))]
        for store in stores:
            self.addCleanup(store.close)
        return self.world("with", attached={STORAGE: stores[0]}, top_level={AGENT_STORAGE: stores[1]}, go_on=self.taken.append)

    def test_the_agent_begins_with_programs_of_its_own(self):
        self.assertEqual(self.names(), [APP, AGENT])
        self.w.begin()
        self.assertEqual(self.steps()[:3], [("/App", "start"), ("/Agent", "start"), ("/App/board", "start")])
        self.external("board", "note", content={"name": "n", "text": "hi"})
        self.w.event_occurred(CLOCK_EVENT, 60)
        seen = [{"component": "board", "kind": "note", "object": "/App/board/n"}, 60]
        self.assertEqual(self.content("/Agent")["seen"], seen)
        [execution] = self.taken
        self.assertEqual((execution.path(), execution.value), ("/Agent", "begun"))
        execution.create("in")
        self.w.close()
        self.w = self.opened()
        create_initial_objects(self.w, self.COMPONENTS, self.AGENT)
        self.w.begin()
        self.assertEqual((self.names(), self.names("/Agent"), self.content("/Agent")["seen"]), ([APP, AGENT], ["in"], seen))
        [left] = self.w.unfinished()
        left.create("later")
        self.assertEqual((self.names("/Agent"), left.number), (["in", "later"], execution.number))

    def test_without_the_storage_there_is_no_such_agent(self):
        w = self.world("without", attached={STORAGE: ObjectStore(self.base / "without.db", natives(self.COMPONENTS))})
        self.addCleanup(w._outside[STORAGE].close)
        with self.assertRaisesRegex(Refused, "'agent'"):
            create_initial_objects(w, self.COMPONENTS, self.AGENT)
        self.assertEqual(everything(w), {})


# Ends the process at one point of a change, in a world that has begun: `sys.argv` is this directory, the folder, the point.
DYING = """
import os, sys
sys.path[:0] = sys.argv[1].split(os.pathsep)
from pathlib import Path
from harness_agent.app import STORAGE, ObjectStore, exchanged, natives
from harness_agent.world import EXTERNAL_EVENT, World
from test_agent_app import BOARD
folder, point = Path(sys.argv[2]), sys.argv[3]
store = ObjectStore(folder / "app.db", natives([BOARD]))
world = World(folder, clock=lambda: 0, attached={STORAGE: store})
if point == "before":
    world._own.commit = lambda: os._exit(7)
else:
    store.commit = lambda: os._exit(7)
world.event_occurred(EXTERNAL_EVENT, exchanged("board", "note", content={"name": "n", "text": "hi \\u2028"}))
"""


class StorageTests(AppCase):
    COMPONENTS = (BOARD,)

    def setUp(self):
        super().setUp()
        self.w.begin()

    def die(self, point):
        self.w.close()
        self.store.close()
        path = ";".join(sys.path) if sys.platform == "win32" else ":".join(sys.path)
        done = subprocess.run([sys.executable, "-c", textwrap.dedent(DYING), path, str(self.base / "world"), point],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 7, done.stderr)

    def test_a_crash_before_the_world_has_decided_undoes_all_of_a_change(self):
        still = self.content("/App/board")
        self.die("before")
        self.open()
        self.assertEqual((self.names("/App/board"), self.content("/App/board"), self.last()), (["first"], still, 2))
        self.external("board", "note", content={"name": "n", "text": "again"})
        self.assertEqual(self.content("/App/board/n")["text"], "again")

    def test_a_crash_after_the_world_has_decided_undoes_nothing_of_a_change(self):
        self.die("after")
        self.open()
        self.assertEqual((self.content("/App/board/n"), self.last()), ({"text": "hi \u2028", "permissions": {"*": {"*": True}}}, 4))
        self.assertEqual(self.content("/App/board")["last"]["kind"], "note")
        self.assertFalse((self.base / "world" / "undo").exists())
        self.external("board", "note", content={"name": "m", "text": "next"})
        self.open()
        self.assertEqual(self.names("/App/board"), ["first", "n", "m"])

    def test_a_change_that_cannot_be_written_now_is_written_with_the_next(self):
        reader = sqlite3.connect(self.base / "world" / "app.db", isolation_level=None)
        self.addCleanup(reader.close)
        with mock.patch.object(ObjectStore, "_committed", side_effect=sqlite3.OperationalError("database or disk is full")):
            with self.assertLogs("harness_agent.app", "WARNING"):
                self.external("board", "note", content={"name": "n", "text": "hi"})
            self.assertEqual(self.names("/App/board"), ["first", "n"])
            with self.assertRaisesRegex(WorldError, "cannot be changed now"):
                execute(self.w, self.w.resolve("/App/board"), "tell")
        self.external("board", "note", content={"name": "m", "text": "hi"})
        self.assertEqual(reader.execute("SELECT name FROM objects WHERE container > 0 ORDER BY id").fetchall(),
                         [("first",), ("n",), ("m",)])

    def test_all_steps_of_a_change_are_written_to_the_disk_at_once(self):
        with mock.patch("harness_agent.app.storage.os.fsync", wraps=os.fsync) as written:
            self.external("board", "note", content={"name": "n", "text": "hi"})
        self.assertEqual((written.call_count, self.names("/App/board")), (1, ["first", "n"]))

    def test_a_failed_change_leaves_the_files_as_they_were(self):
        with mock.patch.dict(self.store._natives, {"board.receive": lambda me, value: (note(me, value), 1 / 0)}):
            self.refused(exchanged("board", SENT, content={"name": "n", "text": "hi"}))
        self.assertEqual(self.names("/App/board"), ["first"])

    def test_objects_change_only_as_part_of_a_change_of_the_world(self):
        key = self.w.resolve("/App/board").key
        with self.assertRaises(RuntimeError):
            self.store.change(key, {})


if __name__ == "__main__":
    unittest.main()

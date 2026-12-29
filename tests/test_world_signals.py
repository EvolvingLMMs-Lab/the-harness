"""Signals in one agent's world (harness_agent.world): every object emits one, with a strength that the world determines when the
object is created and that nothing changes; how it is received depends on the distance alone; and when it arrives at the current
location of an object, the programs that wait for it are executed."""

from __future__ import annotations

import ast
import contextlib
import itertools
import json
import math
import os
import random
import shutil
import sqlite3
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import AGENT, COMPONENTS, STORAGE, ObjectStore, create_initial_objects, exchanged, natives
from harness_agent.world import (CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Event, NoSuchObject, OtherFormat, Refused, WorkDirectory, World, WorldError, WorldStore,
                                 backends, objects, signals)
from harness_agent.world.arrivals import Creation
from harness_agent.world.programs import Own
from other_strengths import OtherWaysCase
from test_agent_app import AppCase
from test_world_events import CANCEL, EventCase, noting, starting
from test_world_locations import distances_by_definition
from test_world_objects import everything, execute
from test_world_programs import CALL, PUT, having, source

WORLD = REPO / "packages" / "agent" / "harness_agent" / "world"
NOW = 1_800_000_000
NOTE = source("me.change(me.content() | {'seen': me.content().get('seen', []) + [a]})")
WAIT = source("me.wait('signal', 'note', object=a.get('object'), strength=a.get('strength'))")
# An object that others can have do all that the tests need.
ANY = having(note=NOTE, wait=WAIT, call=CALL, put=PUT, cancel=CANCEL, move=source("return me.move(a['step'])"),
             make=source("return me.create(a['name'], a.get('content'))"), leave=source("me.remove(a.get('name'))"))


class SignalCase(EventCase):
    def seen(self, path):
        """The path of each object whose signal has arrived at the one at a path, in order."""
        return [value["object"]["path"] for value in self.values(path)]

    def values(self, path):
        return [given["value"] for given in self.w.content(self.w.resolve(path)).get("seen", [])]

    def do(self, path, program, /, **arguments):
        return execute(self.w, self.w.resolve(path), program, arguments)

    def forget(self, path):
        content = self.w.content(self.w.resolve(path))
        if "seen" in content:
            self.do(path, "put", field="seen", value=[])

    def strengths(self, world=None):
        world = world or self.w
        return {path: world.strength(obj) for path, obj in everything(world).items()}

    def received(self, path, location):
        return self.w.received(self.w.resolve(path), self.w.resolve(location))


class StrengthTests(AppCase, SignalCase):
    """The App with its components, the Agent, and a work directory."""

    def setUp(self):
        super().setUp()
        self.world_clock.now = NOW

    def open(self, send=None):
        if self.w is not None:
            self.w.close()
            self.store.close()
        self.dir = self.base / "work"
        self.dir.mkdir(exist_ok=True)
        self.store = ObjectStore(self.base / "world" / "app.db", natives(self.COMPONENTS))
        self.addCleanup(self.store.close)
        self.w = self.world(top_level={"work": WorkDirectory(self.dir)}, attached={STORAGE: self.store}, send=lambda number, value: None)

    def fill(self):
        with self.w._changing():
            self.w._change(self.w.resolve(f"/{AGENT}"), ANY | {"programs": ANY["programs"] | {
                "file": source("me.create_at_top_level(a['name'], {'data': 'x'.encode()})")}})
        self.w.begin()
        self.do("/Agent", "file", name="made")
        (self.dir / "folder").mkdir()
        self.do("/Agent", "call", path="/folder", program="create", **{"with": {"name": "made", "text": "x"}})
        (self.dir / "by a command").write_bytes(b"x")
        (self.dir / "folder" / "inside").write_bytes(b"x")
        self.do("/Agent", "call", path="/App/chat", program="send", **{"with": {"participant": {"platform": "mail", "account": "ada"},
                                                                                  "content": {"text": "hi"}}})
        for text in ("one", "two"):
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("chat", "message", participant={"platform": "mail", "account": "ada"},
                                                            content={"text": text}))
        self.do("/Agent", "call", path="/App/tasks", program="create",
                **{"with": {"text": "a", "attached": {"name": "about", "content": {"link": self.w.resolve("/App/browser").id}}}})

    def test_every_object_has_one(self):
        self.fill()
        found = self.strengths()
        self.assertLessEqual({"/App", "/Agent", "/made", "/folder", "/folder/made", "/folder/inside", "/by a command", "/App/chat/mail:ada/1",
                              *(f"/App/{component.name}" for component in COMPONENTS)}, set(found))
        links = [path for path, obj in everything(self.w).items() if self.w._backend(obj.backend).link(obj.key) is not None]
        self.assertTrue(links)
        self.assertEqual({obj.backend for obj in everything(self.w).values()}, {"", STORAGE, "work"})
        for path, strength in found.items():
            self.assertIs(type(strength), float, path)
            self.assertGreater(strength, 0)

    def test_it_stays_as_it_was_determined(self):
        self.fill()
        before = self.strengths()
        number = lambda: self.w._own._db.execute("SELECT object, strength FROM signals ORDER BY number").fetchall()
        rows = number()
        for n in range(20):
            self.do("/Agent", "put", field="n", value=n)
            self.do("/Agent", "call", path="/made", program="write", **{"with": {"text": "other" * n}})
            self.do("/Agent", "call", path="/App/chat", program="read", **{"with": {"participant": {"platform": "mail", "account": "ada"}}})
        self.world_clock.now = NOW + 400 * 86400
        self.do("/Agent", "move", step="App")
        now = self.strengths()
        self.assertEqual({path: now[path] for path in before}, before)
        self.open()
        create_initial_objects(self.w)
        self.w.begin()
        now = self.strengths()
        self.assertEqual({path: now[path] for path in before}, before)
        self.assertEqual(number()[:len(rows)], rows)

    def test_initial_objects_are_created_together(self):
        with mock.patch.object(signals, "_drawn", lambda seed, name: 0.0):
            w = self.world("plain", attached={STORAGE: ObjectStore(self.base / "plain.db", natives())})
            self.addCleanup(w._outside[STORAGE].close)
            create_initial_objects(w)
            found = self.strengths(w)
        self.assertEqual({path: strength for path, strength in found.items() if path.count("/") == 1}, {"/App": 93.0, "/Agent": 93.0})
        self.assertEqual({strength for path, strength in found.items() if path.count("/") == 2}, {82.6})

    def test_nobody_says_how_strong_a_new_object_is(self):
        self.fill()
        for content in ({"strength": 90}, {"strength": 90.0, "text": "x"}, {"strength": None}):
            still = self.disk()
            with self.assertRaisesRegex(WorldError, "determined by the world"):
                self.do("/Agent", "make", name="n", content=content)
            with self.assertRaisesRegex(WorldError, "is given no strength"):
                self.do("/Agent", "call", path="/folder", program="create", **{"with": {"name": "n", "strength": content["strength"]}})
            self.assertEqual((self.disk(), (self.dir / "folder" / "n").exists()), (still, False))

    def test_files_and_what_the_storages_hold_follow_one_rule(self):
        """The same facts of a creation, and what is drawn held still."""
        with mock.patch.object(signals, "_drawn", lambda seed, name: 0.0):
            for name in ("three", "stores"):
                (self.base / name).mkdir()
            w = self.world("three stores", top_level={"work": WorkDirectory(self.base / "three"), "top": (top := ObjectStore(self.base / "top.db"))})
            self.addCleanup(top.close)
            make = source("for name in a['names']:\n    me.create_at_top_level(name, {'data': 'x'.encode()} if a['files'] else {})")
            with w.initial_state() as state:
                maker = state.create(None, "maker", having(make=make))
                state.create(None, "kept", stored_in="top")
            found = self.strengths(w)
            self.assertEqual(found["/maker"], found["/kept"])
            for start, files in ((0, True), (1, False)):  # five together, after a day of nothing
                self.world_clock.now = NOW + (start + 1) * 86400 * 30
                execute(w, maker, "make", {"names": [f"{files}{n}" for n in range(5)], "files": files})
            found = self.strengths(w)
            self.assertEqual({found[f"{path}{n}"] for path in ("/True", "/False") for n in range(5)}, {found["/True0"]})
            (self.base / "three" / "alone").write_bytes(b"")
            self.assertEqual(w.strength(w.resolve("/alone")), signals.START)


class NobodyChangesItTests(SignalCase):
    def test_no_program_changes_it(self):
        attempts = [
            "me.strength = 1", "me.strength('/a', 90)", "me.strength(strength=90)", "me.change(me.content() | {'strength': 90})",
            "me.call('/b', 'put', {'field': 'strength', 'value': 90})", "me.call('/a/in', 'put', {'field': 'strength', 'value': 90})",
            "me.create('n', {'strength': 90})", "me.create('n', {}, 90)", "me.create('n', {}, strength=90)",
            "me.create_at_top_level('n', {'strength': 90})", "me.create_at_top_level('f', {'data': 'x'.encode(), 'strength': 90})",
            "me._world._own.see('1', 90)", "me.signals.strength = 90",
            "me.signals(limit='3')", "me.signals(offset=-1)", "me.received('/none')", "me.strength('/')",
        ]
        a, b = self.begun(a=having(call=CALL, **{f"p{n}": source(text) for n, text in enumerate(attempts)}), b=ANY)
        execute(self.w, b, "make", {"name": "x"})
        before = self.strengths()
        for number, text in enumerate(attempts):
            with self.subTest(text):
                self.refused(WorldError, a, f"p{number}")
        execute(self.w, b, "put", {"field": "text", "value": "x" * 5000})
        self.assertEqual(self.strengths(), before)

    def test_the_initial_state_is_not_told_either(self):
        with self.w.initial_state() as state:
            with self.assertRaises(Refused):
                state.create(None, "a", {"strength": 5})
            with self.assertRaises(TypeError):
                state.create(None, "a", {}, strength=5)

    def test_what_is_read_in_the_change_it_is_created_in_stays(self):
        a, = self.begun(a=having(go=source("""
            me.create('one')
            one = me.path() + '/one'
            first = me.strength(one)
            for n in range(9):
                me.create('n' + str(n))
            return [first, me.strength(one), me.received(one, me.path()), me.signals(me.path())[0]['strength']]
        """)))
        first, *others = execute(self.w, a, "go")
        self.assertEqual(others[:2], [first, first])
        self.assertEqual(self.w.strength(self.w.resolve("/a/one")), first)

    def test_reading_executes_and_changes_nothing(self):
        a, _ = self.begun(a=ANY, b=None)
        execute(self.w, a, "wait")
        (self.dir / "new").write_bytes(b"")
        still, count = self.disk(), len(self.records())
        for path, obj in everything(self.w).items():
            self.w.strength(obj), self.w.received(obj, None), self.w.signals(obj)
        self.assertEqual((self.disk(), len(self.records())), (still, count))

    def test_the_operations_say_what_they_take(self):
        said = {name: {given: one["required"] for given, one in getattr(Own, name).parameters.items()} for name in ("strength", "received", "signals")}
        self.assertEqual(said, {"strength": {"path": False}, "received": {"path": True, "location": False},
                                "signals": {"location": False, "limit": False, "offset": False}})
        self.assertEqual(set(Own.wait.parameters), {"event", "program", "time", "object", "strength", "without", "together", "every"})


class OnlyInOneFileTests(unittest.TestCase):
    def test_how_strong_it_is_depends_on_no_name(self):
        tree = ast.parse((WORLD / "signals.py").read_text(encoding="utf-8"))
        docs = {id(node.body[0].value) for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and isinstance(node.body[0], ast.Expr)}
        texts = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs}
        self.assertEqual(texts - {"utf-8", "surrogatepass", "big"}, set())
        for node in ast.walk(tree):
            if isinstance(node, (ast.If, ast.IfExp, ast.Compare)):
                self.assertFalse({"name", "containers"} & {inner.attr for inner in ast.walk(node.test if not isinstance(node, ast.Compare) else node)
                                                           if isinstance(inner, ast.Attribute)}, ast.unparse(node))

    def test_no_other_file_computes_it(self):
        """The world has its three operations, and the Agent and all else no more than the two numbers."""
        used = {True: set(), False: set()}
        for file in WORLD.parent.rglob("*.py"):
            if file == WORLD / "signals.py":
                continue
            names, tree = used[file.parent == WORLD], ast.parse(file.read_text(encoding="utf-8"))
            imports = [(node.module, one) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for one in node.names]
            names |= {one.name for module, one in imports if module == "harness_agent.world.signals"}
            self.assertNotIn("harness_agent.world.signals", [one.name for node in ast.walk(tree) if isinstance(node, ast.Import) for one in node.names], file.name)
            if whole := [one for module, one in imports if module == "harness_agent.world" and one.name == "signals"]:
                self.assertEqual([one.asname for one in whole], [None], file.name)
                attributes = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "signals"]
                names |= {node.attr for node in attributes}
                uses = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "signals"]
                self.assertEqual(len(uses), len(attributes), file.name)  # and it is not given to anything as a whole
        self.assertEqual(used, {True: {"strengths", "received", "listed"}, False: {"MOST", "LEAST_RECEIVED"}})

    def test_the_numbers_keep_their_relations(self):
        self.assertGreater(signals.LEAST, 4 * signals.STEP)
        self.assertGreater(2 * signals.LAYER - signals.CROWD * math.log2(1 + 7 / signals.CROWD_SCALE), 2 * signals.DRAW)
        self.assertLess(signals.DRAW, signals.STEP / 2)
        received = [signals.received(strength / 10, distance) for strength in range(450, 1001) for distance in range(11)]
        self.assertEqual((min(one for one in received if one > 0), max(received)), (signals.LEAST_RECEIVED, signals.MOST))


class ReliedOnTests(unittest.TestCase):
    """What all others can rely on, of whatever way there is to compute it."""

    def test_the_strengths_there_can_be(self):
        self.assertTrue(0 < signals.LEAST_RECEIVED <= signals.MOST)
        places = [[Creation(f"{around} {number}", tuple(map(str, range(around))), None if number % 7 == 0 else NOW + 60.0 * number) for number in range(60)] for around in range(12)]
        found = {strength for place in places for strength in signals.strengths(place, b"seed", lambda _after, _until: {NOW - 5.0: 40})}
        self.assertTrue(all(0 < one <= signals.MOST for one in found))
        strengths = sorted({*found, signals.MOST})
        for distance in range(60):
            received = [signals.received(one, distance) for one in strengths]
            self.assertTrue(all(one == 0 or signals.LEAST_RECEIVED <= one <= signals.MOST for one in received), distance)
            self.assertEqual(received, sorted(received))  # a stronger one is not received weaker
            self.assertTrue(all(farther <= one for one, farther in zip(received, (signals.received(one, distance + 1) for one in strengths))), distance)


class ReceivedTests(SignalCase):
    def test_it_is_the_same_whoever_asks_and_weaker_farther_away(self):
        ask = having(ask=source("return [me.received(a['path'], a['at']), me.received(a['path'], a['at'])]"), here=source("return me.received(a['path'])"))
        self.begun(a=ask, b=ANY)
        self.do("/b", "make", name="n", content=ask)
        far = next(steps for steps in itertools.count() if signals.received(signals.MOST, steps) == 0)
        place = "/b"
        for step in range(far - 1):
            self.do(place, "make", name="d", content=ANY)
            place += "/d"
        last = None
        while place != "/":
            got = {json.dumps(self.do(who, "ask", path="/a", at=place)) for who in ("/a", "/b/n")}
            self.assertEqual(got, {json.dumps([self.received("/a", place)] * 2)})
            now = self.received("/a", place)
            if last is not None:
                self.assertGreaterEqual(now, last)
            if place.count("/") == far:
                self.assertEqual(now, 0)
            last, place = now, place.rpartition("/")[0] or "/"
        self.assertEqual(self.do("/a", "here", path="/a"), self.w.strength(self.w.resolve("/a")))
        self.assertGreater(self.received("/a", "/"), self.received("/a", "/b"))
        with self.assertRaises(NoSuchObject):
            self.w.received(self.w.resolve("/a"), self.w._named("999"))

    def test_links_count_and_only_in_their_direction(self):
        with self.w.initial_state() as state:
            app = state.create(None, "App")
            browser, tasks = state.create(app, "browser"), state.create(app, "tasks")
            state.create(browser, "page")
            task = state.create(tasks, "task")
            state.create(task, "note")
        before = self.received("/App/tasks/task/note", "/App/browser"), self.received("/App/browser/page", "/App/tasks/task")
        with self.w.initial_state() as state:
            state.create(task, "about", {"link": browser.id})
        self.assertGreater(self.received("/App/tasks/task/note", "/App/browser"), before[0])
        self.assertEqual(self.received("/App/browser/page", "/App/tasks/task"), before[1])

    def test_a_link_can_point_to_what_is_created_later(self):
        a, _ = self.begun(a=ANY, box=None)
        at = lambda: self.w.distance(self.w.resolve("/box"), self.w.resolve("/a"))
        execute(self.w, a, "make", {"name": "to", "content": {"link": "9"}})
        execute(self.w, a, "make", {"name": "file", "content": {"link": "work/later"}})
        far = lambda path: self.w.distance(a, self.w.resolve(path))
        while (last := execute(self.w, a, "make", {"name": f"n{len(list(self.w.components(a)))}"})) != "9":
            self.assertEqual((far(f"/a/n{len(list(self.w.components(a))) - 1}"), at()), (1, 2))
        self.assertEqual(self.w.distance(a, self.w._named(last)), 1)
        (self.dir / "later").mkdir()
        self.assertEqual(far("/later"), 1)
        (self.dir / "later").rmdir()
        (self.dir / "later").write_bytes(b"")
        self.assertEqual(far("/later"), 1)

    def test_a_list_has_what_every_object_is_received_with(self):
        for seed in range(3):
            dice, folder = random.Random(seed), self.base / f"files{seed}"
            for name in ("d/e/f", "g"):
                (folder / name).mkdir(parents=True)
            for name in ("d/1", "d/e/2", "d/e/f/3", "4", "5"):
                (folder / name).write_bytes(b"")
            store = ObjectStore(self.base / f"{seed}.db")
            self.addCleanup(store.close)
            with self.subTest(seed), self.world(f"random{seed}", top_level={"work": WorkDirectory(folder)}, attached={"store": store}) as world:
                with world.initial_state() as state:
                    made = [state.create(None, "box")]
                    state.attach(made[0], "store")
                    mover = state.create(None, "mover", ANY)
                    for number in range(40):
                        targets = [obj.id for obj in made] + ["work/d/e", "work/g", "none"]
                        content = ANY | ({"link": dice.choice(targets)} if dice.random() < 0.2 else {})
                        made.append(state.create(dice.choice([None, *made]), f"n{number}", content))
                for _ in range(25):
                    who = dice.choice([mover, *made])
                    steps = [name for name, _ in world.adjacent_objects(who)] + [".."]
                    with contextlib.suppress(WorldError):
                        execute(world, who, "move", {"step": dice.choice(steps)})
                for gone in dice.sample(made[1:], 3):
                    if world._exists(gone):
                        execute(world, gone, "leave")
                far, there = distances_by_definition(world), everything(world)
                for location in (None, world.resolve("/d/e"), world.location(mover), *dice.sample(list(there.values()), 8)):
                    expected = {}
                    for obj in there.values():
                        distance = far.get((world.location(obj), location))
                        strength = 0 if distance is None else signals.received(world.strength(obj), distance)
                        self.assertEqual(world.received(obj, location), strength)
                        if strength > 0:
                            expected[obj] = strength
                    found = world.signals(location)
                    self.assertEqual(dict(found), expected)
                    self.assertEqual(len(found), len(expected))
                    self.assertEqual([strength for _, strength in found], sorted(expected.values(), reverse=True))
                    parts = [world.signals(location, limit=7, offset=start) for start in range(0, len(found) + 7, 7)]
                    self.assertEqual(list(itertools.chain(*parts)), found)

    def test_a_program_reads_the_list_where_it_is(self):
        a, b = self.begun(a=having(list=source("return me.signals(a.get('at'), a.get('limit', 256), a.get('offset', 0))"),
                                   move=source("me.move(a['step'])")), b=ANY)
        execute(self.w, b, "make", {"name": "n"})
        found = execute(self.w, a, "list")
        self.assertEqual(found, [{"object": {"id": obj.id, "path": self.w.path(obj)}, "strength": strength} for obj, strength in self.w.signals(None)])
        execute(self.w, a, "move", {"step": "b"})
        self.assertEqual({one["object"]["path"]: one["strength"] for one in execute(self.w, a, "list")}["/b/n"], self.w.strength(self.w.resolve("/b/n")))
        self.assertEqual(execute(self.w, a, "list", {"at": "/", "limit": 1, "offset": 1}), execute(self.w, a, "list", {"at": "/"})[1:2])


class ArrivalTests(SignalCase):
    """What has a signal arrive, and what does not. The tests hold for any way to compute the strengths."""

    def test_a_new_object(self):
        self.begun(a=ANY, b=ANY)
        self.do("/a", "wait")
        self.assertEqual(self.seen("/a"), [])  # what was there when it began to wait has not arrived
        self.do("/b", "make", name="n")
        self.assertEqual(self.values("/a"), [{"object": {"id": self.w.resolve("/b/n").id, "path": "/b/n"}, "strength": self.received("/b/n", "/"), "at": "/", "created": True}])
        record = self.records()[-1]
        self.assertEqual((record.path, record.program, record.cause, record.arguments["value"]["object"]["path"]), ("/a", "note", Event(SIGNAL), "/b/n"))
        self.assertEqual(record.arguments["event"], SIGNAL)

    def test_nothing_arrives_again_while_nothing_changes(self):
        self.begun(a=ANY, b=ANY)
        self.do("/a", "wait")
        self.do("/b", "make", name="n")
        for number in range(3):
            self.do("/b", "put", field="n", value=number)
            self.w.event_occurred(CLOCK_EVENT, number)
            self.do("/b", "move", step="..")  # it stays
            self.reopen()
            self.w.begin()
        self.assertEqual(self.seen("/a"), ["/b/n"])

    def test_everything_received_arrives_with_a_move(self):
        self.begun(a=ANY, b=ANY)
        self.do("/a", "wait")
        for step, at in (("b", "/b"), ("..", "/"), ("b", "/b")):
            self.forget("/a")
            self.do("/a", "move", step=step)
            self.assertEqual([(value["object"]["path"], value["strength"]) for value in self.values("/a")],
                             [(self.w.path(obj), strength) for obj, strength in self.w.signals(self.w.resolve(at))])
            self.assertLessEqual({"/a", "/b", "/notes.txt"}, set(self.seen("/a")))  # its own, too

    def test_the_signals_of_an_object_and_of_what_it_contains_can_be_left_out(self):
        waits = source("me.wait('signal', 'note', without=a['without'])\nreturn me.content()['waits']")
        self.begun(a=ANY | {"programs": ANY["programs"] | {"without": waits, "with": source("me.cancel_wait('signal', 'note', without=me.path())")}}, b=ANY)
        self.assertEqual(self.do("/a", "without", without="/a"), [{"event": SIGNAL, "program": "note", "without": self.w.resolve("/a").id}])
        self.do("/a", "make", name="n", content=ANY)
        self.do("/a/n", "make", name="n")
        self.assertEqual(self.seen("/a"), [])
        self.do("/b", "make", name="n")
        self.assertEqual(self.seen("/a"), ["/b/n"])
        self.forget("/a")
        self.do("/a", "move", step="b")
        self.assertEqual(set(self.seen("/a")), {self.w.path(obj) for obj, _ in self.w.signals(self.w.resolve("/b"))} - {"/a", "/a/n", "/a/n/n"})
        self.do("/a", "with")
        self.assertNotIn("waits", self.w.content(self.w.resolve("/a")))

    def test_what_arrives_by_one_change_can_have_the_program_executed_once(self):
        together = having(note=NOTE, wait=source("me.wait('signal', 'note', together=True)"), move=source("return me.move(a['step'])"))
        two = source("for name in ('x', 'y'):\n    me.create(name)")
        self.begun(a=together, b=ANY | {"programs": ANY["programs"] | {"two": two}}, c=ANY)
        self.do("/a", "wait"), self.do("/c", "wait")
        given = lambda: [[one["value"]["object"]["path"] for one in given["events"]] for given in self.w.content(self.w.resolve("/a")).get("seen", [])]
        self.do("/b", "two")
        self.assertEqual((given(), self.seen("/c")), ([["/b/x", "/b/y"]], ["/b/x", "/b/y"]))  # the other has it executed for each
        self.do("/b", "make", name="z")
        self.assertEqual(given()[1:], [["/b/z"]])
        self.do("/a", "move", step="b")
        there = {self.w.path(obj): strength for obj, strength in self.w.signals(self.w.resolve("/b"))}
        moved = self.w.content(self.w.resolve("/a"))["seen"][-1]["events"]
        self.assertEqual({one["value"]["object"]["path"]: one["value"]["strength"] for one in moved}, there)
        own = [path for path in given()[-1] if path != "/notes.txt" and not path.startswith("/src")]
        self.assertEqual(own, ["/a", "/b", "/c", "/b/x", "/b/y", "/b/z"])  # in the order they were created
        self.assertEqual(len(given()), 3)
        with mock.patch("harness_agent.world.objects.TOGETHER", 4):  # more than one value holds: nothing is lost
            self.do("/a", "move", step="..")
        parts = given()[3:]
        self.assertGreater(len(parts), 1)
        self.assertEqual(sorted(sum(parts, [])), sorted(self.w.path(obj) for obj, _ in self.w.signals(None)))

    def test_what_arrives_at_several_locations_by_one_change_is_given_for_each_of_them(self):
        both = source("for step in a['steps']:\n    me.move(step)")
        self.begun(a=having(note=NOTE, wait=source("me.wait('signal', 'note', together=True)"), both=both), b=ANY, c=ANY)
        self.do("/a", "wait")
        self.do("/a", "both", steps=["b", "..", "c", "..", "b", "..", "c"])
        given = [[one["value"] for one in given["events"]] for given in self.w.content(self.w.resolve("/a"))["seen"]]
        self.assertEqual([{one["at"] for one in values} for values in given], [{"/b"}, {"/"}, {"/c"}])  # in the order it was there first
        for values in given:
            at = self.w.resolve(values[0]["at"])
            self.assertEqual({one["object"]["path"]: one["strength"] for one in values}, {self.w.path(obj): strength for obj, strength in self.w.signals(at)})

    def test_what_arrives_with_an_external_event(self):
        both = starting("me.wait('external event', 'note', together=True)\nme.wait('signal', 'note', together=True)", note=NOTE)
        enter = starting("me.wait('external event', 'enter')", enter=source(
            "for name in a['value']['new']:\n    me.create(name)\nreturn a['value']['told']"),
                         again=source("me.wait('external event', 'enter', together=True)"))
        self.begun(app=enter, both=both, signal=ANY)
        self.do("/signal", "wait")
        given = lambda: [[one["value"]["object"]["path"] if one["event"] == SIGNAL else one["value"] for one in given["events"]]
                         for given in self.w.content(self.w.resolve("/both")).get("seen", [])]
        self.w.event_occurred(EXTERNAL_EVENT, {"new": ["x", "y"], "told": "one"})
        self.w.event_occurred(EXTERNAL_EVENT, {"new": [], "told": "two"})
        self.w.event_occurred(EXTERNAL_EVENT, {"new": ["z"], "told": None})  # which says that nothing happened that concerns others
        self.assertEqual(given(), [["one", "/app/x", "/app/y"], ["two"], ["/app/z"]])
        self.assertEqual(self.seen("/signal"), ["/app/x", "/app/y", "/app/z"])
        self.assertEqual((self.w._held, self.w._own.next_arrival()), (set(), None))
        with self.assertRaisesRegex(WorldError, "at which it enters"):
            execute(self.w, self.w.resolve("/app"), "again")

    def test_what_is_held_for_an_execution_that_fails_arrives_by_itself(self):
        note = "if a['events'][0]['event'] != 'signal':\n    raise ValueError('no')\nme.change(me.content() | {'seen': [a]})"
        self.begun(app=starting("me.wait('external event', 'enter')", enter=source("me.create('n')\nreturn 1")),
                   both=starting("me.wait('external event', 'note', together=True)\nme.wait('signal', 'note', together=True)", note=source(note)))
        with self.assertLogs("harness_agent.world", "WARNING"):
            self.w.event_occurred(EXTERNAL_EVENT)
        [given] = self.w.content(self.w.resolve("/both"))["seen"]
        self.assertEqual([one["value"]["object"]["path"] for one in given["events"]], ["/app/n"])
        self.assertEqual([(one.cause.kind, len(one.arguments["events"]), one.failure) for one in self.w.executions() if one.path == "/both" and one.program == "note"],
                         [("external event", 2, "'note' of '/both': ValueError: no"), ("signal", 1, None)])
        still = self.disk()
        self.w.event_occurred(CLOCK_EVENT, 1)  # and that was once
        self.assertEqual(self.disk(), still)

    def test_an_object_that_moves_near(self):
        self.begun(a=ANY, b=ANY, deep=ANY)
        place = "/deep"
        for _ in range(12):
            self.do(place, "make", name="d", content=ANY)
            place += "/d"
        for step in ["deep", *"d" * 12]:
            self.do("/b", "move", step=step)
        self.do("/a", "wait")
        strengths = []
        for _ in range(13):
            strengths.append(self.received("/b", "/"))
            self.do("/b", "move", step="..")
        strengths.append(self.received("/b", "/"))
        self.assertEqual(strengths[0], 0)
        self.assertEqual([value["strength"] for value in self.values("/a")], [strength for strength in strengths[1:] if strength > 0])
        self.assertEqual(set(self.seen("/a")), {"/b"})
        self.do("/a", "put", field="seen", value=[])
        self.do("/b", "move", step="a")  # CHOICE: weaker than before, and it arrives
        self.assertEqual([value["strength"] for value in self.values("/a")], [self.received("/b", "/")])

    def test_one_that_moves_and_is_received_as_before(self):
        self.begun(a=ANY, b=ANY, one=None, two=None)
        with self.w._changing():
            self.w._create(self.w.resolve("/one"), "to", {"link": self.w.resolve("/two").id})
        self.do("/b", "move", step="one")
        self.do("/a", "wait")
        self.do("/b", "move", step="to")
        self.assertEqual((self.at("/b"), self.seen("/a")), ("/two", []))

    def at(self, path):
        return self.w.path(self.w.location(self.w.resolve(path)))

    def test_a_removal(self):
        self.begun(a=ANY, b=ANY, c=ANY)
        self.do("/b", "make", name="n", content=ANY)
        self.do("/c", "move", step="b")
        self.do("/c", "move", step="n")
        self.do("/a", "wait")
        self.do("/a", "wait", object="/b/n")
        gone = self.w.resolve("/b/n")
        self.do("/b", "leave", name="n")
        self.assertEqual(self.seen("/a"), ["/c"])  # it was there, and is at the top level now
        self.assertNotIn(gone, dict(self.w.signals(None)))
        with self.assertRaises(NoSuchObject):
            self.w.received(gone, None)
        self.do("/a", "cancel", event=SIGNAL)
        self.assertEqual([wait["object"] for wait in self.w.content(self.w.resolve("/a"))["waits"]], [gone.id])

    def test_a_new_object_that_waits(self):
        """CHOICE: what is received where it is created arrives once."""
        born = having(note=NOTE, begin=source("me.wait('signal', 'note')"))
        self.begun(a=having(go=source("me.create('n', a['content'])\nme.call(me.path() + '/n', 'begin')\nme.create('later')")), b=ANY)
        self.do("/a", "go", content=born)
        self.assertEqual(sorted(self.seen("/a/n")), sorted({self.w.path(obj) for obj, _ in self.w.signals(self.w.resolve("/a"))}))
        self.assertLessEqual({"/a/n", "/a/later", "/b"}, set(self.seen("/a/n")))
        self.w.event_occurred(CLOCK_EVENT, 5)
        self.assertEqual(self.seen("/a/n").count("/b"), 1)

    def test_a_new_object_whose_location_is_gone_when_the_change_is_complete(self):
        born = having(note=NOTE, go=source("me.create('in', a)\nme.move('n')\nme.move('in')\nme.wait('signal', 'note', object='/b')"))
        make = source("me.create('n', a['content'])\nme.call(me.path() + '/n', 'go', a['in'])\nme.call(me.path() + '/n/in', 'leave')")
        self.begun(a=having(go=make), b=ANY)
        self.do("/a", "go", content=born, **{"in": {"programs": {"leave": source("me.remove()")}}})
        self.assertEqual([value["strength"] for value in self.values("/a/n")], [self.received("/b", "/a")])

    def test_what_came_first_in_one_change(self):
        self.begun(a=having(
            note=NOTE, put=PUT, after=source("me.create('x')\nme.wait('signal', 'note')\nme.create('y')\nme.cancel_wait('external event', 'note')"),
            begin=source("me.wait('external event', 'note')"), moved=source("me.move('b')\nme.wait('signal', 'note')")), b=None)
        self.do("/a", "begin")
        self.do("/a", "after")
        self.assertEqual(self.seen("/a"), ["/a/y"])

    def test_every_location_on_the_way(self):
        self.begun(a=having(note=NOTE, go=source("me.wait('signal', 'note', object='/b/n')\nfor step in ['b', 'n', '..', '..']:\n    me.move(step)")), b=ANY)
        self.do("/b", "make", name="n")
        self.do("/a", "go")
        self.assertEqual([value["strength"] for value in self.values("/a")],
                         [self.received("/b/n", at) for at in ("/b", "/b/n", "/")])  # there twice in one change, once for each

    def test_a_link_that_begins_to_lead_there(self):
        self.begun(a=ANY, box=ANY)
        place = "/box"
        for _ in range(12):
            self.do(place, "make", name="d", content=ANY)
            place += "/d"
        self.do(place, "make", name="far")
        self.do("/a", "wait")
        self.assertEqual(self.received(f"{place}/far", "/"), 0)
        self.do(place, "make", name="to", content={"link": self.w.resolve("/box").id})
        seen = self.seen("/a")
        self.assertLessEqual({f"{place}/far", f"{place}/to"}, set(seen))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertNotIn("/box", seen)  # it was received before
        self.assertGreater(self.received(f"{place}/far", "/"), 0)

    def test_only_one_object_and_only_so_strong(self):
        self.begun(a=ANY, b=ANY, c=ANY, d=ANY)
        self.do("/a", "wait", object="/c")
        self.do("/d", "wait", strength=self.received("/b", "/b") + 0.05)
        for path in ("/b", "/c"):
            self.do(path, "move", step="b")
        self.assertEqual(self.seen("/a"), ["/c"])
        self.forget("/a")
        self.do("/a", "move", step="b")
        self.assertEqual(self.seen("/a"), ["/c"])
        near, far = self.received("/b", "/"), self.received("/b", "/b")
        self.do("/b", "wait", object="/b", strength=max(near, far))
        self.do("/b", "move", step="..")
        self.do("/b", "move", step="b")
        self.assertEqual(set(self.seen("/b")), {"/b"})
        for wrong in ({"object": "/none"}, {"object": 5}, {"object": {"path": "/b"}}, {"strength": "5"}, {"strength": True}, {"object": "/"}):
            self.refused(WorldError, self.w.resolve("/a"), "wait", wrong)

    def test_who_asks_for_a_strength_gets_nothing_weaker(self):
        self.begun(a=ANY, b=ANY, c=ANY)
        self.do("/b", "make", name="in", content=ANY)
        least = self.received("/c", "/")
        self.do("/a", "wait", object="/c", strength=least)
        self.do("/c", "move", step="b")
        self.assertEqual(self.seen("/a"), [])
        self.do("/c", "move", step="..")
        self.assertEqual([value["strength"] for value in self.values("/a")], [least])

    def test_a_program_that_fails_keeps_no_other_from_being_executed(self):
        self.begun(bad=starting("me.wait('signal', 'bad')", bad=source("me.change({'x': 1})\n1 / 0")), a=noting((SIGNAL, "note")), b=ANY)
        with self.assertLogs("harness_agent.world", "WARNING") as logs:
            self.do("/b", "make", name="n")
        self.assertEqual((len(logs.output), len(self.w.content(self.w.resolve("/a"))["seen"])), (1, 1))
        self.w.event_occurred(CLOCK_EVENT, 1)
        self.assertEqual(len(self.w.content(self.w.resolve("/a"))["seen"]), 1)

    def test_what_a_crash_left_is_done_when_the_world_is_opened_again(self):
        self.begun(a=ANY, b=ANY)
        self.do("/a", "wait")
        with mock.patch.object(World, "_arrive", side_effect=[[], KeyboardInterrupt]), self.assertRaises(KeyboardInterrupt):
            self.do("/b", "make", name="n")
        self.assertEqual((self.seen("/a"), self.w.earliest_awaited_time()), ([], 0))
        self.reopen()
        self.w.begin()
        self.assertEqual((self.seen("/a"), self.w.earliest_awaited_time()), (["/b/n"], None))

    def test_two_that_never_stop_do_not_hold_the_world(self):
        go = source("me.move('c' if me.location() == '/' else '..')")
        self.begun(a=having(go=go, begin=source("me.wait('signal', 'go', object=me.path())")), c=None)
        with mock.patch.object(objects, "ARRIVALS", 10):
            self.do("/a", "begin")
            self.do("/a", "go")
            count = len(self.records())
            self.assertEqual((count, self.w.earliest_awaited_time()), (12, 0))
            self.assertEqual(len(self.w.event_occurred(CLOCK_EVENT).executions), 10)

    def test_the_signals_that_a_refused_change_would_have_had_arrive(self):
        self.begun(a=ANY, b=having(go=source("me.create('n')\nme.move('a')\n1 / 0")))
        self.do("/a", "wait")
        self.refused(WorldError, self.w.resolve("/b"), "go")
        self.assertEqual(self.seen("/a"), [])
        self.assertEqual(self.w._changes, None)


class ExampleTests(SignalCase):
    def test_an_agent_that_goes_from_a_chat_to_the_terminal(self):
        with self.w.initial_state() as state:
            app = state.create(None, "App")
            browser, terminal, chats = (state.create(app, name) for name in ("browser", "terminal", "chat"))
            ada = state.create(chats, "ada")
            state.create(ada, "1", {"text": "hi"})
            state.create(None, "Agent", ANY)
        for step in ("App", "chat", "ada"):
            self.do("/Agent", "move", step=step)
        there, passing = self.received("/App/browser", "/App/chat/ada"), self.received("/App/browser", "/App")
        self.assertLess(there, passing)
        near = self.received("/App/browser", "/App/chat")  # one step away, as is the terminal
        self.do("/Agent", "wait", object="/App/browser", strength=(near + passing) / 2)
        seen = []
        for step in ("..", "..", "terminal"):
            before = len(self.values("/Agent"))
            self.do("/Agent", "move", step=step)
            seen.append((self.w.path(self.w.location(self.w.resolve("/Agent"))), self.values("/Agent")[before:]))
        self.assertEqual(seen, [("/App/chat", []), ("/App", [{"object": {"id": browser.id, "path": "/App/browser"}, "strength": passing, "at": "/App"}]),
                                ("/App/terminal", [])])


class FileTests(SignalCase):
    """What a command does in the work directory. The world finds it with the next event."""

    def tick(self):
        self.w.event_occurred(CLOCK_EVENT)

    def test_a_file_that_a_command_made(self):
        self.begun(a=ANY)
        (self.dir / "new").write_bytes(b"x")
        (self.dir / "folder" / "deep").mkdir(parents=True)
        (self.dir / "folder" / "deep" / "in").write_bytes(b"")
        paths = ("/new", "/folder", "/folder/deep", "/folder/deep/in")
        before = [self.w.strength(self.w.resolve(path)) for path in paths]
        self.do("/a", "wait")
        self.tick()
        self.assertEqual(self.seen("/a"), [])  # they were there
        self.reopen()
        self.w.begin()
        (self.dir / "new").write_bytes(b"other")
        self.tick()
        self.assertEqual([self.w.strength(self.w.resolve(path)) for path in paths], before)
        (self.dir / "folder" / "later").write_bytes(b"")
        later = self.w.strength(self.w.resolve("/folder/later"))
        self.tick()
        self.tick()
        self.assertEqual((self.seen("/a"), self.w.strength(self.w.resolve("/folder/later"))), (["/folder/later"], later))

    def test_what_was_made_while_the_world_was_closed(self):
        self.begun(a=ANY)
        self.do("/a", "wait")
        self.w.close()
        (self.dir / "new").write_bytes(b"x")
        self.reopen()
        self.w.begin()
        self.assertEqual(self.seen("/a"), ["/new"])

    def test_one_whose_strength_was_asked_for_arrives_all_the_same(self):
        self.begun(a=ANY)
        self.do("/a", "wait")
        (self.dir / "new").write_bytes(b"")
        strength = self.w.strength(self.w.resolve("/new"))
        self.reopen()  # which keeps it
        self.w.begin()
        self.assertEqual([(value["object"]["path"], value["strength"]) for value in self.values("/a")], [("/new", strength)])

    def test_a_file_is_its_place(self):
        self.begun(a=ANY, maker=having(make=source("for n in range(9):\n    me.create_at_top_level('f' + str(n), {'data': 'x'.encode()})")))
        self.do("/maker", "make")
        self.do("/a", "wait")
        made = self.w.strength(self.w.resolve("/f0"))
        # Another file is put in its place, as an editor does when it saves: the same object with another content.
        (self.dir / "other").write_bytes(b"y")
        os.replace(self.dir / "other", self.dir / "f0")
        self.tick()
        self.assertEqual((self.seen("/a"), self.w.strength(self.w.resolve("/f0"))), ([], made))
        (self.dir / "f0").unlink()
        (self.dir / "f0").write_bytes(b"z")
        self.tick()
        self.assertEqual((self.seen("/a"), self.w.strength(self.w.resolve("/f0"))), ([], made))
        # The world has seen that it was gone: another object, and it is created now.
        (self.dir / "f0").unlink()
        self.tick()
        self.assertEqual(self.seen("/a"), [])
        (self.dir / "f0").write_bytes(b"z")
        self.tick()
        again = self.w.strength(self.w.resolve("/f0"))
        self.assertEqual(self.seen("/a"), ["/f0"])
        self.reopen()
        self.assertEqual(self.w.strength(self.w.resolve("/f0")), again)
        # With another name it is another object, and the one with the name it had is gone.
        os.rename(self.dir / "f1", self.dir / "g1")
        self.assertNotIn("/f1", {self.w.path(obj) for obj, _ in self.w.signals(None)})
        self.tick()
        self.assertEqual(self.seen("/a"), ["/f0", "/g1"])

    def test_the_removal_of_a_directory_where_an_object_is(self):
        self.begun(a=ANY, b=ANY)
        self.do("/b", "move", step="src")
        self.do("/b", "move", step="deep")
        self.do("/a", "wait", object="/b")
        shutil.rmtree(self.dir / "src")
        self.tick()
        self.tick()
        self.assertEqual([value["strength"] for value in self.values("/a")], [self.w.strength(self.w.resolve("/b"))])

    def test_a_directory_that_cannot_be_read_is_as_it_was(self):
        self.begun(a=ANY)
        self.do("/a", "wait")
        whole = WorkDirectory._entries

        def some(directory, key):
            if key == "src":
                raise PermissionError("no")
            return whole(directory, key)

        with mock.patch.object(WorkDirectory, "_entries", some):
            (self.dir / "new").write_bytes(b"")
            self.tick()
            self.assertIn("/new", [self.w.path(obj) for obj, _ in self.w.signals(None)])
        self.tick()
        self.assertEqual(self.seen("/a"), ["/new"])


class FileStrengthTests(SignalCase):
    """The strength of what a command makes is computed as that of every other object, from when the objects in a place appeared."""

    def crowded(self, times):
        """A world where the file system says of the files with these names that they appeared at these times, and nothing is drawn."""
        for patch in (mock.patch.object(backends, "_appeared_at", lambda file, _found: times.get(os.path.basename(file))),
                      mock.patch.object(signals, "_drawn", lambda seed, name: 0.0)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_what_a_command_makes_is_as_strong_as_what_a_program_makes(self):
        """As many objects at the same times in two places like each other: the ones made by programs, the others by a command."""
        made = source("for name in a['names']:\n    me.create(name)")
        self.begun(box=having(make=made))
        self.world_clock.now = NOW
        times = {f"n{number}": NOW + 60.0 * (number // 3) for number in range(12)}
        self.crowded(times)
        (self.dir / "folder").mkdir()
        for start in range(0, 12, 3):
            self.world_clock.now = NOW + 60 * (start // 3)
            self.do("/box", "make", names=[f"n{number}" for number in range(start, start + 3)])
        for name in times:
            (self.dir / "folder" / name).write_bytes(b"")
        by_program = [self.w.strength(self.w.resolve(f"/box/{name}")) for name in times]
        self.assertEqual([self.w.strength(self.w.resolve(f"/folder/{name}")) for name in times], by_program)
        self.assertEqual(len(set(by_program)), 4)
        self.assertEqual(by_program, sorted(by_program, reverse=True))

    def test_files_and_objects_in_one_place_count_for_each_other(self):
        self.begun(box=having(make=source("me.create_at_top_level(a['name'], {'data': 'x'.encode()} if a['file'] else {})")))
        self.crowded({f"f{n}": NOW + 1.0 for n in range(9)} | {"last": NOW + 3.0})
        self.world_clock.now = NOW
        self.do("/box", "make", name="before", file=False)
        for n in range(9):
            (self.dir / f"f{n}").write_bytes(b"")
        self.world_clock.now = NOW + 2
        self.do("/box", "make", name="object", file=False)
        self.world_clock.now = NOW + 2 + signals.CROWD_COUNTED
        self.do("/box", "make", name="later", file=True)
        strength = {name: self.w.strength(self.w.resolve(f"/{name}")) for name in ("before", "f0", "object", "later")}
        self.assertGreater(strength["before"], strength["f0"])
        self.assertGreater(strength["f0"], strength["object"])
        self.assertEqual(strength["later"], strength["before"])
        (self.dir / "last").write_bytes(b"")
        self.assertLess(self.w.strength(self.w.resolve("/last")), strength["object"])

    def test_it_is_the_same_whether_a_file_is_seen_early_or_late(self):
        """With the times that the file system itself gives."""
        self.begun(a=ANY)
        shutil.copytree(self.base / "world", self.base / "late")  # another opening of what was the same world
        early = []
        self.do("/a", "wait")
        for number in range(8):
            (self.dir / "src" / f"made{number}").write_bytes(b"x")
            time.sleep(0.02)
            self.w.event_occurred(CLOCK_EVENT)
            early.append(self.w.strength(self.w.resolve(f"/src/made{number}")))
        with self.world("late", top_level={"work": WorkDirectory(self.dir)}) as other:
            self.assertEqual([other.strength(other.resolve(f"/src/made{number}")) for number in range(8)], early)
            with mock.patch.object(signals, "_drawn", lambda seed, name: 0.0):
                (self.dir / "src" / "crowd").write_bytes(b"")
                self.assertLess(other.strength(other.resolve("/src/crowd")), signals.START - signals.LAYER)  # the others count

    def test_it_stays_when_what_is_beside_it_is_removed(self):
        self.begun(a=ANY)
        for number in range(30):
            (self.dir / f"n{number}").write_bytes(b"")
        time.sleep(0.02)
        (self.dir / "one").write_bytes(b"")
        obj, still = self.w.resolve("/one"), self.disk()
        before = self.w.strength(obj)
        self.assertEqual(self.disk(), still)  # reading it changes nothing
        for number in range(30):
            (self.dir / f"n{number}").unlink()
        self.assertEqual(self.w.strength(obj), before)
        self.reopen()
        self.assertEqual(self.w.strength(obj), before)
        self.do("/a", "wait")
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual((self.seen("/a"), self.w.strength(obj)), ([], before))
        fresh = signals.strengths([Creation(obj.id, (), 0.0)], self.w._own.seed(), lambda after, until: {})
        self.assertNotEqual(fresh, [before])  # what it would be now


class ManyObjectsTests(SignalCase):
    def test_a_few_of_tens_of_thousands_are_read(self):
        chats, messages = 300, 100
        with self.w.initial_state() as state:
            app = state.create(None, "App")
            chat = state.create(app, "chat")
            made = [state.create(chat, f"c{n}", {"text": "x"}) for n in range(chats)]
            for one in made:
                for number in range(messages):
                    state.create(one, str(number))
            state.create(None, "a", ANY | {"link": None})
            state.create(made[7], "to", {"link": made[9].id})
            state.create(made[5], "maker", ANY)
        for step in ("App", "chat", "c5"):
            self.do("/a", "move", step=step)
        self.do("/a", "wait", object="/App/chat/c5")
        self.do("/a", "wait", strength=signals.LEAST)
        db, steps, asked = self.w._own._db, [0], []

        def count():
            steps[0] += 1

        def cost(what):
            """What it takes: instructions of SQLite, of which reading a row takes several, and questions to it."""
            steps[0], asked[:] = 0, []
            db.set_progress_handler(count, 1)
            db.set_trace_callback(asked.append)
            try:
                found = what()
            finally:
                db.set_progress_handler(None, 1)
                db.set_trace_callback(None)
            return found, steps[0], len(asked)

        objects = chats * messages
        for location in (None, app, chat, made[5], made[299]):
            found, took, questions = cost(lambda: self.w.signals(location, limit=20))
            self.assertEqual(len(found), 20)
            self.assertLess(took, objects / 5, location)
            self.assertLess(questions, 200, location)
        far = self.w.resolve("/App/chat/c200/50")
        _, took, questions = cost(lambda: self.w.received(far, made[5]))
        self.assertLess(took, 2000)
        self.assertLess(questions, 100)
        before = len(self.values("/a"))
        maker = self.w.resolve("/App/chat/c5/maker")
        _, took, questions = cost(lambda: execute(self.w, maker, "make", {"name": "new"}))
        self.assertEqual([value["object"]["path"] for value in self.values("/a")[before:]], ["/App/chat/c5/maker/new"])
        self.assertLess(took, 10_000)
        self.assertLess(questions, 300)


class ReplaceableTests(OtherWaysCase):
    """Those of the world; those of the Agent take long, and are in `test_other_strengths_agent`."""

    OF_THE_WORLD = ("test_world_locations", "test_world_events", "test_world_unfinished", "test_world_app",
                    *(f"test_world_signals.{case}" for case in ("ReliedOnTests", "NobodyChangesItTests", "ReceivedTests", "ArrivalTests", "ExampleTests", "FileTests",
                                                               "UpgradeTests")))

    def test_all_the_rest_of_the_world_holds_with_another_way_to_compute_it(self):
        self.holds_with_another_way(self.OF_THE_WORLD)


def as_format_9(folder):
    """Take from the files of a world what came after format 9. Those of objects had one format up to 13."""
    for file, format in (("world.db", 9), ("app.db", 7)):
        if (folder / file).exists():
            with contextlib.closing(sqlite3.connect(folder / file, isolation_level=None)) as db:
                for table in ("apart", *(("reached", "kept", "places", "noted_there", "numbered") if format == 9 else ())):
                    db.execute(f"DROP TABLE {table}")
                if format == 9:
                    db.execute("ALTER TABLE executions DROP COLUMN failed")
                db.execute(f"PRAGMA user_version={format}")


def as_format_7(folder):
    """Take from the file of a world what came after format 7."""
    as_format_9(folder)
    with contextlib.closing(sqlite3.connect(folder / "world.db", isolation_level=None)) as db:
        for table in ("creations", "signals", "seen", "storages", "arrivals"):
            db.execute(f"DROP TABLE {table}")
        db.execute("PRAGMA user_version=7")
        db.execute("VACUUM")


def as_format_8(folder):
    """Take from the file of a world what came after format 8."""
    as_format_9(folder)
    with contextlib.closing(sqlite3.connect(folder / "world.db", isolation_level=None)) as db:
        db.execute("DROP INDEX appeared_in")
        for column in ("signals DROP COLUMN time", "seen DROP COLUMN time", "seen DROP COLUMN noticed"):
            db.execute(f"ALTER TABLE {column}")
        db.execute("CREATE TABLE noted (container TEXT PRIMARY KEY, value TEXT NOT NULL)")  # what only that one had
        db.execute("PRAGMA user_version=8")


class EarlierWorldCase(SignalCase):
    """A world whose files are as the version before signals wrote them."""

    def setUp(self):
        super().setUp()
        self.w.close()
        self.store = self.stored()
        self.w = self.opened()
        with self.w.initial_state() as state:
            app = state.create(None, "app", ANY)
            state.attach(app, "store")
            state.create(app, "chat", ANY)
            state.create(None, "a", ANY)
            state.external_events_enter_at(app)
        self.world_clock.now = NOW
        for number in range(5):
            self.do("/app/chat", "make", name=str(number))
        self.do("/a", "move", step="app")
        self.world_clock.now = NOW + 86400
        self.do("/app/chat", "make", name="later", content={"link": "store/1"})
        self.w.close()
        self.store.close()
        as_format_7(self.base / "world")

    def stored(self):
        store = ObjectStore(self.base / "world" / "app.db")
        self.addCleanup(store.close)
        return store

    def opened(self):
        return self.world(top_level={"work": WorkDirectory(self.dir)}, attached={"store": self.store})


class UpgradeTests(EarlierWorldCase):
    def test_a_world_from_before_is_brought_up_to_date_in_place(self):
        self.world_clock.now = NOW + 10 ** 7
        self.store = self.stored()
        self.w = self.opened()
        found = self.strengths()
        self.assertEqual({path for path in found if path.startswith(("/a", "/app"))},
                         {"/a", "/app", "/app/chat", "/app/chat/later", *(f"/app/chat/{n}" for n in range(5))})
        self.assertEqual(self.w._own._db.execute("PRAGMA user_version").fetchone(), (WorldStore.FORMAT,))
        self.assertLessEqual({"/a", "/app/chat/later"}, {self.w.path(obj) for obj, _ in self.w.signals(None)})
        names = [self.w.path(self.w._named(json.loads(id))) for id, in self.w._own._db.execute("SELECT object FROM signals ORDER BY number")]
        self.assertEqual([name for name in names if name.startswith("/app/chat/")], [*(f"/app/chat/{n}" for n in range(5)), "/app/chat/later"])
        self.w.begin()
        for _ in range(2):
            self.w.close()
            self.store.close()
            self.store = self.stored()
            self.w = self.opened()
            self.w.begin()
            self.assertEqual(self.strengths(), found)
        self.do("/a", "wait")
        self.do("/app/chat", "make", name="new")
        self.assertEqual(self.seen("/a"), ["/app/chat/new"])

    def test_one_that_fails_leaves_the_files_as_they_were(self):
        before = self.disk()
        whole, calls = signals.strengths, []

        def failing(*given):
            calls.append(given)
            if len(calls) == 4:
                raise RuntimeError("no")
            return whole(*given)

        self.store = self.stored()
        with mock.patch.object(signals, "strengths", failing), self.assertRaisesRegex(OtherFormat, "as it was"):
            self.opened()
        self.store.close()
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.disk(), before)
        self.store = self.stored()
        self.w = self.opened()
        self.assertIn("/app/chat/later", self.strengths())

    def test_a_format_this_version_does_not_know_is_left(self):
        for number in (6, WorldStore.FORMAT + 1):
            with contextlib.closing(sqlite3.connect(self.base / "world" / "world.db", isolation_level=None)) as db:
                db.execute(f"PRAGMA user_version={number}")
            before = self.disk()
            store = self.stored()
            self.store = store
            with self.assertRaises(OtherFormat):
                self.opened()
            store.close()
            self.assertEqual(self.disk(), before)


class Format8Tests(SignalCase):
    def test_the_strengths_stay_and_the_times_are_those_of_the_records(self):
        self.begun(box=ANY)
        self.world_clock.now = NOW
        with mock.patch.object(signals, "_drawn", lambda seed, name: 0.0):
            for number in range(5):
                self.do("/box", "make", name=str(number))
            self.do("/box", "wait")
            before = self.strengths()
            self.w.close()
            as_format_8(self.base / "world")
            self.w = self.world(top_level={"work": WorkDirectory(self.dir)})
            self.assertEqual(self.w._own._db.execute("PRAGMA user_version").fetchone(), (WorldStore.FORMAT,))
            self.assertEqual(self.strengths(), before)
            self.do("/box", "make", name="more")
            self.assertLess(self.w.strength(self.w.resolve("/box/more")), before["/box/4"])  # the five before it count


class RecordedTimesTests(EarlierWorldCase):
    def test_the_times_of_the_records_count(self):
        """What is known of a creation from before is what the execution that created the object recorded."""
        self.store = self.stored()
        with mock.patch.object(signals, "_drawn", lambda seed, name: 0.0):
            self.w = self.opened()
        found = self.strengths()
        self.assertGreater(found["/app/chat/0"], found["/app/chat/4"])  # five in a moment
        self.assertEqual(found["/app/chat/0"], found["/app/chat/later"])  # and a day later one


if __name__ == "__main__":
    unittest.main()

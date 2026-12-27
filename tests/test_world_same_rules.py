"""The rules are the same for every object (harness_agent.world): each is tried on an object of the top level, in the App, in the Agent, on a file and on a
directory, and what comes of it is the same."""

from __future__ import annotations

import contextlib
import functools
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app.storage import ObjectStore
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, NoSuchObject, WorkDirectory, WorldError, WorldStore
from test_world_objects import WorldCase, everything, execute
from test_world_programs import CALL, PUT, having, source

CREATE = source("return me.create(a['name'], a.get('content'))")
NOTE = source("me.change(me.content() | {'seen': me.content().get('seen', []) + [a['event']]})\nreturn a['value']")
DOES = dict(call=CALL, put=PUT, create=CREATE, note=NOTE, remove=source("me.remove(a.get('name'))"), move=source("return me.move(a['step'])"),
            wait=source("me.wait(a['event'], 'note', a.get('time'), object=a.get('object'))"), own=source("return me.content()"),
            fail=source("me.call(a['path'], a['program'], a.get('with'))\n1 / 0"),
            here=source("return [me.location(), me.adjacent_objects()]"))


def for_each_kind(test):
    @functools.wraps(test)
    def tried(self):
        for kind in KINDS:
            with self.subTest(kind):
                self.begin(kind)
                test(self)

    return tried


OBJECT = having(**DOES)
KINDS = {"of the top level": "/box", "in the App": "/App/box", "in the Agent": "/Agent/box", "a file": "/src", "a directory": "/src"}


class SameRulesCase(WorldCase):
    def opened(self):
        if not self.dir.exists():
            self.dir.mkdir()
            (self.dir / "src").mkdir()
        self.stores = [ObjectStore(self.at / name) for name in ("app.db", "agent.db")]
        for store in self.stores:
            self.addCleanup(store.close)
        self.w = self.world(self.at.name, attached={"app": self.stores[0]}, top_level={"agent": self.stores[1], "work": WorkDirectory(self.dir)})

    def reopen(self):
        self.w.close()
        for store in self.stores:
            store.close()
        self.opened()

    def begin(self, kind):
        """A world of its own for a kind of object, that has begun. `/hand` and what an object is created in can do all that is tried."""
        self.kind, self.container, self.at = kind, KINDS[kind], self.base / kind.replace(" ", "_")
        self.at.mkdir()
        self.dir = self.at / "work"
        self.opened()
        with self.w.initial_state() as state:
            app = state.create(None, "App", OBJECT)
            state.attach(app, "app")
            agent = state.create(None, "Agent", OBJECT, stored_in="agent")
            for container in (None, app, agent):
                state.create(container, "box", OBJECT)
            state.create(None, "hand", OBJECT)
            state.external_events_enter_at(app)
        self.w.begin()
        self.do("/App", "wait", event=EXTERNAL_EVENT)

    def do(self, path, program, /, **arguments):
        return execute(self.w, self.w.resolve(path), program, arguments)

    def by_hand(self, path, program, **arguments):
        return self.do("/hand", "call", path=path, program=program, **{"with": arguments})

    def make(self, name="one", content=OBJECT, at=None):
        """An object of this kind, or in another container one that is no file."""
        content = dict(content)
        if at is None and self.kind == "a file":
            content = {"data": b"bytes"} | content
        self.do(at or self.container, "create", name=name, content=content)
        return f"{at or self.container}/{name}"

    def there(self, path):
        return self.w.content(self.w.resolve(path))

    def signals(self, location):
        return [self.w.path(obj) for obj, _ in self.w.signals(self.w.resolve(location))]


class SameRulesTests(SameRulesCase):
    @for_each_kind
    def test_permissions(self):
        hand = self.w.resolve("/hand").id
        only = self.make("only", OBJECT | {"permissions": {"own": {hand: True}}})
        self.assertEqual(self.by_hand(only, "own")["permissions"], {"own": {hand: True}})
        for by, program in (("/box", "own"), ("/hand", "put")):
            with self.assertRaisesRegex(WorldError, "does not let"):
                self.do(by, "call", path=only, program=program)
        any = self.make("any")
        self.assertEqual(self.there(any)["permissions"], {"*": {"*": True}})
        self.do("/box", "call", path=any, program="own")
        self.do(any, "put", field="permissions", value={"own": {hand: True}})
        self.by_hand(any, "own")
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.do("/box", "call", path=any, program="own")
        self.reopen()
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.do("/box", "call", path=any, program="own")

    @for_each_kind
    def test_programs(self):
        one = self.make(content=having(double=source("return a['n'] * 2"), broken="no") | {"parameters": {"double": {"n": {"required": True, "about": "a number"}}}})
        self.assertEqual(self.w.programs(self.w.resolve(one), parameters=True), {"double": {"n": {"required": True, "about": "a number"}}})
        self.assertEqual((self.do(one, "double", n=2), self.by_hand(one, "double", n=3)), (4, 6))
        with self.assertRaisesRegex(WorldError, "has no program"):
            self.do(one, "read")

    @for_each_kind
    def test_events(self):
        one = self.make()
        self.do(one, "wait", event=EXTERNAL_EVENT)
        self.do(one, "wait", event=CLOCK_EVENT, time=7)
        target = self.make("target", {}, at="/box")
        self.do(one, "wait", event=SIGNAL, object=target)
        waits = self.there(one)["waits"]
        self.assertEqual([wait["event"] for wait in waits], [EXTERNAL_EVENT, CLOCK_EVENT, SIGNAL])
        self.reopen()
        self.assertEqual((self.there(one)["waits"], self.w.earliest_awaited_time()), (waits, 7))
        self.w.event_occurred(EXTERNAL_EVENT, "e")
        self.w.event_occurred(CLOCK_EVENT, 8)
        self.w.event_occurred(CLOCK_EVENT, 9)
        self.assertEqual(self.there(one)["seen"], [EXTERNAL_EVENT, CLOCK_EVENT])
        self.do(one, "move", step="..")  # to the container of its container, or to the top level
        self.assertEqual(self.there(one)["seen"][2:], [SIGNAL])  # what is received at another location arrives there
        self.do(one, "wait", event=SIGNAL)
        self.make("more", {}, at="/box")
        self.assertEqual(self.there(one)["seen"][3:], [SIGNAL])

    @for_each_kind
    def test_a_move(self):
        one = self.make()
        self.make("in", {}, at="/hand")
        before, strength = self.w.container(self.w.resolve(one)), self.w.strength(self.w.resolve(one))
        self.assertEqual(self.do(one, "here"), [self.container, ["one"]])
        while self.do(one, "move", step="..") != "/":
            pass
        self.assertEqual(self.do(one, "move", step="hand"), "/hand")
        obj = self.w.resolve(one)
        self.assertEqual((self.do(one, "here"), self.w.container(obj)), (["/hand", ["in"]], before))
        self.assertEqual(self.w.received(obj, self.w.resolve("/hand")), strength)
        self.assertLess(self.w.received(obj, before), strength)
        for location in ("/hand", self.container):
            self.assertEqual(self.signals(location).count(one), 1)
            self.assertEqual({self.w.path(found): received for found, received in self.w.signals(self.w.resolve(location))}[one],
                             self.w.received(obj, self.w.resolve(location)))
        self.reopen()
        self.assertEqual(self.do(one, "here"), ["/hand", ["in"]])
        self.by_hand("/hand", "remove", name="in")
        self.assertEqual(self.do(one, "here"), ["/hand", []])

    @for_each_kind
    def test_a_link(self):
        self.make("goal", {}, at="/hand")
        goal = self.w.resolve("/hand/goal")
        one = self.make(content=OBJECT | {"link": goal.id})
        self.make("walker", OBJECT, at="/box")
        container = self.w.resolve(self.container)
        self.assertEqual(self.w.distance(container, goal), 1)
        self.assertEqual([(name, self.w.path(to)) for name, to in self.w.links(container) if name == "one"], [("one", "/hand/goal")])
        self.do("/box/walker", "move", step="..")
        for step in self.container.split("/")[1:]:
            self.do("/box/walker", "move", step=step)
        self.assertEqual(self.do("/box/walker", "move", step="one"), "/hand/goal")
        self.do(one, "put", field="link", value=None)
        self.assertGreater(self.w.distance(container, goal), 1)
        self.assertEqual(self.w.distance(container, self.w.resolve(one)), 1)

    @for_each_kind
    def test_what_it_contains(self):
        one = self.make()
        self.do(one, "create", name="in", content=OBJECT | {"text": "x", "permissions": {"own": {"*": True}}})
        inside = self.w.resolve(f"{one}/in")
        self.assertEqual((self.by_hand(f"{one}/in", "own")["text"], self.w.container(inside)), ("x", self.w.resolve(one)))
        self.do(f"{one}/in", "create", name="deep", content={"n": 1})
        self.assertEqual((self.there(f"{one}/in/deep")["n"], [name for name, _ in self.w.components(inside)]), (1, ["deep"]))
        self.assertEqual(self.w.distance(self.w.resolve(self.container), inside), 2)
        self.assertIn(f"{one}/in/deep", self.signals(one))
        with self.assertRaisesRegex(WorldError, "taken"):
            self.do(one, "create", name="in")
        self.reopen()
        there = {path: self.w.content(obj) for path, obj in self.check_tree(self.w).items()}
        self.assertIn(f"{one}/in/deep", there)
        with self.assertRaises(WorldError):
            self.do("/hand", "fail", path=one, program="remove")
        self.assertEqual({path: self.w.content(obj) for path, obj in self.check_tree(self.w).items()}, there)
        self.by_hand(one, "remove")
        self.assertEqual(set(everything(self.w)), {path for path in there if not path.startswith(one)})
        self.assertFalse(any(path.startswith(one) for path in self.signals("/")))
        with self.assertRaises(NoSuchObject):
            self.w.content(inside)

    @for_each_kind
    def test_bytes(self):
        one = self.make()
        for value in (b"\x00\xff", b"", bytes(range(256)) * 400):
            for field in ("data", "other"):
                self.do(one, "put", field=field, value=value)
                self.assertEqual(self.do(one, "own")[field], value)
        self.do(one, "put", field="other", value={"$apart": [b"x", {"$bytes": "y"}], "$$apart": {"$apart": b""}})
        kept = self.there(one)
        self.assertEqual(kept["other"], {"$apart": [b"x", {"$bytes": "y"}], "$$apart": {"$apart": b""}})
        self.reopen()
        self.assertEqual(self.there(one), kept)
        for data in ("text", None):
            self.do(one, "put", field="data", value=data)
            self.assertEqual(self.there(one), kept | {"data": data})

    @for_each_kind
    def test_a_new_object_is_not_the_one_that_was_there(self):
        one = self.make()
        old = self.w.resolve(one)
        self.make("link", {"link": old.id}, at="/box")
        self.make("guest", OBJECT, at="/box")
        self.make("shut", OBJECT | {"permissions": {"own": {old.id: True}}}, at="/box")
        for step in ("..", "..", *one.split("/")[1:]):
            self.do("/box/guest", "move", step=step)
        self.do(one, "create", name="in")
        inside = self.w.resolve(f"{one}/in")
        self.assertEqual((self.do("/box/guest", "here")[0], self.w.links(self.w.resolve("/box")).__next__()[0]), (one, "link"))
        for again in range(2):
            self.by_hand(one, "remove")
            self.assertEqual(self.do("/box/guest", "here")[0], "/box")
            self.make()
            new = self.w.resolve(one)
            self.assertNotEqual(new.id, old.id)
            self.assertEqual((self.do("/box/guest", "here")[0], list(self.w.links(self.w.resolve("/box")))), ("/box", []))
            self.assertEqual(list(self.w.components(new)), [])
            with self.assertRaisesRegex(WorldError, "does not let"):
                self.do(one, "call", path="/box/shut", program="own")
            for gone in (old, inside):
                with self.assertRaises(NoSuchObject):
                    self.w.content(gone)
            self.do(one, "create", name="in")
            self.assertNotEqual(self.w.resolve(f"{one}/in").id, inside.id)

    def test_one_whose_components_are_stored_elsewhere_is_removed_like_any(self):
        self.begin("in the App")
        self.make("in", {"n": 1}, at="/App/box")
        there = {path: self.w.content(obj) for path, obj in self.check_tree(self.w).items()}
        with self.assertRaises(WorldError):
            self.do("/hand", "fail", path="/App", program="remove")
        self.assertEqual({path: self.w.content(obj) for path, obj in self.check_tree(self.w).items()}, there)
        app, box = self.w.resolve("/App"), self.w.resolve("/App/box")
        self.by_hand("/App", "remove")
        self.assertEqual(set(self.check_tree(self.w)), {path for path in there if not path.startswith("/App")})
        for gone in (app, box):
            with self.assertRaises(NoSuchObject):
                self.w.content(gone)
        self.assertEqual(self.w.executions(object=app, latest_first=True).__next__().changed[0].how, "removed")
        self.reopen()
        self.assertEqual(set(self.check_tree(self.w)), {path for path in there if not path.startswith("/App")})
        self.do("/hand", "own")


class FileTests(SameRulesCase):
    """What only a file has: bytes that are on the disk, where commands read and write them."""

    def setUp(self):
        super().setUp()
        self.begin("a file")
        self.file = self.dir / "src" / "one"

    def test_its_own_programs_write_only_the_bytes(self):
        self.make(content=OBJECT | {"programs": DOES | {"write": {"native": "file.write"}, "read": {"native": "file.read"}}, "permissions": {"*": {"*": True}, "own": {}}})
        self.do("/src/one", "wait", event=EXTERNAL_EVENT)
        before = self.there("/src/one")
        self.by_hand("/src/one", "write", text="new")
        self.assertEqual((self.there("/src/one"), self.file.read_bytes()), (before | {"data": b"new"}, b"new"))
        self.file.write_bytes(b"by a command")
        self.assertEqual((self.there("/src/one"), self.by_hand("/src/one", "read")), (before | {"data": b"by a command"}, b"by a command"))

    def test_only_other_bytes_are_written(self):
        self.make()
        os.utime(self.file, ns=(10 ** 18, 10 ** 18))
        self.do("/src/one", "move", step="..")
        self.do("/src/one", "wait", event=EXTERNAL_EVENT)
        self.do("/src/one", "put", field="x", value=1)
        self.do("/src/one", "put", field="data", value=b"bytes")
        self.assertEqual(self.file.stat().st_mtime_ns, 10 ** 18)
        self.do("/src/one", "put", field="data", value=b"other")
        self.assertNotEqual(self.file.stat().st_mtime_ns, 10 ** 18)

    def test_a_file_of_a_command_is_like_any_and_needs_nothing_written(self):
        (self.dir / "made").write_bytes(b"x")
        self.do("/src", "create", name="same", data=b"x")
        self.assertEqual(self.there("/made"), self.there("/src/same"))
        self.assertEqual(self.w._backend("work")._kept.keys(), [])
        self.assertEqual(sorted(self.there("/made")["programs"]), ["read", "read_as_text", "remove", "write"])
        self.assertEqual(self.there("/made")["permissions"], {"*": {"*": True}})

    def test_what_a_command_removes_is_gone_with_all_that_is_kept_of_it(self):
        for awaited in (False, True):
            with self.subTest(awaited=awaited):
                (self.dir / "d").mkdir()
                (self.dir / "d" / "f").write_bytes(b"1")
                old = self.w.resolve("/d"), self.w.resolve("/d/f")
                self.do("/box", "create", name=f"link{awaited}", content={"link": old[1].id})
                self.do("/src", "create", name="one", data=b"x", content=OBJECT)
                self.do("/src/one", "create", name="in", content=OBJECT)
                self.do("/src/one", "wait", event=EXTERNAL_EVENT)
                if awaited:
                    self.do("/box", "wait", event=SIGNAL)
                self.w.event_occurred(CLOCK_EVENT)
                (self.dir / "d" / "f").unlink()
                (self.dir / "d").rmdir()
                self.file.unlink()
                self.w.event_occurred(CLOCK_EVENT)
                self.assertEqual(self.w._backend("work")._kept.keys(), [])
                changes = self.w._own.changes()
                self.w.event_occurred(CLOCK_EVENT)
                self.assertEqual(self.w._own.changes(), changes)  # it is noted once
                (self.dir / "d").mkdir()
                (self.dir / "d" / "f").write_bytes(b"2")
                self.file.write_bytes(b"new")
                self.w.event_occurred(CLOCK_EVENT)
                for obj in old:
                    with self.assertRaises(NoSuchObject):
                        self.w.content(obj)
                self.assertNotIn(f"link{awaited}", dict(self.w.links(self.w.resolve("/box"))))
                self.assertNotIn("waits", self.there("/src/one"))
                self.assertEqual((list(self.w.components(self.w.resolve("/src/one"))), self.w.programs(self.w.resolve("/src/one"))[0]), ([], "read"))
                self.check_tree(self.w)
                for path in ("/d", "/src/one"):
                    self.do("/hand", "call", path=path, program="remove")

    def test_a_world_of_the_version_before_is_opened_and_no_file_is_written(self):
        (self.dir / "made").write_bytes(b"x")
        self.do("/box", "wait", event=SIGNAL)
        self.w.event_occurred(CLOCK_EVENT)
        obj, there = self.w.resolve("/made"), self.w.strength(self.w.resolve("/made"))
        state = (self.dir / "made").stat()
        self.w.close()
        with contextlib.closing(sqlite3.connect(self.at / "world.db")) as db:
            for table in ("kept", "places", "noted_there", "numbered"):
                db.execute(f"DROP TABLE {table}")
            db.execute("PRAGMA user_version=11")
        self.reopen()
        self.assertEqual((self.w._own.format(), self.w.resolve("/made"), self.w.strength(obj), self.w._backend("work")._kept.keys()), (WorldStore.FORMAT, obj, there, []))
        after = (self.dir / "made").stat()
        self.assertEqual((after.st_mtime_ns, after.st_ino, after.st_size), (state.st_mtime_ns, state.st_ino, state.st_size))
        self.by_hand("/made", "write", text="y")
        self.assertEqual(self.there("/made")["data"], b"y")

    def test_what_an_undone_creation_was_given_is_given_to_no_other(self):
        given = []
        whole = WorkDirectory.create

        def create(storage, *arguments):
            given.append(whole(storage, *arguments))
            return given[-1]

        self.do("/hand", "put", field="programs", value=DOES | {"try": source("""
            try:
                me.call('/box', 'fail', {'path': '/src', 'program': 'create', 'with': {'name': 'x', 'text': 'a'}})
            except Exception:
                pass
        """)})
        with mock.patch.object(WorkDirectory, "create", create):
            self.do("/hand", "try")
            self.assertEqual(list((self.dir / "src").iterdir()), [])
            self.do("/src", "create", name="x", text="b")
        self.assertEqual(len(set(given)), 2)
        self.assertEqual(self.w.resolve("/src/x").key, given[1])

    def test_an_editor_that_puts_a_new_file_there_saves_the_same_object(self):
        self.make()
        obj, before = self.w.resolve("/src/one"), self.there("/src/one")
        (self.dir / "new").write_bytes(b"saved")
        (self.dir / "new").replace(self.file)
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual((self.w.resolve("/src/one"), self.there("/src/one")), (obj, before | {"data": b"saved"}))


if __name__ == "__main__":
    unittest.main()

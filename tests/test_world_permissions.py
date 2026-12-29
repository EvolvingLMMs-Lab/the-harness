"""Who may call the programs of an object in one agent's world (harness_agent.world): each object has permissions from its creation on, what they
do not allow is refused, and the objects from before that was so are as open as they were."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import ObjectStore, storage
from harness_agent.world import NoSuchProgram, Refused, WorkDirectory, WorldError, backends
from test_world_objects import everything, execute
from test_world_programs import CALL, PUT, ProgramCase, having, source
from test_world_signals import as_format_9

OPEN = {"*": {"*": True}}
MAKE = source("return me.create(a['name'], a.get('content'))")
ONE, TWO = source("return 1"), source("return 2")


class PermissionCase(ProgramCase):
    def call(self, by, path, program, **arguments):
        return execute(self.w, self.w.resolve(by), "call", {"path": path, "program": program, "with": arguments})

    def denied(self, by, path, program):
        """The call is refused, and nothing on the disk is another."""
        self.refused(Refused, self.w.resolve(by), "call", {"path": path, "program": program}, f"does not let '{by}' call '{program}'")


class NewObjectTests(PermissionCase):
    def setUp(self):
        super().setUp()
        with self.w.initial_state() as state:
            self.a = state.create(None, "a", having(call=CALL, make=MAKE))
            self.b = state.create(None, "b", having(call=CALL))

    def made(self, name, content=None):
        execute(self.w, self.a, "make", {"name": name} | ({} if content is None else {"content": content}))
        return self.w.content(self.w.resolve(f"/a/{name}"))

    def test_an_object_is_created_with_permissions_in_its_content(self):
        for number, content in enumerate((None, {}, {"text": "hi"}, {"link": self.b.id}, having(one=ONE), {"permissions": None})):
            with self.subTest(content):
                self.assertEqual(self.made(str(number), content), (content or {}) | {"permissions": OPEN})
        self.assertEqual(self.w.content(self.a)["permissions"], OPEN)  # so has one of the initial state

    def test_every_object_may_call_every_program_of_one_that_was_given_none(self):
        self.made("n", having(one=ONE, put=PUT))
        for by in ("/a", "/b"):
            self.assertEqual(self.call(by, "/a/n", "one"), 1)
        self.call("/b", "/a/n", "put", field="programs", value={"two": TWO})
        self.assertEqual(self.call("/b", "/a/n", "two"), 2)  # a program it has later is one of them
        self.refused(NoSuchProgram, self.b, "call", {"path": "/a/n", "program": "one"}, "has no program")

    def test_what_is_given_stays_as_it_is_and_what_it_does_not_say_is_refused(self):
        for number, permissions in enumerate(({}, {"one": {"*": True}}, {"one": {"*": True}, "two": {}}, {"one": {"*": True}, "two": {"*": False}},
                                              {"one": {"*": True}, "two": {self.b.id: False}})):
            with self.subTest(permissions):
                content = having(permissions, one=ONE, two=TWO)
                self.assertEqual(self.made(str(number), content), content)
                self.denied("/a", f"/a/{number}", "two")
                self.assertEqual(self.w.content(self.w.resolve(f"/a/{number}")), content)
                self.refused(NoSuchProgram, self.a, "call", {"path": f"/a/{number}", "program": "none"}, "has no program")
                if permissions:
                    self.assertEqual(self.call("/a", f"/a/{number}", "one"), 1)

    def test_nobody_but_those_that_are_named(self):
        for number, permissions in enumerate(({"one": {self.b.id: True}}, {"one": {"*": False, self.b.id: True}},
                                              OPEN | {"one": {self.b.id: True}}, {"*": {self.b.id: True}}, {"*": {"*": False, self.b.id: True}})):
            with self.subTest(permissions):
                self.made(str(number), having(permissions, one=ONE, two=TWO))
                self.assertEqual(self.call("/b", f"/a/{number}", "one"), 1)
                self.denied("/a", f"/a/{number}", "one")  # which created it

    def test_who_created_an_object_may_not_call_what_it_gave_as_not_allowed(self):
        self.made("n", having(OPEN | {"one": {"*": False}}, one=ONE, two=TWO))
        self.denied("/a", "/a/n", "one")
        self.assertEqual(self.call("/a", "/a/n", "two"), 2)

    def test_an_object_lets_itself_call_by_a_name_that_needs_no_id(self):
        again = source("return me.call(me.path(), 'one')")
        self.made("n", having({"one": {"*": False, ".": True}, "again": {"*": True}}, one=ONE, again=again))
        self.assertEqual(self.call("/a", "/a/n", "again"), 1)
        self.denied("/a", "/a/n", "one")
        self.made("m", having({"one": {"*": True, ".": False}, "again": {"*": True}}, one=ONE, again=again))
        self.refused(Refused, self.a, "call", {"path": "/a/m", "program": "again"}, "does not let '/a/m' call 'one'")
        self.assertEqual(self.call("/a", "/a/m", "one"), 1)

    def test_an_object_that_writes_away_its_permissions_allows_nothing(self):
        self.made("n", having(one=ONE, forget=source("me.change({'programs': me.content()['programs']})")))
        self.call("/a", "/a/n", "forget")
        self.denied("/a", "/a/n", "one")

    def test_files_and_directories_have_the_default_of_a_file_system(self):
        for path in ("/notes.txt", "/src"):
            self.assertEqual(self.w._permissions(self.w.resolve(path)), OPEN)
        self.assertEqual(self.call("/b", "/notes.txt", "read"), b"hello")
        self.call("/b", "/notes.txt", "write", text="new")
        self.call("/b", "/src", "create", name="f", text="x")
        self.assertEqual((self.dir / "src" / "f").read_bytes() + (self.dir / "notes.txt").read_bytes(), b"xnew")
        self.call("/b", "/src/f", "remove")
        self.call("/b", "/notes.txt", "remove")
        self.assertEqual(sorted(p.name for p in self.dir.rglob("*") if p.is_file()), ["empty", "main.py"])


class EarlierObjectTests(PermissionCase):
    """A world of the version before, with objects in its own storage and in one that is attached."""

    WRITTEN = {"none": None, "empty": {}, "some": {"one": {"*": False}}, "junk": "junk", "all": "ALL"}
    ALLOWED = {"none": (True, True), "empty": (True, True), "some": (False, True), "junk": (False, False), "all": (True, False), "but": (False, True)}

    def setUp(self):
        super().setUp()
        self.w.close()
        self.open()
        with mock.patch.object(backends, "with_permissions", dict), mock.patch.object(storage, "with_permissions", dict):
            with self.w.initial_state() as state:
                app = state.create(None, "app", having(make=MAKE, call=CALL))
                state.attach(app, "store")
                self.a = state.create(None, "a", having(make=MAKE, call=CALL))
                state.create(app, "chat", having(make=MAKE, call=CALL))
            self.w.begin()
            for place in ("/a", "/app/chat"):
                for name, written in (self.WRITTEN | {"but": {"one": {self.a.id: False}}}).items():
                    written = {"one": {"*": False, self.a.id: True}, "two": {"*": 1}} if written == "ALL" else written
                    execute(self.w, self.w.resolve(place), "make", {"name": name, "content": having(written, one=ONE, two=TWO, put=PUT)})
                execute(self.w, self.w.resolve(place), "make", {"name": "bare", "content": {"text": "hi"}})
        self.closed()
        as_format_9(self.base / "world")
        self.before = self.rows()

    def open(self):
        self.store = ObjectStore(self.base / "world" / "app.db")
        self.addCleanup(self.store.close)
        self.w = self.world(top_level={"work": WorkDirectory(self.dir)}, attached={"store": self.store})

    def closed(self):
        self.w.close()
        self.store.close()

    def rows(self):
        found = {}
        for file in ("world.db", "app.db"):
            with contextlib.closing(sqlite3.connect(self.base / "world" / file)) as db:
                found |= {(file, id): json.loads(content) for id, content in db.execute("SELECT id, content FROM objects WHERE id > 0")}
        return found

    def check(self):
        for place in ("/a", "/app/chat"):
            for name, allowed in self.ALLOWED.items():
                for program, (gives, may) in zip(("one", "two"), zip((1, 2), allowed)):
                    with self.subTest(place, name=name, program=program):
                        if may:
                            self.assertEqual(self.call("/a", f"{place}/{name}", program), gives)
                        else:
                            with self.assertRaisesRegex(Refused, "does not let"):
                                self.call("/a", f"{place}/{name}", program)

    def test_what_was_allowed_stays_so_and_each_says_it_itself(self):
        for _ in range(2):
            self.open()
            self.check()
            self.assertEqual({path for path in everything(self.w) if path.endswith("bare")}, {"/a/bare", "/app/chat/bare"})
            self.closed()
            for at, content in self.rows().items():
                written, permissions = self.before[at].get("permissions"), content["permissions"]
                self.assertEqual(content, self.before[at] | {"permissions": permissions})
                self.assertEqual(permissions, written if isinstance(written, str) else
                                 OPEN | {program: who if who == {"*": 1} else {"*": True} | who for program, who in (written or {}).items()})

    def test_an_object_that_is_created_there_now_is_as_any_new_one(self):
        self.open()
        for place in ("/a", "/app/chat"):
            for name, content in (("open", having(one=ONE)), ("shut", having({}, one=ONE))):
                execute(self.w, self.w.resolve(place), "make", {"name": name, "content": content})
        for _ in range(2):
            for place in ("/a", "/app/chat"):
                self.assertEqual(self.w.content(self.w.resolve(f"{place}/open"))["permissions"], OPEN)
                self.assertEqual(self.call("/a", f"{place}/open", "one"), 1)
                self.denied("/a", f"{place}/shut", "one")
            self.check()
            self.closed()
            self.open()

    def test_one_that_changes_its_content_stays_as_open_as_it_was(self):
        self.open()
        for place in ("/a", "/app/chat"):
            self.call("/a", f"{place}/none", "put", field="x", value=1)
        self.check()

    def test_a_creation_that_is_undone_is_no_earlier_one(self):
        self.open()
        with self.assertRaises(WorldError):
            execute(self.w, self.w.resolve("/app/chat"), "make", {"name": "none"})
        execute(self.w, self.w.resolve("/app/chat"), "make", {"name": "shut", "content": having({}, one=ONE)})
        self.denied("/a", "/app/chat/shut", "one")
        self.check()


if __name__ == "__main__":
    unittest.main()

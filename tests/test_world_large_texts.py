"""Long texts in the content of an object (harness_agent.world): how they are stored is no difference to whoever reads or writes the content. And a call
whose execution goes on, waited for until it has ended."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import ObjectStore
from harness_agent.world import Refused, WorldStore
from test_world_objects import WorldCase, execute
from test_world_unfinished import UnfinishedCase

LARGE = 'a"\n\ud800é' * 600_000  # with what JSON writes otherwise, and what is no text of a file
PUT = "def run(me, a):\n    me.change(me.content() | a)"
KIT = {"programs": {"put": PUT, "make": "def run(me, a):\n    me.create(a['name'], a['content'])", "drop": "def run(me, a):\n    me.remove(a['name'])",
                    "fail": "def run(me, a):\n    me.change(me.content() | a)\n    1 / 0"}}


class LargeTextCase(WorldCase):
    def setUp(self):
        super().setUp()
        self.store, self.w = None, None
        self.open()
        with self.w.initial_state() as state:
            box = state.create(None, "box", KIT)
            state.attach(box, "store")
            state.create(box, "own", KIT)
            state.create(None, "other", KIT)

    def open(self):
        if self.w is not None:
            self.w.close()
            self.store.close()
        self.store = ObjectStore(self.base / "world" / "app.db")
        self.addCleanup(self.store.close)
        self.w = self.world(attached={"store": self.store})

    def do(self, path, program, **given):
        return execute(self.w, self.w.resolve(path), program, given)

    def content(self, path):
        return {name: value for name, value in self.w.content(self.w.resolve(path)).items() if name not in ("programs", "permissions")}

    def rows(self, file):
        with contextlib.closing(sqlite3.connect(self.base / "world" / file)) as db:
            return [json.loads(value) for value, in db.execute("SELECT value FROM apart ORDER BY rowid")]


class StoredTests(LargeTextCase):
    def test_it_reads_as_it_was_written_in_every_storage(self):
        for path, file in (("/box/own", "app.db"), ("/other", "world.db")):
            with self.subTest(path):
                given = {"one": [LARGE, {"deep": LARGE}], "two": "short", "$apart": "a name", "three": {"$apart": "no digest"}, "$$apart": 1, "$other": 2}
                self.do(path, "put", **given)
                self.assertEqual(self.content(path), given)
                self.assertEqual(self.rows(file), [LARGE])  # once, though it is there twice
                self.open()
                self.assertEqual(self.content(path), given)
                self.do(path, "put", one=1)
                self.assertEqual((self.content(path), self.rows(file)), (given | {"one": 1}, []))

    def test_it_goes_with_the_object(self):
        self.do("/box/own", "make", name="in", content={"text": LARGE})
        self.do("/box/own", "make", name="too", content={"text": LARGE + "."})
        self.do("/box/own", "drop", name="in")
        self.assertEqual(self.rows("app.db"), [LARGE + "."])

    def test_a_change_beside_it_does_not_write_it_again(self):
        self.do("/box/own", "put", text=LARGE)
        written = []

        class Noting:
            """The connection, with how much is written by it."""

            def __init__(self, db):
                self.db = db

            def __getattr__(self, name):
                def called(query, *values):
                    if not query.startswith("SELECT"):
                        written.append(sum(len(str(value)) for value in values))
                    return getattr(self.db, name)(query, *values)

                return called if name in ("execute", "executemany") else getattr(self.db, name)

        notes, keep = [], ObjectStore._note
        db = self.store._db
        with mock.patch.object(ObjectStore, "_note", lambda store, *step: (notes.append(len(json.dumps(step))), keep(store, *step))):
            self.store._db = Noting(db)
            self.do("/box/own", "put", other="a word")
            self.store._db = db
        self.assertEqual(self.content("/box/own"), {"text": LARGE, "other": "a word"})
        self.assertGreater(len(written), 0)
        self.assertLess(sum(written) + sum(notes), 10_000)

    def test_what_fails_leaves_nothing_of_it(self):
        with self.assertRaises(ValueError):
            self.do("/box/own", "fail", text=LARGE)
        self.assertEqual((self.content("/box/own"), self.rows("app.db")), ({}, []))
        self.do("/box/own", "put", text=LARGE)
        with self.assertRaises(ValueError):
            self.do("/box/own", "fail", text="gone")
        self.assertEqual((self.content("/box/own"), self.rows("app.db")), ({"text": LARGE}, [LARGE]))

    def test_what_was_committed_and_not_written_is_carried_out_again(self):
        self.do("/box/own", "put", text=LARGE)
        with mock.patch.object(ObjectStore, "_committed", side_effect=sqlite3.OperationalError("the disk is full")), self.assertLogs("harness_agent.app.storage"):
            self.do("/box/own", "put", text=LARGE + ".")
        self.do("/other", "put", n=1)  # the next change begins with it
        self.assertEqual((self.content("/box/own"), self.rows("app.db")), ({"text": LARGE + "."}, [LARGE + "."]))

    def test_a_world_of_the_format_before(self):
        self.do("/other", "put", text="a word")
        self.w.close()
        with contextlib.closing(sqlite3.connect(self.base / "world" / "world.db", isolation_level=None)) as db:
            db.execute("DROP TABLE apart")
            db.execute("CREATE TABLE earlier AS SELECT 0 AS last")
            db.execute("PRAGMA user_version=10")
        self.w = self.world(attached={"store": self.store})
        self.assertEqual(self.w._own.format(), WorldStore.FORMAT)
        self.do("/other", "put", text=LARGE)
        self.assertEqual(self.content("/other"), {"text": LARGE})


class ToItsEndTests(UnfinishedCase):
    def test_a_call_that_goes_on_is_waited_for_and_gives_all_it_ended_with(self):
        caller = self.ring("go")
        self.taken.clear()
        whole = ["x" * 5000, {"more": "y" * 5000}]

        def ends():
            while not self.taken:
                pass
            self.taken[0].end(whole)

        thread = threading.Thread(target=ends)
        thread.start()
        found = caller.call_to_its_end("/worker", "go_on")
        thread.join()
        self.assertEqual(found, whole)
        self.assertEqual(caller.call_to_its_end("/log", "add"), 1)  # one that does not go on gives what it returns
        self.assertEqual(self.w._awaited, {})

    def test_it_ends_before_anybody_looks(self):
        caller = self.ring("go")
        given = self.w._go_on
        self.w._go_on = lambda execution: execution.end("over")
        self.assertEqual(caller.call_to_its_end("/worker", "go_on"), "over")
        self.w._go_on = given

    def test_it_is_not_waited_for_once_that_is_said(self):
        caller = self.ring("go")
        with self.assertRaisesRegex(Refused, "waited"):
            caller.call_to_its_end("/worker", "go_on", stopped=lambda: True)


if __name__ == "__main__":
    unittest.main()

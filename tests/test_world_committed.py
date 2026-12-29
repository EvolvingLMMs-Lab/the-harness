"""`World.committed`: who only reads has the world as it was between two changes, in all its storages, and neither waits for a change nor keeps one waiting."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)

from harness_agent.app import ObjectStore
from harness_agent.world import NoSuchObject, WorkDirectory, World


class CommittedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder, self.files = Path(folder.name).resolve() / "world", Path(folder.name).resolve() / "files"
        self.files.mkdir()
        self.stores = [ObjectStore(self.folder / f"{name}.db") for name in ("inside", "beside")]
        self.world = World(self.folder, clock=lambda: 1.0, attached={"inside": self.stores[0]},
                           top_level={"beside": self.stores[1], "files": WorkDirectory(self.files)})
        self.addCleanup(self.close)
        with self.world.initial_state() as state:
            holder = state.create(None, "holder", {"n": 0})
            state.attach(holder, "inside")
            state.create(holder, "part", {"n": 0})
            state.create(None, "other", {"n": 0}, stored_in="beside")
        self.paths = ("/holder", "/holder/part", "/other")
        self.world.begin()

    def close(self):
        self.world.close()
        for store in self.stores:
            store.close()

    def change(self, number, before_it_takes_effect=lambda: None):
        with self.world._changing():
            for path in self.paths:
                self.world._change(self.world.resolve(path), {"n": number})
            before_it_takes_effect()

    @staticmethod
    def numbers(world, paths):
        return [world.content(world.resolve(path))["n"] for path in paths]

    def seen(self):
        with self.world.committed() as world:
            return self.numbers(world, self.paths)

    def test_the_same_is_asked_of_a_storage_once_until_there_is_a_change(self):
        asked = []
        with self.world.committed() as world:
            for name in ("inside", "beside"):
                world._outside[name]._db.set_trace_callback(lambda query, name=name: asked.append((name, query)))
            for _ in range(3):
                self.assertEqual(self.numbers(world, self.paths), [0, 0, 0])
        there = [one for one in asked if "FROM objects" in one[1]]
        self.assertEqual((bool(there), sorted(there)), (True, sorted(set(there))))
        self.change(1)
        self.assertEqual(self.seen(), [1, 1, 1])

    def test_a_change_under_way_is_neither_seen_nor_waited_for(self):
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        changing = threading.Thread(target=self.change, args=(1, lambda: (reached.set(), go.wait(30))), daemon=True)
        changing.start()
        self.assertTrue(reached.wait(20))
        began = time.perf_counter()
        self.assertEqual(self.seen(), [0, 0, 0])
        self.assertLess(time.perf_counter() - began, 1)
        go.set()
        changing.join(20)
        self.assertEqual(self.seen(), [1, 1, 1])

    def test_a_change_takes_effect_while_somebody_reads_and_is_seen_by_the_next(self):
        with self.world.committed() as world:
            self.assertEqual(world.content(world.resolve("/holder"))["n"], 0)
            began = time.perf_counter()
            self.change(1)
            self.assertLess(time.perf_counter() - began, 5)
            self.assertEqual(self.numbers(world, self.paths), [0, 0, 0])
            self.assertEqual(self.seen(), [1, 1, 1])
        self.assertEqual(self.seen(), [1, 1, 1])

    def test_it_is_of_one_moment_in_all_storages(self):
        over, found = threading.Event(), []

        def read():
            while not over.is_set():
                found.append(self.seen())

        readers = [threading.Thread(target=read, daemon=True) for _ in range(3)]
        for reader in readers:
            reader.start()
        for number in range(1, 61):
            self.change(number)
        over.set()
        for reader in readers:
            reader.join(20)
        self.assertGreater(len({tuple(one) for one in found}), 1)
        self.assertEqual([one for one in found if len(set(one)) != 1], [])

    def test_it_is_only_read(self):
        with self.world.committed() as world:
            obj = self.world.resolve("/other")
            self.assertEqual((world.resolve("/other"), world.path(obj)), (obj, "/other"))
            with self.assertRaises(Exception), world._changing():
                world._change(obj, {"n": 5})
        self.assertEqual(self.seen(), [0, 0, 0])

    def test_an_object_that_was_removed_is_gone_for_the_next(self):
        self.seen()
        with self.world._changing():
            self.world._remove(self.world.resolve("/other"))
        with self.world.committed() as world, self.assertRaises(NoSuchObject):
            world.resolve("/other")

    def test_what_is_read_once_is_read_again_after_a_change(self):
        def kept():
            with self.world.committed() as world:
                return world.read_once("n", lambda: self.numbers(world, self.paths))

        self.assertIs(kept(), kept())
        self.change(1)
        self.assertEqual(kept(), [1, 1, 1])

    def test_closing_waits_for_who_reads_and_leaves_one_file_for_each_storage(self):
        with self.world.committed() as world:
            closing = threading.Thread(target=self.close, daemon=True)
            closing.start()
            time.sleep(0.2)
            self.assertEqual(self.numbers(world, self.paths), [0, 0, 0])
        closing.join(20)
        with self.world.committed() as world:
            self.assertIsNone(world)
        self.assertEqual(sorted(file.name for file in self.folder.iterdir()), ["beside.db", "inside.db", "world.db"])


if __name__ == "__main__":
    unittest.main()

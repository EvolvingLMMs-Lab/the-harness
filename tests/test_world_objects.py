"""One agent's world (harness_agent.world): every object has one container and one path, worlds share nothing,
and the files of the agent's work directory are objects that never lead out of it."""

from __future__ import annotations

import inspect
import itertools
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.memory.state import Identity
from harness_agent.world import (NoSuchObject, Refused, WorkDirectory, World, WorldError, WorldObject, WorldStore,
                                 open_world)

MESSAGES = 5000


def everything(world, container=None):
    """Every object of the world as {path: object}, reached by containment alone."""
    found = {}
    for name, obj in world.parts(container):
        path = ("" if container is None else world.path(container)) + "/" + name
        assert path not in found, path
        found[path] = obj
        found |= everything(world, obj)
    return found


def link(at: Path, target: Path) -> None:
    try:
        os.symlink(target, at, target_is_directory=target.is_dir())
    except OSError:
        if os.name != "nt" or not target.is_dir():
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(at))  # needs no privilege, and leads out just the same


class Records:
    """A backend over storage that already exists: `counts` maps a container's name to its number of records."""

    top = "all"

    def __init__(self, counts, *, listable=True):
        self.counts, self.listable, self.read = counts, listable, 0

    def entry(self, key):
        group, _, number = key.partition("#")
        return (group, number) if number else ("all", group)

    def part(self, key, name):
        if key == "all":
            return name if name in self.counts else None
        return f"{key}#{name}" if name.isdigit() and 0 < int(name) <= self.counts.get(key, 0) else None

    def parts(self, key):
        if not self.listable:
            raise AssertionError("read every object of a container")
        names = self.counts if key == "all" else map(str, range(1, self.counts.get(key, 0) + 1))
        for name in names:
            self.read += 1
            yield name, self.part(key, name)

    def content(self, key):
        return {"text": key}

    def create(self, key, name, content):
        raise Refused("read only")

    def remove(self, key):
        raise Refused("read only")


class WorldCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()

    def world(self, name="world", **options):
        world = World(self.base / name, **options)
        self.addCleanup(world.close)
        return world

    def work(self):
        work = self.base / "work"
        (work / "src" / "deep").mkdir(parents=True)
        (work / "notes.txt").write_bytes(b"hello")
        (work / "src" / "main.py").write_bytes(b"print(1)\r\n")
        (work / "src" / "deep" / "empty").write_bytes(b"")
        return work

    def check_tree(self, world):
        """Rule E and F on every object: one container, a path that leads back, nothing left dangling."""
        found = everything(world)
        self.assertEqual(len(set(found.values())), len(found))
        for path, obj in found.items():
            self.assertEqual(world.path(obj), path)
            self.assertEqual(world.resolve(path), obj)
            above = path.rpartition("/")[0]
            self.assertEqual(world.container(obj), found[above] if above else None)
        return found


class ContainmentTests(WorldCase):
    def test_a_path_names_the_same_object_from_the_top_level_and_from_any_object(self):
        world = self.world(attached={"work": WorkDirectory(self.work())})
        a = world.create(None, "a")
        b = world.create(a, "b")
        world.create(b, "c d.é中")
        world.create(None, "x")
        found = self.check_tree(world)
        self.assertGreater(len(found), 8)
        for start, target in itertools.product([None, *found.values()], [None, *found.values()]):
            self.assertEqual(world.resolve(world.path(target, start), start), target)
        self.assertEqual(world.resolve("../x", a), world.resolve("/x"))
        self.assertEqual(world.resolve("./b//../b/", a), b)
        self.assertEqual(world.path(world.resolve("/x"), b), "../../x")
        self.assertEqual(world.path(b, b), ".")

    def test_the_top_level_is_its_own_parent_directory(self):
        world = self.world()
        a = world.create(None, "a")
        for path in ("/", "/..", "/../..", "/a/..", "/a/../../.."):
            self.assertIsNone(world.resolve(path), path)
        self.assertIsNone(world.resolve("../..", a))
        self.assertIsNone(world.resolve(".."))
        self.assertEqual(world.resolve("/../../a"), a)
        self.assertEqual(world.path(None), "/")

    def test_refused_changes_leave_the_world_as_it_was(self):
        world = self.world(attached={"work": WorkDirectory(self.work())})
        a = world.create(None, "a", {"text": "1"})
        gone = world.create(a, "gone")
        world.remove(gone)
        work = world.resolve("/work")
        before = {path: (obj, world.content(obj)) for path, obj in self.check_tree(world).items()}
        attempts = [
            lambda: world.create(None, "a"),  # a taken name
            lambda: world.create(None, "work"),
            lambda: world.create(work, "notes.txt", {"data": b"other"}),
            lambda: world.create(gone, "child"),  # a container that is gone, or never was
            lambda: world.create(WorldObject(a.world, "", "999"), "child"),
            lambda: world.create(WorldObject(a.world, "", "0"), "child"),
            lambda: world.create(WorldObject(a.world, "nowhere", "1"), "child"),
            lambda: world.create(world.resolve("/work/notes.txt"), "child"),  # a file contains nothing
            lambda: world.remove(gone),
            lambda: world.remove(work),
            lambda: world.create(a, "n", {"number": float("nan")}),
            lambda: world.create(a, "n", {1: "x"}),
            lambda: world.create(a, "n", {"data": b"x"}),
            lambda: world.create(work, "n", {"text": "x"}),
            lambda: world.create(a, "\ud800"),
            lambda: world.create(work, "a\0b"),
            *(lambda name=name, at=at: world.create(at, name)
              for name in ("", ".", "..", "a/b", "/", None, 7) for at in (None, a, work)),
        ]
        for number, attempt in enumerate(attempts):
            with self.subTest(number), self.assertRaises(WorldError):
                attempt()
        after = {path: (obj, world.content(obj)) for path, obj in self.check_tree(world).items()}
        self.assertEqual(after, before)

    def test_no_sequence_of_changes_breaks_the_tree(self):
        world, dice = self.world(attached={"work": WorkDirectory(self.work())}), random.Random(7)
        known = [None]
        for step in range(300):
            at = dice.choice(known)
            try:
                if dice.random() < 0.7:
                    known.append(world.create(at, dice.choice("abcdef")))
                elif at is not None:
                    world.remove(at)
            except WorldError:
                pass
            if step % 50 == 49:
                self.check_tree(world)
        alive = set(self.check_tree(world).values())
        for obj in known[1:]:
            if obj not in alive:
                with self.assertRaises(NoSuchObject):
                    world.path(obj)

    def test_removing_the_middle_of_three_levels_removes_what_it_contains(self):
        world = self.world()
        chats = world.create(None, "chats")
        ada, bob = world.create(chats, "ada"), world.create(chats, "bob")
        messages = [world.create(ada, str(n), {"text": f"message {n}"}) for n in range(20)]
        kept = world.create(bob, "0")
        self.assertEqual([name for name, _ in world.parts(chats)], ["ada", "bob"])
        self.assertEqual([obj for _, obj in world.parts(ada)], messages)
        self.assertEqual(world.content(world.resolve("/chats/ada/7")), {"text": "message 7"})
        self.assertEqual(world.path(messages[3]), "/chats/ada/3")
        world.remove(ada)
        self.assertEqual(self.check_tree(world), {"/chats": chats, "/chats/bob": bob, "/chats/bob/0": kept})
        for obj in (ada, *messages):
            with self.assertRaises(NoSuchObject):
                world.content(obj)
        self.assertNotIn(world.create(chats, "ada"), (ada, *messages))  # a new object, not the old one again

    def test_a_very_deep_object_is_reached_and_removed(self):
        world = self.world()
        first = here = world.create(None, "d")
        for _ in range(1500):
            here = world.create(here, "d")
        self.assertEqual(world.path(here), "/d" * 1501)
        self.assertEqual(world.resolve("/d" * 1501), here)
        world.remove(first)
        self.assertEqual(list(world.parts()), [])


class SeparateWorldsTests(WorldCase):
    def test_no_path_and_no_object_reaches_another_world(self):
        one, two = self.world("one"), self.world("two")
        hidden = two.create(two.create(None, "secret"), "inner", {"text": "two"})
        mine = one.create(one.create(None, "mine"), "inner", {"text": "one"})
        for path in ("/secret", "/../secret", "/../two/secret/inner", "../../two/secret", "secret",
                     str(self.base / "two"), (self.base / "two").as_posix(), "/../../two/world.db", "/world.db"):
            for start in (None, mine):
                with self.subTest(path=path), self.assertRaises(NoSuchObject):
                    one.resolve(path, start)
        for use in (one.path, one.content, one.container, one.remove, lambda obj: list(one.parts(obj)),
                    lambda obj: one.create(obj, "x"), lambda obj: one.resolve(".", obj)):
            with self.assertRaises(Refused):
                use(hidden)
        self.assertEqual(set(everything(one)), {"/mine", "/mine/inner"})
        self.assertEqual(two.content(hidden), {"text": "two"})

    def test_a_world_reads_back_the_same_after_it_is_opened_again(self):
        work = self.work()
        with World(self.base / "w", attached={"work": WorkDirectory(work)}) as world:
            a = world.create(None, "a", {"text": "line\n\ud800", "later": {"program": ["x", 1, None, True]}})
            world.create(world.create(a, "b"), "c")
            world.create(world.resolve("/work/src"), "new", {"data": b"\x00\xff"})
            before = {path: (obj, world.content(obj)) for path, obj in self.check_tree(world).items()}
        again = self.world("w", attached={"work": WorkDirectory(work)})
        self.assertEqual({path: (obj, again.content(obj)) for path, obj in self.check_tree(again).items()}, before)

    def test_two_openings_of_one_world_see_the_same_objects(self):
        one, two = self.world(), self.world()
        a = one.create(None, "a")
        self.assertEqual(two.resolve("/a"), a)
        with self.assertRaises(Refused):
            two.create(None, "a")
        two.remove(a)
        with self.assertRaises(NoSuchObject):
            one.create(a, "b")

    def test_an_attached_name_never_hides_an_object(self):
        with World(self.base / "w") as world:
            world.create(None, "work")
        with self.assertRaises(Refused):
            World(self.base / "w", attached={"work": WorkDirectory(self.work())})


class WorkDirectoryTests(WorldCase):
    def setUp(self):
        super().setUp()
        self.dir = self.work()
        (self.base / "outside").mkdir()
        (self.base / "outside" / "secret.txt").write_bytes(b"secret")
        self.w = self.world(attached={"work": WorkDirectory(self.dir)})

    def test_files_and_directories_are_objects(self):
        self.assertEqual(set(self.check_tree(self.w)), {
            "/work", "/work/notes.txt", "/work/src", "/work/src/main.py", "/work/src/deep", "/work/src/deep/empty"})
        read = lambda path: self.w.content(self.w.resolve(path))
        self.assertEqual(read("/work/src/main.py"), {"data": b"print(1)\r\n"})
        self.assertEqual(read("/work/src/deep/empty"), {"data": b""})
        self.assertEqual(read("/work/src"), {})
        (self.dir / "later").mkdir()  # made by the agent's own programs, not through the world
        self.assertEqual(self.w.path(self.w.resolve("/work/later")), "/work/later")

    def test_changes_reach_the_disk(self):
        made = self.w.create(self.w.create(self.w.resolve("/work"), "out"), "a b.bin", {"data": b"\r\n\x00"})
        self.assertEqual((self.dir / "out" / "a b.bin").read_bytes(), b"\r\n\x00")
        os.chmod(self.dir / "out" / "a b.bin", 0o444)
        self.w.remove(made)
        self.assertEqual(list((self.dir / "out").iterdir()), [])
        self.w.remove(self.w.resolve("/work/src"))
        self.assertEqual({p.name for p in self.dir.iterdir()}, {"notes.txt", "out"})
        self.check_tree(self.w)

    def test_no_path_leads_out_of_the_directory(self):
        secret = self.base / "outside" / "secret.txt"
        for path in ("/work/../outside/secret.txt", "/work/src/../../../outside/secret.txt", "/work/" + str(secret),
                     "/work/..\\outside\\secret.txt", "/work/src\\main.py", "/work/notes.txt:stream", "/work/\0",
                     "/work/" + "n" * 400, "/work/notes.txt/.x", "/work/C:", "/work/*"):
            with self.subTest(path=path), self.assertRaises(NoSuchObject):
                self.w.resolve(path)
        self.assertIsNone(self.w.resolve("/work/.."))  # above the directory is the world, not the disk

    def test_links_are_refused_wherever_they_point(self):
        inside = self.w.resolve("/work/src/deep/empty")
        link(self.dir / "escape", self.base / "outside")
        link(self.dir / "again", self.dir / "src")
        link(self.dir / "src" / "loop", self.dir)
        for path in ("/work/escape", "/work/escape/secret.txt", "/work/again", "/work/again/main.py",
                     "/work/src/loop", "/work/src/loop/notes.txt"):
            with self.subTest(path=path), self.assertRaises(Refused):
                self.w.resolve(path)
        with self.assertRaises(Refused):
            self.w.create(self.w.resolve("/work"), "escape")
        self.assertEqual(len(self.check_tree(self.w)), 6)  # and none of them is listed, so listing ends
        # A directory replaced by a link after an object in it was named.
        os.rename(self.dir / "src", self.base / "moved")
        link(self.dir / "src", self.base / "moved")
        for use in (self.w.content, self.w.path, self.w.remove):
            with self.assertRaises(Refused):
                use(inside)
        self.assertTrue((self.base / "moved" / "deep" / "empty").is_file())

    def test_removing_a_directory_leaves_what_its_links_point_to(self):
        link(self.dir / "src" / "out", self.base / "outside")
        self.w.remove(self.w.resolve("/work/src"))
        self.assertEqual((self.base / "outside" / "secret.txt").read_bytes(), b"secret")

    def test_one_file_has_one_name(self):
        # On a file system that ignores case, another spelling would be a second path to the same object.
        for name in ("NOTES.TXT", "Src", "notes.txt.", "notes.txt "):
            with self.subTest(name=name), self.assertRaises(NoSuchObject):
                self.w.resolve(f"/work/{name}")

    @unittest.skipUnless(os.name == "nt", "names that only Windows treats specially")
    def test_windows_names_that_other_programs_cannot_open_are_refused(self):
        work = self.w.resolve("/work")
        for name in ("NUL", "end.", "end ", "a:b", "a\\b", "a<b", "NOTES.txt"):
            with self.subTest(name=name), self.assertRaises(Refused):
                self.w.create(work, name, {"data": b"x"})
        self.check_tree(self.w)

    @unittest.skipUnless(os.name == "nt", "only Windows keeps an open file from being moved")
    def test_a_file_in_use_refuses_the_whole_removal(self):
        before = self.check_tree(self.w)
        with open(self.dir / "src" / "main.py", "rb"), self.assertRaises(Refused):
            self.w.remove(self.w.resolve("/work/src"))
        self.assertEqual(self.check_tree(self.w), before)


class OutsideThingsTests(WorldCase):
    def test_an_open_world_has_no_operation_that_brings_in_what_others_change(self):
        operations = {name for name, _ in inspect.getmembers(World, callable) if not name.startswith("_")}
        self.assertEqual(operations, {"apply", "close", "create", "remove",
                                      "container", "content", "parts", "path", "resolve"})
        outside = self.work()
        world = self.world()
        for reference in (str(outside), outside.as_uri(), "https://example.org"):
            made = world.create(None, f"n{len(everything(world))}", {"text": reference})
            self.assertEqual(list(world.parts(made)), [])  # text that names a folder does not contain its files
        for wrong in (WorkDirectory(outside), outside, str(outside)):
            with self.assertRaises((TypeError, WorldError)):
                world.create(None, "folder", wrong)
            with self.assertRaises(TypeError):
                world.create(wrong, "folder")
            with self.assertRaises(TypeError):
                world.apply(wrong)

    def test_the_world_of_an_identity_holds_its_own_work_directory(self):
        ada, bob = (Identity(name, root=self.base / "agents") for name in ("ada", "bob"))
        (ada.workspace_dir() / "plan.md").write_bytes(b"# plan")
        with open_world(ada) as one, open_world(bob) as two:
            self.assertEqual(one.content(one.resolve("/workspace/plan.md")), {"data": b"# plan"})
            self.assertEqual(list(everything(two)), ["/workspace"])
            one.create(None, "note")
            self.assertEqual(list(everything(two)), ["/workspace"])
        self.assertTrue((ada.directory / "world" / "world.db").is_file())


class ManyPartsTests(WorldCase):
    def test_one_object_of_thousands_is_found_without_listing_them(self):
        world = self.world(attached={"chats": Records({"ada": MESSAGES}, listable=False)})
        found = world.resolve("/chats/ada/4321")
        self.assertEqual(world.content(found), {"text": "ada#4321"})
        self.assertEqual(world.path(found), "/chats/ada/4321")
        self.assertEqual(world.path(found, world.resolve("/chats/ada/1")), "../4321")

    def test_listing_reads_only_as_far_as_asked(self):
        records = Records({"ada": MESSAGES, "bob": 2})
        world = self.world(attached={"chats": records})
        first = list(itertools.islice(world.parts(world.resolve("/chats/ada")), 10))
        self.assertEqual([name for name, _ in first], [str(n) for n in range(1, 11)])
        self.assertEqual(records.read, 10)

    def test_the_worlds_own_storage_finds_and_lists_thousands_on_demand(self):
        world = self.world()
        box = world.create(None, "box")
        made = [world.create(box, f"m{n}") for n in range(MESSAGES)]
        with mock.patch.object(WorldStore, "parts", side_effect=AssertionError("read every object of a container")):
            self.assertEqual(world.resolve("/box/m4321"), made[4321])
            self.assertEqual(world.path(made[4321]), "/box/m4321")
        store = world._own
        plan = store._db.execute("EXPLAIN QUERY PLAN SELECT id FROM objects WHERE container = 1 AND name = 'x'")
        self.assertIn("SEARCH", str(plan.fetchall()))
        asked = []
        store._db.set_trace_callback(asked.append)
        list(itertools.islice(world.parts(box), 10))
        store._db.set_trace_callback(None)
        self.assertEqual(len([query for query in asked if "LIMIT" in query]), 1)  # one page, not all of them
        self.assertEqual([obj for _, obj in world.parts(box)], made)


if __name__ == "__main__":
    unittest.main()

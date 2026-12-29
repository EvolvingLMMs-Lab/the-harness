"""One agent's world (harness_agent.world): every object has one container and one path, worlds share nothing,
and the files of the agent's work directory are objects that never lead out of it."""

from __future__ import annotations

import contextlib
import inspect
import itertools
import os
import stat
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
from harness_agent.world import (CLOCK_EVENT, EXTERNAL_EVENT, Event, NoSuchObject, Refused, WorkDirectory, World, WorldError, WorldObject, WorldStore,
                                 open_world)
from harness_agent.world.backends import default_permissions

MESSAGES = 5000

# Programs that let whoever calls them do to an object what its own programs can do.
KIT = {"programs": {
    "create": "def run(me, a):\n    me.create(a['name'], a.get('content'))",
    "create_at_top_level": "def run(me, a):\n    me.create_at_top_level(a['name'], a.get('content'))",
    "remove": "def run(me, a):\n    me.remove(a.get('name'))",
}}


def execute(world, obj, program, arguments=None):
    """The step inside the rules of the world that executes a program, as for an external event. It gives the
    result and raises what went wrong; `World.event_occurred` does neither. What arrives by it has its programs executed."""
    world.begin()
    awaited = [(obj, program, lambda: None)]
    result = world._execute_programs(Event(EXTERNAL_EVENT), awaited, {} if arguments is None else arguments)[0].result
    world._arrive()
    return result


class Clock:
    """The clock of a test's worlds. It shows what the test sets."""

    now = 0

    def __call__(self):
        return self.now


def nothing_there_at_first():
    """A world begins as if there was nothing yet when an object began to wait by its startup, so nothing arrives for it because of that. For tests about what comes later."""
    return mock.patch.object(World, "_starting", property(lambda _world: None, lambda _world, _obj: None), create=True)


class SetWorld(World):
    """A world whose clock a test sets with the clock event itself: `event_occurred(CLOCK_EVENT, 10)` sets it to 10 and
    has the world look at it.

    Most tests are about what arrives after the beginning. So nothing arrives for an object because it begins to wait by its startup, but with `arrives_at_first`."""

    arrives_at_first = False

    def begin(self):
        with contextlib.nullcontext() if self.arrives_at_first else nothing_there_at_first():
            super().begin()

    def event_occurred(self, event, value=None):
        if event == CLOCK_EVENT and value is not None:
            self._clock.now, value = value, None
        return super().event_occurred(event, value)


def everything(world, container=None):
    """Every object of the world as {path: object}, reached by containment alone."""
    found = {}
    for name, obj in world.components(container):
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


def of_every(kind, *names):
    """The fields of a file or directory that were not given any."""
    return {"permissions": default_permissions(), "programs": {name: {"native": f"{kind}.{name}"} for name in names}}


A_DIRECTORY = of_every("directory", "create", "remove", "change_permissions")


def a_file(data):
    return {"data": data} | of_every("file", "read", "write", "remove", "read_as_text", "change_permissions")


class Records:
    """A backend over storage that already exists: `counts` maps a container's name to its number of records."""

    top = "all"
    shared = True

    def __init__(self, counts, *, listable=True):
        self.counts, self.listable, self.read = counts, listable, 0

    def entry(self, key):
        group, _, number = key.partition("#")
        return (group, number) if number else ("all", group)

    def component(self, key, name):
        if key == "all":
            return name if name in self.counts else None
        return f"{key}#{name}" if name.isdigit() and 0 < int(name) <= self.counts.get(key, 0) else None

    def components(self, key):
        if not self.listable:
            raise AssertionError("read every object of a container")
        names = self.counts if key == "all" else map(str, range(1, self.counts.get(key, 0) + 1))
        for name in names:
            self.read += 1
            yield name, self.component(key, name)

    def containers(self, key):
        return iter(self.counts if key == "all" else ())

    def appeared(self, key):
        inside = ((name, name) for name in self.counts) if key == "all" else self.components(key)
        return ((name, found, None) for name, found in inside)

    def keep_in(self, kept):
        pass

    def moved(self):
        return iter(())

    def note(self, key):
        pass

    def lost(self, keys):
        return set()

    def forget(self, keys):
        pass

    def file_size(self, key):
        return None

    def content(self, key, *, data=True):
        return {"text": key}

    def programs(self, key):
        return {}

    def permissions(self, key):
        return default_permissions()

    def location(self, key):
        return None

    link = location

    def links(self):
        return iter(())

    def create(self, key, name, content, creator=None):
        raise Refused("read only")

    def change(self, key, content):
        raise Refused("read only")

    def remove(self, key):
        raise Refused("read only")

    def begin(self, folder, number):
        pass

    waits = location
    waiting = startups = links

    prepare = commit = rollback = savepoint = lambda self: None
    rollback_to = release = lambda self, savepoint: None
    reading = contextlib.nullcontext


class WorldCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.world_clock = Clock()

    def world(self, name="world", **options):
        world = SetWorld(self.base / name, clock=self.world_clock, **options)
        self.addCleanup(world.close)
        return world

    def made(self, world, container, name, content=None):
        """Has a container create an object in itself; `None` as the container: an object `hand` does it on top."""
        by, program = (world.resolve("/hand"), "create_at_top_level") if container is None else (container, "create")
        execute(world, by, program, {"name": name} | ({} if content is None else {"content": content}))
        return world.resolve(name, container)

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
        world = self.world(top_level={"work": WorkDirectory(self.work())})
        with world.initial_state() as state:
            a = state.create(None, "a")
            b = state.create(a, "b")
            state.create(b, "c d.é中")
            state.create(None, "x")
        found = self.check_tree(world)
        self.assertGreater(len(found), 7)
        for start, target in itertools.product([None, *found.values()], [None, *found.values()]):
            self.assertEqual(world.resolve(world.path(target, start), start), target)
        self.assertEqual(world.resolve("../x", a), world.resolve("/x"))
        self.assertEqual(world.resolve("./b//../b/", a), b)
        self.assertEqual(world.path(world.resolve("/x"), b), "../../x")
        self.assertEqual(world.path(b, b), ".")

    def test_the_top_level_is_its_own_parent_directory(self):
        world = self.world()
        with world.initial_state() as state:
            a = state.create(None, "a")
        for path in ("/", "/..", "/../..", "/a/..", "/a/../../.."):
            self.assertIsNone(world.resolve(path), path)
        self.assertIsNone(world.resolve("../..", a))
        self.assertIsNone(world.resolve(".."))
        self.assertEqual(world.resolve("/../../a"), a)
        self.assertEqual(world.path(None), "/")

    def test_refused_changes_leave_the_world_as_it_was(self):
        world = self.world(top_level={"work": WorkDirectory(self.work())})
        with world.initial_state() as state:
            state.create(None, "hand", KIT)
            a = state.create(None, "a", KIT)
            gone = state.create(a, "gone", KIT)
        execute(world, gone, "remove")
        src = world.resolve("/src")
        before = {path: (obj, world.content(obj)) for path, obj in self.check_tree(world).items()}
        attempts = [
            lambda: self.made(world, None, "a"),  # a taken name
            lambda: self.made(world, None, "src"),
            lambda: self.made(world, None, "notes.txt", {"text": "other"}),
            lambda: execute(world, src, "create", {"name": "main.py", "data": b"other"}),
            lambda: self.made(world, gone, "child"),  # a container that is gone, or never was
            lambda: self.made(world, WorldObject(a.world, "", "999"), "child"),
            lambda: self.made(world, WorldObject(a.world, "", "0"), "child"),
            lambda: self.made(world, WorldObject(a.world, "nowhere", "1"), "child"),
            lambda: self.made(world, world.resolve("/notes.txt"), "child"),  # no program of a file creates something
            lambda: execute(world, gone, "remove"),
            lambda: self.made(world, a, "n", {"number": float("nan")}),
            lambda: self.made(world, a, "n", {1: "x"}),
            lambda: self.made(world, a, "n", {"data": {1: b"x"}}),
            lambda: execute(world, src, "create", {"name": "n", "data": "x"}),
            lambda: execute(world, src, "create", {"name": "n", "text": "x", "content": {"data": b"x"}}),
            lambda: execute(world, src, "create", {"name": "n", "text": "x", "content": {"number": float("nan")}}),
            lambda: execute(world, src, "create", {"name": "n", "text": "x", "content": {"strength": 1}}),
            lambda: self.made(world, a, "\ud800"),
            lambda: self.made(world, src, "a\0b"),
            *(lambda name=name, at=at: self.made(world, at, name)
              for name in ("", ".", "..", "a/b", "/", None, 7) for at in (None, a, src)),
        ]
        for number, attempt in enumerate(attempts):
            with self.subTest(number), self.assertRaises(WorldError):
                attempt()
        after = {path: (obj, world.content(obj)) for path, obj in self.check_tree(world).items()}
        self.assertEqual(after, before)

    def test_what_the_initial_state_refuses_is_not_in_it(self):
        world = self.world(top_level={"work": WorkDirectory(self.work())})
        src = world.resolve("/src")
        before = self.check_tree(world)
        with world.initial_state() as state:
            for wrong in (lambda: state.create(None, "src"),
                          lambda: state.create(src, "main.py", {"data": b"x"}), lambda: state.create(src, "n", {"text": {"x"}}),
                          lambda: state.create(None, "n", {"data": b"x", "text": {"x"}}),
                          lambda: state.create(None, WorkDirectory.HELD, {"data": b"x"}),
                          lambda: state.create(None, "n", {1: "x"}), lambda: state.create(None, "n", ["x"]),
                          lambda: state.create(WorldObject(src.world, "", "999"), "n")):
                with self.assertRaises(WorldError):
                    wrong()
        self.assertEqual(self.check_tree(world), before)

    def test_no_sequence_of_changes_breaks_the_tree(self):
        world, dice = self.world(top_level={"work": WorkDirectory(self.work())}), random.Random(7)
        with world.initial_state() as state:
            state.create(None, "hand", KIT)
        known = [None, world.resolve("/src")]
        for step in range(300):
            at = dice.choice(known)
            try:
                if dice.random() < 0.7:
                    known.append(self.made(world, at, dice.choice("abcdef"), None if at and at.backend else KIT))
                elif at is not None:
                    above, name = world.container(at), world.path(at).rpartition("/")[2]
                    execute(world, above or at, "remove", {"name": name} if above else {})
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
        with world.initial_state() as state:
            chats = state.create(None, "chats", KIT)
            ada, bob = state.create(chats, "ada"), state.create(chats, "bob")
            messages = [state.create(ada, str(n), {"text": f"message {n}"}) for n in range(20)]
            kept = state.create(bob, "0")
        self.assertEqual([name for name, _ in world.components(chats)], ["ada", "bob"])
        self.assertEqual([obj for _, obj in world.components(ada)], messages)
        self.assertEqual(world.content(world.resolve("/chats/ada/7"))["text"], "message 7")
        self.assertEqual(world.path(messages[3]), "/chats/ada/3")
        execute(world, chats, "remove", {"name": "ada"})
        self.assertEqual(self.check_tree(world), {"/chats": chats, "/chats/bob": bob, "/chats/bob/0": kept})
        for obj in (ada, *messages):
            with self.assertRaises(NoSuchObject):
                world.content(obj)
        self.assertNotIn(self.made(world, chats, "ada"), (ada, *messages))  # a new object, not the old one again

    def test_a_very_deep_object_is_reached_and_removed(self):
        world = self.world()
        with world.initial_state() as state:
            first = here = state.create(None, "d", KIT)
            for _ in range(1500):
                here = state.create(here, "d")
        self.assertEqual(world.path(here), "/d" * 1501)
        self.assertEqual(world.resolve("/d" * 1501), here)
        execute(world, first, "remove")
        self.assertEqual(list(world.components()), [])


class SeparateWorldsTests(WorldCase):
    def test_no_path_and_no_object_reaches_another_world(self):
        one, two = self.world("one"), self.world("two")
        with two.initial_state() as state:
            hidden = state.create(state.create(None, "secret"), "inner", {"text": "two"} | KIT)
        with one.initial_state() as state:
            mine = state.create(state.create(None, "mine"), "inner", {"text": "one"})
            with self.assertRaises(Refused):
                state.create(hidden, "x")
        for path in ("/secret", "/../secret", "/../two/secret/inner", "../../two/secret", "secret",
                     str(self.base / "two"), (self.base / "two").as_posix(), "/../../two/world.db", "/world.db"):
            for start in (None, mine):
                with self.subTest(path=path), self.assertRaises(NoSuchObject):
                    one.resolve(path, start)
        for use in (one.path, one.content, one.container, one.programs, lambda obj: list(one.components(obj)),
                    lambda obj: execute(one, obj, "remove"), lambda obj: one.resolve(".", obj)):
            with self.assertRaises(Refused):
                use(hidden)
        self.assertEqual(set(everything(one)), {"/mine", "/mine/inner"})
        self.assertEqual(two.content(hidden), {"text": "two", "permissions": default_permissions()} | KIT)

    def test_a_world_reads_back_the_same_after_it_is_opened_again(self):
        work = self.work()
        with World(self.base / "w", clock=self.world_clock, top_level={"work": WorkDirectory(work)}) as world:
            with world.initial_state() as state:
                a = state.create(None, "a", {"text": "line\n\ud800", "later": {"program": ["x", 1, None, True]}})
                state.create(state.create(a, "b"), "c")
                state.create(world.resolve("/src"), "new", {"data": b"\x00\xff"})
            before = {path: (obj, world.content(obj)) for path, obj in self.check_tree(world).items()}
        again = self.world("w", top_level={"work": WorkDirectory(work)})
        self.assertEqual({path: (obj, again.content(obj)) for path, obj in self.check_tree(again).items()}, before)

    def test_two_openings_of_one_world_see_the_same_objects(self):
        one, two = self.world(), self.world()
        with one.initial_state() as state:
            state.create(None, "hand", KIT)
            a = state.create(None, "a", KIT)
        self.assertEqual(two.resolve("/a"), a)
        with self.assertRaises(Refused):
            self.made(two, None, "a")
        execute(two, a, "remove")
        with self.assertRaises(NoSuchObject):
            self.made(one, a, "b")

    def test_of_two_objects_with_one_name_at_the_top_level_the_worlds_own_counts(self):
        world = self.world(top_level={"work": WorkDirectory(self.work())})
        with world.initial_state() as state:
            box = state.create(None, "box", KIT)
        main = world.resolve("/src/main.py")
        (self.base / "work" / "box").mkdir()  # by another program: the world itself refuses a taken name
        (self.base / "work" / "box" / "in").write_bytes(b"x")
        self.assertEqual(world.resolve("/box"), box)
        self.assertEqual(set(self.check_tree(world)), {"/box", "/notes.txt", "/src", "/src/main.py", "/src/deep", "/src/deep/empty"})
        for key in ("box", "box/in"):
            with self.assertRaises(NoSuchObject):
                world.path(WorldObject(box.world, "work", key))
        execute(world, box, "remove")
        self.assertEqual(world.path(WorldObject(box.world, "work", "box/in")), "/box/in")
        self.assertEqual(world.path(main), "/src/main.py")


class WorkDirectoryTests(WorldCase):
    def setUp(self):
        super().setUp()
        self.dir = self.work()
        (self.base / "outside").mkdir()
        (self.base / "outside" / "secret.txt").write_bytes(b"secret")
        self.w = self.world(top_level={"work": WorkDirectory(self.dir)})

    def test_files_and_directories_are_objects(self):
        self.assertEqual(set(self.check_tree(self.w)), {
            "/notes.txt", "/src", "/src/main.py", "/src/deep", "/src/deep/empty"})
        read = lambda path: self.w.content(self.w.resolve(path))
        self.assertEqual(read("/src/main.py"), a_file(b"print(1)\r\n"))
        self.assertEqual(read("/src/deep/empty"), a_file(b""))
        self.assertEqual(read("/src"), A_DIRECTORY)
        (self.dir / "later").mkdir()  # made by the agent's own programs, not through the world
        self.assertEqual(self.w.path(self.w.resolve("/later")), "/later")

    def test_a_removal_takes_only_the_name_of_a_component(self):
        with self.w.initial_state() as state:
            box = state.create(None, "box", KIT)
            state.create(state.create(box, "in"), "deep")
        before = self.check_tree(self.w)
        for path, names in {"/src": ("deep/empty", "deep/", "/deep", "./deep", "deep/../main.py", "../notes.txt"), "/box": ("in/deep", "in/")}.items():
            for name in (*names, "", ".", "..", "/"):
                with self.subTest(path=path, name=name), self.assertRaisesRegex(WorldError, "cannot name an object"):
                    execute(self.w, self.w.resolve(path), "remove", {"name": name})
        self.assertEqual(self.check_tree(self.w), before)

    def test_changes_reach_the_disk(self):
        out = self.made(self.w, self.w.resolve("/src"), "out")
        execute(self.w, out, "create", {"name": "a b.bin", "data": b"\r\n\x00"})
        self.assertEqual((self.dir / "src" / "out" / "a b.bin").read_bytes(), b"\r\n\x00")
        os.chmod(self.dir / "src" / "out" / "a b.bin", stat.S_IREAD)
        execute(self.w, out, "remove", {"name": "a b.bin"})
        self.assertEqual(list((self.dir / "src" / "out").iterdir()), [])
        execute(self.w, self.w.resolve("/src"), "remove", {"name": "deep"})
        self.assertEqual({p.name for p in (self.dir / "src").iterdir()}, {"main.py", "out"})
        execute(self.w, self.w.resolve("/notes.txt"), "remove")
        execute(self.w, self.w.resolve("/src"), "remove")
        self.assertEqual(list(self.dir.iterdir()), [])
        self.check_tree(self.w)

    def test_no_path_leads_out_of_the_directory(self):
        secret = self.base / "outside" / "secret.txt"
        for path in ("/../outside/secret.txt", "/src/../../outside/secret.txt", "/" + str(secret),
                     "/..\\outside\\secret.txt", "/src\\main.py", "/notes.txt:stream", "/\0",
                     "/" + "n" * 400, "/notes.txt/.x", "/C:", "/*"):
            with self.subTest(path=path), self.assertRaises(NoSuchObject):
                self.w.resolve(path)
        self.assertIsNone(self.w.resolve("/src/../.."))  # above the directory is the world, not the disk

    def test_links_are_refused_wherever_they_point(self):
        inside, deep = self.w.resolve("/src/deep/empty"), self.w.resolve("/src/deep")
        link(self.dir / "escape", self.base / "outside")
        link(self.dir / "again", self.dir / "src")
        link(self.dir / "src" / "loop", self.dir)
        with self.w.initial_state() as state:
            state.create(None, "hand", KIT)
        for path in ("/escape", "/escape/secret.txt", "/again", "/again/main.py", "/src/loop", "/src/loop/notes.txt"):
            with self.subTest(path=path), self.assertRaises(Refused):
                self.w.resolve(path)
        with self.assertRaises(Refused):
            self.made(self.w, None, "escape")
        self.assertEqual(len(self.check_tree(self.w)), 6)  # and none of them is listed, so listing ends
        # A directory replaced by a link after an object in it was named.
        os.rename(self.dir / "src", self.base / "moved")
        link(self.dir / "src", self.base / "moved")
        for use in (self.w.content, self.w.path, lambda obj: execute(self.w, obj, "write", {"data": b""}),
                    lambda _: execute(self.w, deep, "remove", {"name": "empty"})):
            with self.assertRaises(Refused):
                use(inside)
        self.assertTrue((self.base / "moved" / "deep" / "empty").is_file())

    def test_removing_a_directory_leaves_what_its_links_point_to(self):
        link(self.dir / "src" / "out", self.base / "outside")
        execute(self.w, self.w.resolve("/src"), "remove")
        self.assertEqual((self.base / "outside" / "secret.txt").read_bytes(), b"secret")

    def test_one_file_has_one_name(self):
        # On a file system that ignores case, another spelling would be a second path to the same object.
        for name in ("NOTES.TXT", "Src", "notes.txt.", "notes.txt "):
            with self.subTest(name=name), self.assertRaises(NoSuchObject):
                self.w.resolve(f"/{name}")

    @unittest.skipUnless(os.name == "nt", "names that only Windows treats specially")
    def test_windows_names_that_other_programs_cannot_open_are_refused(self):
        with self.w.initial_state() as state:
            state.create(None, "hand", KIT)
        src = self.w.resolve("/src")
        for name in ("NUL", "end.", "end ", "a:b", "a\\b", "a<b", "MAIN.py", "NOTES.txt"):
            with self.subTest(name=name), self.assertRaises(Refused):
                execute(self.w, src, "create", {"name": name if name != "NOTES.txt" else "main.py", "data": b"x"})
            with self.subTest(name=name, at="/"), self.assertRaises(Refused):
                self.made(self.w, None, name if name != "MAIN.py" else "SRC", {"data": b"x"})
        self.check_tree(self.w)

    @unittest.skipUnless(os.name == "nt", "only Windows keeps an open file from being moved")
    def test_a_file_in_use_refuses_the_whole_removal(self):
        before = self.check_tree(self.w)
        with open(self.dir / "src" / "main.py", "rb"), self.assertRaises(Refused):
            execute(self.w, self.w.resolve("/src"), "remove")
        self.assertEqual(self.check_tree(self.w), before)


class OutsideThingsTests(WorldCase):
    def test_an_open_world_has_no_operation_that_brings_in_what_others_change(self):
        operations = {name for name, _ in inspect.getmembers(World, callable) if not name.startswith("_")}
        self.assertEqual(operations, {"adjacent_objects", "begin", "beside_file", "begun", "changed_files", "changes", "close", "committed", "components", "container", "content", "drawn",
                                      "distance", "earliest_awaited_time", "event_occurred", "executions", "file_changes", "given_by",
                                      "initial_state", "keep_strengths", "linked", "links", "location", "path", "programs", "read_once", "reading", "received", "resolve", "signals", "strength",
                                      "time", "times_executed", "unfinished", "upgrading"})
        outside = self.work()
        world = self.world()
        with world.initial_state() as state:
            state.create(None, "hand", KIT)
            for number, reference in enumerate((str(outside), outside.as_uri(), "https://example.org")):
                made = state.create(None, f"n{number}", {"text": reference})
                self.assertEqual(list(world.components(made)), [])  # text that names a folder does not contain its files
            for wrong in (WorkDirectory(outside), outside, str(outside)):
                with self.assertRaises((TypeError, WorldError)):
                    state.create(None, "folder", wrong)
                with self.assertRaises(TypeError):
                    state.create(wrong, "folder")
        for wrong in (WorkDirectory(outside), outside, str(outside)):
            with self.assertRaises((TypeError, WorldError)):
                self.made(world, None, "folder", wrong)
            with self.assertRaises(TypeError):
                execute(world, wrong, "create", {"name": "folder"})

    def test_the_world_of_an_identity_holds_its_own_work_directory(self):
        ada, bob = (Identity(name, root=self.base / "agents") for name in ("ada", "bob"))
        (ada.world_directory / "plan.md").write_bytes(b"# plan")
        with open_world(ada, clock=self.world_clock) as one, open_world(bob, clock=self.world_clock) as two:
            self.assertEqual(one.content(one.resolve("/plan.md")), a_file(b"# plan"))
            self.assertEqual(list(everything(two)), [])
            with one.initial_state() as state:
                state.create(None, "note")
            self.assertEqual(list(everything(two)), [])
        self.assertTrue((ada.world_storage / "world.db").is_file())


class ManyComponentsTests(WorldCase):
    def test_one_object_of_thousands_is_found_without_listing_them(self):
        world = self.world(top_level={"chats": Records({"ada": MESSAGES}, listable=False)})
        found = world.resolve("/ada/4321")
        self.assertEqual(world.content(found), {"text": "ada#4321"})
        self.assertEqual(world.path(found), "/ada/4321")
        self.assertEqual(world.path(found, world.resolve("/ada/1")), "../4321")

    def test_listing_reads_only_as_far_as_asked(self):
        records = Records({"ada": MESSAGES, "bob": 2})
        world = self.world(top_level={"chats": records})
        first = list(itertools.islice(world.components(world.resolve("/ada")), 10))
        self.assertEqual([name for name, _ in first], [str(n) for n in range(1, 11)])
        self.assertEqual(records.read, 10)

    def test_the_worlds_own_storage_finds_and_lists_thousands_on_demand(self):
        world = self.world()
        with world.initial_state() as state:
            box = state.create(None, "box")
            made = [state.create(box, f"m{n}") for n in range(MESSAGES)]
        with mock.patch.object(WorldStore, "components", side_effect=AssertionError("read every object of a container")):
            self.assertEqual(world.resolve("/box/m4321"), made[4321])
            self.assertEqual(world.path(made[4321]), "/box/m4321")
        store = world._own
        plan = store._db.execute("EXPLAIN QUERY PLAN SELECT id FROM objects WHERE container = 1 AND name = 'x'")
        self.assertIn("SEARCH", str(plan.fetchall()))
        asked = []
        store._db.set_trace_callback(asked.append)
        list(itertools.islice(world.components(box), 10))
        store._db.set_trace_callback(None)
        self.assertEqual(len([query for query in asked if "LIMIT" in query]), 1)  # one page, not all of them
        self.assertEqual([obj for _, obj in world.components(box)], made)


if __name__ == "__main__":
    unittest.main()

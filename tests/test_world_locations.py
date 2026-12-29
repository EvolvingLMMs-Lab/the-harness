"""Current locations, links and distances in one agent's world (harness_agent.world): every object has a current
location, only its own program moves it and only by one step, and distances follow from the steps."""

from __future__ import annotations

import contextlib
import itertools
import random
import sys
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.world import Refused, WorkDirectory, World, WorldError, WorldObject, WorldStore, objects
from harness_agent.world.distances import Distances
from test_world_objects import MESSAGES, Records, everything, execute
from test_world_programs import CALL, PUT, ProgramCase, having, source

MOVE = source("return me.move(a['step'])")
SEE = source("return [me.location(), me.adjacent_objects()]")
MOVING = having(move=MOVE, see=SEE, call=CALL, put=PUT, make=source("return me.create(a['name'], a.get('content'))"),
                top=source("return me.create_at_top_level(a['name'], a.get('content'))"),
                leave=source("me.remove(a.get('name'))"))


def distances_by_definition(world):
    """The distance between any two locations, from every step out of every location, reading everything."""
    objects = {obj.id: obj for obj in everything(world).values()}
    steps = {}
    for here in (None, *objects.values()):
        steps[here] = [] if here is None else [world.container(here)]
        for _, found in world.components(here):
            passed = set()
            while found is not None and "link" in world.content(found):
                following = None if found in passed else objects.get(world.content(found)["link"])
                passed.add(found)
                found = following
            if found is not None:
                steps[here].append(found)
    far = {}
    for start in steps:
        far[start, start], ahead = 0, deque([start])
        while ahead:
            here = ahead.popleft()
            for there in steps[here]:
                if (start, there) not in far:
                    far[start, there] = far[start, here] + 1
                    ahead.append(there)
    return far


class LocationCase(ProgramCase):
    def at(self, path, world=None):
        world = world or self.w
        location = world.location(world.resolve(path))
        return "/" if location is None else world.path(location)

    def near(self, path):
        return {name for name, _ in self.w.adjacent_objects(self.w.resolve(path))}

    def move(self, path, *steps):
        for step in steps:
            at = execute(self.w, self.w.resolve(path), "move", {"step": step})
            self.assertEqual(at, self.at(path))

    def far(self, start, goal):
        return self.w.distance(self.w.resolve(start), self.w.resolve(goal))


class LocationTests(LocationCase):
    def test_every_object_begins_at_its_container(self):
        a, _ = self.begin(a=MOVING, b=None)
        execute(self.w, a, "make", {"name": "n", "content": MOVING})
        execute(self.w, self.w.resolve("/a/n"), "make", {"name": "deep"})
        execute(self.w, a, "top", {"name": "t"})
        execute(self.w, self.w.resolve("/src"), "create", {"name": "f", "data": b"x"})
        found = everything(self.w)
        self.assertGreater(len(found), 10)
        for path, obj in found.items():
            self.assertEqual(self.w.location(obj), self.w.container(obj), path)
            self.assertEqual(list(self.w.adjacent_objects(obj)), list(self.w.components(self.w.container(obj))), path)
        self.assertEqual(self.at("/t"), "/")

    def test_a_new_object_cannot_begin_elsewhere(self):
        with self.w.initial_state() as state:
            a, b = state.create(None, "a", MOVING), state.create(None, "b")
            for wrong in (b.id, World.TOP_LEVEL, "junk", 3):
                with self.assertRaises(Refused):
                    state.create(a, "n", {"location": wrong})
        self.refused(WorldError, a, "make", {"name": "n", "content": {"location": b.id}}, "is its container")

    def test_a_moved_object_stays_contained_where_it_was_and_so_do_its_components(self):
        a, b = self.begin(a=MOVING, b=None)
        with self.w.initial_state() as state:
            state.create(a, "own")
            state.create(state.create(b, "in"), "deep")
        for step, at in (("b", "/b"), ("in", "/b/in"), ("deep", "/b/in/deep"), ("..", "/b/in"), ("..", "/b"),
                         ("..", "/"), ("a", "/a"), ("own", "/a/own")):  # its own component, too
            self.move("/a", step)
            self.assertEqual(self.at("/a"), at)
            self.assertIsNone(self.w.container(a))
            self.assertEqual([name for name, _ in self.w.components()], ["a", "b", "notes.txt", "src"])
            self.assertEqual([name for name, _ in self.w.components(self.w.location(a))],
                             {"/b": ["in"], "/b/in": ["deep"], "/": ["a", "b", "notes.txt", "src"], "/a": ["own"]}.get(at, []))
            self.assertEqual(self.at("/a/own"), "/a")

    def test_a_program_reads_its_location_and_adjacent_objects(self):
        a, b = self.begin(a=MOVING, b=None)
        self.assertEqual(execute(self.w, a, "see"), ["/", ["a", "b", "notes.txt", "src"]])
        self.move("/a", "src")
        self.assertEqual(execute(self.w, a, "see"), ["/src", ["deep", "main.py"]])

    def test_each_move_has_its_record(self):
        a, _ = self.begin(a=MOVING, b=None)
        for number, step in enumerate(("b", "..", "src", "deep"), 1):
            self.move("/a", step)
            record = self.records()[-1]
            self.assertEqual((record.number, record.object, record.program, record.arguments),
                             (number, a, "move", {"step": step}))
            self.assertEqual([(change.how, change.object) for change in record.changed], [("changed", a)])
        self.assertEqual(len(self.records()), 4)

    def test_locations_are_the_same_when_the_world_is_opened_again(self):
        a, *_ = self.begin(a=MOVING, b=MOVING, c=MOVING, d=None)
        execute(self.w, a, "make", {"name": "n", "content": MOVING})
        self.move("/a", "src", "deep")
        self.move("/b", "d")
        self.move("/a/n", "..")
        before = {path: self.at(path) for path in everything(self.w)}
        self.assertEqual([before[path] for path in ("/a", "/b", "/c", "/a/n")], ["/src/deep", "/d", "/", "/"])
        self.w.close()
        with World(self.base / "world", clock=self.world_clock, top_level={"work": WorkDirectory(self.dir)}) as again:
            self.assertEqual({path: self.at(path, again) for path in everything(again)}, before)

    def test_reading_writes_nothing(self):
        a, b = self.begin(a=MOVING, b={"link": "2"})
        still = self.disk()
        for obj in everything(self.w).values():
            self.w.location(obj), list(self.w.adjacent_objects(obj)), self.w.distance(a, obj)
        self.assertEqual(self.disk(), still)

    def test_a_location_that_is_gone_is_the_container_again(self):
        a, b = self.begin(a=MOVING, b=MOVING)
        execute(self.w, b, "make", {"name": "n"})
        self.move("/a", "b", "n")
        execute(self.w, b, "leave", {"name": "n"})
        self.assertEqual(self.at("/a"), "/")
        execute(self.w, a, "put", {"field": "x", "value": 1})
        self.move("/a", "b")


class OneStepTests(LocationCase):
    def test_only_a_program_of_the_object_itself_moves_it(self):
        attempts = [
            "me.move('/b', 'c')", "me.move('../b', 'c')", "me.location = 'c'", "me.location('/b')", "me.b.move('c')",
            "me.call('/b', 'location', {'step': 'c'})", "me.id('/b').move('c')", "me._world._move('b', 'c')",
            "me._execution.object = 1", "me.move.__self__", "me.create('../b', {'location': me.id('/c')})",
            "me.create_at_top_level('b', {'location': me.id('/c')})", "me.call('/b', 'change', {'location': me.id('/c')})",
            "me.call('/b', 'put', {'field': 'location', 'value': me.id('/c')})",
        ]
        a, b, _ = self.begin(a=having(call=CALL, **{f"p{n}": source(text) for n, text in enumerate(attempts)}),
                             b=MOVING, c=None)
        for number, text in enumerate(attempts):
            with self.subTest(text):
                self.refused(WorldError, a, f"p{number}")
                self.assertEqual(self.at("/b"), "/")
        execute(self.w, a, "call", {"path": "/b", "program": "move", "with": {"step": "c"}})
        self.assertEqual((self.at("/b"), self.at("/a")), ("/c", "/"))
        self.assertEqual(self.records()[-1].object, b)

    def test_anything_but_one_step_is_refused(self):
        a, b, _ = self.begin(a=MOVING, b=None, c=None)
        with self.w.initial_state() as state:
            deep = state.create(state.create(b, "in"), "deep")
        for at in ("/", "/b", "/src"):
            for step in ("b/in", "/b/in/deep", "../c", "src/main.py", "src\\main.py", "deep/empty", "/", "", ".", "../..", "none",
                         "in/deep", b.id if at == "/" else "b", deep.id, None, 3, ["b"]):
                with self.subTest(at=at, step=step):
                    self.refused(WorldError, a, "move", {"step": step})
                    self.assertEqual(self.at("/a"), at)
            for value in (deep.id, World.TOP_LEVEL if at != "/" else b.id, "junk", 3, ["x"]):
                with self.subTest(at=at, value=value):
                    self.refused(WorldError, a, "put", {"field": "location", "value": value}, "only by a move")
            self.move("/a", *{"/": ["b"], "/b": ["..", "src"], "/src": []}[at])
        self.move("/a", "..")

    def test_a_program_that_replaces_its_content_keeps_its_location(self):
        a, _ = self.begin(a=having(move=MOVE, forget=source("me.change({'x': 1})"),
                                   keep=source("me.change({'x': 1, 'location': me.content()['location']})")), b=None)
        self.move("/a", "b")
        self.refused(WorldError, a, "forget", None, "only by a move")
        execute(self.w, a, "keep")
        self.assertEqual((self.at("/a"), self.w.content(a)["x"]), ("/b", 1))

    def test_going_up_at_the_top_level_stays_there(self):
        a, *_ = self.begin(a=MOVING)
        before = self.w.content(a)
        self.assertEqual(execute(self.w, a, "move", {"step": ".."}), "/")
        self.assertEqual(self.w.content(a), before)
        self.assertEqual(self.records()[-1].changed, [])

    def test_a_link_leads_to_what_it_points_to_in_one_step(self):
        a, b = self.begin(a=MOVING, b=None)
        with self.w.initial_state() as state:
            goal = state.create(state.create(b, "in"), "goal")
            first = state.create(a, "first", {"link": goal.id, "text": "kept"})
            state.create(None, "second", {"link": first.id})
            state.create(None, "file", {"link": self.w.resolve("/src/main.py").id})
        self.move("/a", "second")
        self.assertEqual(self.at("/a"), "/b/in/goal")
        self.assertEqual(self.w.path(first), "/a/first")
        self.assertEqual(self.w.content(first)["text"], "kept")
        self.assertEqual(list(self.w.components(goal)), [])
        self.move("/a", "..", "..", "..", "file")
        self.assertEqual(self.at("/a"), "/src/main.py")
        self.assertEqual([self.far("/", "/b/in/goal"), self.far("/", "/src/main.py")], [1, 1])

    def test_a_link_that_leads_nowhere_is_not_followed(self):
        a, b = self.begin(a=MOVING, b=MOVING)
        with self.w.initial_state() as state:
            state.create(b, "gone")
            state.create(None, "dangling", {"link": self.w.resolve("/b/gone").id})
            one = state.create(None, "one")
            two = state.create(None, "two", {"link": one.id} | MOVING)
        execute(self.w, b, "leave", {"name": "gone"})
        self.refused(WorldError, a, "move", {"step": "dangling"}, "no object with the id")
        self.assertEqual((self.at("/a"), self.w.path(self.w.resolve("/dangling"))), ("/", "/dangling"))
        # A link turns into one to itself, then into anything that is not the id of an object.
        for value in (two.id, "0", "0" + a.id, " " + a.id, "/" + a.id, "", "/", "work", "nowhere/1", "work/none",
                      "work/src//main.py", "work/../world", "work/a\0b", "9" * 30, "9" * 5000, "\ud800", "work/\ud800",
                      "https://example.org", 7, True, [a.id]):
            with self.subTest(value=value):
                execute(self.w, two, "put", {"field": "link", "value": value})
                self.refused(WorldError, a, "move", {"step": "two"}, "" if value != two.id else "back to itself")
                self.assertEqual(self.at("/a"), "/")
                self.assertIsNone(self.far("/", "/two"))
                self.assertEqual(self.far("/", "/b"), 1)
        with World(self.base / "circle", clock=self.world_clock) as world:
            with world.initial_state() as state:
                c = state.create(None, "c", MOVING)
                state.create(None, "x", {"link": "3"}), state.create(None, "y", {"link": "2"})
            with self.assertRaisesRegex(WorldError, "back to itself"):
                execute(world, c, "move", {"step": "x"})
            self.assertIsNone(world.location(c))
            self.assertIsNone(world.distance(None, world.resolve("/x")))

    def test_an_object_becomes_and_stops_being_a_link_with_its_content(self):
        a, b, c = self.begin(a=MOVING, b=MOVING, c=None)
        self.assertEqual(self.far("/", "/b"), 1)
        execute(self.w, b, "put", {"field": "link", "value": c.id})
        self.assertIsNone(self.far("/", "/b"))
        self.move("/a", "b")
        self.assertEqual(self.at("/a"), "/c")
        execute(self.w, b, "put", {"field": "link", "value": None})
        self.move("/a", "..", "b")
        self.assertEqual((self.at("/a"), self.far("/", "/b")), ("/b", 1))


class WalkTests(LocationCase):
    """One object walks among those that another contains."""

    def setUp(self):
        super().setUp()
        self.components = ["chats", "notes", "tasks", "calendar", "photos", "music", "mail", "map"]
        with World(self.base / "walk", clock=self.world_clock) as world, world.initial_state() as state:
            a, b = state.create(None, "a"), state.create(None, "b", MOVING)
            inside = {name: state.create(a, name, MOVING) for name in self.components}
            for chat in ("one", "two"):
                made = state.create(inside["chats"], chat, MOVING)
                for number in range(4):
                    state.create(made, f"m{number}", MOVING)
            state.create(inside["tasks"], "task", MOVING)
        self.w = self.world("walk")  # the objects are the same after opening it again
        execute(self.w, b, "top", {"name": "file", "content": {"text": "x"}})
        execute(self.w, b, "top", {"name": "program", "content": having(go=source("return 1"))})
        execute(self.w, self.w.resolve("/a/chats/one/m1"), "make",
                       {"name": "attachment", "content": {"link": self.w.resolve("/file").id}})
        execute(self.w, self.w.resolve("/a/tasks/task"), "make",
                       {"name": "about", "content": {"link": self.w.resolve("/a/photos").id}})

    def disk(self):
        return {file: file.read_bytes() for file in sorted((self.base / "walk").rglob("*")) if not file.name.endswith("-shm")}  # where SQLite notes who reads

    def test_a_walk_down_and_across(self):
        still = {path: self.at(path) for path in everything(self.w) if path.startswith("/a/chats/")}
        self.assertEqual(self.near("/b"), {"a", "b", "file", "program"})
        self.move("/b", "a")
        self.assertEqual(self.near("/b"), set(self.components))
        self.move("/b", "chats")
        self.assertEqual(self.near("/b"), {"one", "two"})
        self.move("/b", "two")
        self.assertEqual(self.near("/b"), {"m0", "m1", "m2", "m3"})
        passed = []
        for step in ("..", "..", "notes"):
            self.move("/b", step)
            passed.append(self.at("/b"))
        self.assertEqual(passed, ["/a/chats", "/a", "/a/notes"])
        self.assertEqual(self.far("/a/chats/two", "/a/notes"), 3)
        self.assertIsNone(self.w.container(self.w.resolve("/b")))
        self.assertEqual(list(self.w.components(self.w.resolve("/a/notes"))), [])
        for path, at in still.items():
            self.assertEqual((self.at(path), at), (path.rpartition("/")[0],) * 2)

    def test_links_shorten_the_way(self):
        self.move("/b", "a", "chats", "one", "m1")
        self.assertEqual(self.near("/b"), {"attachment"})
        self.move("/b", "attachment")
        self.assertEqual(self.at("/b"), "/file")
        self.assertEqual((self.far("/a/chats/one/m1", "/file"), self.far("/file", "/a/chats/one/m1")), (1, 5))
        self.move("/b", "..", "a", "tasks", "task", "about")
        self.assertEqual(self.at("/b"), "/a/photos")
        self.assertEqual((self.far("/a/tasks/task", "/a/photos"), self.far("/a/photos", "/a/tasks/task")), (1, 3))
        self.assertEqual(self.far("/a/tasks", "/a/photos"), 2)


class DistanceTests(LocationCase):
    def test_without_links_it_is_the_way_along_the_tree(self):
        a, b = self.begin(a=None, b=None)
        with self.w.initial_state() as state:
            state.create(state.create(a, "c"), "d")
            state.create(b, "e")
        locations = [None, *everything(self.w).values()]
        for start, goal in itertools.product(locations, repeat=2):
            relative = self.w.path(goal, start) if start else self.w.path(goal)[1:] or "."
            self.assertEqual(self.w.distance(start, goal), 0 if relative == "." else relative.count("/") + 1)

    def test_a_link_itself_is_no_location_a_step_leads_to(self):
        a, link = self.begin(a=None, link={"link": "1"})
        with self.w.initial_state() as state:
            inside = state.create(link, "inside")
        for goal in (link, inside):
            self.assertIsNone(self.w.distance(None, goal))
            self.assertEqual(self.w.distance(goal, goal), 0)
        self.assertEqual((self.w.distance(inside, link), self.w.distance(inside, a)), (1, 3))
        for gone in (WorldObject(a.world, "", "99"), WorldObject("other", "", "1")):
            with self.assertRaises(WorldError):
                self.w.distance(None, gone)

    def test_it_is_what_trying_every_step_gives(self):
        for seed in range(6):
            dice = random.Random(seed)
            with self.subTest(seed), World(self.base / f"random{seed}", clock=self.world_clock) as world:
                with world.initial_state() as state:
                    made = [None]
                    for number in range(20):
                        content = {"link": str(dice.randint(1, 22))} if dice.random() < 0.35 else None
                        made.append(state.create(dice.choice(made), f"n{number}", content))
                far = distances_by_definition(world)
                for start, goal in itertools.product(made, repeat=2):
                    self.assertEqual(world.distance(start, goal), far.get((start, goal)), (start, goal))

    def test_what_a_new_link_adds_is_what_all_of_them_give(self):
        """The world keeps what the links add. In each change that creates some, how it is now and how it was before are compared with what is
        found from all links, and so is what is kept afterwards."""
        compared = [0, 0]

        def ways(world, pointed):
            distances = Distances(world, pointed)
            return {goal: distances.near(goal) for goal in [None, *everything(world).values()]}

        def judged(world, changes):
            for pointed in (None, {link: before for link, (_, before) in changes.linked.items()}):
                found = ways(world, pointed)
                with mock.patch.object(world, "_ways", None):
                    self.assertEqual(found, ways(world, pointed))
                compared[bool(pointed)] += world._ways is not None
            return judge(world, changes)

        judge = objects.arrivals
        make = having(call=CALL, leave=source("me.remove()"), put=PUT, make=source("""
            for name, content in a["made"]:
                me.create(name, content)
            if a.get("fails"):
                raise ValueError("as asked")
        """))
        for seed in range(2):
            dice = random.Random(seed)
            with self.subTest(seed), World(self.base / f"kept{seed}", clock=self.world_clock) as world, \
                    mock.patch.object(objects, "arrivals", judged):
                with world.initial_state() as state:
                    for number in range(3):
                        state.create(None, f"n{number}", make)
                world.begin()
                for number in range(30):
                    there = list(everything(world).values())
                    given = [[f"m{number}-{one}", make | ({"link": str(dice.randint(1, 60))} if dice.random() < 0.5 else {})] for one in range(2)]
                    who, what = dice.choice(there), dice.random()
                    with contextlib.suppress(WorldError):
                        if what < 0.05 and len(there) > 5:
                            execute(world, who, "leave")
                        elif what < 0.15:
                            execute(world, who, "put", {"field": "link", "value": str(dice.randint(1, 60))})
                        else:
                            execute(world, who, "make", {"made": given, "fails": what > 0.9})
                far, distances, places = distances_by_definition(world), Distances(world), [None, *everything(world).values()]
                for start, goal in itertools.product(places, repeat=2):
                    self.assertEqual(distances.distance(start, goal), far.get((start, goal)), (start, goal))
        self.assertGreater(min(compared), 20)


class ManyComponentsTests(LocationCase):
    def test_a_move_and_a_distance_do_not_read_what_a_location_contains(self):
        class Unlisted(Records):
            asked = 0

            def entry(self, key):
                self.asked += 1
                return super().entry(key)

        backend = Unlisted({"ada": MESSAGES, "bob": MESSAGES}, listable=False)
        world = self.world("many", top_level={"chats": backend})
        with world.initial_state() as state:
            a, box = state.create(None, "a", MOVING), state.create(None, "box")
            made = [state.create(box, f"m{number}") for number in range(MESSAGES)]
            state.create(made[7], "to", {"link": world.resolve("/bob/4321").id})
            state.create(box, "back", {"link": a.id})
        asked = []
        with mock.patch.object(WorldStore, "components", side_effect=AssertionError("read every object of a container")):
            backend.asked = 0
            world._own._db.set_trace_callback(asked.append)
            self.assertEqual(world.distance(made[7], made[4999]), 2)
            self.assertEqual(world.distance(made[7], world.resolve("/bob/4321")), 1)
            self.assertEqual(world.distance(made[8], world.resolve("/ada/17")), 4)
            self.assertEqual(world.distance(world.resolve("/ada/17"), made[8]), 4)
            for step in ("box", "m7", "to", "..", "..", "ada", "4999", "..", "..", "box", "back"):
                execute(world, a, "move", {"step": step})
            world._own._db.set_trace_callback(None)
        self.assertEqual(world.location(a), a)
        self.assertLess(len(asked), 600)
        self.assertLess(backend.asked, 200)
        for query in ("SELECT id FROM objects WHERE link = 1 AND id > 0 ORDER BY id LIMIT 256",):
            self.assertIn("links", str(world._own._db.execute("EXPLAIN QUERY PLAN " + query).fetchall()))


if __name__ == "__main__":
    unittest.main()

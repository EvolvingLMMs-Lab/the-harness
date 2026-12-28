"""What an app needs of the world it is in (harness_agent.world): components stored elsewhere, who called, the time of
the world, the records of executions, external events that enter at one object, and sending out of the world."""

from __future__ import annotations

import contextlib
import copy
import itertools
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.memory.state import Identity
from harness_agent.world import (CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Event, Failed, Model, NoSuchObject, Occurred, Refused, Startup, World,
                                 WorldError, WorldObject, open_world, programs)
from harness_agent.world.backends import with_permissions
from test_world_events import NOTE, WAITING, EventCase, noting, starting
from test_world_objects import MESSAGES, Records, everything, execute
from test_world_programs import CALL, having, source

WHO = source("return me.caller()")
PASS = source("return [me.caller(), me.call(a['to'][0], a['program'], {'to': a['to'][1:], 'program': a['program']})"
              " if a['to'] else None]")


class Shelf:
    """A backend that keeps its objects in memory and outlives the worlds opened with it. `natives` gives programs that
    come with this storage, to the object with a name."""

    top = "0"
    shared = False

    def __init__(self, objects, natives=None):
        self.rows, self.natives, self.last, self.before = {}, natives or {}, 0, None
        for name, content in objects.items():
            self.create(self.top, name, content)

    def entry(self, key):
        return self.rows[key][:2] if key in self.rows else None

    def component(self, key, name):
        return dict(self.components(key)).get(name)

    def components(self, key):
        return iter([(name, found) for found, (container, name, _) in self.rows.items() if container == key])

    def content(self, key):
        return copy.deepcopy(self.rows[key][2])

    def programs(self, key):
        return self.content(key).get("programs", {}) | self.natives.get(self.rows[key][1], {})

    def _field(name):
        return lambda self, key: self.content(key).get(name)

    permissions, location, waits, link = map(_field, ("permissions", "location", "waits", "link"))

    def _having(name):
        return lambda self: iter([key for key, row in self.rows.items() if row[2].get(name) is not None])

    waiting, links = map(_having, ("waits", "link"))

    def startups(self):
        return iter([(key, row[2]["startup"]) for key, row in self.rows.items() if "startup" in row[2]])

    def create(self, key, name, content, creator=None):
        if self.component(key, name) is not None:
            raise Refused(f"the name {name!r} is taken")
        if any(isinstance(value, bytes) for value in content.values()):
            raise Refused("no bytes here")
        self.last += 1
        self.rows[str(self.last)] = (key, name, copy.deepcopy(with_permissions(content)))
        return str(self.last)

    def change(self, key, content):
        self.rows[key] = (*self.rows[key][:2], copy.deepcopy(dict(content)))

    def remove(self, key):
        for _, inside in list(self.components(key)):
            self.remove(inside)
        del self.rows[key]

    def begin(self, folder, number):
        self.before = dict(self.rows)

    reading = contextlib.nullcontext

    def prepare(self):
        pass

    def commit(self):
        self.before = None

    def savepoint(self):
        return dict(self.rows)

    def rollback_to(self, savepoint):
        self.rows = savepoint

    def release(self, savepoint):
        pass

    def rollback(self):
        if self.before is not None:
            self.rows, self.before = self.before, None


class FilesAtTheTopLevelTests(EventCase):
    def setUp(self):
        super().setUp()
        self.identity = Identity("ada", root=self.base / "agents")
        self.files = self.identity.world_directory
        self.w = open_world(self.identity, clock=self.world_clock)
        self.addCleanup(self.w.close)

    def names(self):
        return [name for name, _ in self.w.components()]

    def test_the_top_level_holds_the_two_initial_objects_and_then_each_file_that_appears(self):
        make = source("return me.create_at_top_level(a['name'], a.get('content'))")
        app, agent = self.begin(App=having(call=CALL), Agent=having(make=make, call=CALL, near=source("return me.adjacent_objects()")))
        self.assertEqual(self.names(), ["App", "Agent"])
        id = execute(self.w, agent, "make", {"name": "plan.md", "content": {"data": b"# plan"}})
        execute(self.w, agent, "make", {"name": "program", "content": having(go=source("return 1"))})
        self.assertEqual((self.files / "plan.md").read_bytes(), b"# plan")
        (self.files / "from-a-subprocess").write_bytes(b"x")
        (self.files / "folder").mkdir()
        (self.files / "folder" / "in").write_bytes(b"y")
        self.assertEqual(self.names(), ["App", "Agent", "program", "folder", "from-a-subprocess", "plan.md"])
        self.assertEqual(execute(self.w, agent, "near"), self.names())
        self.assertEqual(self.w.resolve("/plan.md").id, id)
        self.assertEqual({path: self.w.content(obj).get("data") for path, obj in self.check_tree(self.w).items() if obj.backend},
                         {"/plan.md": b"# plan", "/from-a-subprocess": b"x", "/folder": None, "/folder/in": b"y"})
        self.assertIsNone(self.w.container(self.w.resolve("/folder")))
        ask = lambda path, program, given=None: execute(self.w, agent, "call", {"path": path, "program": program, "with": given})
        self.assertEqual(ask("/from-a-subprocess", "read"), b"x")
        ask("/from-a-subprocess", "remove")
        ask("/folder", "remove", {"name": "in"})
        ask("/folder", "remove")
        self.assertEqual([p.name for p in self.files.iterdir()], [self.identity.world_storage.name, "plan.md"])
        self.assertEqual(self.names(), ["App", "Agent", "program", "plan.md"])

    def test_a_taken_name_is_refused_whichever_storage_has_it(self):
        make = source("me.create_at_top_level(a['name'], a.get('content'))")
        _, agent = self.begin(App=None, Agent=having(make=make))
        (self.files / "file").write_bytes(b"x")
        for name in ("App", "file"):
            for content in ({"data": b"y"}, {"text": "y"}, None):
                with self.assertRaisesRegex(WorldError, "taken"):
                    execute(self.w, agent, "make", {"name": name, "content": content})
        self.assertEqual((self.names(), (self.files / "file").read_bytes()), (["App", "Agent", "file"], b"x"))
        (self.files / "App").write_bytes(b"not the app")
        self.assertEqual((self.names(), self.w.content(self.w.resolve("/App"))), (["App", "Agent", "file"], {"permissions": {"*": {"*": True}}}))


class ThreeLevelsTests(EventCase):
    """`/app` is in the world's own storage, its components in `one`, and those of `/app/chats` in `two`."""

    MOVING = having(move=source("return me.move(a['step'])"), call=CALL, note=NOTE,
                    make=source("return me.create(a['name'], a.get('content'))"), leave=source("me.remove(a.get('name'))"),
                    fail=source("me.change(me.content() | {'x': 1})\nme.create('n')\n1 / 0"),
                    wait=WAITING["programs"]["wait"])

    def setUp(self):
        super().setUp()
        self.one = Shelf({"chats": self.MOVING, "tasks": self.MOVING})
        self.two = Shelf({"ada": self.MOVING | {"startup": "go", "programs": self.MOVING["programs"] | {
            "go": source("me.change(me.content() | {'started': True})")}}, "bob": self.MOVING})
        self.w = self.world("three", attached={"one": self.one, "two": self.two})
        with self.w.initial_state() as state:
            self.app = state.create(None, "app", self.MOVING)
            state.attach(self.app, "one")
            state.attach(self.w.resolve("/app/chats"), "two")
            self.agent = state.create(None, "agent", self.MOVING)

    def test_the_rules_are_the_same_for_all_of_them(self):
        found = self.check_tree(self.w)
        self.assertEqual(set(found), {"/app", "/app/chats", "/app/tasks", "/app/chats/ada", "/app/chats/bob", "/agent"})
        ada, chats = found["/app/chats/ada"], found["/app/chats"]
        for start, goal in itertools.product(found.values(), repeat=2):
            self.assertEqual(self.w.resolve(self.w.path(goal, start), start), goal)
        self.w.begin()
        self.assertTrue(self.w.content(ada)["started"])

        made = execute(self.w, self.agent, "call", {"path": "/app/chats", "program": "make",
                                                    "with": {"name": "eve", "content": self.MOVING}})
        eve = self.w.resolve("/app/chats/eve")
        self.assertEqual((eve.id, self.w.container(eve), self.two.rows[eve.key][:2]), (made, chats, ("0", "eve")))
        execute(self.w, ada, "make", {"name": "1", "content": {"text": "hi"}})
        self.assertEqual(self.w.content(self.w.resolve("/app/chats/ada/1")), {"text": "hi", "permissions": {"*": {"*": True}}})

        for step, at in (("app", "/app"), ("chats", "/app/chats"), ("ada", "/app/chats/ada"), ("1", "/app/chats/ada/1")):
            self.assertEqual(execute(self.w, self.agent, "move", {"step": step}), at)
        self.assertEqual([execute(self.w, ada, "move", {"step": ".."}) for _ in range(3)], ["/app", "/", "/"])
        self.assertEqual(self.w.container(ada), chats)
        self.assertEqual({name for name, _ in self.w.adjacent_objects(ada)}, {"app", "agent"})
        self.assertEqual(self.w.distance(self.agent, self.w.resolve("/app/chats/ada/1")), 5)
        self.assertEqual(self.w.distance(ada, self.w.resolve("/app/tasks")), 3)

        for obj in (chats, eve):
            execute(self.w, obj, "wait", {"event": SIGNAL})
        new = execute(self.w, chats, "make", {"name": "new"})  # it is where `eve` is, and two steps from where `chats` is
        [[far], [near]] = self.seen(chats), self.seen(eve)
        self.assertEqual((far["object"], near["object"]), ({"id": new, "path": "/app/chats/new"},) * 2)
        self.assertEqual(near["strength"], self.w.strength(self.w.resolve("/app/chats/new")))
        self.assertLess(far["strength"], near["strength"])
        before = everything(self.w), self.w.content(eve), len(list(self.w.executions()))
        with self.assertRaises(Failed):
            execute(self.w, self.agent, "call", {"path": "/app/chats/eve", "program": "fail"})
        self.assertEqual((everything(self.w), self.w.content(eve), len(list(self.w.executions()))), before)
        execute(self.w, chats, "leave", {"name": "ada"})
        self.assertEqual(set(self.check_tree(self.w)),
                         {"/app", "/app/chats", "/app/tasks", "/app/chats/bob", "/app/chats/eve", "/app/chats/new", "/agent"})

        there = everything(self.w)
        self.w.close()
        self.w = self.world("three", attached={"one": self.one, "two": self.two})
        self.assertEqual(everything(self.w), there)
        execute(self.w, chats, "make", {"name": "again"})
        self.assertEqual([value["object"]["path"] for value in self.seen(eve)],
                         ["/app/chats/new", "/agent", "/app/chats/again"])  # the agent was at `ada`, and with that gone is elsewhere

    def test_an_object_is_removed_with_the_components_in_it_that_are_stored_elsewhere(self):
        there = everything(self.w)
        with self.assertRaises(WorldError):
            execute(self.w, self.agent, "call", {"path": "/app", "program": "leave", "with": {"name": "none"}})
        with mock.patch.object(self.w._own, "record", side_effect=Refused("no")), self.assertRaises(WorldError):
            execute(self.w, self.app, "leave")
        self.assertEqual(everything(self.w), there)
        execute(self.w, self.app, "leave", {"name": "chats"})
        self.assertEqual((set(self.check_tree(self.w)), self.two.rows), ({"/app", "/app/tasks", "/agent"}, {}))
        execute(self.w, self.app, "leave")
        self.assertEqual((set(self.check_tree(self.w)), self.one.rows), ({"/agent"}, {}))
        self.w.close()
        self.w = self.world("three", attached={"one": self.one, "two": self.two})
        self.assertEqual(set(self.check_tree(self.w)), {"/agent"})

    def test_what_cannot_be_attached(self):
        three, top = Shelf({"x": {}}), Shelf({"y": {}})
        w = self.world("other", top_level={"top": top}, attached={"one": self.one, "two": self.two, "three": three})
        self.assertEqual(set(everything(w)), {"/y"})  # what is not attached yet is not in the world
        with w.initial_state() as state:
            a, full = state.create(None, "a"), state.create(None, "full")
            state.create(full, "in")
            state.attach(a, "one")
            for obj, name in ((a, "two"), (full, "two"), (w.resolve("/y"), "one"), (w.resolve("/y"), "top"), (w.resolve("/y"), "none"),
                              (self.app, "two")):
                with self.assertRaises(Refused):
                    state.attach(obj, name)
        w.begin()
        with self.assertRaises(Refused):
            state.attach(w.resolve("/y"), "two")
        w.close()
        with self.assertRaisesRegex(Refused, "'one'"):
            self.world("other", top_level={"top": top})
        for given in ({"top_level": {"t": top}, "attached": {"t": three}}, {"top_level": {"t": top, "u": top}}):
            with self.assertRaises(Refused):
                self.world("other", **given)

    def test_thousands_of_components_are_not_read_to_reach_one(self):
        w = self.world("many", attached={"one": Shelf({"chats": {}}), "two": Records({"ada": MESSAGES}, listable=False)})
        with w.initial_state() as state:
            app = state.create(None, "app")
            state.attach(app, "one")
            state.attach(w.resolve("/app/chats"), "two")
            agent = state.create(None, "agent", self.MOVING)
        found = w.resolve("/app/chats/ada/4321")
        self.assertEqual((w.content(found), w.path(found)), ({"text": "ada#4321"}, "/app/chats/ada/4321"))
        self.assertEqual(w.distance(agent, found), 5)
        for step in ("app", "chats", "ada", "4321"):
            at = execute(w, agent, "move", {"step": step})
        self.assertEqual(at, "/app/chats/ada/4321")
        listed = Records({"ada": MESSAGES})
        w = self.world("listed", attached={"two": listed})
        with w.initial_state() as state:
            state.attach(state.create(None, "chats"), "two")
        self.assertEqual(len(list(itertools.islice(w.components(w.resolve("/chats/ada")), 10))), 10)
        self.assertEqual(listed.read, 10)


class ExecutionTests(EventCase):
    def test_a_program_knows_its_execution_and_which_program_called_it(self):
        ask = source("own = me.execution()\nme.change(me.content() | {'own': own})\nreturn own")
        a, b = self.begun(a=having(call=CALL, ask=ask), b=having(ask=ask))
        own = execute(self.w, a, "call", {"path": "/b", "program": "ask", "with": {"x": 1}})
        first, second = self.w.executions()
        self.assertEqual(own["cause"], {"kind": "call", "number": first.number, "object": a.id, "path": "/a", "program": "call"})
        self.assertEqual((own["number"], own["program"], own["arguments"]), (second.number, "ask", {"x": 1}))
        self.assertEqual(execute(self.w, a, "ask")["cause"], {"kind": EXTERNAL_EVENT})

    def test_a_program_knows_what_remains_of_the_quota(self):
        ask = source("return me.remaining()")
        [a] = self.begun(a=having(ask=ask))
        self.assertIsNone(execute(self.w, a, "ask"))
        self.w.model = Model(self.base / "world", clock=self.world_clock, limit=6)
        self.assertEqual(execute(self.w, a, "ask"), 100)
        self.w.model.report(self.w.model.begin(None), {"cost_usd": 1.0}, finished=True)
        self.assertEqual(execute(self.w, a, "ask"), 50)

    def test_a_program_knows_the_three_numbers_of_the_quota(self):
        [a] = self.begun(a=having(ask=source("return me.quota()")))
        asked = lambda: execute(self.w, a, "ask")
        self.assertIsNone(asked())
        self.world_clock.now = 1_000_000.0
        model = self.w.model = Model(self.base / "world", clock=self.world_clock)
        self.assertEqual(asked(), {"left": 100, "executions": 999, "per_hour": 999.0})  # without a limit
        model.change(limit=6)  # $2 are kept at most, and $4 come back in 24 hours; an execution is taken to use $0.10
        self.assertEqual(asked(), {"left": 100, "executions": 20, "per_hour": 1.7})
        model.report(model.begin(None), {"cost_usd": 1.95}, finished=True)
        self.assertEqual(asked(), {"left": 0, "executions": 0, "per_hour": 1.7})
        self.world_clock.now += 6 * 3600
        self.assertEqual(asked(), {"left": 52, "executions": 10, "per_hour": 1.7})
        for _ in range(4):  # with the fifth it is known what one uses
            model.report(model.begin(None), {"cost_usd": 0.01}, finished=True)
        model.change(fill=True)
        self.assertEqual(asked(), {"left": 100, "executions": 200, "per_hour": 16.7})


class CallerTests(EventCase):
    def test_each_program_knows_the_object_that_called_it(self):
        a, b, c = self.begun(a=having(go=PASS), b=having(go=PASS), c=having(go=PASS))
        self.assertEqual(execute(self.w, a, "go", {"to": ["/b", "/c"], "program": "go"}),
                         [None, [{"id": a.id, "path": "/a"}, [{"id": b.id, "path": "/b"}, None]]])
        self.assertEqual(execute(self.w, a, "go", {"to": ["/a"], "program": "go"})[1][0], {"id": a.id, "path": "/a"})
        self.assertEqual([record.caller for record in self.records()], [None, a, b, None, a])

    def test_no_object_called_what_a_startup_or_an_event_executes(self):
        note = source("me.change(me.content() | {'who': me.content().get('who', []) + [me.caller()]})")
        [a] = self.begun(a=starting("me.call(me.path(), 'note')\nme.change(me.content() | {'started': [me.caller()]})\n"
                                    "for event in ['external event', 'signal']:\n    me.wait(event, 'note')\n"
                                    "me.wait('clock event', 'note', 1)", note=note))
        self.w.event_occurred(EXTERNAL_EVENT)
        (self.dir / "new").write_bytes(b"")  # its signal arrives
        self.w.event_occurred(CLOCK_EVENT, 1)
        content = self.w.content(a)
        self.assertEqual((content["started"], content["who"]), ([None], [{"id": a.id, "path": "/a"}, None, None, None]))

    def test_the_caller_cannot_be_forged(self):
        attempts = ["me.caller = 1", "me.call.caller = 1", "me._execution.cause = 1", "me.call('/b', 'who', {}, '/c')",
                    "me.call('/b', 'who', caller='/c')", "me.call('/b', 'who', {}, caller={'id': '3', 'path': '/c'})",
                    "me.caller()['id'].x = 1", "me.caller('/c')", "a.caller = '/c'", "me.id('/c').call('/b', 'who')"]
        as_told = ["return me.call('/b', 'who', {'caller': '/c', 'cause': ['call', 1, '3', '/c', 'x']})",
                   "me.change(me.content() | {'id': '3', 'path': '/c', 'caller': '/c'})\nreturn me.call('../b', 'who')",
                   "got = me.call('/b', 'who')\ngot['id'] = '3'\nreturn me.call('/b', 'who', got)"]
        a, *_ = self.begun(a=having(**{f"p{n}": source(text) for n, text in enumerate(attempts)},
                                    **{f"t{n}": source(text) for n, text in enumerate(as_told)}), b=having(who=WHO), c=None)
        for number, text in enumerate(attempts):
            with self.subTest(text):
                self.refused(WorldError, a, f"p{number}")
        for number, text in enumerate(as_told):
            with self.subTest(text):
                self.assertEqual(execute(self.w, a, f"t{number}"), {"id": a.id, "path": "/a"})


class TimeTests(EventCase):
    def test_the_clock_is_read_at_every_moment_and_its_time_is_in_every_record(self):
        self.world_clock.now = 4
        [a] = self.begun(a=starting("me.change(me.content() | {'at': me.time()})", time=source("return me.time()"), call=CALL))
        self.assertEqual((self.w.time(), self.w.content(a)["at"], self.records()[0].time), (4, 4, 4))
        for time in (5, 7.25, 2 ** 60 + 1):  # and no clock event occurs
            self.world_clock.now = time
            self.assertEqual((self.w.time(), execute(self.w, a, "call", {"path": "/a", "program": "time"})), (time, time))
            self.assertEqual([record.time for record in self.records()[-2:]], [time, time])
            self.reopen()
            self.assertEqual((self.w.time(), self.records()[-1].time), (time, time))
        for wrong in (10 ** 400, float("nan"), None, "5"):
            self.world_clock.now = wrong
            with self.subTest(wrong), self.assertRaisesRegex(Refused, "finite number"):
                self.w.time()
            self.refused(Refused, a, "time", None, "finite number")

    def test_what_waits_for_a_time_finds_it_shown(self):
        [a] = self.begun(a=starting("me.wait('clock event', 'note', 10)",
                                    note=source("me.change(me.content() | {'at': me.time()})")))
        self.w.event_occurred(CLOCK_EVENT, 12)
        self.assertEqual((self.w.content(a)["at"], self.records()[-1].time), (12, 12))


class RecordTests(EventCase):
    def setUp(self):
        super().setUp()
        ask = source("return me.executions(a.get('path'), a.get('program'), a.get('since'), after=a.get('after', 0))")
        self.a, self.b, self.log = self.begun(
            a=having(call=CALL), b=having(fields={"secret": "s3cret"}, note=source("return a"), call=CALL),
            log=having(ask=ask, by=source("return me.executions(caller=a['caller'])"), last=source("me.remove()")))
        self.call("/b", "note", {"n": 1})
        self.w.event_occurred(CLOCK_EVENT, 10)
        self.call("/b", "call", {"path": "/b", "program": "note", "with": {"n": b"\0"}})
        self.w.event_occurred(CLOCK_EVENT, 20)
        self.call("/b", "note", {"n": 3})

    def call(self, path, program, given):
        execute(self.w, self.a, "call", {"path": path, "program": program, "with": given})

    def asked(self, program="ask", **given):
        return [record["number"] for record in execute(self.w, self.log, program, given)]

    def test_a_program_finds_records_by_object_program_time_and_caller(self):
        still = self.disk()
        inside = lambda **asked: [record.number for record in self.w.executions(**asked)]
        for asked, numbers in (({"object": self.b}, [2, 4, 5, 7]), ({"program": "note"}, [2, 5, 7]), ({"since": 10}, [3, 4, 5, 6, 7]),
                               ({"object": self.b, "program": "note", "since": 11}, [7]), ({"caller": self.b}, [5]),
                               ({"caller": None}, [1, 3, 6]), ({"program": "none"}, []), ({"after": 5}, [6, 7])):
            self.assertEqual(inside(**asked), numbers)
        self.assertEqual(self.disk(), still)
        self.assertEqual(self.asked(path="../b"), [2, 4, 5, 7])
        self.assertEqual(self.asked(path="/b", since=11), [7])
        self.assertEqual(self.asked("by", caller="/b"), [5])
        self.assertEqual(self.asked("by", caller=None), [1, 3, 6, 8, 9, 10])
        self.assertTrue(all(record.changed == [] for record in self.w.executions()))
        self.assertEqual(self.asked(after=9, since=20), [10, 11])  # never what is not finished
        for wrong in ({"path": "/none"}, {"since": "10"}, {"since": True}):
            self.refused(WorldError, self.log, "ask", wrong)
        execute(self.w, self.log, "last")
        self.assertEqual(len(inside(object=self.log)), 6)

    def test_a_record_is_told_whole_and_no_content_with_it(self):
        found = execute(self.w, self.log, "ask", {"path": "/b"})
        self.assertEqual(found[2], {
            "number": 5, "cause": {"kind": "call", "number": 4, "object": self.b.id, "path": "/b", "program": "call"},
            "object": self.b.id, "path": "/b", "program": "note", "arguments": {"n": b"\0"}, "result": {"n": b"\0"}, "time": 10, "ended": 10,
            "failure": None, "failed_calls": [], "failed_later": None})
        found = execute(self.w, self.log, "ask", {})
        self.assertEqual(found[0]["cause"], {"kind": EXTERNAL_EVENT})
        self.assertNotIn("s3cret", str(found))
        self.assertNotIn("def run", str(found))

    def test_many_records_are_given_a_part_at_a_time(self):
        for _ in range(130):
            self.call("/b", "note", {})
        first = self.asked()
        self.assertEqual(first, list(range(1, 257)))
        self.assertEqual(self.asked(after=256), list(range(257, 269)))
        plan = self.w._own._db.execute("EXPLAIN QUERY PLAN SELECT number FROM executions WHERE number > 0 AND object IS 'x' "
                                       "ORDER BY number LIMIT 1").fetchall()
        self.assertIn("executions_of", str(plan))

    def test_the_latest_are_read_first_and_no_more_than_the_limit(self):
        numbers = lambda *given, **asked: [record.number for record in self.w.executions(*given, **asked)]
        self.assertEqual(numbers(latest_first=True), [7, 6, 5, 4, 3, 2, 1])
        self.assertEqual((numbers(limit=2), numbers(3, limit=2), numbers(limit=0)), ([1, 2], [4, 5], []))
        self.assertEqual(numbers(2, before=6, latest_first=True), [5, 4, 3])
        self.assertEqual(numbers(object=self.b, latest_first=True, limit=3), [7, 5, 4])
        for wrong in (-1, 1.0, True, "2"):
            with self.assertRaises(Refused):
                self.w.executions(limit=wrong)
        asking = starting("", ask=source("return [one['number'] for one in me.executions(a.get('path'), before=a.get('before'), "
                                         "limit=a['limit'], latest_first=True)]"))
        w = self.world("asking")
        with w.initial_state() as state:
            a = state.create(None, "a", asking | {"programs": asking["programs"] | {"go": source("return 1")}})
        for _ in range(300):
            execute(w, a, "go")
        self.assertEqual(execute(w, a, "ask", {"limit": 3}), [301, 300, 299])
        self.assertEqual(execute(w, a, "ask", {"limit": 2, "before": 4, "path": "/a"}), [3, 2])
        self.assertEqual(len(execute(w, a, "ask", {"limit": 1000})), 256)
        for wrong in (None, -1, "3"):
            with self.assertRaises(WorldError):
                execute(w, a, "ask", {"limit": wrong})

    def test_a_few_of_thousands_of_records_are_read_without_the_others(self):
        store, many = self.w._own, 5000
        with store.transaction():
            for number in range(8, 8 + many):  # those of `rare` are far back
                rare = number < 20
                store.record(number, "rare" if rare else "often", "seldom" if rare else "note", "rare" if rare else None, 30,
                             programs.Execution(number, Startup(), self.a, "/a", "note", {}, time=30).text())
            store.commit()
        rare = WorldObject(self.a.world, "", "rare")
        steps = [0]

        def count():
            steps[0] += 1

        for asked, latest in (({}, 5007), ({"object": rare}, 19), ({"program": "seldom"}, 19), ({"caller": rare}, 19),
                              ({"object": rare, "program": "seldom"}, 19), ({"object": WorldObject(self.a.world, "", "often"),
                                                                            "program": "seldom"}, None)):
            with self.subTest(asked), mock.patch.object(store, "executions", side_effect=store.executions) as read:
                steps[0] = 0
                store._db.set_progress_handler(count, 1)  # each instruction of SQLite, of which reading a row takes several
                found = [record.number for record in self.w.executions(limit=5, latest_first=True, **asked)]
                store._db.set_progress_handler(None, 1)
                self.assertEqual(found, [] if latest is None else list(range(latest, latest - 5, -1)))
                self.assertLessEqual(read.call_args.args[2], 5)
                self.assertLess(steps[0], 200)

    def test_the_record_of_an_execution_has_a_greatest_size(self):
        long, limit = "x" * 30_000, programs.RECORDED_TEXT
        [a] = self.world_with(a=having(keep=source("me.change(me.content() | {'got': [len(a['text']), len(a['in'][0]['data'])]})\nreturn a")))
        given = {"text": long, "in": [{"data": long.encode(), "short": "é"}]}
        self.assertEqual(execute(self.w, a, "keep", given), given)  # what a program is given and returns is whole
        self.assertEqual(self.w.content(a)["got"], [30_000, 30_000])
        [record] = self.w.executions(object=a)
        kept = {"text": "x" * limit + "... [30000 characters]", "in": [{"data": b"x" * limit + b"... [30000 bytes]", "short": "é"}]}
        self.assertEqual((record.arguments, record.result), (kept, kept))
        execute(self.w, a, "keep", {"text": "", "in": [{"data": ""}], "many": [long] * 1000, "small": [1] * 100_000})
        *_, record = self.w.executions(object=a)
        self.assertRegex(record.arguments["many"][-1], r"^\.\.\. \[\d+ more\]$")
        for _ in range(200):
            execute(self.w, a, "keep", {"text": long, "in": [{"data": long}]} | {f"n{n}": "\U0001f600" * 9000 for n in range(20)})
        sizes = [size for size, in self.w._own._db.execute("SELECT length(record) FROM executions")]
        self.assertGreater(len(sizes), 200)
        self.assertLess(max(sizes), 2 * 12 * programs.RECORDED_SIZE + 5000)  # JSON writes such a character with twelve

    def world_with(self, **objects):
        self.w = self.world("size")
        return self.begin(**objects)


class EntranceTests(EventCase):
    LATER = source("me.change(me.content() | {'found': me.path('/app/message')})")

    def test_an_external_event_is_first_one_for_the_object_it_enters_at(self):
        with self.w.initial_state() as state:
            early = state.create(None, "early", starting("me.wait('external event', 'later')", later=self.LATER))
            app = state.create(None, "app", starting("me.wait('external event', 'take')", take=source(
                "me.call(me.path(), 'put', a)\nreturn {'object': me.path() + '/message'}"), put=source("me.create('message', {'text': a['value']})")))
            state.external_events_enter_at(app)
            with self.assertRaises(Refused):
                state.external_events_enter_at(early)
        self.w.begin()
        self.reopen()
        self.w.event_occurred(EXTERNAL_EVENT, "hi")
        self.assertEqual(self.w.content(early)["found"], "/app/message")
        self.assertEqual([path for path, *_ in self.causes(after=2)], ["/app", "/app", "/early"])
        self.assertEqual(self.records()[-1].arguments, {"event": EXTERNAL_EVENT, "value": {"object": "/app/message"}})

    def test_others_are_given_what_the_programs_of_that_object_return_and_nothing_from_outside(self):
        take = source("return {'happened': len(a['value'])}")
        app, one, two = self.begun(app=starting("me.wait('external event', 'take')", take=take),
                                   one=noting((EXTERNAL_EVENT, "note")), two=noting((EXTERNAL_EVENT, "note")))
        after = len(self.records())
        occurred = self.w.event_occurred(EXTERNAL_EVENT, "secret")
        self.assertEqual(occurred, Occurred(True, None, (after + 1, after + 2, after + 3)))
        self.assertEqual([(record.path, record.cause, record.arguments["value"]) for record in self.w.executions(after)],
                         [("/app", Event(EXTERNAL_EVENT), "secret"), ("/one", Event(EXTERNAL_EVENT), {"happened": 6}),
                          ("/two", Event(EXTERNAL_EVENT), {"happened": 6})])
        self.assertEqual((self.seen(one), self.seen(two)), ([{"happened": 6}], [{"happened": 6}]))

    def test_one_waiting_object_that_fails_keeps_no_other_from_being_executed(self):
        app, bad, two = self.begun(app=noting((EXTERNAL_EVENT, "note")), bad=starting("me.wait('external event', 'bad')", bad=source("1 / 0")),
                                   two=noting((EXTERNAL_EVENT, "note")))
        after = len(self.records())
        with self.assertLogs("harness_agent.world", "WARNING"):
            occurred = self.w.event_occurred(EXTERNAL_EVENT, "e")
        self.assertEqual((occurred, self.seen(two)), (Occurred(True, None, (after + 1, after + 2, after + 3)), ["e"]))
        self.assertEqual([(one.path, one.failure is None) for one in self.w.executions(after)], [("/app", True), ("/bad", False), ("/two", True)])

    def test_nothing_that_concerns_others_reaches_no_other_object(self):
        app, other = self.begun(app=starting("me.wait('external event', 'take')", take=source("me.create('n')")),
                                other=noting((EXTERNAL_EVENT, "note")))
        after = len(self.records())
        self.assertEqual(self.w.event_occurred(EXTERNAL_EVENT, "hi"), Occurred(True, None, (after + 1,)))
        self.assertEqual(([name for name, _ in self.w.components(app)], self.seen(other)), (["n"], []))

    def test_what_waits_at_the_entrance_takes_an_event_together(self):
        app, other = self.begun(
            app=starting("for program in ('one', 'two', 'three'):\n    me.wait('external event', program)", one=source("me.create(a['value'])\nreturn 1"),
                         two=source("if a['value'] == 'bad':\n    1 / 0\nreturn 2"), three=source("return 3")), other=noting((EXTERNAL_EVENT, "note")))
        after, contents = len(self.records()), lambda: {path: self.w.content(obj) for path, obj in everything(self.w).items()}
        before = contents()
        with self.assertLogs("harness_agent.world", "WARNING"):
            occurred = self.w.event_occurred(EXTERNAL_EVENT, "bad")
        why = "'two' of '/app': ZeroDivisionError: division by zero"
        self.assertEqual((occurred, contents()), (Occurred(False, why, (after + 1, after + 2)), before))
        # Each record says what became of its own program; `three` was not executed any more.
        self.assertEqual([(one.path, one.program, one.cause, one.arguments["value"], one.failure, one.changed) for one in self.w.executions(after)],
                         [("/app", "one", Event(EXTERNAL_EVENT), "bad", f"undone, as another program executed for the same event failed: {why}", []),
                          ("/app", "two", Event(EXTERNAL_EVENT), "bad", why, [])])
        self.assertEqual(len(self.w.event_occurred(EXTERNAL_EVENT, "good").executions), 6)
        self.assertEqual(self.seen(other), [1, 2, 3])

    def test_what_fails_by_the_change_as_a_whole_has_the_same_reason_for_each_program(self):
        self.begun(app=starting("me.wait('external event', 'one')\nme.wait('external event', 'two')", one=source("pass"), two=source("pass")))
        after = len(self.records())
        with mock.patch.object(self.w, "_keep_arrivals", side_effect=[Refused("no room"), None]), self.assertLogs("harness_agent.world", "WARNING"):
            occurred = self.w.event_occurred(EXTERNAL_EVENT)
        self.assertEqual((occurred.entered, [(one.program, one.failure) for one in self.w.executions(after)]), (False, [("one", "no room"), ("two", "no room")]))

    def test_an_event_that_did_not_enter_reaches_no_other_object(self):
        app, other = self.begun(app=starting("me.wait('external event', 'take')", take=source("1 / 0")),
                                other=noting((EXTERNAL_EVENT, "note")))
        after = len(self.records())
        with self.assertLogs("harness_agent.world", "WARNING"):
            occurred = self.w.event_occurred(EXTERNAL_EVENT, "hi")
        self.assertEqual((occurred.entered, occurred.executions), (False, (after + 1,)))
        self.assertRegex(occurred.reason, "'take' of '/app': ZeroDivisionError")
        self.assertEqual([(one.path, one.program, one.failure, one.changed) for one in self.w.executions(after)], [("/app", "take", occurred.reason, [])])
        self.assertEqual(self.seen(other), [])
        still = self.disk()
        self.w.event_occurred(CLOCK_EVENT, 1)
        self.assertEqual(self.disk(), still)
        app, other = self.world("none"), None
        with app.initial_state() as state:
            state.external_events_enter_at(state.create(None, "app"))
        app.begin()
        self.assertEqual(app.event_occurred(EXTERNAL_EVENT, "hi"), Occurred(False, "no program waits for it"))

    def test_without_such_an_object_an_external_event_is_refused(self):
        app, other = self.begin(app=having(leave=source("me.remove()")), other=noting((EXTERNAL_EVENT, "note")))
        self.w.begin()
        still = self.disk()
        with self.assertRaisesRegex(Refused, "enters at"):
            self.w.event_occurred(EXTERNAL_EVENT, "hi")
        self.assertEqual((self.disk(), self.seen(other)), (still, []))
        self.w.event_occurred(CLOCK_EVENT)
        w = self.world("left")
        with w.initial_state() as state:
            app = state.create(None, "app", having(leave=source("me.remove()")))
            state.external_events_enter_at(app)
        execute(w, app, "leave")
        with self.assertRaises(NoSuchObject):
            w.event_occurred(EXTERNAL_EVENT)


def send_twice(me, arguments):
    me.change(me.content() | {"state": "sending"})
    me.send({"to": "ada", "text": arguments["text"]})
    me.send(b"\x00\xff")
    if arguments.get("fail"):
        raise ValueError("no")


class SendingTests(EventCase):
    """`/app` and what it contains come with programs that send; `/other` has the same programs."""

    def setUp(self):
        super().setUp()
        natives = {name: {"send": send_twice} for name in ("app", "chat", "other")}
        self.top = Shelf({"app": having(call=CALL), "other": having(call=CALL)}, natives)
        self.inner = Shelf({"chat": having(call=CALL, source=source("me.send(1)"))}, natives)
        self.sent = []
        self.w = self.opened(self.take)
        with self.w.initial_state() as state:
            self.app = self.w.resolve("/app")
            state.attach(self.app, "inner")
            state.external_events_enter_at(self.app)
            self.agent = state.create(None, "agent", having(
                call=CALL, source=source("me.send(1)"), broken=source("me.call('/app/chat', 'send', {'text': 'hi'})\n1 / 0")))
        self.w.begin()
        self.chat = self.w.resolve("/app/chat")

    def opened(self, send):
        return self.world("sending", top_level={"top": self.top}, attached={"inner": self.inner}, send=send)

    def reopened(self, send):
        self.w.close()
        self.w = self.opened(send)

    def take(self, number, value):
        self.sent.append((number, value))

    def left(self):
        return self.w._own._db.execute("SELECT number FROM outgoing ORDER BY number").fetchall()

    def ask(self, path, text="hi", **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": "send", "with": {"text": text} | given})

    def test_it_is_sent_after_the_change_is_on_the_disk_and_without_holding_the_world(self):
        def send(number, value):
            with World(self.base / "sending", clock=self.world_clock, top_level={"top": self.top}, attached={"inner": self.inner}) as again:
                state = again.content(self.chat)["state"], len(list(again.executions()))
            self.take(number, value)
            other = threading.Thread(target=self.w.event_occurred, args=(CLOCK_EVENT, number))
            other.start()
            other.join(20)
            states.append((*state, other.is_alive(), self.w._own._db.in_transaction))
            if len(self.sent) == 1:
                self.w.event_occurred(EXTERNAL_EVENT, "sent")  # which has two more sent, after what was registered before

        states = []
        self.reopened(send)
        execute(self.w, self.app, "call", {"path": "/app/chat", "program": "send", "with": {"text": "first"}})
        self.assertEqual(self.sent, [(1, {"to": "ada", "text": "first"}), (2, b"\x00\xff")])
        self.assertEqual(states, [("sending", 2, False, False)] * 2)
        self.assertEqual((self.w.time(), self.left()), (2, []))

    def test_what_an_event_from_the_handler_has_sent_comes_after_what_was_there(self):
        def send(number, value):
            self.take(number, value)
            if number == 1:
                self.ask("/app", "second")

        self.reopened(send)
        self.ask("/app/chat", "first")
        self.assertEqual([number for number, _ in self.sent], [1, 2, 3, 4])
        self.assertEqual(self.sent[2][1]["text"], "second")

    def test_nothing_is_sent_by_an_execution_that_fails(self):
        with self.assertRaises(Failed):
            self.ask("/app/chat", fail=True)
        with self.assertRaises(WorldError):
            execute(self.w, self.agent, "broken")  # after what it called to send was finished
        self.assertEqual((self.sent, self.left()), ([], []))
        self.ask("/app", "ok")
        self.assertEqual([value for _, value in self.sent], [{"to": "ada", "text": "ok"}, b"\x00\xff"])

    def test_only_programs_that_come_with_the_storage_of_the_app_can_send(self):
        for obj, program in ((self.w.resolve("/other"), "send"), (self.agent, "source"), (self.chat, "source")):
            before = len(list(self.w.executions()))
            with self.subTest(self.w.path(obj)), self.assertRaisesRegex(Failed, "has no attribute 'send'"):
                execute(self.w, obj, program, {"text": "hi"})
            self.assertEqual(len(list(self.w.executions())), before)
        self.assertEqual((self.sent, self.left()), ([], []))

    def test_what_nobody_takes_is_kept_until_somebody_does(self):
        self.reopened(None)
        self.ask("/app/chat", "kept")
        self.assertEqual(self.left(), [(1,), (2,)])
        self.reopened(self.take)
        self.assertEqual(self.sent, [])
        self.w.begin()
        self.assertEqual(self.sent, [(1, {"to": "ada", "text": "kept"}), (2, b"\x00\xff")])
        self.assertEqual(self.left(), [])

    def test_what_was_not_taken_is_handed_over_again_in_its_order(self):
        broken = mock.Mock(side_effect=[ConnectionError("no"), None, None, None, None])
        self.reopened(broken)
        with self.assertLogs("harness_agent.world", "ERROR"):
            self.ask("/app/chat", "first")
        self.assertEqual(self.left(), [(1,), (2,)])
        self.ask("/app/chat", "second")
        self.assertEqual([call.args[0] for call in broken.call_args_list], [1, 1, 2, 3, 4])
        self.assertEqual(self.left(), [])


class BegunTests(EventCase):
    def test_a_world_says_whether_it_has_begun(self):
        self.begin(a=None)
        self.assertIs(self.w.begun(), False)
        self.w.begin()
        self.assertIs(self.w.begun(), True)
        self.reopen()
        self.assertIs(self.w.begun(), True)


if __name__ == "__main__":
    unittest.main()

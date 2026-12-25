"""What the programs of objects say that they take: native ones where they are defined, those that are source next to the
source; that every program of the App that others may call says it, and that it is what the program knows."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent import host
from harness_agent.app import AGENT, COMPONENTS
from harness_agent.world import WorldError
from harness_agent.world.backends import said_to_take, takes
from harness_agent.world.programs import allows
from test_agent_app import AppCase
from test_life_world import LifeWorldCase
from test_world_objects import everything, execute
from test_world_programs import CALL, ProgramCase, having, source

ADA = {"platform": "mail", "account": "ada"}
GROUP = {"platform": "mail", "group": "tea"}
NOW = 1_800_000_000
PROGRAMS = "def run(me, a):\n    return me.programs(a['path'], parameters=a['parameters'])"


class SayingTests(ProgramCase):
    def test_a_program_that_is_source_says_it_in_the_content(self):
        about = {"n": {"required": True, "about": "a number"}, "by": {"required": False, "about": "another"}}
        a, asker = self.begin(
            a=having(fields={"parameters": {"double": about, "gone": about, "odd": {"n": "a number"}, "worse": 3}},
                     double=source("return a['n'] * a.get('by', 2)"), odd=source("return 1"), worse=source("return 2"),
                     silent=source("return a")),
            asker=having(ask=PROGRAMS))
        said = {"double": about, "odd": None, "worse": None, "silent": None}
        self.assertEqual(self.w.programs(a), list(said))
        self.assertEqual(self.w.programs(a, parameters=True), said)
        self.assertEqual(execute(self.w, asker, "ask", {"path": "/a", "parameters": True}), said)
        self.assertEqual(execute(self.w, asker, "ask", {"path": "/a", "parameters": False}), list(said))
        self.assertEqual(execute(self.w, a, "double", {"n": 4}), 8)
        self.assertEqual(execute(self.w, a, "silent", {"x": 1}), {"x": 1})

    def test_a_content_can_say_anything_of_it(self):
        for number, said in enumerate((None, 3, [], "text", {"f": None})):
            with self.subTest(said):
                w = self.world(f"world{number}")
                with w.initial_state() as state:
                    a = state.create(None, "a", having(fields={"parameters": said}, f=source("return 1")))
                self.assertEqual(w.programs(a, parameters=True), {"f": None})
                self.assertEqual(execute(w, a, "f"), 1)

    def test_a_native_program_says_it_where_it_is_defined(self):
        @takes({"a": "one"}, {"b": "two"})
        def program(me, arguments):
            return arguments

        said = {"a": {"required": True, "about": "one"}, "b": {"required": False, "about": "two"}}
        self.assertEqual(said_to_take(program.parameters), said)
        self.assertEqual(program(None, 1), 1)
        self.begin()
        file, folder = self.w.resolve("/notes.txt"), self.w.resolve("/src")
        self.assertEqual({name: sorted(one) for name, one in self.w.programs(folder, parameters=True).items()},
                         {"create": ["data", "name", "text"], "remove": ["name"]})
        given = self.w.programs(file, parameters=True)
        self.assertEqual({name: sorted(one) for name, one in given.items()}, {"read": ["text"], "write": ["data", "text"], "remove": []})
        given["write"]["data"]["about"] = "spoiled"  # a copy
        self.assertNotEqual(self.w.programs(file, parameters=True), given)


class AppTests(AppCase):
    def setUp(self):
        super().setUp()
        self.world_clock.now = NOW
        with self.w._changing():
            self.w._change(self.w.resolve(f"/{AGENT}"), {"programs": {"call": CALL}})
        self.w.begin()

    def ask(self, path, program, given):
        return execute(self.w, self.w.resolve(f"/{AGENT}"), "call", {"path": path, "program": program, "with": given})

    def for_others(self, obj):
        """What the programs of an object take that the Agent may call."""
        agent, permissions = self.w.resolve(f"/{AGENT}"), self.w._permissions(obj)
        return {name: said for name, said in self.w.programs(obj, parameters=True).items() if allows(permissions, agent, obj, name)}

    def test_every_program_for_others_says_what_it_takes(self):
        self.assertEqual(len(COMPONENTS), 8)
        for component in COMPONENTS:
            programs = self.for_others(self.w.resolve(f"/App/{component.name}"))
            self.assertIn("read", programs)
            for name, said in programs.items():
                with self.subTest(component.name, program=name):
                    self.assertIsNotNone(said)
                    self.assertTrue(all(one["about"] for one in said.values()))

    def test_what_they_say_is_what_they_know(self):
        text, back = {"text": "hi"}, {"since": NOW - 9, "limit": 5}
        task = {"text": "a", "target": "/App", "assigned_to": {"object": "/Agent"}, "appears": NOW, "open_until": NOW + 99,
                "deliver_within": 9}
        # Calls in this order, each with arguments that are all valid. The first of a program has what is required.
        calls = [
            ("/App/chat", "send", {"participant": ADA, "content": text}),
            ("/App/chat", "read", {"participant": ADA}, {"participant": ADA, "before": 9} | back),
            ("/App/chat/mail:ada", "read", {}, {"before": 9} | back),
            ("/App/chat/mail:ada/1", "read", {}),
            ("/App/browser", "open", {"url": "https://example.org"}),
            ("/App/browser", "search", {"query": "rain"}),
            ("/App/browser", "subscribe", {"url": "https://example.org/feed"}, {"url": "https://example.org/feed", "title": "news"}),
            ("/App/browser", "read", {}, {"before": 2, "limit": 1}, {"page": "/App/browser/1", "start": 0}),
            ("/App/browser/1", "read", {}, {"start": 0, "limit": 5}),
            ("/App/browser/1", "describe", {}),
            ("/App/browser/https:%2F%2Fexample.org%2Ffeed", "read", {}, {"before": 2, "limit": 1}),
            ("/App/browser", "unsubscribe", {"url": "https://example.org/feed"}),
            ("/App/terminal", "execute", {"command": "ls"}, {"command": "ls", "seconds": 3}),
            ("/App/terminal", "read", {}, {"number": 1}, {"before": 2, "limit": 1}),
            ("/App/group_chat", "join", {"group": GROUP}),
            ("joined",),
            ("/App/group_chat", "send", {"group": GROUP, "content": text}),
            ("/App/group_chat", "read", {"group": GROUP}, {"group": GROUP, "before": 9} | back),
            ("/App/group_chat/mail:tea", "read", {}, {"before": 9} | back),
            ("/App/group_chat/mail:tea/1", "read", {}),
            ("/App/group_chat", "leave", {"group": GROUP}),
            ("/App/moments", "send", {"content": text}),
            ("/App/moments", "comment", {"post": "1", "content": text}),
            ("/App/moments", "like", {"post": "1"}),
            ("/App/moments", "read", {}, {"before": "1"} | back, {"post": "1"}),
            ("/App/moments/1", "read", {}),
            ("/App/moments/1", "read_components", {}, {"before": "1"} | back),
            ("/App/moments/1/1", "read", {}),
            ("/App/moments/1/like", "read", {}),
            ("/App/calendar", "create", {"text": "tea", "time": NOW + 9}, {"text": "tea", "time": NOW + 9, "repeat": "daily", "lasts": 9, "kind": "a"}),
            ("/App/calendar", "change", {"entry": "/App/calendar/1", "text": "x", "time": NOW + 8, "repeat": "weekly", "lasts": 8, "kind": "b"}),
            ("/App/calendar", "read", {}, {"from": NOW, "until": NOW + 99, "limit": 1, "after": [NOW, 1]}),
            ("/App/calendar/1", "read", {}),
            ("/App/calendar", "remove", {"entry": "/App/calendar/1"}),
            ("/App/showcase", "publish", {"title": "a", "kind": "b", "body": "c"}, {"title": "a", "kind": "b", "object": "/App"},
             {"title": "a", "kind": "b", "body": b"c", "summary": "d", "name": "e.md", "tags": ["f"]}),
            ("published",),
            ("/App/showcase", "publish", {"title": "a", "kind": "b", "body": "c", "work": "/App/showcase/1"}),
            ("published",),
            ("/App/showcase", "publish", {"work": "/App/showcase/1"}),
            ("published",),
            ("/App/showcase", "comment", {"work": "/App/showcase/1", "text": "c"}),
            ("/App/showcase", "read", {}, {"before": 2, "limit": 1}, {"work": "/App/showcase/1"}),
            ("/App/showcase/1", "read", {}, {"before": 2, "limit": 1}),
            ("/App/showcase/1", "summary", {}),
            ("/App/showcase/1/1", "read", {}),
            ("/App/showcase", "remove", {"work": "/App/showcase/1"}),
            ("/App/tasks", "create", {"text": "a"}, task | {"attached": {"name": "b", "content": {}}},
             {"text": "a", "done_when": {"object": "/App/chat", "program": "send"}}),
            ("/App/tasks", "claim", {"task": "TASK"}),
            ("/App/tasks", "create", {"text": "b", "delivers": "TASK"}),
            ("/App/tasks", "read", {}, {"after": "open 0", "limit": 1}, {"task": "TASK"}),
        ]
        happens = {"joined": {"component": "group_chat", "kind": "joined", "participant": None, "content": {"group": GROUP}, "object": None},
                   "published": {"component": "showcase", "kind": "sent", "participant": None, "content": None, "object": "/App/showcase/1"}}
        known, expected, made = {}, {}, None
        for path, *rest in calls:
            if not rest:
                self.assertTrue(self.w.event_occurred("external event", happens[path]).entered)
                continue
            program, *given = rest
            obj = self.w.resolve(path)
            said = expected[path, program] = self.for_others(obj)[program]
            needed = {name for name, one in said.items() if one["required"]}
            for number, arguments in enumerate(given):
                arguments = {name: made if value == "TASK" else value for name, value in arguments.items()}
                with self.subTest(path, program=program, given=arguments):
                    self.assertLessEqual(needed, set(arguments))
                    for name in needed if number == 0 and "delivers" not in arguments else ():
                        with self.assertRaises(WorldError):
                            self.ask(path, program, {other: value for other, value in arguments.items() if other != name})
                    if len(needed) < len(said):  # it knows its arguments, so those it takes are known to it
                        with self.assertRaises(WorldError):
                            self.ask(path, program, arguments | {"unheard of": 1})
                    result = self.ask(path, program, arguments)
                    if (path, program, number) == ("/App/tasks", "create", 0) and made is None:
                        made = result
                known.setdefault((path, program), set()).update(arguments)
        for (path, program), names in known.items():
            with self.subTest(path, program=program):
                self.assertEqual(names, set(expected[path, program]))
        # And every kind of object was asked, for every program.
        asked = {(self.kind(path), program) for path, program in known}
        for path, obj in everything(self.w).items():
            if path.startswith("/App/") and "programs" in self.w.content(obj):
                for program, said in self.for_others(obj).items():
                    self.assertIsNotNone(said, (path, program))
                    self.assertIn((self.kind(path), program), asked)

    @staticmethod
    def kind(path):
        """Where in its component an object is."""
        steps = path.split("/")
        return steps[2], len(steps)


class ToolTests(LifeWorldCase):
    def test_a_list_has_what_the_programs_take(self):
        life = self.life()
        self.call(life, "/App/chat", "send", participant=ADA, content={"text": "hi"})
        listed = self.do(life, "list", path="/App")["objects"]
        chat = next(one["programs"] for one in listed if one["name"] == "chat")
        self.assertEqual(chat["send"].splitlines(), [
            "send(participant, content)", 'participant: {"platform": text, "account": text}',
            'content: {"text": text}, and other named fields'])
        self.assertEqual(chat["read"].splitlines()[0], "read(participant, since?, before?, limit?)")
        self.assertIsNone(chat["receive"])
        self.assertTrue(all(one["programs"]["read"] for one in listed))  # the limit is not reached
        self.assertEqual(self.do(life, "list", path="/App/chat/mail:ada")["objects"], [{"name": "1", "programs": {"read": "read()", "settle": None}}])

    def test_what_is_the_same_is_there_once_and_there_is_a_limit(self):
        life = self.life()
        folder = life.identity.workspace_dir()
        for number in range(60):
            (folder / f"{number:02}.txt").write_bytes(b"")
        files = [one["programs"] for one in self.do(life, "list", limit=200)["objects"] if one["name"].endswith(".txt")]
        self.assertEqual(len(files), 60)
        self.assertGreater(len(files[0]["write"].splitlines()), 1)
        self.assertEqual({one["write"] for one in files[1:]}, {files[0]["write"].splitlines()[0]})
        with mock.patch("harness_agent.runtime.life_world.DESCRIBED", 100):
            programs = [text for one in self.do(life, "list", path="/App")["objects"] for text in one["programs"].values()]
        self.assertLessEqual(sum(len(text or "") for text in programs), 100)
        self.assertIn(None, programs)

    def test_the_route_has_them_too(self):
        life = self.life()
        server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life)})
        view = host.world(server, {"identity": ["ada"], "path": ["/App/chat"]})
        self.assertEqual(view["programs"], ["send", "read", "receive"])
        self.assertEqual(set(view["parameters"]), {"send", "read"})
        self.assertEqual(view["parameters"]["send"]["participant"], {"required": True, "about": '{"platform": text, "account": text}'})
        self.assertEqual(host.world(server, {"identity": ["ada"]})["parameters"], {})


if __name__ == "__main__":
    unittest.main()

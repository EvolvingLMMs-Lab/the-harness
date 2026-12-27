"""What the programs of objects say that they take: native ones where they are defined, those that are source next to the
source; that every program of the App that others may call says it, and that it is what the program knows."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent import host
from harness_agent.app import AGENT, COMPONENTS
from harness_agent.app.terminal import OF_A_WAKE
from harness_agent.world import WorldError
from harness_agent.world.backends import said_to_take, takes
from harness_agent.world.programs import allows
from test_agent_app import OWNER, AppCase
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
                         {"create": ["content", "data", "name", "object", "text"], "remove": ["name"], "change_permissions": ["permissions"]})
        given = self.w.programs(file, parameters=True)
        self.assertEqual({name: sorted(one) for name, one in given.items()}, {"read": ["text"], "write": ["data", "text"], "remove": [], "read_as_text": [],
                                                                                        "change_permissions": ["permissions"]})
        given["write"]["data"]["about"] = "spoiled"  # a copy
        self.assertNotEqual(self.w.programs(file, parameters=True), given)


class AppTests(AppCase):
    def setUp(self):
        super().setUp()
        self.world_clock.now = NOW
        with self.w._changing():
            self.w._change(self.w.resolve(f"/{AGENT}"), {"programs": {"call": CALL, "wake": CALL}})
        self.w.begin()

    def ask(self, path, program, given):
        by = "wake" if program in OF_A_WAKE else "call"  # these are called only by the program of the Agent that is a wake
        return execute(self.w, self.w.resolve(f"/{AGENT}"), by, {"path": path, "program": program, "with": given})

    def for_others(self, obj):
        """What the programs of an object take that the Agent may call."""
        agent, permissions = self.w.resolve(f"/{AGENT}"), self.w._permissions(obj)
        return {name: said for name, said in self.w.programs(obj, parameters=True).items() if allows(permissions, agent, obj, name) and name != "inside"}  # what the chat or a connection contains calls it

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
            ("/App/chat", "send", {"participant": ADA, "content": text}, {"participant": ADA, "content": text, "object": "/App/chat/mail:ada"}),
            ("/App/chat", "read", {"participant": ADA}, {"participant": ADA, "before": 9} | back),
            ("/App/chat", "accounts", {}),
            ("/App/chat/mail:ada", "read", {}, {"before": 9} | back),
            ("/App/chat/mail:ada/1", "read", {}),
            ("attached",),
            ("/App/chat/mail:ada/3/attachment-1", "read", {}),
            ("/App/chat/mail:ada/3/attachment-1", "read_as_text", {}),
            ("/App/chat/mail:ada", "send", {"content": text}),
            ("/App/browser", "open", {"url": "https://example.org"}),
            ("/App/browser", "search", {"query": "rain"}),
            ("/App/browser", "subscribe", {"url": "https://example.org/feed"}, {"url": "https://example.org/feed", "title": "news"}),
            ("/App/browser", "read", {}, {"before": 2, "limit": 1}, {"page": "/App/browser/1", "start": 0}),
            ("/App/browser/1", "read", {}, {"start": 0, "limit": 5}),
            ("/App/browser/1", "describe", {}),
            ("/App/browser/https:%2F%2Fexample.org%2Ffeed", "read", {}, {"before": 2, "limit": 1}),
            ("/App/browser", "unsubscribe", {"url": "https://example.org/feed"}),
            ("/App/terminal", "request", {"command": "ls"}, {"command": "ls", "seconds": 3}),
            ("allowed",),
            ("/App/terminal", "execute", {"command": "ls"}, {"command": "ls", "seconds": 3}),
            ("/App/terminal", "read", {}, {"number": 1}, {"before": 2, "limit": 1}, {"request": 1}),
            ("/App/terminal", "model_did", {"command": "ls", "kind": "execute", "paths": [], "output": "a"},
             {"command": "ls", "kind": "execute", "paths": [], "output": "a", "exit_code": 2}),
            ("/App/terminal", "model_asks", {"command": "ls", "kind": "execute", "paths": [], "options": []}),
            ("/App/terminal", "model_asks_no_more", {"state": "cancelled"}, {"state": "cancelled", "request": 3}),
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
            ("/App/showcase/1", "read_as_text", {}),
            ("/App/showcase/1/1", "read", {}),
            ("/App/showcase", "remove", {"work": "/App/showcase/1"}),
            ("/App/tasks", "create", {"text": "a"}, task | {"attached": {"name": "b", "content": {}}},
             {"text": "a", "done_when": {"object": "/App/chat", "program": "send"}}, {"text": "a", "board": ADA}),
            ("/App/tasks", "claim", {"task": "TASK"}),
            ("/App/tasks", "create", {"text": "b", "delivers": "TASK"}),
            ("/App/tasks", "read", {}, {"after": "open 0", "limit": 1}, {"task": "TASK"}),
        ]
        file = {"type": "resource_link", "uri": "attachment:1", "name": "a.pdf"}
        happens = {"attached": {"component": "chat", "kind": "message", "participant": ADA, "content": {"blocks": [file]}, "object": None},
                   "allowed": {"component": "terminal", "kind": "allow", "participant": OWNER, "content": {"program": "execute"}, "object": None},
                   "joined": {"component": "group_chat", "kind": "joined", "participant": None, "content": {"group": GROUP}, "object": None},
                   "published": {"component": "showcase", "kind": "sent", "participant": None, "content": None, "object": "/App/showcase/1"}}
        self.asked(calls, happens)

    def test_of_what_is_connected_too(self):
        """The programs of a connection, of what is in it, and the App's own. What a package declares is declared here with what it takes."""
        text, back, about = {"text": "hi"}, {"since": NOW - 9, "limit": 5}, {"n": {"required": True, "about": "a number"}, "m": {"required": False, "about": "another"}}
        given = {"n": 1}, {"n": 1, "m": 2}
        read = {"news": 1}, {"act": 1}, {"before": 9} | back
        there = {"things": {"chat": {"in": None}}, "messages": {"send": True, "reply": True, "private": "private:", "kind": "chat"},
                 "programs": {kind: {"do": {"verb": "there.do", "effect": "change", "about": "", "takes": about}} for kind in ("", "chat", "message")}}
        S, CHAT = "/App/there", "/App/there/private:ada"
        calls = [
            ("offered",),
            ("/App/showcase/1", "request_install", {}, {"settings": {}}),
            ("/App", "request", {"program": "install"}, {"program": "install", "arguments": {"what": "there"}, "object": "/App"}),
            ("/App", "install", {"what": "there"}, {"what": "there", "title": "a", "settings": {}}),
            ("/App", "disconnect", {"connection": S}),
            ("/App", "install", {"connection": S}),
            ("there",), ("everyone",), ("said",), ("news",), ("news there",),
            ("/App", "connections", {}, {"request": 1}),
            ("/App/there", "do", *given), (CHAT, "do", *given), (f"{CHAT}/1", "do", *given),
            ("/App/there", "send", {"account": "bob", "content": text}, {"to": CHAT, "content": text}),
            ("/App/there", "begin", {"account": "eve", "content": text}, {"to": CHAT, "content": text}),
            ("/App/there", "request", {"program": "do", "arguments": {"n": 1}}, {"program": "do", "arguments": {"n": 1}, "object": CHAT}),
            ("/App/there", "read", {}, {"request": 1}, {"before": CHAT}, *read[:2]),
            (CHAT, "read", {}, *read), (CHAT, "send", {"content": text}, {"content": text, "reply_to": f"{CHAT}/1"}),
            (f"{CHAT}/1", "read", {}, {"act": 1}), (f"{CHAT}/1", "reply", {"content": text}),
            ("/App", "remove", {"connection": f"{S}-2"}),
        ]
        chat = {"in": [{"kind": "chat", "id": "private:ada", "name": "Ada"}], "person": ADA | {"platform": "there"}}
        one = {"title": "There", "kind": "connection", "body": "b", "publisher": {"platform": "a", "account": "b"},
               "installs": {"what": "there", "title": "There", "declared": there, "settings": [], "needs": []}}
        happens = {name: {"component": "there", "participant": None, "object": None} | one for name, one in {
            "offered": {"component": "showcase", "kind": "offered", "content": {"works": [one]}}, "there": {"kind": "state", "content": {"state": "connected", "account": "me"}},
            "everyone": {"kind": "admission", "participant": OWNER, "content": {"people": "everyone"}},
            "said": {"kind": "message", "participant": ADA | {"platform": "there"}, "content": chat | {"title": "Ada", "message": text}},
            "news": {"kind": "news", "content": {"in": [], "news": {"id": "1", "text": "a"}}}, "news there": {"kind": "news", "content": chat | {"news": {"id": "2", "text": "a"}}}}.items()}
        self.asked(calls, happens, "/App/there", own=True)

    def asked(self, calls, happens, below="/App", own=False):
        """These calls are made, and what comes in between happens; all that is in the arguments is known, and every program was asked."""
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
                self.assertEqual(names, set(expected[path, program]) - ({"by"} if program == "request" and "object" in expected[path, program] else set()))  # which only an object that hands one on says
        # And every kind of object was asked, for every program.
        asked = {(self.kind(path), program) for path, program in known}
        for path, obj in everything(self.w).items():
            if (path.startswith(f"{below}/") or own and path in ("/App", below)) and "programs" in self.w.content(obj):
                for program, said in self.for_others(obj).items():
                    self.assertIsNotNone(said, (path, program))
                    self.assertIn((self.kind(path), program), asked)

    @staticmethod
    def kind(path):
        """Where in its component an object is."""
        steps = path.split("/")
        return steps[2] if len(steps) > 2 else None, len(steps)


class ToolTests(LifeWorldCase):
    def test_the_route_has_them_too(self):
        life = self.life()
        server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life)})
        view = host.world(server, {"identity": ["ada"], "path": ["/App/chat"]})
        self.assertEqual(view["programs"], ["send", "read", "accounts", "receive", "inside", "admitting", "admit", "read_request", "permit"])
        self.assertEqual(set(view["parameters"]), {"send", "read", "accounts", "inside", "admit", "read_request"})
        self.assertEqual(view["parameters"]["read"]["participant"], {"required": True, "about": '{"platform": text, "account": text}'})
        self.assertEqual(host.world(server, {"identity": ["ada"]})["parameters"], {})


if __name__ == "__main__":
    unittest.main()

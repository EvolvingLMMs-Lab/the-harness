"""A path names an object from the top level or from the current location of whoever wrote it, and from nowhere else: in the `path` of a call, in its arguments, and in what a program
writes itself."""

from __future__ import annotations

import unittest

from test_world_agent_wake import ADA, call, calls_in, cause_in, one_after_another  # first: it finds the packages

from harness_agent.agent import Reply
from harness_agent.app import AGENT_STORAGE, COMPONENTS, STORAGE, InitialAgent, ObjectStore, create_initial_objects, exchanged, natives
from harness_agent.app.consent import ALLOW_ONCE
from harness_agent.app.tasks import TASKS
from harness_agent.world import EXTERNAL_EVENT, NoSuchObject, Refused
from test_agent_app import OWNER, AppCase
from test_world_agent_tick import CHAT, PROBE, TERMINAL, AgentCase, happens
from test_world_objects import execute
from test_world_programs import CALL, ProgramCase, having, source

THERE = "/App/chat/test:ada"  # `test:ada` from the chat


class AgentPathTests(AgentCase):
    """The Agent is at the chat, and a conversation is there."""

    AT = "/App/chat"
    COMPONENTS = (CHAT, TERMINAL, TASKS, PROBE)

    def setUp(self):
        super().setUp()
        self.message()
        self.settled()

    def made(self, *calls):
        """What came of these calls, which the model makes in one wake."""
        seen = []
        self.times = getattr(self, "times", 0) + 1  # another event each time, for which there is no node yet: one that grew for it would make the calls of the last time again
        kind = f"a{self.times}"

        def answer(given, stopped):
            if f"external event probe/{kind}" not in cause_in(given):
                return Reply()
            if len(calls_in(given)) == len(calls):
                seen.append(calls_in(given))
            return one_after_another(*calls)(given, stopped)

        self.stand_in.answer = answer
        self.happen(kind)
        self.settled()
        self.stand_in.answer = lambda given, stopped: Reply()
        return seen[0]

    def tasks(self):
        return self.names("/App/tasks")

    def test_what_is_at_a_location(self):
        [found, none] = self.made(call("/Agent", "adjacent_objects", path="test:ada"), call("/Agent", "adjacent_objects", path="memory"))
        self.assertEqual((found["result"]["path"], [one["name"] for one in found["result"]["objects"]]), (THERE, ["1"]))
        self.assertIn("there is no object 'memory'", none["failed"])

    def test_what_a_task_is_about(self):
        before = self.tasks()
        [made, none] = self.made(call("../tasks", "create", text="look", target="test:ada"), call("../tasks", "create", text="look", target="nobody"))
        path = made["result"]
        self.assertEqual(self.w._followed(self.w.resolve(f"{path}/target")), self.w.resolve(THERE))
        self.assertEqual(self.w.distance(self.w.resolve(path), self.w.resolve(THERE)), 1)
        self.assertIn("there is no object 'nobody'", none["failed"])
        self.assertEqual(self.tasks(), [*before, path.rpartition("/")[2]])

    def test_what_a_message_is_about(self):
        [sent, none] = self.made(call(".", "send", participant=ADA, content={"text": "this one", "about": "test:ada"}),
                                 call(".", "send", participant=ADA, content={"text": "this one", "about": "nobody"}))
        self.assertEqual(self.w._followed(self.w.resolve(f"{sent['result']}/about")), self.w.resolve(THERE))
        self.assertIn("there is no object 'nobody'", none["failed"])

    def test_what_a_link_in_a_message_leads_to(self):
        self.do("/Agent", "create", name="note.txt", content={"programs": {"read": source("return {'type': 'text', 'text': 'what it says'}")}})
        given = lambda uri: {"participant": ADA, "content": [{"type": "resource_link", "uri": uri, "name": "it"}]}
        [sent, outside, none] = self.made(call(".", "send", **given("../../note.txt")), call(".", "send", **given("https://example.com/a")), call(".", "send", **given("nobody")))
        self.assertEqual([one["text"] for one in self.content(sent["result"])["content"]["blocks"]], ["what it says"])
        self.assertEqual(self.content(outside["result"])["content"]["blocks"][0]["uri"], "https://example.com/a")
        self.assertIn("there is no object 'nobody'", none["failed"])

    def test_the_agent_goes_on_wherever_it_is(self):
        for step in ("..", "terminal"):
            self.made(call("/Agent", "move", step=step))
        self.assertEqual(self.w.path(self.w.location(self.agent)), "/App/terminal")
        records = self.content("/Agent/memory")["records"]
        [written, found, added] = self.made(call("/Agent/memory", "create", text="from the Terminal"), call("/Agent/memory", "find", kind="text", objects=["../chat"]),
                                            call("/Agent/behavior_tree", "add", kind="leaf", action={"kind": "call", "path": "../chat", "program": "read", "arguments": {"participant": ADA}},
                                                 condition=[{"item": {"what": "external event probe/b", "object": "../probe"}, "direction": "not below", "threshold": 0}]))
        self.assertEqual(written["result"].rpartition("/")[0], "/Agent/memory")
        self.assertNotIn("failed", found)
        self.assertGreater(self.content("/Agent/memory")["records"], records)
        node = self.content(added["result"])
        self.assertEqual((node["condition"][0]["item"]["object"], node["action"]["path"]), ("/App/probe", "../chat"))  # what is done is named each time anew
        tick = self.happen("b", "/App/probe")
        self.settled()
        self.assertEqual([(one["node"], one["result"]) for one in tick.result["triggered"]], [(added["result"], "success")])
        [record] = self.do("/Agent/memory", "find", node=added["result"])["records"]
        self.assertEqual([(one["path"], one["program"]) for one in record["result"]["calls"]], [("/App/chat", "read")])

    def test_a_node_does_each_time_what_is_said_from_where_the_agent_is_then(self):
        self.made(call("/Agent/behavior_tree", "add", kind="leaf", condition=happens("b"),
                       action={"kind": "call", "path": "../tasks", "program": "create", "arguments": {"text": "look", "target": "test:ada"}}))
        [node] = [one["node"] for one in self.happen("b").result["triggered"]]
        self.settled()
        self.assertEqual(self.w._followed(self.w.resolve(f"/App/tasks/{self.tasks()[-1]}/target")), self.w.resolve(THERE))
        there = self.tasks()
        self.made(call("/Agent", "move", step=".."), call("/Agent", "move", step="terminal"))
        [again, *_] = self.happen("b").result["triggered"]
        self.settled()
        self.assertEqual((again["node"], again["result"]), (node, "failure"))
        self.assertIn("there is no object 'test:ada'", again["reason"])
        self.assertEqual(self.tasks(), there)

    def test_a_program_elsewhere_is_called_without_moving(self):
        [found] = self.made(call("../terminal", "read"))
        self.assertEqual(found["result"]["commands"], [])
        self.assertEqual(self.w.path(self.w.location(self.agent)), "/App/chat")

    def test_an_object_that_is_not_there_is_no_condition(self):
        condition = happens("b")
        condition[0]["item"]["object"] = "nobody"
        [none] = self.made(call("/Agent/behavior_tree", "add", kind="leaf", condition=condition, action={"kind": "nothing"}))
        self.assertIn("there is no object 'nobody'", none["failed"])

    def test_the_model_is_told(self):
        [facts] = [entry["text"] for entry in self.stand_in.asked[0] if entry.get("kind") == "facts"]
        self.assertIn("A path that begins with / goes from the top level of the world, any other from the current location of Agent, whether it is the `path` or among the `arguments`.", facts)


class EveryObjectTests(ProgramCase):
    """The same rule for every object."""

    TOLD = source("return [me.given_path(a['path']), me.path(a['path']) if a['path'].startswith('/') else None]")

    def test_both_paths_name_the_same_object_in_the_path_and_in_the_arguments(self):
        paths = {"/a/b/c/d": ["/a/b/c/d", "d", "./d"], "/a/b/c": [".", "/a/b/c", "d/.."], "/a/b": ["..", "/a/b"], "/a/b/side": ["../side", "/a/b/side"], "/": ["../../..", "/"]}
        who = having(call=CALL, told=self.TOLD)
        with self.w.initial_state() as state:
            container = None
            for name in "abc":
                container = state.create(container, name, who)
                if name == "b":
                    state.create(container, "side", who)
            state.create(container, "d", who)
            state.create(None, "far", who)
        self.w.begin()
        for whole, written in paths.items():
            for path in written:
                with self.subTest(path, whole=whole):
                    for called in ("/a/b/side", "../side", "/far"):
                        found = execute(self.w, self.w.resolve("/a/b/c/d"), "call", {"path": called, "program": "told", "with": {"path": path}})
                        self.assertEqual(found[0], whole)
                    if whole != "/":
                        execute(self.w, self.w.resolve("/a/b/c/d"), "call", {"path": path, "program": "told", "with": {"path": "/"}})
                        self.assertEqual(list(self.w.executions())[-1].path, whole)

    def test_one_that_moved_goes_from_where_it_came_to(self):
        look = source("return [me.path('in'), me.path('x'), me.path('.'), me.path('..'), me.path(), me.components(), me.path(me.path() + '/in')]")
        with self.w.initial_state() as state:
            state.create(state.create(None, "one", having(move=source("return me.move(a['step'])"), look=look, call=CALL)), "in")
            there = state.create(state.create(None, "there"), "room")
            state.create(there, "x", having(told=self.TOLD))
        self.w.begin()
        one = self.w.resolve("/one")
        self.assertEqual(execute(self.w, one, "look", {}), [None, None, "/", "/", "/one", ["in"], "/one/in"])
        for step in ("there", "room"):
            execute(self.w, one, "move", {"step": step})
        self.assertEqual(execute(self.w, one, "look", {}), [None, "/there/room/x", "/there/room", "/there", "/one", ["in"], "/one/in"])
        self.assertEqual(execute(self.w, one, "call", {"path": "x", "program": "told", "with": {"path": "x"}})[0], "/there/room/x")
        with self.assertRaises(NoSuchObject):
            execute(self.w, one, "call", {"path": "in", "program": "told", "with": {"path": "x"}})

    def test_it_goes_from_where_the_caller_was_as_it_called(self):
        """The one that is called has the caller move before it looks at the path."""
        with self.w.initial_state() as state:
            state.create(None, "one", having(move=source("return me.move(a['step'])"), go=source("return me.call('/two', 'late', {'path': 'room'})")))
            state.create(state.create(None, "room"), "room")
            state.create(None, "two", having(late=source("me.call('/one', 'move', {'step': 'room'})\nreturn [me.given_path(a['path']), me.given_from()]")))
        self.w.begin()
        self.assertEqual(execute(self.w, self.w.resolve("/one"), "go", {}), ["/room", "/"])
        self.assertEqual(self.w.path(self.w.location(self.w.resolve("/one"))), "/room")

    def test_nobody_in_the_world_gave_it(self):
        with self.w.initial_state() as state:
            state.create(None, "a", having(told=self.TOLD))
        self.w.begin()
        self.assertEqual(execute(self.w, self.w.resolve("/a"), "told", {"path": "/a"}), ["/a", "/a"])
        with self.assertRaisesRegex(Refused, "has to begin with '/'"):
            execute(self.w, self.w.resolve("/a"), "told", {"path": "a"})


class RequestTests(AppCase):
    """The Agent asks for something at the terminal, and a participant allows it when the Agent is somewhere else."""

    AGENT = InitialAgent(lambda app: {"programs": {"call": CALL, "move": source("return me.move(a['step'])")}})

    def open(self, send=None):
        if self.w is not None:
            self.w.close()
            self.store.close()
            self.agents.close()
        self.store = ObjectStore(self.base / "world" / "app.db", natives())
        self.agents = ObjectStore(self.base / "world" / "agent.db", {})
        for store in (self.store, self.agents):
            self.addCleanup(store.close)
        self.w = self.world(attached={STORAGE: self.store}, top_level={AGENT_STORAGE: self.agents}, send=lambda number, value: self.sent.append(value))
        create_initial_objects(self.w, COMPONENTS, self.AGENT, [OWNER])

    def agent(self, path, program, /, **given):
        return execute(self.w, self.w.resolve("/Agent"), "call", {"path": path, "program": program, "with": given})

    def test_what_was_asked_for_is_what_is_done(self):
        self.w.begin()
        declared = {"what": "there", "name": "there", "title": "There", "declared": {}}
        self.assertTrue(self.w.event_occurred(EXTERNAL_EVENT, exchanged("App", "install", participant=OWNER, content=declared)).entered)
        execute(self.w, self.w.resolve("/Agent"), "move", {"step": "App"})
        self.assertEqual(self.agent(".", "request", program="disconnect", arguments={"connection": "there"}), 1)
        self.assertEqual(self.content("/App")["requests"][0]["from"], "/App")
        for step in ("chat", "..", ".."):
            execute(self.w, self.w.resolve("/Agent"), "move", {"step": step})
        occurred = self.w.event_occurred(EXTERNAL_EVENT, exchanged("App", ALLOW_ONCE, participant=OWNER, content={"request": 1}))
        self.assertTrue(occurred.entered, occurred.reason)
        self.assertEqual(self.content("/App/there")["state"], "disconnected")
        [done] = [one for one in self.w.executions() if one.program == "disconnect"]
        self.assertEqual((done.caller, done.path), (self.w.resolve("/App"), "/App"))  # who calls is the one that was asked

    def test_what_comes_from_outside_names_objects_from_the_top_level(self):
        self.w.begin()
        self.external("chat", "message", participant=ADA, content={"text": "hi"})
        path, tasks = "/App/chat/test:ada/1", self.names("/App/tasks")
        change = {"change": "reaction", "reaction": "+"}
        for wrong in ("App/chat/test:ada/1", "chat/test:ada/1", "test:ada/1", "../chat/test:ada/1"):
            with self.subTest(wrong):
                for value in (exchanged("chat", "changed", participant=ADA, object=wrong, content=change),
                              exchanged("chat", "message", participant=ADA, content={"text": "this", "about": wrong}),
                              exchanged("tasks", "create", participant=ADA, content={"text": "look", "target": wrong}),
                              exchanged("tasks", "create", participant=ADA, content={"text": "look", "assigned_to": {"object": wrong}}),
                              exchanged("tasks", "claim", participant=ADA, object=wrong),
                              exchanged("terminal", "revert", participant=OWNER, object="/a.txt", content={"files": [{"object": wrong, "data": b"a"}]}),
                              exchanged("terminal", "revert", participant=OWNER, object=wrong, content={"files": []})):
                    occurred = self.w.event_occurred(EXTERNAL_EVENT, value)
                    self.assertFalse(occurred.entered)
                    self.assertIn("has to begin with '/'", occurred.reason)
        self.assertEqual((self.names("/App/chat/test:ada"), self.names("/App/tasks")), (["1"], tasks))
        self.external("chat", "changed", participant=ADA, object=path, content=change)
        self.external("chat", "message", participant=ADA, content={"text": "this", "about": path})
        self.external("tasks", "create", participant=ADA, content={"text": "look", "target": path})
        self.assertEqual(len(self.names("/App/tasks")), len(tasks) + 1)


if __name__ == "__main__":
    unittest.main()

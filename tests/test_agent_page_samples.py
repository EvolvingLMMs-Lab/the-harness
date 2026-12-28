"""What the routes give the pages that show the behavior tree, the blackboard and the memory of an agent, in each situation the pages have to show. The model is a
`StandIn`; the lives, the service and the routes are the real ones.

What they gave is kept in `agent_page_samples.json`, by which the pages are tested (packages/app/ui/static/js/agent_pages.test.mjs). A test here fails if the routes give
something of another shape than what is kept there. To write it anew:

    HARNESS_WRITE_SAMPLES=1 python -m unittest test_agent_page_samples"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from test_life_agent import CHAT, AgentCase  # first: it finds the packages

from harness_agent.agent import Reply, situation
from harness_agent.app.consent import WITHDRAW
from harness_agent.memory.state import Identity
from harness_agent.runtime.own_tools import OwnTools
from harness_agent.world import Model
from test_life_chat import PERSON_THERE
from test_world_agent_wake import cause_in
from test_world_objects import nothing_there_at_first
from world_entries import StandIn, asked

SAMPLES = Path(__file__).with_name("agent_page_samples.json")
WRITE = bool(os.environ.get("HARNESS_WRITE_SAMPLES"))
TREE, SELECTOR = "/Agent/behavior_tree", "/Agent/behavior_tree/1"


def shape(value):
    """The names of the fields and the kinds of the values, wherever they are."""
    if isinstance(value, dict):
        return {(name, *inner) for name, one in value.items() if name not in ("arguments", "input", "came") for inner in shape(one)} or {("{}",)}
    if isinstance(value, list):
        return {("[]", *inner) for one in value for inner in shape(one)}
    return {("number" if type(value) in (int, float) else type(value).__name__,)}


class SampleTests(AgentCase):
    def setUp(self):
        at_first = nothing_there_at_first()  # what is there arrives when the Agent goes there
        at_first.start()
        self.addCleanup(at_first.stop)
        # The model does something for what a new world has to begin with, so there are nodes that wake it for several things.
        begins = StandIn.__init__

        def does_something(stand_in, life):
            begins(stand_in, life)
            stand_in.answer = lambda context, _call, _stopped: Reply([] if any(entry["from"] == "call" for entry in context) else [asked("/Agent/memory", "create", text="Something is here")])

        with mock.patch.object(StandIn, "__init__", does_something):
            super().setUp()
        for life in (self.ada, self.bo):
            life.given_ask.answer = lambda _context, _call, _stopped: Reply()

    def kept(self, name, **given):
        """What was given in a situation is as it is kept, but for the numbers, the times and how much there is of it."""
        given = json.loads(json.dumps(given).replace(json.dumps(str(self.root))[1:-1], "/work"))
        for one in given.values():
            one.pop("identity", None)
        samples = json.loads(SAMPLES.read_text(encoding="utf-8")) if SAMPLES.exists() else {}
        if WRITE:
            samples[name] = given
            SAMPLES.write_text(json.dumps(samples, ensure_ascii=False, indent=1, sort_keys=False) + "\n", encoding="utf-8", newline="\n")
        self.assertEqual({page: shape(one) for page, one in given.items()}, {page: shape(one) for page, one in samples[name].items()})

    def when(self, **does):
        """What the model does in a wake that is caused by something whose name has one of these words: these calls, one execution after another."""
        def answer(context, _call, _stopped):
            done, cause = sum(entry["from"] == "call" for entry in context), cause_in(context)
            return Reply(next((calls[done:done + 1] for word, calls in does.items() if word in cause), []))

        self.ada.given_ask.answer = answer

    def shown(self):
        return {route: self.ask(route) for route in ("behavior_tree", "blackboard", "memory")}

    def came(self):
        """What the last tick was for, as the page of the blackboard marks it."""
        shown = self.ask("blackboard")
        return [(shown["items"][number]["what"], shown["items"][number]["object"]) for number in shown["came"]]

    def test_at_the_beginning(self):
        Identity("cy")
        with mock.patch.object(Model, "begin", return_value=None):  # nothing grows from what a new world has to begin with
            cy = self.service.life("cy")
            self.settled(cy)
        tree = self.ask("behavior_tree", identity="cy")
        self.assertEqual([(one["node"], (one.get("action") or {}).get("kind")) for one in tree["nodes"]], [(SELECTOR, None), (f"{SELECTOR}/2", "nothing"), (f"{SELECTOR}/1", "wake")])
        self.assertEqual((tree["rewrites"], [one for one in tree["nodes"] if "rewritten" in one]), (0, []))
        self.kept("beginning", behavior_tree=tree)

    def test_several_that_came_together(self):
        """The Agent goes where it receives what the App contains."""
        self.when(message=[asked("/Agent", "move", step="App")], signal=[asked("/Agent/memory", "create", text="They came together")])
        self.say("look around")
        self.settled(self.ada)
        shown = self.shown()
        groups = [one for one in shown["behavior_tree"]["nodes"] if len(judged(one).get("any", ())) > 3]
        self.assertEqual(len(groups), 2)  # for what came to a new world, and for what is received there
        for group in groups:
            writers = [one for one in shown["behavior_tree"]["nodes"] if one["node"].startswith(group["node"][:-1] + "1/")]
            self.assertEqual(judged(group)["any"], [judged(one) for one in writers])
        self.assertEqual(sorted(self.came()), [(situation.ARRIVED, f"/App/tasks/{number}") for number in range(1, 9)])  # the last tick was for these, and one before it for the rest
        record = next(one for one in shown["memory"]["records"] if len(one.get("cause", {}).get("each", ())) > 8)
        self.assertEqual((record["cause"]["what"], record["cause"]["object"]), (situation.ARRIVED, None))
        self.kept("together", **shown)

    def test_a_tree_that_was_rewritten(self):
        self.when(message=[asked("/Agent", "move", step="App"), asked("/Agent/memory", "create", text="Good evening")])  # what it receives there has a node, which is triggered
        self.say("good evening")
        self.settled(self.ada)
        gone = next(one["node"] for one in self.ask("behavior_tree")["nodes"] if (judged(one) or {}).get("object") == "/App/tasks/1").rpartition("/1/1")[0]
        several = {"any": [{"what": "external event chat/message", "in": f"{CHAT}/harness:@user"}, {"what": "signal that arrived", "object": CHAT},
                           {"what": "signal that arrived", "object": "/App/calendar"}, {"what": "external event probe/a"}]}
        self.when(message=[
            asked(TREE, "add", kind="leaf", condition=[{"item": several, "direction": "not below", "threshold": 40}, {"item": {"what": "time of day"}, "direction": "not below", "threshold": 22.5}],
                  action={"kind": "nothing"}, position=0),
            asked(TREE, "change", node=f"{SELECTOR}/2", action={"kind": "call", "path": "/Agent/memory", "program": "create", "arguments": {"text": "I did that"}}),
            asked(TREE, "remove", node=gone)])
        self.say("do not wake for me at night")
        self.settled(self.ada)
        shown = self.shown()
        nodes = {one["node"]: one for one in shown["behavior_tree"]["nodes"]}
        self.assertEqual((shown["behavior_tree"]["rewrites"], nodes[f"{SELECTOR}/2"]["rewritten"] > 0, "rewritten" in nodes[f"{SELECTOR}/1"]), (3, True, False))
        self.assertEqual([one["kind"] for path, one in nodes.items() if "rewritten" in one and path != f"{SELECTOR}/2"], ["leaf"])
        self.assertNotIn(gone, nodes)
        self.assertTrue([one for one in shown["memory"]["records"] if str(one.get("node")).startswith(gone)])
        self.kept("rewritten", **shown)

    def test_what_the_agent_does_in_a_wake_in_progress(self):
        self.when(message=[asked("/App/tasks", "create", text="Water the plants")])
        self.say("remember the plants")
        self.settled(self.ada)
        self.assertEqual([what for what, _ in self.came()], [situation.OWN])
        shown = self.shown()
        self.assertEqual(shown["memory"]["records"][0]["node"], f"{SELECTOR}/2")
        self.kept("own", **shown)

    def test_an_external_agent_with_tools_of_its_own(self):
        """One reads, writes a file, has a command executed that fails, and asks for a permission that nobody answers."""
        folder = self.ada.identity.world_directory

        def told(id, kind, title, paths=(), **outcome):
            return {"id": id, "kind": kind, "title": title, "paths": list(map(str, paths)), "input": None, "output": ""} | outcome

        def answer(context, call, _stopped):
            if "message" not in cause_in(context):
                return Reply()
            own = OwnTools(call, folder)
            own.did(told("1", "read", "Read notes.md", [folder / "notes.md"], output="# Notes\n\n- <b>one</b>\n- two", input={"file_path": "notes.md"}))
            call(asked("/Agent/memory", "create", text="There are notes"))
            (folder / "plan.md").write_text("a plan", encoding="utf-8")
            own.did(told("2", "edit", "Edit files", [folder / "plan.md", folder / "notes.md"]))
            own.did(told("3", "execute", "python -m unittest", output="Ran 3 tests in 0.1s\n\nOK\n" + "." * 5000, input={"command": "python -m unittest"}))
            own.did(told("4", "execute", "false", failed="exit code 1", input={"command": "false"}))
            asks = told("5", "execute", "npm install", input={"command": "npm install"})
            own.permit(asks, [{"optionId": "yes", "name": "Yes", "kind": "allow_once"}, {"optionId": "no", "name": "No", "kind": "reject_once"}], 0.2)
            call({"path": None, "program": None, "arguments": "{", "failed": "the arguments of the tool are no JSON"})
            return Reply(text="done")

        self.ada.given_ask.answer = answer
        self.enters(self.ada, "terminal", WITHDRAW, participant=PERSON_THERE, object="/App/terminal", content={"program": "execute"})  # it is asked first
        self.say("test it")
        self.settled(self.ada)
        memory = self.ask("memory")
        record = next(one for one in memory["records"] if any("own_tool" in made for made in (one.get("result") or {}).get("calls", ())))
        calls = record["result"]["calls"]
        self.assertEqual([one.get("own_tool", one.get("program")) for one in calls], ["read", "create", "edit", "execute", "execute", "execute", None])
        self.assertRegex(calls[5]["failed"], "^nobody answered in 0.2 seconds")
        self.kept("external", memory=memory)

    def test_what_an_earlier_version_left(self):
        """One item of the situation was said to have caused the tick, and a judgment could say of an item that it had to be that."""
        self.say("hi")
        self.settled(self.ada)
        items = [situation.item("signal received", 41.5, "/App/tasks"), situation.item(situation.ARRIVED, 60.25, CHAT), situation.item(situation.ARRIVED, 70.5, "/App/calendar"),
                 situation.item("clock", 1_766_600_000.0)]
        with self.ada._world_lock, self.ada.world._changing():
            world = self.ada.world
            board, memory, node = map(world.resolve, ("/Agent/blackboard", "/Agent/memory", f"{SELECTOR}/2"))
            world._change(board, world.content(board) | {"items": items, "cause": 1})
            last = world.resolve(f"/Agent/memory/{world.content(memory)['records']}")
            world._change(last, world.content(last) | {"situation": {"items": items, "cause": 1}})
            own = world.content(node)
            world._change(node, own | {"condition": [own["condition"][0] | {"item": {"what": situation.ARRIVED, "object": CHAT, "cause": True}}]})
        shown = self.shown()
        self.assertEqual(self.came(), [(situation.ARRIVED, CHAT)])
        self.assertEqual(shown["memory"]["records"][0]["cause"], items[1])
        self.kept("earlier", **shown)


def judged(node):
    """The item of the first judgment of a node."""
    item = (node["condition"] or [{}])[0].get("item")
    return item if isinstance(item, dict) else {}


del AgentCase

if __name__ == "__main__":
    unittest.main()

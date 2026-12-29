"""A participant has the behavior tree of an agent rewritten: what is done outside the world comes to the App as an external event, the App calls the tree and says for whom, and the tree looks at what the
Agent said of that. The lives, the service and the routes are the real ones, and a `StandIn` takes the place of the model."""

from __future__ import annotations

import unittest

from test_life_agent import AgentCase  # first: it finds the packages

from harness_agent.app import exchanged
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.world import WorldError
from test_life_world import until

TREE, SELECTOR = "/Agent/behavior_tree", "/Agent/behavior_tree/1"
LAST = f"{SELECTOR}/1"  # the node that wakes the model for what no other handles
EVE = {"platform": "test", "account": "eve"}
NODE = {"kind": "leaf", "condition": [{"item": {"what": "external event App/nothing_yet"}, "direction": "not below", "threshold": 40}], "action": {"kind": "nothing"}}
ALL = ["add", "change", "remove"]


class RewriteCase(AgentCase):
    def setUp(self):
        super().setUp()
        self.settled(self.ada)

    def asked(self, program, *, identity="ada", **arguments):
        """The person at a frontend has it done, as every frontend can."""
        return self.ask("exchange", identity=identity, component="App", kind="behavior_tree", content={"program": program, "arguments": arguments})

    def by(self, participant, program, **arguments):
        return self.ada.world_event(exchanged("App", "behavior_tree", participant=participant, content={"program": program, "arguments": arguments}), wait=20)

    def nodes(self):
        return {one["node"]: one for one in self.ask("behavior_tree")["nodes"]}

    def allowed(self):
        return self.ask("behavior_tree")["allowed"]

    def refused(self, said, why):
        """It did not enter, and the reason is told."""
        self.assertFalse(said["entered"])
        self.assertRegex(said["reason"], why)

    def told(self):
        """What the App gave of the last of these events."""
        return [one for one in self.records(self.ada) if (one.path, one.program) == ("/App", "receive")][-1].result

    def added(self):
        self.assertEqual(self.asked("add", **NODE), {"identity": "ada", "entered": True, "reason": None})
        return self.told()["node"]


class PersonTests(RewriteCase):
    def test_a_node_is_added_changed_and_removed(self):
        node = self.added()
        self.assertEqual(self.told(), {"participant": PERSON, "kind": "behavior_tree", "object": node, "program": "add", "node": node, "component": "App"})
        self.assertEqual((self.nodes()[node]["action"], self.nodes()[node]["condition"][0]["item"]["what"]), ({"kind": "nothing"}, "external event App/nothing_yet"))
        call = {"kind": "call", "path": "/Agent/memory", "program": "create", "arguments": {"text": "They changed it"}}
        self.assertTrue(self.asked("change", node=node, action=call)["entered"])
        self.assertEqual((self.nodes()[node]["action"], self.told()["object"]), (call, node))
        self.assertTrue(self.asked("remove", node=node)["entered"])
        self.assertNotIn(node, self.nodes())
        self.assertEqual({name: self.told()[name] for name in ("object", "program", "node")}, {"object": None, "program": "remove", "node": node})
        self.settled(self.ada)

        # From the records it is found who had each done: the event is of the participant, and the App called the tree for them.
        of_the_tree = [one for one in self.records(self.ada) if one.path == TREE and one.program in ALL]
        self.assertEqual([one.program for one in of_the_tree], ALL)
        received = {one.number: one for one in self.records(self.ada) if (one.path, one.program) == ("/App", "receive")}
        for one in of_the_tree:
            with self.subTest(one.program):
                self.assertEqual((one.arguments["participant"], one.caller.id, received[one.cause.number].arguments["value"]["participant"]), (PERSON, self.ada.world.resolve("/App").id, PERSON))
        changes = [one for one in self.ask("behavior_tree_changes")["changes"] if one["program"] in ALL]
        self.assertEqual([(one["program"], one["given"]["participant"]) for one in changes], [(program, PERSON) for program in reversed(ALL)])

        # The Agent is told of it as of all that happens.
        events = [each["value"] for one in self.records(self.ada, program="tick") for each in one.arguments.get("events", []) if each["event"] == "external event"]
        self.assertEqual([one["program"] for one in events if one["kind"] == "behavior_tree"], ALL)

    def test_what_is_refused_says_why(self):
        node = self.added()
        before = self.content(self.ada, TREE), {path: one["action"] if "action" in one else one["children"] for path, one in self.nodes().items()}
        for why, asked in (("there would be no node that handles what no other does", lambda: self.asked("remove", node=LAST)),
                           ("contains no such node", lambda: self.asked("change", node=f"{SELECTOR}/99", action={"kind": "nothing"})),
                           ("`lasts` is a number or null, above 0, not \"an hour\"", lambda: self.asked("change", node=node, action={
                               "kind": "call", "path": "/App/calendar", "program": "create", "arguments": {"text": "tea", "time": 2_000_000_000, "lasts": "an hour"}})),
                           ("has to begin with '/'", lambda: self.asked("remove", node=node.lstrip("/"))),
                           ("does not let", lambda: self.asked("permit", permissions={"add": {"*": True}})),
                           ("does not let", lambda: self.asked("grow", nodes=[])),
                           ("for whom it is done is not among them", lambda: self.asked("remove", node=node, participant=EVE)),
                           ("no more than", lambda: self.ask("exchange", component="App", kind="behavior_tree", content={"program": "remove", "arguments": {"node": node}, "by": EVE}))):
            with self.subTest(why):
                self.refused(asked(), why)
        self.assertEqual((self.content(self.ada, TREE), {path: one["action"] if "action" in one else one["children"] for path, one in self.nodes().items()}), before)

    def test_whether_it_is_done_and_for_whom_is_for_the_agent_to_say(self):
        node, person = self.added(), f"{PERSON['platform']}:{PERSON['account']}"
        change = {"node": node, "action": {"kind": "nothing"}}
        self.assertEqual(self.allowed(), ALL)
        self.call(self.ada, TREE, "permit", participants={"change": {person: False}})
        self.assertEqual(self.allowed(), ["add", "remove"])
        self.refused(self.asked("change", **change), f"does not let {person} have it do 'change'")
        self.assertTrue(self.by(EVE, "change", **change).entered)
        self.call(self.ada, TREE, "permit", participants={"change": {person: True, "*": False}})
        self.assertEqual(self.allowed(), ALL)
        self.assertTrue(self.asked("change", **change)["entered"])
        self.assertRegex(self.by(EVE, "change", **change).reason, "does not let test:eve")
        self.call(self.ada, TREE, "permit", permissions={"remove": {"/App": False}, "add": {"*": False}})
        self.assertEqual(self.allowed(), ["change"])
        self.refused(self.asked("remove", node=node), "does not let '/App' call 'remove'")
        self.refused(self.asked("add", **NODE), "does not let '/App' call 'add'")
        self.assertIn(node, self.nodes())
        self.call(self.ada, TREE, "remove", node=node)

    def test_another_agent_goes_the_same_way(self):
        bo = {"platform": "harness", "account": "bo"}
        occurred = self.service.exchange.event("bo", "ada", "App", "behavior_tree", content={"program": "add", "arguments": NODE})
        self.assertTrue(occurred.entered, occurred.reason)
        self.assertEqual(self.told()["participant"], bo)
        self.call(self.ada, TREE, "permit", participants={"add": {"harness:bo": False}})
        self.assertRegex(self.service.exchange.event("bo", "ada", "App", "behavior_tree", content={"program": "add", "arguments": NODE}).reason, "does not let harness:bo")
        self.assertEqual(self.allowed(), ALL)

    def test_no_node_is_changed_but_by_the_tree(self):
        node = self.added()
        go = {"programs": {"go": "def run(me, arguments):\n    return me.call(arguments['path'], arguments['program'], arguments['given'])"}}
        self.call(self.ada, "/Agent", "create", name="tool", content=go)
        before = self.content(self.ada, node)
        for program, given in (("change", {"fields": {"kind": "leaf", "condition": [], "action": {"kind": "nothing"}}, "time": 0}), ("determine", {"condition": []}), ("insert", {}), ("split", {}), ("remove", {"name": "1"})):
            with self.subTest(program), self.assertRaisesRegex(WorldError, "does not let"):
                self.call(self.ada, "/tool", "go", path=node, program=program, given=given)
        self.assertEqual(self.content(self.ada, node), before)

    def test_a_node_is_moved_by_who_does_not_know_all_the_others(self):
        """What was added since they read the tree stays, also if both wait for a stopped world."""
        first, second = self.added(), self.added()
        names = lambda: [f"{SELECTOR}/{name}" for name in self.nodes()[SELECTOR]["children"]]
        seen = names()
        self.ada.pause()
        self.assertTrue(until(lambda: self.ada._world_stopped))
        self.refused(self.asked("add", **NODE), "this enters when it goes on")
        self.refused(self.asked("change", node=second, before=first), "this enters when it goes on")
        self.assertEqual(names(), seen)
        self.ada.resume()
        self.assertTrue(until(lambda: names().index(second) < names().index(first)))
        self.settled(self.ada)
        given = [one["nodes"][0] for one in self.ask("behavior_tree_changes")["changes"] if one["program"] == "add"]
        self.assertEqual((len(given), given[1:]), (3, [second, first]))
        self.assertIn(given[0], names())  # and what grew meanwhile is there too
        self.assertEqual([one for one in names() if one in seen], [each for one in seen if one != second for each in ([second, first] if one == first else [one])])
        self.assertEqual({name: self.told()[name] for name in ("object", "program", "node")}, {"object": second, "program": "change", "node": second})
        change = next(one for one in self.ask("behavior_tree_changes")["changes"] if one["program"] == "change")
        self.assertEqual((change["program"], change["nodes"], change["given"]), ("change", [second], {"node": second, "before": first, "participant": PERSON}))
        self.refused(self.asked("change", node=second, before=None), "there would be no node that handles what no other does")
        self.assertTrue(self.asked("remove", node=first)["entered"])
        self.refused(self.asked("change", node=second, before=first), "beside")  # it is gone since they read the tree

    def test_a_new_node_is_beside_the_one_it_was_put_by(self):
        """Also if there are fewer nodes when a stopped world goes on, so that the number it had there is no longer one."""
        gone = self.added()
        last = f"{SELECTOR}/{self.nodes()[SELECTOR]['children'][-1]}"
        self.ada.pause()
        self.assertTrue(until(lambda: self.ada._world_stopped))
        self.refused(self.asked("remove", node=gone), "this enters when it goes on")
        self.refused(self.asked("add", **NODE, before=last), "this enters when it goes on")
        self.ada.resume()
        added = lambda: [one for one in self.ask("behavior_tree_changes")["changes"] if one["program"] == "add"]
        self.assertTrue(until(lambda: len(added()) == 2))
        self.settled(self.ada)
        [new], given = added()[0]["nodes"], added()[0]["given"]
        names = [f"{SELECTOR}/{name}" for name in self.nodes()[SELECTOR]["children"]]
        self.assertEqual((given["before"], gone in names, new in names, names[-1]), (last, False, True, last))

    def test_with_a_stopped_world_it_waits(self):
        self.ada.pause()
        self.assertTrue(until(lambda: self.ada._world_stopped))
        before = self.nodes()
        self.refused(self.asked("add", **NODE), "this enters when it goes on")
        self.assertEqual(set(self.nodes()), set(before))
        self.ada.resume()
        self.assertTrue(until(lambda: len(self.nodes()) > len(before)))


del AgentCase, RewriteCase


if __name__ == "__main__":
    unittest.main()

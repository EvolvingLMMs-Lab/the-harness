"""How the behavior tree of the Agent changes by itself (harness_agent.agent): the nodes that grow from wakes, whether the model was due to be
woken, the split of a node, and the records of all this. Nothing here depends on how thresholds are computed, and to show that, all of it
is also done with another way to compute them."""

from __future__ import annotations

import itertools
import random
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness.sdk import Preempted
from harness_agent.agent import AgentExecutions, Reply, behavior_tree, executions, growth, initial, nodes, situation, thresholds
from harness_agent.agent.behavior_tree import STEPS
from harness_agent.agent.records import Records, did
from harness_agent.agent.tick import handler, read_tree, reaches
from harness_agent.app import ANYONE, exchanged, having
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, signals
from said import words
from test_world_agent_tick import ADA, DEEP, FIRST, AgentCase, happens, judged, leaf, of_most
from test_world_agent_wake import BOB, call, calls_in, cause_in, one_after_another
from test_world_objects import execute
from test_world_programs import source

LAST = FIRST + "/1"  # the node that wakes the model for what no other handles
NOTHING = {"kind": "nothing"}


class GrowthCase(AgentCase):
    def setUp(self):
        """At the end of each wake in which the model began, each thing that came is handled by another node than the last, and no node that grew wakes the model."""
        conclude = AgentExecutions._conclude

        def concluded(go, wake):
            def not_handled():
                tree, now = go._tree(wake.execution), wake.tick.situation  # a test can have several worlds
                return [one for one in situation.came(now) if handler(tree, situation.alone(now, one)) is None]

            with go._changing:
                before = not_handled()
                conclude(go, wake)
                # A wake that was not due makes the node that handled it harder to trigger after that, but then nothing was left before.
                if wake.executed and (left := not_handled() if wake.due else before and not_handled()):
                    self.not_handled.append((wake.node, left))
                self.not_handled += [path for path in wake.grown or () if any(node.path == path and node.wakes for node in go._tree(wake.execution).each())]

        self.not_handled = []
        concluding = mock.patch.object(AgentExecutions, "_conclude", concluded)
        concluding.start()
        self.addCleanup(concluding.stop)
        self.addCleanup(lambda: self.assertEqual(self.not_handled, []))
        super().setUp()

    def as_of_an_earlier_version(self):
        """The world has not been brought up to the present version."""
        with self.w._changing():
            self.w._change(self.agent, {name: value for name, value in self.w.content(self.agent).items() if name != initial.BROUGHT})
            if "2" in self.names(FIRST) and self.is_of_own_doings(FIRST + "/2"):
                own = self.content(FIRST)
                self.w._change(self.w.resolve(FIRST), own | {"children": [name for name in own["children"] if name != "2"]})
                self.w._remove(self.w.resolve(FIRST + "/2"))

    def is_of_own_doings(self, path):
        """Whether it is the node that a tree begins with for what a wake in progress brings about (test_world_agent_own_doings)."""
        return [one["item"] for one in self.content(path)["condition"]] == [{"what": situation.OWN, "object": None}]

    def children(self):
        """All nodes of the Selector but that for what a wake in progress brings about."""
        return [path for name in self.content(FIRST)["children"] if not self.is_of_own_doings(path := f"{FIRST}/{name}")]

    def grew(self, wake=None):
        """The one node that grew from a wake, the last one if none is given; None if none did."""
        grown = (self.ended[-1] if wake is None else wake).grown
        self.assertLessEqual(len(grown), 1)
        return grown[0] if grown else None

    def parts(self, path):
        return [f"{path}/{name}" for name in self.content(path).get("children", ())]

    def action(self, path):
        return self.content(path)["action"]["kind"]

    def named(self, path):
        return [one["item"] for one in self.content(path)["condition"]]

    def items(self, path):
        """What a node is for, without the ids of the objects."""
        return [one if one == nodes.CAUSE else {name: value for name, value in one.items() if name != "id"} for one in self.named(path)]

    def threshold(self, path, number=0):
        """As it is now, computed up to now."""
        root = read_tree(self.w, self.w.resolve("/Agent/behavior_tree"))
        [node] = [one for one in root.each() if one.path == path]
        return node.condition[number]["threshold"]

    def easier(self, path, before):
        """Whether the first judgment of a node, a value that is not below the threshold, is easier to hold than with a threshold before."""
        return self.threshold(path) < before

    def signal_of(self, path):
        """The signal of an object of the App arrives, as it moves out of the App or back. Gives the leaves that are triggered."""
        obj, before = self.w.resolve(path), self.last()
        with self.w._changing():
            self.w._move(obj, "App" if self.w.location(obj) is None else "..")
        self.w.begin()
        self.settled()
        [tick] = self.ticks(before)
        return self.triggered(tick)

    def triggered(self, tick):
        """The nodes that were triggered but for the leaves that only wrote to a context."""
        [record] = self.w.executions(tick.number - 1, limit=1)
        return [one["node"] for one in record.result["triggered"] if not nodes.only_writes(self.content(one["node"]))]

    def happened(self, kind, object=None):
        tick = self.happen(kind, object)
        self.settled()
        return self.triggered(tick)

    def said(self, text="hi", participant=ADA):
        tick = self.message(text, participant)
        self.settled()
        return self.triggered(tick)

    def records(self):
        return [self.content(f"/Agent/memory/{number}") for number in range(1, self.content("/Agent/memory")["records"] + 1)]


class GrowthTests(GrowthCase):
    AT = FAR = "/a"

    def test_a_situation_for_which_the_model_does_nothing_is_handled_without_it_from_then_on(self):
        self.stand_in.asked.clear()
        there = self.children()
        self.assertEqual(self.signal_of("/App/terminal"), [LAST])
        [grown] = set(self.children()) - set(there)
        self.assertEqual((self.children()[-1], self.items(grown), self.content(grown)["action"]),
                         (LAST, [{"what": "signal that arrived", "object": "/App/terminal"}], NOTHING))
        self.assertEqual((self.ended[-1].due, self.grew(), self.ended[-1].changed, len(self.stand_in.asked)), (True, grown, [], 1))
        records = len(self.records())
        for _ in range(3):
            self.assertEqual(self.signal_of("/App/terminal"), [grown])
        self.assertEqual((len(self.stand_in.asked), len(self.records()) - records, self.records()[-1]["node"]), (1, 3, grown))
        self.assertEqual(self.signal_of("/App/browser"), [LAST])  # it does not take the signal of whatever object
        self.assertEqual(len(self.stand_in.asked), 2)

    def test_what_another_node_handles_does_not_grow_again_and_the_model_was_not_due(self):
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answer(_given, _stopped):
            if not asked.is_set():
                asked.set()
                release.wait(20)
            return Reply()

        self.stand_in.answer = answer
        self.happen("a")
        self.assertTrue(asked.wait(20))
        [first] = self.go.wakes
        self.happen("a")
        [second] = set(self.go.wakes) - {first} or [self.ended[-1]]
        self.assertTrue(self.go.wait(second, 20))
        there, before = self.children(), self.threshold(LAST)
        self.assertEqual((second.due, self.grew(second) in there), (True, True))
        release.set()
        self.settled()
        self.assertEqual((self.children(), first.due, self.grew(first)), (there, False, None))
        self.assertGreater(self.threshold(LAST), before)
        self.assertEqual([one["result"]["due"] for one in self.records()[-2:]], [False, True])

    def test_the_model_adds_the_node_itself(self):
        self.stand_in.answer = one_after_another({"path": "/Agent/behavior_tree", "program": "add", "arguments": leaf("ok", "own", happens("a"))})
        there = self.children()
        self.happened("a")
        self.assertEqual((len(self.children()), self.grew(), self.ended[-1].due), (len(there) + 1, None, True))
        self.assertEqual(len(self.happened("a")), 1)
        self.assertEqual(self.log(), ["own"])

    def there_are(self, *paths):
        with self.w._changing():
            for path in paths:
                container, _, name = path.rpartition("/")
                self.w._create(self.w.resolve(container) if container else None, name, {})
        self.w.begin()  # their signals arrive now, and not with what comes next
        self.settled()

    def acts(self, *calls):
        self.stand_in.answer = lambda given, _stopped: Reply([] if calls_in(given) or "external event" not in cause_in(given) else calls)

    def test_what_grows_is_for_the_one_object_however_new_that_is_and_whatever_the_node_does(self):
        for calls, action in (((), "nothing"), ((call("/App/probe", "ok", n=1),), "call")):
            for place in ("", "/App/probe"):
                with self.subTest(action, place=place):
                    self.there_are(f"{place}/old")
                    self.world_clock.now += 3600
                    self.there_are(f"{place}/new", f"{place}/also")
                    self.acts(*calls)
                    self.assertEqual(self.happened("a", f"{place}/new"), [LAST])
                    grown = self.grew()
                    self.assertEqual((self.named(grown), self.action(grown)),
                                     ([{"what": "external event probe/a", "object": f"{place}/new", "id": self.w.resolve(f"{place}/new").id}], action))
                    self.assertEqual(self.happened("a", f"{place}/new"), [grown])
                    for other in (f"{place}/also", f"{place}/old", *([place] if place else [])):
                        self.assertEqual(self.happened("a", other), [LAST], other)
                    self.doCleanups()
                    self.setUp()

    def test_it_is_written_the_same_whenever_the_object_was_created(self):
        self.acts(call("/App/probe", "ok", n=1))
        self.there_are("/App/probe/one")
        found = []
        for seconds, kind in ((1, "a"), (86400, "b")):
            self.world_clock.now += seconds
            self.assertEqual(self.happened(kind, "/App/probe/one"), [LAST])
            found.append([one | {"what": None} for one in self.named(self.grew())])
        self.assertEqual(found[0], found[1])

    def test_what_is_about_no_object_is_another_thing_than_what_is_about_one(self):
        for calls, action in (((), "nothing"), ((call("/App/probe", "ok", n=1),), "call")):
            with self.subTest(action):
                self.acts(*calls)
                self.assertEqual(self.happened("a"), [LAST])
                grown = self.grew()
                self.assertEqual((self.named(grown), self.action(grown)), ([{"what": "external event probe/a", "no_object": True}], action))
                self.assertEqual((self.happened("a"), self.happened("a", "/App/terminal")), ([grown], [LAST]))
                own = self.add({"kind": "leaf", "condition": happens("b"), "action": NOTHING})  # what the model adds can be for whatever it is about
                self.assertEqual((self.happened("b"), self.happened("b", "/App/terminal")), ([own], [own]))
                self.doCleanups()
                self.setUp()

    def test_another_object_at_the_same_path_is_another_one(self):
        path = "/App/probe/r"
        for calls in ((), (call("/App/probe", "ok", n=1),)):
            with self.subTest(calls):
                self.there_are(path)
                self.acts(*calls)
                self.assertEqual(self.happened("a", path), [LAST])
                grown = self.grew()
                own = self.add({"kind": "leaf", "condition": judged("external event probe/b", path), "action": NOTHING})
                with self.w._changing():
                    self.w._change(self.w.resolve(path), {"text": "other content"})
                self.assertEqual((self.happened("a", path), self.happened("b", path)), ([grown], [own]))
                with self.w._changing():
                    self.w._remove(self.w.resolve(path))
                self.there_are(path)
                self.assertEqual((self.happened("a", path), self.happened("b", path)), ([LAST], [own]))  # what the model adds goes by the path
                again = next(wake for wake in reversed(self.ended) if wake.node == LAST)
                self.assertEqual(self.happened("a", path), [self.grew(again)])
                self.doCleanups()
                self.setUp()

    def test_the_model_can_name_an_object_by_its_id_or_none(self):
        self.there_are("/App/probe/r")
        id = self.w.resolve("/App/probe/r").id
        nothing = lambda **item: {"kind": "leaf", "condition": [{"item": {"what": "external event probe/a"} | item, "direction": "not below", "threshold": 0}], "action": NOTHING}
        for item in ({"no_object": True, "object": "/App"}, {"no_object": 1}, {"no_object": True, "what": "clock"}, {"id": id}, {"id": id, "in": "/App"}, {"id": 3, "object": "/App"},
                     {"id": id, "object": "/App", "what": "signal received"}):
            with self.subTest(item), self.assertRaises(Exception):
                self.add(nothing(**item))
        none, one = self.add(nothing(no_object=True)), self.add(nothing(object="/App/probe/r", id=id))
        self.assertEqual((self.happened("a"), self.happened("a", "/App/probe/r"), self.happened("a", "/App/probe")), ([none], [one], [LAST]))

    def removed_in_its_wake(self, lasts, meanwhile=lambda: None):
        """A node that judges the remaining quota wakes the model, which removes it in a wake that lasts so many seconds. Gives the node that grows from that, and the wake."""
        node = self.add({"kind": "leaf", "condition": judged("remaining quota", threshold=50), "action": self.content(LAST)["action"]})
        self.assertEqual(self.happened("before"), [node])  # it holds for this too

        def answer(given, _stopped):
            if "external event" in cause_in(given):
                return Reply()
            if not calls_in(given):
                return Reply([call("/Agent/behavior_tree", "remove", node=node)])
            self.world_clock.now += lasts / 2
            meanwhile()
            self.world_clock.now += lasts / 2
            return Reply()

        self.stand_in.answer = answer
        self.world_clock.now += 60
        self.clock()
        [wake] = [one for one in self.ended if one.node == node and not situation.came(one.tick.situation)]
        grown = self.grew(wake)
        self.assertEqual((grown in self.children(), wake.due, self.content(grown)["action"], self.items(grown)[0]), (True, True, NOTHING, {"what": "remaining quota", "object": None}))
        return grown, wake

    def clock(self):
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()

    def test_the_model_removes_the_node_that_woke_it_when_nothing_came(self):
        for lasts in (0.2, 20):
            with self.subTest(lasts):
                grown, wake = self.removed_in_its_wake(lasts)
                condition = self.content(grown)["condition"]
                [before] = [one["situation"] for one in self.records() if "before" in str(one["situation"])]
                self.assertEqual([nodes.holds(condition, one) for one in (wake.tick.situation, before)], [True, False])
                # That there is as much of the quota as then is no reason to do nothing for what comes later, however soon it does.
                self.world_clock.now += 0.3
                self.assertEqual(self.happened("a"), [LAST])
                records, asked = len(self.records()), len(self.stand_in.asked)
                for _ in range(5):
                    self.world_clock.now += initial.CLOCK_INTERVAL
                    self.clock()
                self.assertEqual((len(self.records()), len(self.stand_in.asked), self.content(grown)["condition"]), (records, asked, condition))
                self.doCleanups()
                self.setUp()

    def test_what_came_in_the_wake_in_which_it_is_removed_is_not_covered(self):
        grown, wake = self.removed_in_its_wake(20, lambda: self.happen("meanwhile"))
        [came] = [one["situation"] for one in self.records() if "meanwhile" in str(one["situation"])]
        condition = self.content(grown)["condition"]
        self.assertEqual([nodes.holds(condition, one) for one in (wake.tick.situation, came)], [True, False])
        [until] = [one["threshold"] for one in condition if one["direction"] == "not above"]
        self.assertFalse(thresholds.holds(until, "clock", "not above", situation.found(came, "clock")[0]["value"]))

    def test_nothing_grows_if_the_clock_does_not_tell_the_end_of_the_wake_from_its_beginning(self):
        node = self.add({"kind": "leaf", "condition": judged("remaining quota", threshold=50), "action": self.content(LAST)["action"]})
        there = self.children()
        self.stand_in.answer = one_after_another(call("/Agent/behavior_tree", "remove", node=node))
        self.world_clock.now += initial.CLOCK_INTERVAL
        self.clock()
        self.assertEqual((self.ended[-1].node, self.grew(), self.children()), (node, None, [path for path in there if path != node]))

    def test_a_wake_of_which_nothing_is_known_grows_a_node_all_the_same(self):
        there, before = self.children(), self.threshold(LAST)

        def answer(_given, _stopped):
            raise OSError("no network")

        self.stand_in.answer = answer
        self.happened("a")
        self.assertEqual((len(self.children()), self.action(self.grew()), self.records()[-1]["result"]),
                         (len(there) + 1, "nothing", {"calls": [], "failed": 0, "changed_by": [], "ended": "failed", "reason": "OSError: no network", "executed": True, "said": False, "due": True}))
        self.assertTrue(self.easier(LAST, before))  # it was triggered

    def test_the_quota_is_used_up(self):
        there, before, last = self.children(), self.threshold(LAST), self.last()
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        self.happened("a")
        self.assertEqual((self.children(), self.threshold(LAST)), (there, thresholds.triggered(before, None, "not below")))
        self.assertTrue(self.easier(LAST, before))
        self.assertFalse([one for one in self.w.executions(last) if one.program in ("settle", "grow")])
        result = self.records()[-1]["result"]
        self.assertEqual((result["ended"], result["calls"], result["returned"], "due" in result), ("not begun", [], "failure", False))
        self.assertIn("SpendingLimit", result["reason"])

    def test_only_what_the_calls_of_the_wake_changed_counts(self):
        self.stand_in.answer = one_after_another(call("/App/chat", "read", participant=ADA), call("/App/probe", "fail", n=1))
        self.happened("a")
        self.assertEqual((self.ended[-1].changed, self.ended[-1].due, self.action(self.grew())), ([], True, "nothing"))
        self.world_clock.now += 60
        self.stand_in.answer = one_after_another(call("/Agent/memory", "create", text="a"))
        self.happened("a")
        self.assertTrue(self.ended[-1].due)  # by its own memory

    def test_the_model_calls_no_step_of_the_agent(self):
        steps = (("conclude", {"record": "/Agent/memory/1", "result": {"calls": []}}), ("split", {"node": LAST, "children": []}), ("trigger", {"node": LAST}))
        self.stand_in.answer = one_after_another(
            *(call("/Agent", program, **given) for program, given in steps), call(LAST, "trigger"), call(LAST, "settle", due=True), call(LAST, "determine", condition=[]),
            call(LAST, "split", children=[]), call("/Agent/behavior_tree", "grow", node={}, beside=[]), call("/Agent/memory", "record", node=LAST, situation={}),
            call("/Agent/memory/1", "complete", result=None))
        self.happened("a")
        self.assertEqual([entry for entry in calls_in(self.stand_in.asked[-1]) if "failed" not in entry], [])
        for program, given in steps:
            self.add(leaf("ok", 1, happens("b")) | {"action": {"kind": "call", "path": "../Agent", "program": program, "arguments": given}})
        self.assertEqual([one["result"] for one in self.happen("b").result["triggered"]][:3], ["failure"] * 3)
        self.settled()


class FarTests(GrowthCase):
    """The Agent is where nothing of the App is received: a message that the model sends does not arrive."""

    AT = FAR = DEEP

    def test_what_the_model_acts_on_has_a_node_that_does_it_again(self):
        """That is for the one message. Each other one comes to the last node."""
        self.stand_in.answer = one_after_another(call("/App/chat", "send", participant=ADA, content={"text": "hello"}))
        for number in range(20):
            asked, came = len(self.stand_in.asked), f"/App/chat/test:ada/{2 * number + 1}"
            self.assertEqual((self.said(), len(self.stand_in.asked) - asked), ([LAST], 2))
            self.assertIn(came, cause_in(self.stand_in.asked[-1]))
            grown = self.grew()
            self.assertEqual((self.items(grown), self.action(grown), self.ended[-1].due), ([{"what": "external event chat/message", "object": came}], "call", True))
        self.assertEqual(self.happened("a", came), [LAST])
        grown, asked = self.grew(), len(self.stand_in.asked)
        self.assertEqual(self.happened("a", came), [grown])
        self.assertEqual(len(self.stand_in.asked), asked)
        self.assertEqual(self.said("hi", BOB), [LAST])

    def test_each_message_is_answered_by_the_model_and_no_answer_is_given_to_another(self):
        number = iter(range(1, 100))
        self.stand_in.answer = lambda given, _stopped: Reply([] if calls_in(given) else [call("/App/chat", "send", participant=ADA, content={"text": f"answer {next(number)}"})])
        for _ in range(10):
            self.world_clock.now += 60
            self.assertEqual(self.said("hi"), [LAST])
            self.assertTrue(self.ended[-1].due)
        there = [words(self.content(f"/App/chat/test:ada/{one}")["content"]) for one in range(1, 21)]
        self.assertEqual((there, len(self.ended)), ([text for one in range(1, 11) for text in ("hi", f"answer {one}")], 10))

    def test_a_record_has_what_the_model_asked_for(self):
        self.stand_in.answer = one_after_another(call("/App/chat", "send", participant=ADA, content={"text": "a"}), call("/App/none", "read"))
        self.happened("a")
        sent, none = self.records()[-1]["result"]["calls"]
        self.assertEqual(sent, call("/App/chat", "send", participant=ADA, content={"text": "a"}) | {"result": "/App/chat/test:ada/1"})
        self.assertIn("no object", none["failed"])


class ConversationTests(GrowthCase):
    """The Agent is at the top level, where the signal of each new message arrives."""

    def test_a_message_wakes_the_model_once(self):
        """What it sends, and that it was sent while the wake goes on, does not wake it again (test_world_agent_own_doings)."""
        def answer(given, _stopped):
            if calls_in(given):
                self.w.event_occurred(EXTERNAL_EVENT, exchanged("chat", "sent", object=calls_in(given)[0]["result"]))
            asked = "external event chat/message" in cause_in(given) and not calls_in(given)
            return Reply([call("/App/chat", "send", participant=ADA, content={"text": "hello"})] if asked else [])

        self.stand_in.answer, counts = answer, []
        for number in range(1, 7):
            self.stand_in.asked.clear()
            ended = len(self.ended)
            self.said(str(number))
            self.world_clock.now += 3600
            counts.append((len(self.ended) - ended, len(self.stand_in.asked)))  # one request to act and one after it, for the answer
        self.assertEqual((counts, [wake.due for wake in self.ended[-6:]]), ([(1, 2)] * 6, [True] * 6))
        self.assertEqual([words(self.content(f"/App/chat/test:ada/{number}")["content"]) for number in (11, 12)], ["6", "hello"])


class SplitTests(GrowthCase):
    AT = FAR = "/a"
    ROUNDS = 40

    def setUp(self):
        # Of what the App contains the probe is the last that is created, and so the strongest here; and all are well below the greatest strength there is.
        order = itertools.count()
        pinned = mock.patch.multiple(signals, strengths=lambda creations, _seed, _others: [of_most(90 + min(next(order) / 100, 9)) for _ in creations],
                                     received=lambda whole, distance: whole - of_most(8 * distance) if distance < 9 else 0.0)
        pinned.start()
        self.addCleanup(pinned.stop)
        super().setUp()
        self.near = False

        def answer(given, _stopped):
            asked = call("/App/probe", "ok", n=1) if self.near else self.far
            return Reply([asked] if asked and "probe/a" in cause_in(given) and not calls_in(given) else [])

        self.stand_in.answer, self.far = answer, None

    def do(self, path, program, **arguments):
        """The wakes by it have ended when the next thing is done, so that what is recorded is the same each time."""
        result = super().do(path, program, **arguments)
        self.settled()
        return result

    def added(self):
        """A node that the model adds, which wakes it when this happens."""
        return self.add({"kind": "leaf", "condition": happens("a"), "action": self.content(LAST)["action"]})

    def times(self, near, count):
        self.near = near
        self.go_to("/App" if near else "/App/terminal")
        return [self.happened("a") for _ in range(count)]

    def test_a_node_whose_situations_have_different_results_becomes_two(self):
        grown = self.added()
        whole = self.items(grown)
        self.assertEqual(self.times(True, growth.ENOUGH), [[grown]] * growth.ENOUGH)
        self.assertEqual(self.times(False, growth.ENOUGH - 1), [[grown]] * (growth.ENOUGH - 1))
        self.assertEqual(self.content(grown)["kind"], "leaf")  # there are too few of the other yet
        before = self.threshold(grown)
        self.times(False, 1)
        self.assertEqual((self.content(grown)["kind"], self.parts(grown), self.content(grown)["condition"], "action" in self.content(grown)),
                         ("Selector", [f"{grown}/1", f"{grown}/2"], [], False))
        weak, strong = self.parts(grown)  # that which wakes the model is walked last
        near = {"what": "strongest signal received", "object": "/App/probe"}  # both here and there
        self.assertEqual([(self.items(path), self.content(path)["condition"][-1]["direction"], self.action(path)) for path in (weak, strong)],
                         [([*whole, near], "not above", "nothing"), ([*whole, near], "not below", "wake")])
        for path in (weak, strong):
            self.assertNotEqual(self.threshold(path), self.threshold(LAST))
            self.assertLess(abs(self.threshold(path) - before), of_most(10))
        self.assertNotEqual(self.threshold(weak), self.threshold(strong))
        # From now on each is handled as it was, however long it goes on, though every trigger moves a threshold.
        there, seen = [path for path in self.children()], []
        own = [one["situation"]["items"] for one in self.records() if one["node"] == grown]
        strongest = {place: next(one["value"] for one in items if one["what"] == near["what"]) for place, items in (("weak", own[-1]), ("strong", own[0]))}
        self.assertGreater(strongest["strong"], strongest["weak"])
        for _ in range(self.ROUNDS):
            asked = len(self.stand_in.asked)
            self.assertEqual((self.times(False, 1), len(self.stand_in.asked)), ([[weak]], asked))
            seen.append((self.threshold(weak, 1), self.threshold(strong, 1)))
            log = len(self.log())
            self.assertEqual((self.times(True, 1), len(self.log())), ([[strong]], log + 1))
            seen.append((self.threshold(weak, 1), self.threshold(strong, 1)))
        self.assertTrue(all(strongest["weak"] <= above < strongest["strong"] for above, _ in seen), seen)
        self.assertTrue(all(strongest["weak"] < below <= strongest["strong"] for _, below in seen), seen)
        # They do not rest there: each trigger takes them out of it, and they are put back.
        for path in (weak, strong):
            moved = [one for one in self.w.executions(object=self.w.resolve(path), program="determine") if one.changed]
            self.assertGreaterEqual(len(moved), self.ROUNDS // 10)
        self.assertGreater(len({above for above, _ in seen}), 3)
        self.assertEqual((set(there) <= set(self.children()), self.parts(grown)), (True, [weak, strong]))

    def test_two_agents_with_the_same_records_split_at_different_places(self):
        begun = []
        for self.SEED in (1, 2, 1):
            self.doCleanups()
            self.setUp()
            grown = self.added()
            self.times(True, growth.ENOUGH)
            self.times(False, growth.ENOUGH)
            weak, strong = self.parts(grown)
            above, below = ([one for one in self.content(path)["condition"] if one["item"] == {"what": "strongest signal received", "object": "/App/probe"}] for path in (weak, strong))
            recorded = [one["situation"] for one in self.records() if one["node"] == grown]
            self.assertEqual([(nodes.holds(below, now), nodes.holds(above, now)) for now in recorded], [(True, False)] * growth.ENOUGH + [(False, True)] * growth.ENOUGH)
            begun.append((above[0]["threshold"], below[0]["threshold"]))
        self.assertEqual(begun[0], begun[2])
        self.assertEqual(len({*begun[0], *begun[1]}), 4)  # and the two parts are not at the same place either

    def test_a_part_of_what_the_model_added_does_what_that_did_unless_there_was_nothing_to_do(self):
        for self.far, action in ((call("/App/chat", "read", participant=ADA), "nothing"), (call("/App/probe", "fail", n=1), "wake")):
            with self.subTest(self.far["program"]):
                far = self.far
                grown = self.added()
                self.times(True, growth.ENOUGH)
                self.times(False, growth.ENOUGH)
                self.assertEqual(sorted((self.content(f"{grown}/{name}")["condition"][-1]["direction"], self.action(f"{grown}/{name}"))
                                        for name in self.content(grown)["children"]), [("not above", action), ("not below", "wake")])
                self.doCleanups()
                self.setUp()
                self.far = far

    def test_what_grew_does_the_same_wherever_the_agent_is(self):
        self.times(True, 1)
        grown = self.grew()
        asked = len(self.stand_in.asked)
        for near in (False, True, False):
            self.assertEqual(self.times(near, growth.ENOUGH), [[grown]] * growth.ENOUGH)
        self.assertEqual((self.content(grown)["kind"], self.action(grown), len(self.stand_in.asked), len(self.log())), ("leaf", "call", asked, 1 + 3 * growth.ENOUGH))

    def test_what_cannot_be_kept_apart_is_not_split(self):
        grown = self.added()
        for _ in range(growth.ENOUGH + 1):
            for self.near in (True, False):  # in the same place
                self.world_clock.now += 60
                self.assertEqual(self.happened("a"), [grown])
        self.near = False  # and not by the clock either, which would keep what was from what comes
        for _ in range(growth.ENOUGH):
            self.happened("a")
        self.assertEqual(self.content(grown)["kind"], "leaf")


class TerminalCase(GrowthCase):
    """The signal of the Terminal arrives where the Agent is, each time as strong as the test says: in hundredths of the greatest strength there is, as all
    strengths and thresholds that a test says here."""

    AT = FAR = "/a"

    ACT = call("/App/probe", "ok", n=1)
    READ = call("/App/chat", "read", participant=ADA)

    def setUp(self):
        super().setUp()
        self.acts = {}  # what the model does, by how strong the signal is

        def answer(given, _stopped):
            asked = self.acts.get(self.strength) if "about /App/terminal" in cause_in(given) and not calls_in(given) else None
            return Reply([asked] if asked else [])

        self.stand_in.answer = answer

    def arrives(self, strength):
        """Gives what is triggered, and whether the model was woken."""
        self.strength, asked, before = strength, len(self.stand_in.asked), self.last()
        terminal = self.w.resolve("/App/terminal")
        for step, received in (("..", of_most(strength)), ("App", 0)):
            with mock.patch.object(signals, "received", lambda whole, distance: received if distance == 1 else 0.0 if distance else whole):
                with self.w._changing():
                    self.w._move(terminal, step)
                self.w.begin()
                self.settled()
        [tick] = self.ticks(before)
        [node] = self.triggered(tick)
        return node, len(self.stand_in.asked) > asked

    def of_terminal(self, threshold, action):
        return self.add({"kind": "leaf", "condition": judged("signal that arrived", "/App/terminal", of_most(threshold)), "action": action})

    def level(self, node, number=0):
        """The threshold of a node in these hundredths."""
        return round(100 * self.threshold(node, number) / signals.MOST, 6)

    def until_moved(self, node, strength):
        """The node is triggered until its threshold goes back. Gives the thresholds."""
        seen = [self.level(node)]
        while len(seen) < 60 and (len(seen) < 2 or seen[-1] < seen[-2]):
            self.assertEqual(self.arrives(strength)[0], node)
            seen.append(self.level(node))
            if seen[-1] > seen[-2]:
                return seen
        self.fail(f"it was not moved: {seen}")

    def determined(self):
        return [one.path for one in self.w.executions(program="determine") if one.path != "/Agent"]

    def tearDownWorld(self):
        """Another world, as at the beginning."""
        self.doCleanups()
        self.setUp()


class DeterminationTests(TerminalCase):
    def test_a_grown_node_that_does_nothing_does_not_come_to_cover_what_the_model_acts_on(self):
        self.acts[40] = self.ACT
        node, woken = self.arrives(60)
        self.assertEqual((node, woken), (LAST, True))
        node = self.grew()
        days = 0
        while self.level(node) <= 40:  # the time makes it harder to trigger, and not the last node, which is triggered by what is new meanwhile
            self.world_clock.now += 86400
            days += 1
            if days % 5 == 0:
                self.assertEqual(self.happened(f"new {days}"), [LAST])
        self.assertEqual(self.arrives(40), (LAST, True))
        acting, count = self.grew(), len(self.children())
        seen = self.until_moved(node, 60)
        self.assertEqual(seen[-1], 50)
        self.assertTrue(all(40 < one <= 60 for one in seen), seen)
        self.assertEqual((self.arrives(40), self.arrives(60)), ((acting, False), (node, False)))
        self.assertEqual((len(self.children()), self.content(node)["kind"], self.items(node)[0]["object"]), (count, "leaf", "/App/terminal"))
        self.assertNotIn(LAST, self.determined())

    def test_it_is_done_for_a_node_that_calls_and_for_one_that_wakes_the_model(self):
        chat = {"kind": "call", "path": "/App/chat", "program": "read", "arguments": {"participant": ADA}}
        send = {"kind": "call", "path": "/App/chat", "program": "send", "arguments": {"participant": ADA, "content": {"text": "hi"}}}
        # That the model was due makes the threshold so much easier that a signal of 40 would be for the same node.
        for action, weak, acts in ((send, 40, {40: call("/App/probe", "ok", n=1)}), (chat, 40, {40: call("/App/probe", "ok", n=1)}), (self.content(LAST)["action"], 20, {60: call("/App/probe", "ok", n=1)})):
            with self.subTest(action):
                node, self.acts = self.of_terminal(50, action), acts
                self.assertEqual((self.arrives(60)[0], self.arrives(weak)), (node, (LAST, True)))
                count, moved = len(self.children()), len(self.determined())
                self.assertTrue(weak < self.until_moved(node, 60)[-1] <= (weak + 60) / 2)  # to the middle, and that the model was due makes it easier again
                self.assertIn(node, self.determined()[moved:])
                self.assertEqual(len(self.children()), count)
                self.assertNotEqual(self.arrives(weak)[0], node)
                self.assertNotIn(LAST, self.determined())
                self.tearDownWorld()

    def test_a_node_grown_from_a_weak_signal_does_not_take_the_strong_one(self):
        """It is bounded from above at once, as nothing else would keep it from handling what the other does; each Agent near the middle, at another place."""
        bounds = []
        for self.SEED in (1, 2, 1):
            self.tearDownWorld()
            acting = self.of_terminal(50, {"kind": "call"} | self.ACT)
            self.assertEqual((self.arrives(60), self.arrives(40)), ((acting, False), (LAST, True)))
            rests = self.grew()
            self.assertEqual([one["direction"] for one in self.content(rests)["condition"]], ["not below", "not above"])
            bounds.append(self.level(rests, 1))
            self.assertEqual((self.arrives(60), self.arrives(40)), ((acting, False), (rests, False)))
        self.assertTrue(all(48 <= one <= 52 for one in bounds), bounds)
        self.assertEqual(bounds[0], bounds[2])
        self.assertNotEqual(bounds[0], bounds[1])

    def test_what_rests_does_not_take_what_the_model_acted_on(self):
        """It is walked before the node that wakes the model, and bounded from above."""
        self.acts[60] = self.ACT
        acting = self.of_terminal(50, self.content(LAST)["action"])
        self.assertEqual((self.arrives(60), self.arrives(20)), ((acting, True), (LAST, True)))
        grown = self.grew()
        self.assertEqual((self.action(grown), [one["direction"] for one in self.content(grown)["condition"]]), ("nothing", ["not below", "not above"]))
        self.assertEqual((self.arrives(60), self.arrives(20)), ((acting, True), (grown, False)))

    def test_what_was_cut_short_is_not_taken_as_doing_nothing(self):
        node = self.of_terminal(50, NOTHING)

        def answer(_given, _stopped):
            raise OSError("no network")

        self.stand_in.answer = answer
        self.assertEqual(self.arrives(40)[0], LAST)
        while self.level(node) > 40:
            before = self.threshold(node)
            self.assertEqual(self.arrives(60)[0], node)
            self.assertLess(self.threshold(node), before)
        self.assertEqual(self.determined(), [])

    def test_the_records_are_read_again_when_the_world_is_opened(self):
        self.acts[40] = self.ACT
        node = self.of_terminal(50, NOTHING)
        self.arrives(40)
        self.arrives(60)
        answer = self.stand_in.answer
        self.open()
        self.stand_in.answer = answer
        self.assertEqual(self.until_moved(node, 60)[-1], 50)


    def test_what_a_node_grew_from_is_not_dropped(self):
        """However different the wakes are that come after it, nothing but the last node would handle that situation."""
        node = None
        for strength, acts in ((43.3, self.READ), (43.9, self.ACT), (44.8, None), (43.6, self.READ), (45, self.ACT), (43.3, self.READ), (38.4, None), (42, self.ACT)):
            self.acts = {strength: acts}
            self.ended.clear()
            triggered = self.arrives(strength)[0]
            node = node or self.grew()
            self.assertIn(triggered, (LAST, node))
            self.assertEqual((self.grew(self.ended[0]) if self.ended else None, self.content(node)["kind"]), (node if triggered == LAST else None, "leaf"))
            self.assertTrue(nodes.holds(self.content(node)["condition"], self.records()[0]["situation"]))
        self.assertEqual((len(self.children()), self.determined()), (2, []))

    def test_what_was_only_read_is_no_other_result(self):
        node = self.add_exactly({"kind": "leaf", "condition": judged("signal that arrived", "/App/terminal", of_most(50)), "action": NOTHING})
        for strength, acts in ((40, self.READ), (60, None), (30, call("/App/chat", "read", participant=BOB)), (55, None)):
            self.acts = {strength: acts}
            self.arrives(strength)
        self.assertGreater(self.level(node), 40)
        while self.level(node) > 30:  # it comes to cover what the model only read for, and that is as good as nothing
            self.assertEqual(self.arrives(60)[0], node)
        self.assertEqual(self.determined(), [])

    def test_a_situation_of_which_the_result_is_not_known_is_not_dropped_either(self):
        for cut_short in (False, True):
            with self.subTest(cut_short):
                between = [*judged("signal that arrived", "/App/terminal", of_most(45)), *judged("signal that arrived", "/App/terminal", of_most(55), "not above")]
                acting = self.add({"kind": "leaf", "condition": between, "action": {"kind": "call"} | self.ACT})
                self.assertEqual(self.arrives(50)[0], acting)
                if cut_short:
                    self.stand_in.answer = mock.Mock(side_effect=OSError("no network"))
                    self.assertEqual(self.arrives(60)[0], LAST)
                    for path in [path for wake in self.ended for path in wake.grown]:  # so that there is no node for it but the last
                        self.do("/Agent/behavior_tree", "remove", node=path)
                node = self.of_terminal(20, NOTHING)
                with self.w._changing():  # as if it had grown: of one that somebody adds, what was before does not say that it is wrong
                    self.w._change(self.w.resolve(node), {name: value for name, value in self.content(node).items() if name != nodes.REWRITTEN})
                self.assertEqual(self.arrives(30)[0], node)
                self.assertEqual(len(self.content(node)["condition"]), 1 if cut_short else 2)  # bounded, but for what only the last node would handle then
                self.tearDownWorld()


class RepeatedTests(GrowthCase):
    """What the model did when something came is done by a node when that comes again, and the model is woken only for what no other node handles."""

    AT = FAR = "/a"
    ACT, READ = call("/App/probe", "ok", n=1), call("/App/chat", "read", participant=ADA)

    def setUp(self):
        super().setUp()
        with self.w._changing():
            self.w._create(None, "tool", {"count": 0} | having(use=(source("me.change(me.content() | {'count': me.content()['count'] + 1})"), ANYONE)))
        self.w.begin()
        self.settled()

    USE = call("/tool", "use")

    def does(self, *calls):
        """The model asks for these one after another in each wake for what a test has happen, and in no other."""
        answer = one_after_another(*calls)
        self.stand_in.answer = lambda given, stopped: answer(given, stopped) if any(what in cause_in(given) for what in ("probe/a", "about /App/terminal")) else Reply()

    def comes(self, signal=False):
        """A minute later the same comes. Gives the nodes that are triggered, and how often the model was woken."""
        self.world_clock.now += 60
        ended = len(self.ended)
        return self.signal_of("/App/terminal") if signal else self.happened("a", "/App/terminal"), len(self.ended) - ended

    def test_a_situation_that_a_node_handles_does_not_wake_the_model_and_any_other_does(self):
        for signal in (False, True):
            for calls, action in (((), "nothing"), ((self.READ,), "nothing"), ((self.ACT,), "call"), ((self.READ, self.ACT, self.USE), "call")):
                with self.subTest(signal=signal, calls=len(calls)):
                    self.does(*calls)
                    self.assertEqual(self.comes(signal), ([LAST], 1))
                    grown = self.grew()
                    self.assertEqual((self.action(grown), self.named(grown)[0]["object"], len(self.named(grown)), self.ended[-1].due), (action, "/App/terminal", 1, True))
                    for _ in range(5):
                        self.assertEqual(self.comes(signal), ([grown], 0))
                    self.assertEqual(self.signal_of("/App/browser") if signal else self.happened("a", "/App/browser"), [LAST])
                    self.assertEqual(self.happened("b", "/App/terminal"), [LAST])
                    self.doCleanups()
                    self.setUp()

    def test_the_same_objects_are_changed_by_the_same_programs_and_the_record_says_that_the_node_did_it(self):
        for calls in ((self.ACT,), (self.READ, self.ACT, self.USE)):
            with self.subTest(len(calls)):
                self.does(*calls)
                self.assertEqual(self.comes(), ([LAST], 1))
                [by_model], grown = [one["result"] for one in self.records() if one["node"] == LAST and one["result"]["calls"]], self.grew()
                for _ in range(11):
                    self.assertEqual(self.comes(), ([grown], 0))
                self.assertEqual((self.log(), self.content("/tool")["count"]), ([1] * 12, 12 if len(calls) > 1 else 0))
                by_node = self.records()[-1]
                self.assertEqual((by_node["node"], by_node["result"]["returned"], by_node["result"]["failed"]), (grown, "success", 0))
                self.assertEqual(by_node["result"]["changed_by"], by_model["changed_by"])
                self.assertEqual([(one["path"], one["program"], one["arguments"]) for one in by_node["result"]["calls"]],
                                 [(one["path"], one["program"], one["arguments"]) for one in calls if one != self.READ])
                self.assertEqual(self.content(grown)["kind"], "leaf")  # no condition is determined anew, as the outcome is the same
                self.assertEqual([one for one in self.w.executions(program="determine") if one.changed], [])
                self.doCleanups()
                self.setUp()

    def test_the_path_is_from_the_top_level_and_the_whole_of_what_was_given_is_kept(self):
        text = "x" * 50_000
        self.does(call("../Agent/memory", "create", text=text))
        self.comes()
        action = self.content(self.grew())["action"]
        self.assertEqual((action["path"], action["arguments"]), ("/Agent/memory", {"text": text}))
        self.comes()
        self.assertEqual([one.get("text") == text for one in self.records()].count(True), 2)

    def test_bytes_are_given_again(self):
        self.does(call("/App/probe", "ok", n={"$bytes": "aGk="}))
        self.assertEqual((self.comes()[1], self.comes()[1], self.log()), (1, 0, [b"hi", b"hi"]))

    def unknown(self):
        """Wakes of which it is not known what the model would have done, or whose changes no node can bring about."""
        def cut_off(given, _stopped):
            raise OSError("no network")

        def stopped(given, _stopped):
            self.stand_in.call(self.ACT)
            self.go.stop(self.go.wakes[0])
            return Reply()

        def by_itself(given, _stopped):
            if not calls_in(given):
                self.stand_in.call.did({"own_tool": "edit", "title": "a.txt", "paths": []}, changed_by=[{"path": "/a.txt", "program": "write", "changed": ["/App/probe"]}])
                return Reply([self.ACT])
            return Reply()

        return cut_off, stopped, one_after_another(call("/App/probe", "fail", n=1)), one_after_another(self.READ, call("/App/none", "read")), by_itself

    def test_what_is_not_known_or_cannot_be_done_again_is_handled_only_this_time(self):
        for number in range(5):
            with self.subTest(number):
                self.stand_in.answer = self.unknown()[number]
                for _ in range(3):
                    self.assertEqual(self.comes(), ([LAST], 1))
                    grown, wake = self.grew(), self.ended[-1]
                    self.assertEqual((self.action(grown), wake.due), ("nothing", True))
                    self.assertTrue(nodes.holds(self.content(grown)["condition"], wake.tick.situation))
                self.does()
                self.assertEqual((self.comes(), self.comes()), (([LAST], 1), ([self.grew()], 0)))
                self.doCleanups()
                self.setUp()

    def test_a_call_that_failed_and_one_that_changed_something(self):
        """What changed is known, and how."""
        self.does(call("/App/none", "read"), self.ACT)
        self.comes()
        self.assertEqual(self.content(self.grew())["action"], {"kind": "call"} | self.ACT)

    def without_the_tool(self):
        with self.w._changing():
            self.w._remove(self.w.resolve("/tool"))
        self.w.begin()
        self.settled()

    def test_when_what_a_node_does_again_fails_the_model_is_woken_and_another_node_grows(self):
        for before in ((self.USE,), (self.ACT, self.USE)):
            for after, action in (((), "nothing"), ((self.ACT,), "call")):
                with self.subTest(before=len(before), after=action):
                    self.does(*before)
                    self.comes()
                    first = self.grew()
                    self.assertEqual(self.comes(), ([first], 0))
                    self.without_the_tool()
                    self.does(*after)
                    self.assertEqual(self.comes(), ([first, LAST], 1))
                    [failed] = [one["result"] for one in self.records() if one["node"] == first and one["result"]["returned"] == "failure"]
                    self.assertEqual((failed["failed"], [one["program"] for one in failed["calls"]], "failed" in failed["calls"][-1]), (1, [one["program"] for one in before], True))
                    second = self.grew()
                    self.assertEqual((second != first, self.action(second), self.ended[-1].due), (True, action, True))
                    for _ in range(3):
                        self.assertEqual(self.comes(), ([second], 0))  # and the first leaves it to this one
                    self.doCleanups()
                    self.setUp()

    def test_the_leaf_that_failed_is_looked_for_without_going_through_all_that_was_measured_for_each_thing(self):
        """Very many things can have come with the one it failed for (`growth._yields`)."""
        alone, kept = situation.alone, []

        def one_alone(now, came):
            if "_yields" in [sys._getframe(depth).f_code.co_name for depth in range(1, 4)]:
                kept.append(isinstance(now, situation.Kept))
            return alone(now, came)

        self.does(self.USE)
        self.comes()
        first = self.grew()
        self.without_the_tool()
        self.does()
        with mock.patch.object(situation, "alone", one_alone):
            self.assertEqual(self.comes(), ([first, LAST], 1))
        self.assertEqual((bool(kept), all(kept)), (True, True))

    def test_the_leaves_looked_at_for_what_came_are_all_but_those_that_name_only_other_things(self):
        """Among them the one is looked for that is there again (`growth._for_what_came`). A leaf with a judgment of other things that come, and of nothing else, cannot hold when this has come alone."""
        a, at = "external event probe/a", lambda item: [{"item": item, "direction": "not below", "threshold": 0}]
        walked = lambda: [node.path for node, _ in reaches(read_tree(self.w, self.w.resolve("/Agent/behavior_tree")).root) if node.kind == "leaf"]
        others = [path for path in walked() if path != LAST and not self.is_of_own_doings(path)]  # what grew for the tool that there is here: another thing that comes
        of = {name: self.add(leaf("ok", number, condition)) for number, (name, condition) in enumerate({
            "whatever it is about": judged(a), "the browser": judged(a, "/App/browser"), "the terminal": judged(a, "/App/terminal"), "in the App": at({"what": a, "in": "/App"}),
            "about none": at({"what": a, "no_object": True}), "the browser, at a time": [*judged(a, "/App/browser"), *judged("clock", None, self.world_clock.now + 60, "not above")],
            "either": at(nodes.any_of([{"what": a, "object": "/App/browser"}, {"what": a, "object": "/App/terminal"}])), "a signal": judged("signal received", "/App/browser")}.items())}
        leaves, among = walked(), growth._for_what_came(read_tree(self.w, self.w.resolve("/Agent/behavior_tree")))
        for objects, left_out in ((("/App/terminal",), ("the browser", "about none", "the browser, at a time")), ((None,), ("the browser", "the terminal", "the browser, at a time", "either")),
                                  (("/App/terminal", "/App/browser"), ("about none",)), (("/App/probe",), ("the browser", "the terminal", "about none", "the browser, at a time", "either"))):
            with self.subTest(objects):
                found = [node.path for node, _ in among([situation.item(a, 1.0, object) for object in objects])]
                self.assertEqual(found, [path for path in leaves if path not in [*others, *(of[name] for name in left_out)]])
        self.assertLess({*of.values(), *others, LAST}, set(leaves))
        self.assertTrue(others)

    def test_when_it_fails_and_it_is_not_known_what_the_model_would_do_the_next_time_wakes_it(self):
        self.does(self.USE)
        self.comes()
        self.without_the_tool()
        self.stand_in.answer = self.unknown()[0]
        self.assertEqual(self.comes()[1], 1)
        self.assertEqual(self.comes(), ([LAST], 1))

    def test_what_the_model_added_and_fails_does_not_handle_it_and_stays_as_it_is(self):
        added = self.add(leaf("fail", 1, happens("a")))
        self.assertEqual(self.comes(), ([added, LAST], 1))
        grown, condition = self.grew(), self.named(added)
        self.assertEqual((self.comes(), self.named(added)), (([added, grown], 0), condition))

    def ended_when_it_goes_on(self, times, **how):
        """The program that goes on ends, as often as it is called."""
        for _ in range(times):
            end = time.monotonic() + 20
            while not (there := [one for one in self.w.unfinished() if one.record.program == "long"]):
                self.assertLess(time.monotonic(), end)
                time.sleep(0.01)
            there[0].end(**how)

    def until(self, holds):
        end = time.monotonic() + 20
        while not holds():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)

    def test_each_of_several_calls_is_made_when_the_one_before_is_over(self):
        self.does(call("/App/probe", "ok", n="A"), call("/App/probe", "long", n="B"), call("/App/probe", "ok", n="C"))
        ends = threading.Thread(target=self.ended_when_it_goes_on, args=(1,))
        ends.start()
        self.assertEqual(self.comes(), ([LAST], 1))
        ends.join()
        grown = self.grew()
        self.assertEqual(self.content(grown)["action"]["program"], nodes.IN_ORDER)
        self.assertEqual(self.comes(), ([grown], 0))
        self.assertEqual(self.log(), ["A", "B", "C", "A", "B"])
        self.assertEqual(self.happened("b"), [LAST])  # nothing waits for it
        self.ended_when_it_goes_on(1)
        self.until(lambda: len(self.log()) == 6 and not self.w.unfinished())
        self.assertEqual(self.log(), ["A", "B", "C"] * 2)

    def test_if_one_of_several_calls_fails_in_the_end_those_after_it_are_not_made(self):
        self.does(call("/App/probe", "ok", n="A"), call("/App/probe", "long", n="B"), call("/App/probe", "ok", n="C"))
        ends = threading.Thread(target=self.ended_when_it_goes_on, args=(1,))
        ends.start()
        self.comes()
        ends.join()
        self.comes()
        self.ended_when_it_goes_on(1, failed="it broke off")
        self.until(lambda: not self.w.unfinished())
        [*_, last] = self.w.executions(program=nodes.IN_ORDER)
        self.assertEqual((self.log(), last.failed_later), (["A", "B", "C", "A", "B"], "it broke off"))

    def test_calls_in_order_fail_if_the_world_was_closed_meanwhile(self):
        node = self.add({"kind": "leaf", "condition": judged("remaining quota"), "action": nodes.repeating([call("/App/probe", "long", n="A"), self.ACT])})
        self.world_clock.now += 1
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual(self.log(), ["A"])
        self.open()
        self.w.begin()
        [first] = self.w.executions(program=nodes.IN_ORDER)
        self.assertIn("closed", first.failed_later)
        self.world_clock.now += 1
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        [result, *_] = [one["result"] for one in self.records() if one.get("node") == node]
        self.assertEqual((result["returned"], result["failed"], [one["program"] for one in result["calls"]]), ("failure", 1, ["long", "ok"]))

    def test_calls_in_order_are_no_way_to_what_no_action_may_call(self):
        for one in (call("/Agent", "conclude", record="/Agent/memory/1", result=None), call("/App/terminal", "model_did", command="x")):
            self.add({"kind": "leaf", "condition": happens(one["program"].replace("_", "")), "action": nodes.repeating([one, self.ACT])}, position=0)
            tick = self.happen(one["program"].replace("_", "")).result
            self.settled()
            self.assertEqual((tick["triggered"][0]["result"], self.log()), ("failure", []))

    def test_one_that_is_too_hard_to_trigger_is_determined_anew_if_the_model_does_the_same(self):
        for calls in ((), (self.ACT,), (self.ACT, self.USE)):
            with self.subTest(len(calls)):
                self.does(*calls)
                self.comes()
                grown = self.grew()
                self.harder(grown)
                self.assertEqual(self.comes(), ([LAST], 1))
                self.assertEqual((self.grew(), self.ended[-1].due), (grown, True))
                self.assertEqual(self.comes(), ([grown], 0))
                # If it does another thing, another one grows, and what was before is not taken for that.
                self.harder(grown)
                condition = self.content(grown)["condition"]
                self.does(self.USE)
                self.assertEqual(self.comes(), ([LAST], 1))
                other = self.grew()
                self.assertEqual((self.content(other)["action"], self.content(grown)["condition"]), ({"kind": "call"} | self.USE, condition))
                self.assertEqual([one["what"] for one in self.named(other)], ["external event probe/a", "clock"])
                self.assertEqual(self.comes(), ([other], 0))
                self.doCleanups()
                self.setUp()

    def harder(self, path):
        with self.w._changing():
            own = self.content(path)
            self.w._change(self.w.resolve(path), own | {"condition": [own["condition"][0] | {"threshold": of_most(119)}, *own["condition"][1:]]})


class PassingTests(GrowthCase):
    """The Agent goes past an object again and again, and the signal of that arrives each time."""

    def passes(self, way):
        ended = len(self.ended)
        for step in way:
            self.world_clock.now += 60
            self.do("/Agent", "move", step=step)
            self.settled()
        return len(self.ended) - ended

    def test_by_the_signal_of_the_browser_a_node_opens_the_page_again(self):
        opens = call("/App/browser", "open", url="https://example.org/")
        self.stand_in.answer = lambda given, _stopped: Reply([opens] if "signal that arrived, about /App/browser," in cause_in(given) and not calls_in(given) else [])
        opened = lambda: list(self.w.executions(object=self.w.resolve("/App/browser"), program="open"))
        self.passes(("App",))
        [first] = opened()
        self.assertEqual(first.cause.program, "wake")
        for number in range(1, 4):
            self.passes(("..", "App"))
            wakes = [one for wake in self.ended for one in situation.came(wake.tick.situation) if one["object"] == "/App/browser" and one["what"] == "signal that arrived"]
            self.assertGreaterEqual(len(opened()), 1 + number)
            self.assertEqual(({one.cause.program for one in opened()[1:]}, len(wakes)), ({"tick"}, 1))

    def test_a_message_that_was_answered_when_it_came_is_not_answered_again(self):
        self.stand_in.answer = lambda given, _stopped: Reply([call("/App/chat", "send", participant=ADA, content={"text": "hello"})]
                                                             if "external event chat/message" in cause_in(given) and not calls_in(given) else [])
        self.said("hi")
        way = ("App", "chat", "test:ada", "..", "..", "..")
        self.passes(way)
        self.assertEqual([self.passes(way) for _ in range(3)], [0, 0, 0])
        self.assertEqual(self.names("/App/chat/test:ada"), ["1", "2"])


class ClockTests(GrowthCase):
    """Nothing comes but that the time passes."""

    AT = FAR = "/a"

    def clock(self):
        before = self.last()
        self.world_clock.now += initial.CLOCK_INTERVAL
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        return [node for tick in self.ticks(before) for node in self.triggered(tick)]

    def test_nothing_grows_from_a_wake_for_the_clock(self):
        """The node that woke the model is there for that already."""
        for calls, due in (([call("/App/probe", "ok", n=1)], True), ([], False)):
            with self.subTest(due=due):
                node = self.add({"kind": "leaf", "condition": judged("remaining quota"), "action": self.content(LAST)["action"]})
                there = self.children()
                self.stand_in.answer = one_after_another(*calls)
                for _ in range(5):
                    self.assertEqual(self.clock(), [node])
                    self.assertEqual((self.children(), self.grew(), self.ended[-1].due), (there, None, due))
                self.assertEqual(len(self.log()), 5 * due)
                self.doCleanups()
                self.setUp()

    def test_a_node_that_the_model_added_until_a_time_is_left_as_it_is(self):
        node = self.add_exactly({"kind": "leaf", "condition": judged("clock", threshold=self.world_clock.now + 60, direction="not above"), "action": NOTHING})
        self.assertEqual(self.clock(), [node])
        self.world_clock.now += 8 * 86400  # its trigger made it hold a while longer
        before = self.content(node)
        for _ in range(3):
            self.assertEqual(self.clock(), [])
            self.assertNotIn(node, self.happened("a"))
        self.assertEqual(self.content(node), before)

    def test_what_comes_is_split_by_the_remaining_quota(self):
        """The model did something while there was much."""
        remaining = self.model.remaining
        left = lambda value: mock.patch.object(self.model, "remaining", lambda: remaining()._replace(left=value))
        self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))
        with left(90):
            grown = self.add({"kind": "leaf", "condition": happens("a"), "action": self.content(LAST)["action"]})
            for _ in range(growth.ENOUGH):
                self.assertEqual(self.happened("a"), [grown])
        self.stand_in.answer = one_after_another()
        with left(20):
            for _ in range(growth.ENOUGH):
                self.assertEqual(self.happened("a"), [grown])
        self.assertEqual([self.action(path) for path in self.parts(grown)], ["nothing", "wake"])
        still = self.disk()
        with left(90):  # the quota is such that the condition of the part as a whole holds, and nothing came that it is for
            self.assertEqual((self.clock(), self.disk()), ([], still))


class RecordsTests(unittest.TestCase):
    """What a condition covers is the same whether it is looked up or every situation is judged."""

    def test_covered(self):
        dice, contents = random.Random(1), {}
        for number in range(1, 400):
            items = [situation.item("external event a/b", 50) if dice.random() < 0.1 else
                     situation.item(dice.choice(("signal that arrived", "signal received", "external event a/b")), dice.randrange(100), f"/{dice.choice('ab')}/{dice.choice('xyz')}", dice.choice((None, "1", "2")))
                     for _ in range(dice.randrange(1, 5))]
            contents[str(number)] = {"node": f"/n{dice.randrange(3)}", "tick": dice.randrange(1, 300), "situation": {"items": items} | dice.choice(({}, {"cause": dice.randrange(len(items))})),
                                     "result": dice.choice([None, {"calls": []}, {"calls": [{"path": "/p", "program": "ok"}]}, {"calls": [], "ended": "failed"},
                                                            {"calls": [], "failed": 0, "changed_by": [{"path": "/p", "program": "ok"}], "ended": "done"}])}
        for one in contents.values():  # those of one tick have one situation
            one["situation"] = next(other["situation"] for other in contents.values() if other["tick"] == one["tick"])
        world = mock.Mock(components=lambda _: [(name, name) for name in list(contents)[:200]], resolve=lambda name, _: name, content=contents.__getitem__)
        records = Records(world, None)
        for step in range(300):
            if step >= 101:
                records.add(str(step + 99)) if str(step + 99) in contents else None
            item = dice.choice(["cause", {"what": "signal received", "object": "/a/x"}, {"what": "signal that arrived", "in": "/b"},
                                {"what": "signal that arrived", "object": None}, {"what": "external event a/b", "object": None}, {"what": "external event a/b", "no_object": True},
                                {"what": "signal that arrived", "object": "/a/x", "id": "1"}, nodes.any_of([{"what": "signal that arrived", "object": "/a/y", "id": "2"}, {"what": "signal received", "in": "/a"}])])
            condition = [{"item": one, "direction": dice.choice(("not below", "not above")), "threshold": dice.randrange(100)} for one in (item, "cause")][:dice.randrange(1, 3)]
            known = [point for _, point in sorted(records._points.items())]
            self.assertEqual(list(records.covered(condition)), [point for point in known if nodes.holds(condition, point.situation())])
            self.assertEqual(list(records.covered(condition, but=frozenset())),
                             [point for point in known if point.outcome != frozenset() and nodes.holds(condition, point.situation())])

    def test_what_many_conditions_ask_for_is_found_by_going_through_the_situations_once(self):
        dice = random.Random(5)
        item = lambda: situation.item(dice.choice(("signal that arrived", "external event a/b")), dice.randrange(100), f"/{dice.choice('ab')}/{dice.randrange(30)}", dice.choice((None, "1")))
        contents = {str(number): {"node": "/n", "tick": number, "situation": {"items": [item() for _ in range(dice.randrange(1, 9))]}, "result": {"calls": []}} for number in range(1, 80)}
        world = mock.Mock(components=lambda _: [(name, name) for name in contents], resolve=lambda name, _: name, content=contents.__getitem__)
        conditions = [[{"item": situation.itself(one), "direction": "not below", "threshold": dice.randrange(100)}] for found in contents.values() for one in found["situation"]["items"]][:120]

        def covered(together):
            records, went = Records(world, None), [0]
            places = records._places

            def counting(tick, among):
                went[0] += 1
                return places(tick, among)

            records._places = counting
            if together:
                records.together(conditions)
            return [list(records.covered(condition)) for condition in conditions], went[0]

        one_by_one, each_time = covered(False)
        at_once, once = covered(True)
        self.assertEqual(at_once, one_by_one)
        self.assertEqual(at_once, [[point for _, point in sorted(Records(world, None)._points.items()) if nodes.holds(condition, point.situation())] for condition in conditions])
        self.assertEqual((once, each_time > 50 * once), (len(contents), True))

    def test_what_is_recorded_of_a_trigger(self):
        made, read, vain = {"path": "/p", "program": "make"}, {"path": "/p", "program": "read"}, {"path": "/p", "program": "make", "failed": "no"}
        by = frozenset({("/p", "make")})
        for result, expected in (
                (None, (None, False)),
                ({"calls": [read, made], "failed": 0, "changed_by": [made], "ended": "done"}, (by, False)),
                ({"calls": [read], "failed": 0, "changed_by": [], "ended": "done"}, (frozenset(), False)),
                ({"calls": [read, vain], "failed": 1, "changed_by": [], "ended": "done"}, (frozenset(), True)),
                ({"calls": [made], "failed": 0, "changed_by": [made], "ended": "stopped"}, (None, True)),
                ({"calls": [read], "failed": 0, "changed_by": [], "ended": "stopped"}, (None, True)),
                ({"calls": [], "failed": 0, "changed_by": [], "ended": "not begun"}, (None, False)),
                ({"calls": [made], "failed": 0, "changed_by": [made], "returned": "success"}, (by, False)),
                ({"calls": [read], "ended": "done", "due": False}, (frozenset(), False)),  # as it was recorded earlier
                ({"calls": [made, vain], "ended": "done", "due": True}, (by, True))):
            with self.subTest(result):
                self.assertEqual(tuple(did(result)), (*expected, False, 0))


class EndTests(GrowthCase):
    """How a wake ends, and what is done then."""

    AT = FAR = "/a"

    def setUp(self):
        super().setUp()
        self.there, self.before = self.children(), self.threshold(LAST)
        self.ended.clear()

    def nothing_but_the_trigger(self, ended, reason):
        self.assertEqual((self.children(), [wake.due for wake in self.ended if wake.due is not None]), (self.there, []))
        self.assertEqual(self.threshold(LAST), thresholds.triggered(self.before, None, "not below"))
        result = self.records()[-1]["result"]
        self.assertEqual((result["ended"], result["calls"], result["executed"], "due" in result), (ended, [], False, False))
        self.assertIn(reason, result["reason"])
        self.assertEqual((self.content("/Agent")["contexts"], self.content("/Agent")["answered"]), ({}, []))

    def raising(self, error):
        def answer(_given, _stopped):
            raise error

        self.stand_in.answer = answer

    def test_nothing_was_received_and_the_connection_failed(self):
        self.raising(ConnectionError("cut off"))
        self.assertEqual(self.happened("a"), [LAST])
        wake = self.ended[-1]
        self.assertEqual((self.action(self.grew(wake)), wake.due), ("nothing", True))
        self.assertEqual(self.records()[-1]["result"], {"calls": [], "failed": 0, "changed_by": [], "ended": "failed", "reason": "ConnectionError: cut off", "executed": True, "said": False, "due": True})
        self.world_clock.now += 60
        self.assertEqual(self.happened("a"), [LAST])

    def test_the_model_refused(self):
        def answer(_given, _stopped):
            self.stand_in.call.refused()
            raise ConnectionError("refused")

        self.stand_in.answer = answer
        self.happened("a")
        self.nothing_but_the_trigger("not begun", "refused")

    def test_it_was_refused_after_it_may_have_begun(self):
        """What was sent first was cut off, and is sent again."""
        def answer(_given, _stopped):
            self.stand_in.call.asked()
            self.stand_in.call.refused()
            raise ConnectionError("refused")

        self.stand_in.answer = answer
        self.happened("a")
        self.assertEqual((self.ended[-1].ended, self.action(self.grew())), ("failed", "nothing"))

    def test_nothing_was_received_and_it_was_stopped(self):
        asked = threading.Event()

        def answer(_given, stopped):
            asked.set()
            stopped.wait(20)
            raise Preempted("stopped")

        self.stand_in.answer = answer
        self.happen("a")
        self.assertTrue(asked.wait(20))
        self.go.stop(self.go.wakes[0])
        self.settled()
        [wake] = self.ended
        self.assertEqual((wake.ended, wake.reason, self.action(self.grew(wake)), wake.due, self.records()[-1]["result"]["due"]), ("stopped", "stopped", "nothing", True, True))

    def test_the_quota_was_used_up(self):
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        self.happened("a")
        self.nothing_but_the_trigger("not begun", "SpendingLimit")

    def test_a_call_was_made(self):
        def cut_off(given, _stopped):
            if calls_in(given):
                raise ConnectionError("cut off")
            return Reply([call("/App/probe", "ok", n=1)])

        def stop(given, _stopped):
            self.stand_in.call(call("/App/probe", "ok", n=2))
            self.go.stop(self.go.wakes[0])
            return Reply()

        for kind, answer, ended in (("a", cut_off, "failed"), ("b", stop, "stopped")):
            self.stand_in.answer = answer
            self.happened(kind)
            wake = self.ended[-1]
            self.assertEqual((wake.ended, self.action(self.grew(wake)), wake.changed, wake.due), (ended, "nothing", ["/App/probe"], True))
            self.assertEqual([one["program"] for one in self.records()[-1]["result"]["calls"]], ["ok"])
        self.assertEqual(self.log(), [1, 2])

        def in_vain(given, _stopped):
            if calls_in(given):
                raise ConnectionError("cut off")
            return Reply([call("/App/chat", "read", participant=ADA)])

        self.stand_in.answer = in_vain
        self.world_clock.now += 60
        self.assertEqual(self.happened("b"), [LAST])
        self.assertEqual((self.ended[-1].due, self.action(self.grew())), (True, "nothing"))

    def left(self, answer):
        """The world is closed while the model executes, and opened again. Gives the record."""
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answering(given, _stopped):
            if (reply := answer(given)) is not None:
                return reply
            asked.set()
            release.wait(20)
            return Reply()

        self.stand_in.answer = answering
        self.happen("a", "/App/chat")
        self.assertTrue(asked.wait(20))
        [wake], before = self.go.wakes, self.go
        self.open()
        self.w.begin()
        release.set()
        self.assertTrue(before.wait(wake, 20))
        self.assertEqual((self.content("/Agent")["contexts"], self.content("/Agent")["answered"], self.w.unfinished()), ({}, [], []))
        return self.content(wake.record)["result"]

    def test_the_world_was_closed_after_a_call(self):
        result = self.left(lambda given: None if calls_in(given) else Reply([call("../App/none", "read"), call("../App/probe", "ok", n=1)]))
        self.assertEqual((result["ended"], result["executed"], result["due"]), ("interrupted", True, True))
        self.assertEqual([(one["path"], one["program"], "failed" in one) for one in result["calls"]], [("../App/none", "read", True), ("/App/probe", "ok", False)])
        [grown] = set(self.children()) - set(self.there)
        self.assertEqual((self.items(grown), self.action(grown)),
                         ([{"what": "external event probe/a", "object": "/App/chat"}, {"what": "clock", "object": None}], "nothing"))
        kind = (None, "not below")
        self.assertEqual(self.threshold(LAST), thresholds.after_wake(thresholds.triggered(self.before, *kind), *kind, True))

    def test_the_world_was_closed_before_anything_was_received(self):
        result = self.left(lambda given: None)
        self.assertEqual(result, {"calls": [], "failed": 0, "changed_by": [], "ended": "interrupted", "reason": None, "executed": True, "said": False, "due": True})
        [grown] = set(self.children()) - set(self.there)
        self.assertEqual((self.items(grown), self.action(grown)), ([{"what": "external event probe/a", "object": "/App/chat"}, {"what": "clock", "object": None}], "nothing"))

    def test_the_world_was_closed_before_anything_was_sent(self):
        with mock.patch.object(executions.Calling, "asked", lambda _call: None):
            result = self.left(lambda given: None)
        self.assertEqual((result["ended"], result["executed"], "due" in result, self.children()), ("not begun", False, False, self.there))


def grown_earlier(condition, action=None):
    """What grew in an earlier version, in place of `growth._leaf`: if the model had changed something, a leaf that wakes it. The condition said that the item had caused the tick."""
    if action is None or action["kind"] == "nothing":
        return {"kind": "leaf", "condition": condition, "action": NOTHING}
    [named, *more] = condition
    item = {"what": named["item"]["what"], "object": named["item"].get("object"), "cause": True}
    return {"kind": "leaf", "condition": [named | {"item": item}, *more], "action": {"kind": "wake", "before": [call("/Agent", "write_facts"), call("/Agent", "write_cause")]}}


def group_earlier(condition, action=None):
    """And in one after that: a Sequence, in which first a leaf for each thing that came writes what is of that."""
    if action is None or action["kind"] == "nothing":
        return {"kind": "leaf", "condition": condition, "action": NOTHING}
    [judgment] = condition
    items = judgment["item"].get("any", [judgment["item"]])
    writes = [{"kind": "leaf", "condition": [judgment | {"item": one}], "action": {"kind": "call"} | call("/Agent", "write_came", **one)} for one in items]
    return {"kind": "Sequence", "condition": [], "children": [{"kind": "Parallel", "condition": [], "succeeds": "one", "children": writes},
            {"kind": "leaf", "condition": [judgment | {"item": nodes.any_of(items)}], "action": {"kind": "wake", "before": [call("/Agent", "write_facts")]}}]}


class EarlierWorldTests(GrowthCase):
    """The world began when the first node wrote less to a context."""

    AT = FAR = "/a"

    def setUp(self):
        before = [one for one in behavior_tree.initial(lambda _name: 0.5)["children"][-1]["action"]["before"] if one["program"] not in STEPS]
        planted = behavior_tree.initial

        def earlier(*given):
            root = planted(*given)
            root["children"][-1]["action"]["before"] = before
            return root

        with mock.patch.dict(initial._PROGRAMS), mock.patch.object(behavior_tree, "initial", earlier), mock.patch.object(behavior_tree, "with_every_step", lambda _before: None), \
                mock.patch.object(growth, "_leaf", grown_earlier), mock.patch.object(AgentExecutions, "_bring", lambda _self, _execution: None):
            for program in (*STEPS, "write_came", nodes.IN_ORDER):
                del initial._PROGRAMS[program]
            super().setUp()
            self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))
            self.happened("a")
            self.grown = self.ended[-1].grown[0]
            self.not_handled.clear()  # it wakes the model, as it did then
            action = self.content(LAST)["action"]
            self.own = self.add({"kind": "leaf", "condition": happens("b"), "action": action})
            with self.w._changing():
                self.w._change(self.agent, {name: value for name, value in self.content("/Agent").items() if name != "ticks"})
            self.as_of_an_earlier_version()
            for program in STEPS:
                self.assertNotIn(program, str(self.content("/Agent")) + str(self.content(LAST)) + str(self.content(self.grown)))

    def test_the_first_node_writes_it_too_and_those_the_model_added_do_not_and_what_grew_to_wake_the_model_is_taken_out(self):
        self.open()
        self.w.begin()
        own, release = self.content(self.own), threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        changed = self.last()
        for kind in "cab":
            self.happen(kind)
        first, second, third = self.stand_in.asked
        self.assertNotIn("in progress", str(first))
        self.assertIn("in progress", str(second))
        self.assertIn("caused by: external event probe/c", str(second))
        self.assertNotIn("in progress", str(third))
        self.assertEqual([one["node"] for one in self.records()[-3:]], [LAST, LAST, self.own])
        self.assertEqual(self.content(self.own)["action"], own["action"])
        self.assertEqual([one["program"] for one in self.content(LAST)["action"]["before"]], ["write_facts", *STEPS, "write_cause"])
        self.assertNotIn(self.grown, self.children())
        self.assertIn(nodes.IN_ORDER, self.content("/Agent")["programs"])
        by = {(one.path, one.program) for one in self.w.executions(changed) if one.program == "determine"}
        self.assertEqual({path for path, _ in by}, {"/Agent", FIRST, LAST, self.grown, self.own})  # all get the programs that nodes have now
        self.assertEqual(self.items(self.own), [{"what": "external event probe/b", "object": None}])
        release.set()
        self.settled()


class RecordTests(GrowthCase):
    AT = FAR = "/a"

    def test_every_trigger_is_a_record(self):
        self.add({"kind": "Sequence", "condition": happens("a"), "children": [leaf("ok", 1), leaf("fail", 2)]})
        before = len(self.records())
        tick = self.happen("a", "/App/chat").result
        self.settled()
        sequence, first, second, woke = self.records()[before:]
        self.assertEqual({str(one["situation"]) for one in (sequence, first, second, woke)}, {str(tick["situation"])})
        self.assertEqual([one["node"] for one in (first, second, woke)], [one["node"] for one in tick["triggered"]])
        self.assertEqual(sequence["result"], {"returned": "failure"})
        made = {"path": "/App/probe", "program": "ok", "arguments": {"n": 1}}
        self.assertEqual(first["result"], {"calls": [made], "failed": 0, "changed_by": [{"path": "/App/probe", "program": "ok", "changed": ["/App/probe"]}], "returned": "success"})
        [failed] = second["result"]["calls"]
        self.assertEqual((failed["program"], "it fails" in failed["failed"], second["result"]["returned"]), ("fail", True, "failure"))
        self.assertEqual((second["result"]["failed"], second["result"]["changed_by"]), (1, []))
        self.assertEqual(woke["result"], {"calls": [], "failed": 0, "changed_by": [], "ended": "done", "reason": None, "executed": True, "said": False, "due": True})  # a node that fails does not handle it
        self.assertEqual(set(self.content("/Agent/memory/1")), {"node", "tick", "situation", "result", "time", "programs", "permissions"})

    def test_the_records_are_found_and_are_of_one_kind_with_what_the_model_records(self):
        self.happened("a")
        node = self.add({"kind": "leaf", "condition": happens("a"), "action": NOTHING}, position=0)
        self.happened("a")
        text = self.do("/Agent/memory", "create", text="Ada likes tea")
        found = self.do("/Agent/memory", "find", node=node)["records"]
        self.assertEqual([(one["node"], one["cause"]["what"], one["result"]["returned"]) for one in found], [(node, "external event probe/a", "success")])
        whole = self.do("/Agent/memory", "read", record=found[0]["record"])
        self.assertEqual(set(whole), {"node", "tick", "situation", "result", "time"})
        self.assertGreater(len(whole["situation"]["items"]), 1)
        self.assertEqual([one["node"] for one in self.do("/Agent/memory", "find", text="PROBE/A")["records"]], [node, LAST])
        self.assertEqual([one["text"] for one in self.do("/Agent/memory", "find", text="tea")["records"]], ["Ada likes tea"])
        one, other = self.content(text), self.content(found[0]["record"])
        self.assertEqual((one["programs"], one["permissions"]), (other["programs"], other["permissions"]))

    def test_a_tick_that_is_cut_short_leaves_no_record_without_a_result(self):
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))
        left[0].call("/Agent", "measure", {"came": left[0].value, "signals": []})
        record = left[0].call("/Agent", "trigger", {"node": LAST})["record"]
        self.open()
        self.w.begin()
        self.assertEqual(self.content(record)["result"]["ended"], "interrupted")

    def test_neither_a_record_nor_a_grown_node_causes_a_tick(self):
        self.go_to("/Agent/memory")
        before = self.last()
        self.happened("a")
        self.assertIsNotNone(self.grew())
        self.assertEqual(len(self.ticks(before)), 1)

    def test_the_last_records_of_a_node_are_found_among_thousands(self):
        self.happened("a")
        node = self.add({"kind": "leaf", "condition": happens("a"), "action": NOTHING}, position=0)
        for _ in range(5):
            self.happened("a")
        obj, one = self.w.resolve("/Agent/memory"), self.content("/Agent/memory/1")
        with mock.patch("os.fsync"), self.w._changing():
            own = self.w.content(obj)
            for number in range(own["records"] + 1, own["records"] + 3001):
                self.w._create(obj, str(number), one)
            self.w._change(obj, own | {"records": own["records"] + 3000})
        self.happened("a")
        before = self.last()
        found = execute(self.w, obj, "find", {"node": node, "limit": 4})
        self.assertEqual(([entry["node"] for entry in found["records"]], self.last() - before), ([node] * 4, 1 + 4))


class HarderWorldTests(TerminalCase):
    """The world began when the node that is there at the beginning did not hold for a weak signal."""

    EARLIER = of_most(44)  # as if this had been the least strength there is: it began at half of that

    def setUp(self):
        with mock.patch.object(signals, "LEAST_RECEIVED", self.EARLIER):
            super().setUp()
            self.acts[60] = self.ACT
            self.arrives(60)
            self.grown = self.grew()
            self.own = self.add({"kind": "leaf", "condition": [{"item": "cause", "direction": "not below", "threshold": of_most(99)}, *happens("own")], "action": NOTHING})
            self.as_of_an_earlier_version()
        self.assertGreater(self.level(LAST), 1)

    def anew(self, after=0):
        """The executions by which the first node got another condition."""
        return [one for one in self.w.executions(after, object=self.w.resolve(LAST), program="determine") if "condition" in one.arguments]

    def opened(self):
        self.open()
        self.w.begin()

    def test_the_first_node_begins_anew_once_and_no_other_does(self):
        others = [self.content(path)["condition"] for path in (self.grown, self.own)]
        self.opened()
        before = self.last()
        self.assertEqual(self.arrives(100 * signals.LEAST_RECEIVED / signals.MOST), (LAST, True))  # which it did not handle
        self.assertLess(self.threshold(LAST), signals.LEAST_RECEIVED)
        [change] = self.anew(before)
        self.assertEqual((change.cause.path, change.cause.program), ("/Agent", "determine"))
        self.assertEqual([self.content(path)["condition"] for path in (self.grown, self.own)], others)
        self.opened()
        before = self.last()
        self.happened("b")
        self.assertEqual(self.anew(before), [])

    def test_two_worlds_begin_anew_with_different_thresholds(self):
        begun = []
        for self.SEED in (1, 2):
            self.tearDownWorld()
            self.opened()
            before = self.last()
            self.happened("b")
            [change] = self.anew(before)
            begun.append(change.arguments["condition"][0]["threshold"])
        self.assertNotEqual(*begun)
        self.assertTrue(all(0 < one < signals.LEAST_RECEIVED for one in begun), begun)

    def harder(self):
        """The first node with another threshold, as somebody made it."""
        return self.content(LAST) | {"condition": [self.content(LAST)["condition"][0] | {"threshold": of_most(30)}]}

    def determine_the_last(self):
        """As a program by which the model changes the tree would: it gives the first node another threshold."""
        def answer(_given, _stopped):
            self.go.wakes[0].execution.call("/Agent", "determine", {"node": LAST, "condition": self.harder()["condition"]})
            return Reply()

        self.stand_in.answer = answer
        self.happened("c")
        self.assertGreater(self.level(LAST), 1)

    def test_what_was_determined_since_is_left_as_it_is(self):
        self.determine_the_last()
        self.left_as_it_is()

    def test_in_a_world_that_began_as_one_does_now_it_is_left_whatever_changed_it(self):
        self.doCleanups()
        TerminalCase.setUp(self)
        with self.w._changing():
            self.w._change(self.w.resolve(LAST), self.harder())
        self.as_of_an_earlier_version()
        self.left_as_it_is()

    def left_as_it_is(self):
        self.opened()
        before = self.last()
        self.happened("d")
        self.assertEqual(self.anew(before), [])
        self.assertGreater(self.level(LAST), 1)


# Another way to compute thresholds: fixed steps on the scale of the value, of the clock less than a second. A judgment of whatever came is kept
# below the least that can come, as `thresholds` promises of every way, and shares of what is left take the place of the steps there.


def _sign(direction):
    return 1 if direction == "not below" else -1


def _hundredth(what):
    """Of the scale of a value; the clock has none, and a second is taken there."""
    return 1 if what == "clock" else situation.greatest(what) / 100


def _initial(what, direction, draw, number=None, seconds=None, *, paired=False, below=None, above=None):
    if below is not None:
        return below + (above - below) * (0.4 + draw / 5)
    if number is not None:
        return number
    hardness = signals.LEAST_RECEIVED * (0.4 + draw / 5)
    return hardness if direction == "not below" else situation.greatest(what) - hardness


def _step(threshold, what, direction, step):
    return threshold + step * _hundredth(what) * _sign(direction)


def _inherited(threshold, source, target, draw, values=()):
    new = (threshold if source[1] == target[1] else situation.greatest(target[0]) - threshold) + (draw / 2 + 0.01) * _hundredth(target[0])
    return min([new, *values]) if target[1] == "not below" else max([new, *values])


FIXED_STEPS = {
    "initial": _initial,
    "set_to": lambda what, direction, number, was=None: number,
    "holds": lambda threshold, what, direction, value: value >= threshold if direction == "not below" else value <= threshold,
    "triggered": lambda threshold, what, direction: _step(threshold, what, direction, -0.5),
    "after_wake": lambda threshold, what, direction, due, was=None: _step(threshold, what, direction, -0.5 if due else 2.5),
    "passed": lambda threshold, what, direction, seconds: _step(threshold, what, direction, seconds / 86400),
    "inherited": _inherited,
}


class Replaced:
    def setUp(self):
        replaced = mock.patch.multiple(thresholds, **FIXED_STEPS)
        replaced.start()
        self.addCleanup(replaced.stop)
        super().setUp()


class OtherNumbers:
    """The numbers of `thresholds` are others, and nothing else is: those that were proposed for after a wake and for how fast the time goes."""

    def setUp(self):
        whole = thresholds.after_wake

        def after_wake(threshold, what, direction, due, was=None):
            def moved(hardness):
                return max(hardness, min(max(1.25 * hardness, hardness) + 0.015, thresholds.HARDEST))

            return whole(threshold, what, direction, True) if due else thresholds._moved(threshold, what, direction, moved)

        other = mock.patch.multiple(thresholds, DUE=0.5, HALF_WAY=120 * 86400.0, after_wake=after_wake)
        other.start()
        self.addCleanup(other.stop)
        super().setUp()


class OtherNumbersGrowthTests(OtherNumbers, GrowthTests):
    pass


class OtherNumbersHarderWorldTests(OtherNumbers, HarderWorldTests):
    pass


class ReplacedGrowthTests(Replaced, GrowthTests):
    pass


class ReplacedFarTests(Replaced, FarTests):
    pass


class ReplacedConversationTests(Replaced, ConversationTests):
    pass


class ReplacedSplitTests(Replaced, SplitTests):
    ROUNDS = 10


class ReplacedDeterminationTests(Replaced, DeterminationTests):
    pass


class ReplacedRepeatedTests(Replaced, RepeatedTests):
    pass


class ReplacedClockTests(Replaced, ClockTests):
    pass


class ReplacedEndTests(Replaced, EndTests):
    pass


class ReplacedRecordTests(Replaced, RecordTests):
    pass


if __name__ == "__main__":
    unittest.main()

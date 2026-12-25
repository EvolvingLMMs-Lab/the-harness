"""How the behavior tree of the Agent changes by itself (harness_agent.agent): the nodes that grow from wakes, whether the model was due to be
woken, the split of a node, and the records of all this. Nothing here depends on how thresholds are computed, and to show that, all of it
is also done with another way to compute them."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, growth, initial, situation, thresholds
from harness_agent.app import exchanged
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, World
from test_world_agent_tick import ADA, FIRST, AgentCase, happens, leaf
from test_world_agent_wake import BOB, call, calls_in, one_after_another
from test_world_objects import execute

LAST = FIRST + "/1"  # the node that wakes the model for what no other handles
DEEP = "/a/b/c/d/e/f/g/h/i/j/k"
NOTHING = {"kind": "nothing"}


class GrowthCase(AgentCase):
    def children(self):
        return [f"{FIRST}/{name}" for name in self.content(FIRST)["children"]]

    def items(self, path):
        return [one["item"] for one in self.content(path)["condition"]]

    def threshold(self, path, number=0):
        return self.content(path)["condition"][number]["threshold"]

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
        [record] = self.w.executions(tick.number - 1, limit=1)
        return [one["node"] for one in record.result["triggered"]]

    def clock(self):
        self.world_clock.now += initial.CLOCK_INTERVAL
        before = self.last()
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        [tick] = self.ticks(before)
        return self.triggered(tick)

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
                         (LAST, [{"what": "signal that arrived", "object": "/App/terminal", "cause": True}], NOTHING))
        self.assertEqual((self.ended[-1].due, self.ended[-1].grown, self.ended[-1].changed, len(self.stand_in.asked)), (True, grown, [], 1))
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
        self.assertEqual((second.due, second.grown in there), (True, True))
        release.set()
        self.settled()
        self.assertEqual((self.children(), first.due, first.grown), (there, False, None))
        self.assertGreater(self.threshold(LAST), before)
        self.assertEqual([one["result"]["due"] for one in self.records()[-2:]], [False, True])

    def test_the_model_adds_the_node_itself(self):
        self.stand_in.answer = one_after_another({"path": "/Agent/behavior_tree", "program": "add", "arguments": leaf("ok", "own", happens("a"))})
        there = self.children()
        self.happened("a")
        self.assertEqual((len(self.children()), self.ended[-1].grown, self.ended[-1].due), (len(there) + 1, None, True))
        self.assertEqual(len(self.happened("a")), 1)
        self.assertEqual(self.log(), ["own"])

    def test_an_object_that_lasts_is_named_itself_and_of_what_comes_anew_what_contains_it(self):
        self.do("/App/probe", "make", name="old")
        self.happened("a", "/App/probe/old")
        self.world_clock.now += growth.JUST_CREATED + 1
        self.happened("b", "/App/probe/old")
        self.assertEqual([self.items(wake.grown) for wake in self.ended[-2:]], [
            [{"what": "external event probe/a", "in": "/App/probe", "cause": True}], [{"what": "external event probe/b", "object": "/App/probe/old", "cause": True}]])

    def test_a_clock_event_is_handled_where_it_was_and_not_elsewhere(self):
        self.go_to("/App/terminal")
        self.assertEqual(self.clock(), [LAST])
        grown = self.ended[-1].grown
        strongest = next(one for one in self.records()[-1]["situation"]["items"] if one["what"] == "strongest signal received")
        self.assertEqual(self.items(grown), [{"what": "clock event", "object": None, "cause": True}, {"what": "strongest signal received", "object": strongest["object"]}])
        asked = len(self.stand_in.asked)
        self.assertEqual((self.clock(), len(self.stand_in.asked)), ([grown], asked))
        with self.w._changing():  # so that it is another object there
            self.w._create(self.w.resolve("/a"), "b", {})
        self.go_to("/a/b")
        asked = len(self.stand_in.asked)
        self.assertEqual((self.clock(), len(self.stand_in.asked)), ([LAST], asked + 1))

    def test_a_wake_of_which_nothing_is_known_grows_nothing(self):
        there, before = self.children(), self.threshold(LAST)

        def answer(_given, _stopped):
            raise OSError("no network")

        self.stand_in.answer = answer
        self.happened("a")
        self.assertEqual((self.children(), self.ended[-1].due, self.records()[-1]["result"]),
                         (there, None, {"calls": [], "ended": "failed", "reason": "OSError: no network"}))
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
        self.assertEqual((self.ended[-1].changed, self.ended[-1].due, self.content(self.ended[-1].grown)["action"]["kind"]), ([], True, "wake"))
        self.happened("a")
        self.assertEqual((self.ended[-1].grown, self.ended[-1].due), (None, False))
        self.stand_in.answer = one_after_another(call("/Agent/memory", "create", text="a"))
        self.happened("a")
        self.assertTrue(self.ended[-1].due)  # by its own memory

    def test_the_model_calls_no_step_of_the_agent(self):
        steps = (("conclude", {"record": "/Agent/memory/1", "result": {"calls": []}}), ("split", {"node": LAST, "children": []}), ("trigger", {"node": LAST}))
        self.stand_in.answer = one_after_another(
            *(call("/Agent", program, **given) for program, given in steps), call(LAST, "trigger"), call(LAST, "settle", due=True), call(LAST, "pass_time", time=0),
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

    def test_what_the_model_acts_on_wakes_it_again_by_a_node_of_its_own(self):
        self.stand_in.answer = one_after_another(call("/App/chat", "send", participant=ADA, content={"text": "hello"}))
        self.assertEqual(self.said(), [LAST])
        grown = self.ended[-1].grown
        self.assertEqual((self.items(grown), self.content(grown)["action"], self.ended[-1].due),
                         ([{"what": "external event chat/message", "in": "/App/chat/test:ada", "cause": True}], self.content(LAST)["action"], True))
        before, asked = self.threshold(LAST), len(self.stand_in.asked)
        self.assertEqual(self.said("and"), [grown])
        self.assertEqual((self.threshold(LAST), len(self.stand_in.asked) - asked, self.ended[-1].due, self.ended[-1].grown), (before, 2, True, None))
        self.assertIn("test:ada/3", self.stand_in.asked[-1][1]["text"])
        self.assertEqual(self.said("hi", BOB), [LAST])

    def test_a_record_has_what_the_model_asked_for(self):
        self.stand_in.answer = one_after_another(call("/App/chat", "send", participant=ADA, content={"text": "a"}), call("/App/none", "read"))
        self.happened("a")
        sent, none = self.records()[-1]["result"]["calls"]
        self.assertEqual(sent, call("/App/chat", "send", participant=ADA, content={"text": "a"}) | {"result": "/App/chat/test:ada/1"})
        self.assertIn("no object", none["failed"])


class ConversationTests(GrowthCase):
    """The Agent is at the top level, where the signal of each new message arrives."""

    def test_in_the_end_a_message_wakes_the_model_once(self):
        def answer(given, _stopped):
            asked = "external event chat/message" in given[1]["text"] and not calls_in(given)
            return Reply([call("/App/chat", "send", participant=ADA, content={"text": "hello"})] if asked else [])

        self.stand_in.answer, counts = answer, []
        for number in range(1, 7):
            self.stand_in.asked.clear()
            ended = len(self.ended)
            self.said(str(number))
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("chat", "sent", object=f"/App/chat/test:ada/{2 * number}"))
            self.settled()
            self.world_clock.now += 3600
            counts.append((len(self.ended) - ended, len(self.stand_in.asked)))  # one request to act and one after it, for the answer
        self.assertEqual(counts, [(3, 4)] + [(1, 2)] * 5)
        self.assertEqual([self.content(f"/App/chat/test:ada/{number}")["content"]["text"] for number in (11, 12)], ["6", "hello"])


class SplitTests(GrowthCase):
    AT = FAR = "/a"

    def setUp(self):
        super().setUp()
        self.near = False

        def answer(given, _stopped):
            return Reply([call("/App/probe", "ok", n=1)] if self.near and "probe/a" in given[1]["text"] and not calls_in(given) else [])

        self.stand_in.answer = answer

    def times(self, near, count):
        self.near = near
        self.go_to("/App" if near else "/App/terminal")
        return [self.happened("a") for _ in range(count)]

    def test_a_node_whose_situations_have_different_results_becomes_two(self):
        self.assertEqual(self.times(True, 1), [[LAST]])
        grown = self.ended[-1].grown
        whole = self.content(grown)
        self.assertEqual(self.times(True, growth.ENOUGH), [[grown]] * growth.ENOUGH)
        self.assertEqual(self.times(False, growth.ENOUGH - 1), [[grown]] * (growth.ENOUGH - 1))
        self.assertEqual(self.content(grown)["kind"], "leaf")  # there are too few of the other yet
        before = self.threshold(grown)
        self.times(False, 1)
        self.assertEqual((self.content(grown)["kind"], self.names(grown), self.content(grown)["condition"], "action" in self.content(grown)),
                         ("Selector", ["1", "2"], [], False))
        weak, strong = f"{grown}/1", f"{grown}/2"
        near = {"what": "strongest signal received", "object": "/App/probe"}  # both here and there
        self.assertEqual([(self.items(path), self.content(path)["condition"][-1]["direction"], self.content(path)["action"]) for path in (weak, strong)],
                         [([*self.items_of(whole), near], "not above", NOTHING), ([*self.items_of(whole), near], "not below", whole["action"])])
        self.assertEqual(set(self.content(weak)), set(whole))
        for path in (weak, strong):
            self.assertNotEqual(self.threshold(path), self.threshold(LAST))
            self.assertLess(abs(self.threshold(path) - before), 10)
        self.assertNotEqual(self.threshold(weak), self.threshold(strong))
        asked = len(self.stand_in.asked)
        self.assertEqual(self.times(False, 2), [[weak]] * 2)
        self.assertEqual(len(self.stand_in.asked), asked)
        log = len(self.log())
        self.assertEqual((self.times(True, 1), len(self.log())), ([[strong]], log + 1))

    @staticmethod
    def items_of(node):
        return [one["item"] for one in node["condition"]]

    def test_what_cannot_be_kept_apart_is_not_split(self):
        self.times(True, 1)
        grown = self.ended[-1].grown
        for _ in range(growth.ENOUGH + 1):
            for self.near in (True, False):  # in the same place
                self.world_clock.now += 60
                self.assertEqual(self.happened("a"), [grown])
        self.near = False  # and not by the clock either, which would keep what was from what comes
        for _ in range(growth.ENOUGH):
            self.happened("a")
        self.assertEqual(self.content(grown)["kind"], "leaf")

    def test_which_judgment_is_found(self):
        def now(strong, other, cause=50):
            return {"items": [situation.item("signal that arrived", cause, "/x"), situation.item("signal received", strong, "/a"),
                              situation.item("signal received", other, "/b")], "cause": 0}

        acts, rests, more = frozenset({("/p", "ok")}), frozenset(), frozenset({("/p", "more")})
        records = [(now(60 + n, 20 + n), acts) for n in range(4)] + [(now(20 + n, 10 + n), rests) for n in range(4)]
        self.assertEqual(growth.apart(records), ({"what": "signal received", "object": "/a"}, 41.5, ([4, 5, 6, 7], [0, 1, 2, 3])))
        self.assertIsNone(growth.apart(records[:7]))
        self.assertIsNone(growth.apart([*records, (now(61, 21), rests)]))
        self.assertIsNone(growth.apart([*records[:4], *((one, frozenset({n})) for n, (one, _) in enumerate(records[4:]))]))  # each only once
        self.assertEqual(growth.apart([*records, (now(90, 5), more)])[2], ([4, 5, 6, 7], [0, 1, 2, 3, 8]))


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
        self.assertEqual(sequence["result"], {"calls": [], "returned": "failure"})
        made = {"path": "/App/probe", "program": "ok", "arguments": {"n": 1}}
        self.assertEqual(first["result"], {"calls": [made], "returned": "success"})
        [failed] = second["result"]["calls"]
        self.assertEqual((failed["program"], "it fails" in failed["failed"], second["result"]["returned"]), ("fail", True, "failure"))
        self.assertEqual(woke["result"], {"calls": [], "ended": "done", "reason": None, "due": False})  # another node handles this, though it fails
        self.assertEqual(set(self.content("/Agent/memory/1")), {"node", "situation", "result", "time", "programs", "permissions"})

    def test_the_records_are_found_and_are_of_one_kind_with_what_the_model_records(self):
        self.happened("a")
        node = self.ended[-1].grown
        self.happened("a")
        text = self.do("/Agent/memory", "create", text="Ada likes tea")
        found = self.do("/Agent/memory", "find", node=node)["records"]
        self.assertEqual([(one["node"], one["cause"]["what"], one["result"]["returned"]) for one in found], [(node, "external event probe/a", "success")])
        whole = self.do("/Agent/memory", "read", record=found[0]["record"])
        self.assertEqual(set(whole), {"node", "situation", "result", "time"})
        self.assertGreater(len(whole["situation"]["items"]), 1)
        self.assertEqual([one["node"] for one in self.do("/Agent/memory", "find", text="PROBE/A")["records"]], [node, LAST])
        self.assertEqual([one["text"] for one in self.do("/Agent/memory", "find", text="tea")["records"]], ["Ada likes tea"])
        one, other = self.content(text), self.content(found[0]["record"])
        self.assertEqual((one["programs"], one["permissions"]), (other["programs"], other["permissions"]))

    def test_a_wake_that_is_cut_short_is_in_the_record(self):
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answer(given, _stopped):
            if not calls_in(given):
                return Reply([call("/App/probe", "ok", n=1)])
            asked.set()
            release.wait(20)
            return Reply()

        self.stand_in.answer, there = answer, self.children()
        self.happen("a")
        self.assertTrue(asked.wait(20))
        [wake], before = self.go.wakes, self.go
        self.assertIsNone(self.content(wake.record)["result"])
        after = self.threshold(LAST)
        self.open()
        self.w.begin()
        release.set()
        self.assertTrue(before.wait(wake, 20))
        record = self.content(wake.record)
        self.assertEqual((record["node"], record["result"]["ended"], [one["program"] for one in record["result"]["calls"]]), (LAST, "interrupted", ["ok"]))
        self.assertEqual((self.children(), self.threshold(LAST)), (there, after))

    def test_a_tick_that_is_cut_short_leaves_no_record_without_a_result(self):
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))
        left[0].call(".", "measure", {"came": left[0].value, "signals": [], "nodes": []})
        record = left[0].call(".", "trigger", {"node": LAST})["record"]
        self.open()
        self.w.begin()
        self.assertEqual(self.content(record)["result"]["ended"], "interrupted")

    def test_neither_a_record_nor_a_grown_node_causes_a_tick(self):
        self.go_to("/Agent/memory")
        before = self.last()
        self.happened("a")
        self.assertIsNotNone(self.ended[-1].grown)
        self.assertEqual(len(self.ticks(before)), 1)

    def test_the_last_records_of_a_node_are_found_among_thousands(self):
        self.happened("a")
        node = self.ended[-1].grown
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
        with mock.patch.object(World, "content", autospec=True, side_effect=World.content) as read:
            self.assertIsNone(growth.parts(self.w, node))
        self.assertLessEqual(read.call_count, 6 + 1)


# Another way to compute thresholds: fixed steps on the scale of the value. The clock is judged by no node here.


def _sign(direction):
    return 1 if direction == "not below" else -1


def _initial(what, direction, draw, number=None):
    return number if number is not None else (30 if direction == "not below" else 70) + draw


def _inherited(threshold, source, target, draw, values=()):
    new = (threshold if source[1] == target[1] else 100 - threshold) + draw / 2 + 0.01
    return min([new, *values]) if target[1] == "not below" else max([new, *values])


FIXED_STEPS = {
    "initial": _initial,
    "holds": lambda threshold, what, direction, value: value >= threshold if direction == "not below" else value <= threshold,
    "triggered": lambda threshold, what, direction: threshold - 0.5 * _sign(direction),
    "after_wake": lambda threshold, what, direction, due: threshold + (-0.5 if due else 1) * _sign(direction),
    "passed": lambda threshold, what, direction, seconds: threshold + seconds / 86400 * _sign(direction),
    "inherited": _inherited,
}


class Replaced:
    def setUp(self):
        replaced = mock.patch.multiple(thresholds, **FIXED_STEPS)
        replaced.start()
        self.addCleanup(replaced.stop)
        super().setUp()


class ReplacedGrowthTests(Replaced, GrowthTests):
    pass


class ReplacedFarTests(Replaced, FarTests):
    pass


class ReplacedConversationTests(Replaced, ConversationTests):
    pass


class ReplacedSplitTests(Replaced, SplitTests):
    pass


class ReplacedRecordTests(Replaced, RecordTests):
    pass


if __name__ == "__main__":
    unittest.main()

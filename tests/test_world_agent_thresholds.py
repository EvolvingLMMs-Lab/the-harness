"""How the thresholds of the nodes of the Agent change (harness_agent.agent): by triggers, by the time that passes, by whether the model was due to
be woken, and what a node begins with; and that nodes are triggered differently because of it."""

from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, thresholds
from harness_agent.agent.thresholds import EASIEST, HARDEST, NOT_ABOVE, NOT_BELOW
from harness_agent.app import exchanged
from harness_agent.world import EXTERNAL_EVENT, Call, signals
from test_world_agent_growth import LAST, GrowthCase
from test_world_agent_tick import happens, judged, leaf

DAY = 86400.0
KINDS = [(what, direction, given) for direction in (NOT_BELOW, NOT_ABOVE) for what, given in ((None, 40), ("remaining quota", 99), ("clock", 5e6), (None, 0), (None, 100))]


def nothing(condition):
    return {"kind": "leaf", "condition": condition, "action": {"kind": "nothing"}}


class OperationTests(unittest.TestCase):
    def easier(self, one, other, direction):
        """How much easier the first is to hold than the second."""
        one, other = (threshold["at"] if isinstance(threshold, dict) else threshold for threshold in (one, other))
        return other - one if direction == NOT_BELOW else one - other

    def test_each_change_goes_its_way_for_every_value_and_both_directions(self):
        for what, direction, given in KINDS:
            with self.subTest(what=what, direction=direction, given=given):
                begun = thresholds.initial(what, direction, 0.5, given)
                once = thresholds.triggered(begun, what, direction)
                self.assertGreaterEqual(self.easier(once, begun, direction), 0)
                self.assertGreaterEqual(self.easier(thresholds.after_wake(once, what, direction, True), once, direction), 0)
                self.assertLess(self.easier(thresholds.after_wake(once, what, direction, False), begun, direction), 1e-9)
                later = thresholds.passed(once, what, direction, 30 * DAY)
                self.assertLess(self.easier(later, once, direction), 1e-9)
                halves = thresholds.passed(thresholds.passed(once, what, direction, 10 * DAY), what, direction, 20 * DAY)
                self.assertAlmostEqual(self.easier(halves, later, direction), 0, places=3)
                self.assertEqual(thresholds.passed(once, what, direction, -5), once)

    def test_the_greatest_value_always_holds(self):
        for direction, value in ((NOT_BELOW, 100), (NOT_ABOVE, 0)):
            late = thresholds.passed(thresholds.initial(None, direction, 0.5), None, direction, 1e6 * DAY)
            self.assertTrue(thresholds.holds(late, None, direction, value))
            self.assertFalse(thresholds.holds(late, None, direction, 99.9 if value else 0.1))

    def test_a_new_node_inherits_how_easy_it_is_to_hold(self):
        for draw in (0.0, 0.3, 0.999):
            new = thresholds.inherited(60, (None, NOT_BELOW), ("signal that arrived", NOT_BELOW), draw)
            self.assertLessEqual(abs(new - 60), 0.1 * (60 - EASIEST) + 1e-9)
            self.assertAlmostEqual(thresholds.inherited(60, (None, NOT_BELOW), ("remaining quota", NOT_ABOVE), draw), 100 - new)
            self.assertTrue(thresholds.holds(thresholds.inherited(60, (None, NOT_BELOW), (None, NOT_BELOW), draw, [57.3]), None, NOT_BELOW, 57.3))
        clock = ("clock", NOT_BELOW)
        self.assertTrue(thresholds.holds(thresholds.inherited(thresholds.initial("clock", NOT_BELOW, 0, 5e6), clock, clock, 0.999, [4.99e6]), *clock, 4.99e6))

    def test_what_it_begins_with_is_perturbed(self):
        begun = [thresholds.initial(None, NOT_BELOW, draw) for draw in (0.0, 0.5, 0.999)]
        self.assertEqual([round(one, 1) for one in begun], [18.6, 22.0, 25.4])

    def test_no_operation_knows_which_node_it_is_for(self):
        for name in ("initial", "holds", "triggered", "after_wake", "passed", "inherited"):
            self.assertLessEqual(set(inspect.signature(getattr(thresholds, name)).parameters),
                                 {"threshold", "what", "direction", "draw", "number", "value", "due", "seconds", "source", "target", "values"})


class ThresholdCase(GrowthCase):
    AT = FAR = "/a"

    def pass_days(self, days):
        self.world_clock.now += days * DAY


class TriggerTests(ThresholdCase):
    def test_a_node_that_is_triggered_near_is_then_triggered_farther_away_and_after_a_long_time_nowhere(self):
        browser = self.w.resolve("/App/browser")
        near, far = (self.w.received(browser, self.w.resolve(path)) for path in ("/App", "/"))
        self.assertGreater(near - 1, far)
        node = self.add(nothing(judged("signal that arrived", "/App/browser", near - 1)))

        def arrives(step):
            """The Agent moves, and whether the node is triggered."""
            before = self.last()
            self.do("/Agent", "move", step=step)
            self.settled()
            [tick] = self.ticks(before)
            return node in self.triggered(tick)

        self.assertEqual([arrives(".."), arrives("a")], [False, False])
        self.assertFalse(arrives(".."))
        begun = self.threshold(node)
        for _ in range(3):
            self.assertTrue(arrives("App"))
            arrives("..")
        self.assertLess(self.threshold(node), begun)
        arrives("a")
        self.assertTrue(arrives(".."))
        arrives("a")
        self.pass_days(120)
        low = self.threshold(node)
        self.assertFalse(arrives(".."))
        self.assertGreater(self.threshold(node), low)
        self.pass_days(200)
        self.assertFalse(arrives("App"))

    def test_a_node_that_is_triggered_all_the_time_stays_easy(self):
        often, never = (self.add(nothing(judged(f"external event probe/{kind}", threshold=40))) for kind in "ab")
        begun, seen = self.threshold(often), []
        for _ in range(25):
            self.pass_days(1)
            for _ in range(3):
                self.assertEqual(self.happened("a"), [often])
            seen.append(self.threshold(often))
        self.assertLess(max(seen[-10:]) - min(seen[-10:]), 1)
        self.assertLess(seen[-1], (begun + EASIEST) / 2)
        self.assertGreater(self.threshold(never), begun)

    def test_each_node_changes_whichever_it_is(self):
        self.happened("a", "/App/chat")
        self.happened("b")
        self.clock()
        self.add({"kind": "Selector", "condition": judged("external event probe/c", threshold=40), "children": [leaf("ok", 1, judged("remaining quota", threshold=60, direction="not above"))]})
        self.add(leaf("ok", 2, judged("clock", threshold=2e6)))
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        for _ in range(2):
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))
        every = [one["node"] for one in self.do("/Agent/behavior_tree", "read") if one["condition"]]
        self.assertGreater(len(every), 6)
        conditions = lambda: {path: self.content(path)["condition"] for path in every}
        hardness = lambda one: (thresholds._hardness(one["threshold"], one["item"]["what"] if one["item"] != "cause" else None, one["direction"]))
        begun = conditions()
        for path in every:
            self.assertEqual(left[0].call(".", "trigger", {"node": path})["condition"], begun[path])
        triggered = conditions()
        self.pass_days(3)
        left[1].call(".", "measure", {"came": left[1].value, "signals": [], "nodes": every})
        later = conditions()
        for path in every:
            for one, two, three in zip(begun[path], triggered[path], later[path]):
                with self.subTest(path, item=one["item"]):
                    self.assertLess(hardness(two), hardness(one))
                    self.assertGreater(hardness(three), hardness(two))
                    self.assertLess(hardness(three), HARDEST)

    def test_only_a_tick_lets_the_time_pass(self):
        self.happened("a")
        still, before = self.disk(), self.last()
        self.pass_days(40)
        self.w.begin()
        self.w.signals(None), self.w.earliest_awaited_time()
        self.assertEqual(self.disk(), still)
        old = {path: self.threshold(path) for path in self.children()}
        [node] = self.happened("a")
        self.assertTrue(all(self.threshold(path) > old[path] for path in self.children()))
        passed = [one for one in self.w.executions(before) if one.program == "pass_time"]
        self.assertEqual(sorted(one.path for one in passed), sorted(self.children()))
        [measure] = {one.cause.number for one in passed}
        [measure] = self.w.executions(measure - 1, limit=1)
        self.assertTrue(measure.program == "measure" and isinstance(measure.cause, Call) and measure.cause.program == "tick")
        self.assertEqual({self.content(path)["computed_until"] for path in self.children()}, {self.world_clock.now})
        self.assertNotIn(node, [LAST])

    def test_what_a_wake_does_to_the_node_that_began_it(self):
        begun, kind = self.threshold(LAST), (None, NOT_BELOW)
        self.happened("a")
        self.assertEqual(self.threshold(LAST), thresholds.after_wake(thresholds.triggered(begun, *kind), *kind, True))

        def answer(_given, _stopped):  # another than the model has a node added meanwhile
            self.add(nothing(happens("b")))
            return Reply()

        self.stand_in.answer = answer
        begun = self.threshold(LAST)
        self.happened("b")
        self.assertEqual((self.ended[-1].due, self.threshold(LAST)), (False, thresholds.after_wake(thresholds.triggered(begun, *kind), *kind, False)))
        self.assertGreater(self.threshold(LAST), begun)

    def test_a_grown_node_inherits(self):
        begun = self.threshold(LAST)
        self.happened("a")
        [wake] = self.ended[-1:]
        new = self.threshold(wake.grown)
        self.assertEqual(new, thresholds.inherited(begun, (None, NOT_BELOW), ("external event probe/a", NOT_BELOW), self.w.drawn(f"{wake.record} 0"), [100]))
        self.assertNotEqual(new, begun)
        self.assertLessEqual(abs(new - begun), 0.1 * (begun - EASIEST) + 1e-9)

    def test_a_grown_node_holds_for_the_situation_it_grew_from(self):
        begun = self.threshold(LAST)
        # It arrives just strong enough for the node that wakes the model, and the random perturbation is upwards.
        with mock.patch.object(signals, "received", lambda whole, distance: {0: whole, 1: begun}.get(distance, 0)), \
                mock.patch.object(self.w, "drawn", lambda name: 0.999):
            self.assertEqual(self.signal_of("/App/terminal"), [LAST])
        self.assertEqual(self.threshold(self.ended[-1].grown), begun)


class TwoAgentsTests(ThresholdCase):
    def another(self, seed):
        case = type(self)("test_two_agents")
        case.SEED = seed
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_two_agents(self):
        with mock.patch.object(signals, "_drawn", lambda seed, name: 0.0):  # so that all signals are the same for them
            cases = [self.another(seed) for seed in (1, 2, 1)]
            nodes = [case.add(nothing(happens("a") + [{"item": {"what": "signal received", "object": "/App/browser"}, "direction": NOT_BELOW}])) for case in cases]
            [node] = set(nodes)
            begun = [case.threshold(node, 1) for case in cases]
            self.assertNotEqual(begun[0], begun[1])
            self.assertEqual(begun[0], begun[2])
            self.assertEqual(*(case.threshold(LAST) for case in (cases[0], cases[2])))
            self.assertNotEqual(*(case.threshold(LAST) for case in cases[:2]))
            easy, hard = sorted(cases[:2], key=lambda case: case.threshold(node, 1))
            low, high = easy.threshold(node, 1), hard.threshold(node, 1)
            self.assertGreater(high - low, 0.5)

            def triggers(case, strength):
                with mock.patch.object(signals, "received", lambda _whole, _distance: strength):
                    return node in case.happened("a")

            between = round((low + high) / 2, 1)
            found = [[triggers(case, between) for _ in range(5)] for case in (easy, hard)]
            self.assertEqual(found, [[True] * 5, [False] * 5])
            self.assertLess(easy.threshold(node, 1), low)
            self.assertEqual(hard.threshold(node, 1), high)
            self.assertEqual([triggers(case, low - 2) for case in (easy, hard)], [True, False])  # which neither did at first


if __name__ == "__main__":
    unittest.main()

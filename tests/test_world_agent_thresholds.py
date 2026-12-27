"""How the thresholds of the nodes of the Agent change (harness_agent.agent): by triggers, by the time that passes, by whether the model was due to
be woken, and what a node begins with; and that nodes are triggered differently because of it."""

from __future__ import annotations

import inspect
import random
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, growth, nodes, situation, thresholds
from harness_agent.agent.tick import read_tree
from harness_agent.agent.thresholds import NOT_ABOVE, NOT_BELOW
from harness_agent.app import exchanged
from harness_agent.world import EXTERNAL_EVENT, Call, signals
from harness_agent.world.signals import LEAST_RECEIVED, MOST
from test_world_agent_growth import LAST, GrowthCase, TerminalCase
from test_world_agent_tick import ADA, happens, judged, leaf
from test_world_agent_wake import call, one_after_another

DAY = 86400.0
KINDS = [(what, direction, given) for direction in (NOT_BELOW, NOT_ABOVE) for what, given in ((None, 40), ("remaining quota", 99), ("clock", 5e6), (None, 0), (None, 100))]


def nothing(condition):
    return {"kind": "leaf", "condition": condition, "action": {"kind": "nothing"}}


WHATEVER, NAMED = None, "signal that arrived"


def hardness(threshold, what, direction):
    return thresholds._hardness(threshold, what, direction)


def with_hardness(number, direction):
    return number if direction == NOT_BELOW else MOST - number


def not_due(threshold, what, direction=NOT_BELOW):
    """After a trigger, and the wake that it began and for which the model was not due."""
    return thresholds.after_wake(thresholds.triggered(threshold, what, direction), what, direction, False)


def not_due_until_it_rests(threshold, what, value):
    count = 0
    while thresholds.holds(threshold, what, NOT_BELOW, value) and count < 1000:
        threshold, count = not_due(threshold, what), count + 1
    return count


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
                due, not_due = (thresholds.after_wake(once, what, direction, one) for one in (True, False))
                later = thresholds.passed(once, what, direction, 30 * DAY)
                if hardness(begun, what, direction) > 0:  # else every value holds already
                    self.assertGreater(self.easier(once, begun, direction), 0)
                    self.assertGreater(self.easier(due, once, direction), 0)
                if what is not None or hardness(begun, what, direction) < MOST:  # there is no way left for one of whatever came
                    self.assertGreater(self.easier(begun, not_due, direction), 0)  # than before the trigger, whatever that did
                self.assertGreater(self.easier(once, later, direction), 0)
                halves = thresholds.passed(thresholds.passed(once, what, direction, 10 * DAY), what, direction, 20 * DAY)
                self.assertAlmostEqual(self.easier(halves, later, direction), 0, places=3)
                self.assertEqual(thresholds.passed(once, what, direction, -5), once)

    def test_one_of_whatever_came_holds_for_all_that_can_come_whatever_happened(self):
        for direction in thresholds.DIRECTIONS:
            with self.subTest(direction):
                of = lambda threshold: hardness(threshold, WHATEVER, direction)
                threshold = begun = thresholds.initial(WHATEVER, direction, 0.999)
                for _ in range(200):
                    before, threshold = threshold, thresholds.triggered(threshold, WHATEVER, direction)
                    self.assertTrue(0 < of(threshold) < of(before))
                threshold = begun
                for _ in range(20):
                    before, threshold = threshold, not_due(threshold, WHATEVER, direction)
                    self.assertTrue(of(before) < of(threshold) < LEAST_RECEIVED)
                    self.assertTrue(of(threshold) < of(thresholds.passed(threshold, WHATEVER, direction, 30 * DAY)) < LEAST_RECEIVED)
                for _ in range(2000):
                    threshold = not_due(threshold, WHATEVER, direction)
                    self.assertLess(of(threshold), LEAST_RECEIVED)
                self.assertLess(of(thresholds.passed(threshold, WHATEVER, direction, 1e6 * DAY)), LEAST_RECEIVED)
                # Wakes at the same time: all triggers come before what the wakes do.
                threshold = thresholds.passed(begun, WHATEVER, direction, 365 * DAY)
                for _ in range(20):
                    threshold = thresholds.triggered(threshold, WHATEVER, direction)
                for number in range(20):
                    threshold = thresholds.after_wake(threshold, WHATEVER, direction, number == 0)
                self.assertLess(of(threshold), LEAST_RECEIVED)

    def test_one_of_whatever_came_that_was_given_harder_goes_towards_the_greatest_value(self):
        for direction in thresholds.DIRECTIONS:
            with self.subTest(direction):
                of = lambda threshold: hardness(threshold, WHATEVER, direction)
                threshold = begun = thresholds.initial(WHATEVER, direction, 0.5, with_hardness(30, direction))
                for _ in range(20):
                    before, threshold = threshold, not_due(threshold, WHATEVER, direction)
                    self.assertTrue(of(before) < of(threshold) < MOST)
                for _ in range(2000):
                    threshold = not_due(threshold, WHATEVER, direction)
                    self.assertLess(of(threshold), MOST)
                self.assertGreater(of(threshold), 99)
                self.assertLess(of(thresholds.triggered(begun, WHATEVER, direction)), 30)
                self.assertTrue(30 < of(thresholds.passed(begun, WHATEVER, direction, DAY)) < of(thresholds.passed(begun, WHATEVER, direction, 1e6 * DAY)) < MOST)
                beyond = with_hardness(105, direction)  # of a world that began with an earlier version
                self.assertEqual(thresholds.passed(beyond, WHATEVER, direction, 30 * DAY), beyond)
                self.assertLessEqual(of(not_due(beyond, WHATEVER, direction)), 105)

    def test_one_that_says_of_what_it_is_leads_beyond_every_value(self):
        for item, what in (("cause", WHATEVER), ({"what": NAMED, "object": None}, NAMED), (nodes.any_of([{"what": NAMED, "object": "/App"}, {"what": NAMED, "in": "/a"}]), NAMED)):
            self.assertEqual(nodes.kind_of({"item": item, "direction": NOT_BELOW}), (what, NOT_BELOW))  # also if it is of whatever object
        for direction, greatest in ((NOT_BELOW, MOST), (NOT_ABOVE, 0)):
            with self.subTest(direction):
                of = lambda threshold: hardness(threshold, NAMED, direction)
                begun = threshold = thresholds.initial(NAMED, direction, 0.5)
                for _ in range(200):
                    threshold = not_due(threshold, NAMED, direction)
                self.assertFalse(thresholds.holds(threshold, NAMED, direction, greatest))
                self.assertLess(of(threshold), 120)
                after = [thresholds.holds(thresholds.passed(begun, NAMED, direction, days * DAY), NAMED, direction, greatest) for days in (154, 156, 365)]
                self.assertEqual(after, [True, False, False])
                rests = with_hardness(105, direction)
                self.assertTrue(105 < of(thresholds.passed(rests, NAMED, direction, 30 * DAY)) < 120)

    def test_one_of_the_clock_gets_harder_with_the_time_as_far_as_its_scale_goes(self):
        begun = thresholds.initial("clock", NOT_BELOW, 0.5, 1e9, 3600)
        self.assertAlmostEqual(hardness(thresholds.passed(begun, "clock", NOT_BELOW, 1e6 * DAY), "clock", NOT_BELOW), 100, places=3)
        for _ in range(200):
            begun = not_due(begun, "clock")
        self.assertGreater(hardness(begun, "clock", NOT_BELOW), 100)
        self.assertEqual(thresholds.passed(begun, "clock", NOT_BELOW, 30 * DAY), begun)

    def test_wherever_a_threshold_is(self):
        dice = random.Random(0)
        for _ in range(20000):
            what, direction = dice.choice((WHATEVER, NAMED)), dice.choice(thresholds.DIRECTIONS)
            low = what is WHATEVER and dice.random() < 0.5
            # One of whatever came that a trigger takes below the least there is stays there, so the first tenth above that is left out.
            at = dice.uniform(1e-6, 0.0999) if low else dice.uniform(LEAST_RECEIVED / 0.9 + 1e-6, 99.9) if what is WHATEVER else 10 ** dice.uniform(-6, 2.05)
            threshold, seconds = with_hardness(at, direction), dice.uniform(60, 400 * DAY)
            of = lambda one: hardness(one, what, direction)
            at, triggered = of(threshold), thresholds.triggered(threshold, what, direction)
            due, harder, later = thresholds.after_wake(triggered, what, direction, True), not_due(threshold, what, direction), thresholds.passed(threshold, what, direction, seconds)
            with self.subTest(what=what, direction=direction, at=at, seconds=seconds):
                self.assertTrue(0 < of(due) < of(triggered) < at < min(of(harder), of(later)))
                if what is WHATEVER:
                    self.assertLess(max(of(harder), of(later)), LEAST_RECEIVED if low else MOST)
                value = round(dice.uniform(LEAST_RECEIVED, 99.9), 1)
                target = (what if low else NAMED, dice.choice(thresholds.DIRECTIONS))
                draws = dice.random(), dice.random()
                new = [thresholds.inherited(threshold, (what, direction), target, draw, [value]) for draw in draws]
                self.assertNotEqual(*new)
                self.assertTrue(all(thresholds.holds(one, *target, value) for one in new))
                if target[0] is WHATEVER:
                    self.assertLess(max(hardness(one, *target) for one in new), LEAST_RECEIVED)

    def test_a_new_node_inherits_how_easy_it_is_to_hold(self):
        for draw in (0.0, 0.3, 0.999):
            new = thresholds.inherited(60, (None, NOT_BELOW), ("signal that arrived", NOT_BELOW), draw)
            self.assertLessEqual(abs(new - 60), 0.1 * 60 + 1e-9)
            self.assertAlmostEqual(thresholds.inherited(60, (None, NOT_BELOW), ("remaining quota", NOT_ABOVE), draw), 100 - new)
            covers = thresholds.inherited(60, (None, NOT_BELOW), (None, NOT_BELOW), draw, iter([57.3]))
            self.assertTrue(57.3 * 0.9 / 1.1 - 1e-9 <= covers <= 57.3)
        clock = ("clock", NOT_BELOW)
        self.assertTrue(thresholds.holds(thresholds.inherited(thresholds.initial("clock", NOT_BELOW, 0, 5e6), clock, clock, 0.999, [4.99e6]), *clock, 4.99e6))
        far = 5e6 - thresholds.CLOCK_RANGE  # easier than the easy end of the scale
        self.assertEqual(thresholds.inherited(thresholds.initial("clock", NOT_BELOW, 0, 5e6), clock, clock, 0.5, [far])["at"], far)

    def test_what_it_begins_with_is_below_all_that_can_come_and_is_perturbed(self):
        for what in (WHATEVER, NAMED):
            for direction in thresholds.DIRECTIONS:
                begun = [hardness(thresholds.initial(what, direction, draw), what, direction) for draw in (0.0, 0.5, 0.999)]
                self.assertEqual([round(one, 3) for one in begun], [0.04, 0.05, 0.06])
        self.assertTrue(thresholds.holds(thresholds.initial(WHATEVER, NOT_BELOW, 0.999), WHATEVER, NOT_BELOW, LEAST_RECEIVED))

    def test_it_follows_the_least_strength_there_is_and_that_of_the_clock_does_not(self):
        clock = lambda: [growth._of_time(thresholds.NOT_ABOVE, 1e9, 1800.0, draw) for draw in (0.0, 0.5, 0.999)]
        before = clock()
        with mock.patch.object(signals, "LEAST_RECEIVED", 0.01):
            self.assertAlmostEqual(thresholds.initial(WHATEVER, NOT_BELOW, 0.5), 0.005)
            threshold = thresholds.initial(WHATEVER, NOT_BELOW, 0.999)
            for _ in range(100):
                threshold = not_due(threshold, WHATEVER)
            self.assertLess(threshold, 0.01)
            self.assertEqual(clock(), before)
        self.assertEqual(len({one["threshold"]["at"] for one in before}), 3)

    def test_the_least_that_is_received(self):
        received = [signals.received(strength / 10, distance) for strength in range(450, 1001) for distance in range(11)]
        self.assertEqual((min(one for one in received if one > 0), max(received)), (LEAST_RECEIVED, MOST))

    def test_how_many_wakes_for_nothing_it_takes(self):
        counts = {value: [not_due_until_it_rests(thresholds.initial(NAMED, NOT_BELOW, draw), NAMED, value) for draw in (0.0, 0.5, 0.999)] for value in (43, 100)}
        self.assertEqual(counts, {43: [9] * 3, 100: [35] * 3})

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
            return any(node in self.triggered(tick) for tick in self.ticks(before))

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
        low = self.threshold(node)
        self.pass_days(120)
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
        self.assertLess(seen[-1], begun / 2)
        self.assertGreater(self.threshold(never), begun)

    def test_each_node_changes_whichever_it_is(self):
        self.happened("a", "/App/chat")
        self.happened("b")
        self.said()
        self.add({"kind": "Selector", "condition": judged("external event probe/c", threshold=40), "children": [leaf("ok", 1, judged("remaining quota", threshold=60, direction="not above"))]})
        self.add(leaf("ok", 2, judged("clock", threshold=2e6)))
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))
        every = [one["node"] for one in self.do("/Agent/behavior_tree", "read") if one["condition"]]
        self.assertGreater(len(every), 6)
        conditions = lambda: {node.path: node.condition for node in read_tree(self.w, self.w.resolve("/Agent/behavior_tree")).each() if node.condition}
        hard = lambda one: hardness(one["threshold"], *nodes.kind_of(one))
        begun = conditions()
        for path in every:
            self.assertEqual(left[0].call("/Agent", "trigger", {"node": path})["condition"], begun[path])
        triggered = conditions()
        self.pass_days(3)
        later = conditions()
        for path in every:
            for one, two, three in zip(begun[path], triggered[path], later[path]):
                with self.subTest(path, item=one["item"]):
                    self.assertLess(hard(two), hard(one))
                    self.assertGreater(hard(three), hard(two))
                    self.assertLess(hard(three), MOST)

    def test_only_a_tick_lets_the_time_pass(self):
        self.signal_of("/App/terminal")
        still, before = self.disk(), self.last()
        self.pass_days(40)
        self.w.begin()
        self.w.signals(None), self.w.earliest_awaited_time()
        self.assertEqual(self.disk(), still)
        begun = {path: self.content(path) for path in self.children()}
        read = {one["node"]: one["condition"] for one in self.do("/Agent/behavior_tree", "read")}
        self.assertTrue(all(read[path][0]["threshold"] == self.threshold(path) > begun[path]["condition"][0]["threshold"] for path in begun))
        self.assertEqual({path: self.content(path) for path in begun}, begun)  # what is read is computed, and not written
        raised = self.threshold(self.children()[0])
        [node] = self.signal_of("/App/terminal")
        self.assertEqual(self.threshold(node), thresholds.triggered(raised, "signal that arrived", NOT_BELOW))
        self.assertEqual(self.content(node)["computed_until"], self.world_clock.now)
        self.assertEqual({path: self.content(path) for path in begun if path != node}, {path: one for path, one in begun.items() if path != node})
        changes = [one for one in self.w.executions(before) if one.path in begun and one.changed]
        self.assertTrue(all(isinstance(one.cause, Call) for one in changes))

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

    def test_a_node_that_wakes_the_model_for_nothing_is_not_triggered_any_more(self):
        self.stand_in.answer = one_after_another(call("/App/chat", "read", participant=ADA))  # and never changed an object there
        self.happened("a")
        node, counts = self.grew(), []
        expected = not_due_until_it_rests(self.threshold(node), "external event probe/a", MOST)
        for due_at in (None, 10):
            count = 0
            while count < 200:
                self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1)) if count == due_at else lambda given, stopped: Reply()
                before = self.threshold(node)
                [triggered] = self.happened("a")
                if triggered != node:
                    break
                self.assertEqual((self.ended[-1].node, self.ended[-1].due, self.threshold(node) < before), (self.decides(node), count == due_at, count == due_at))
                count += 1
            counts.append(count)
            if due_at is None:
                self.assertEqual((triggered, self.ended[-1].node), (LAST, LAST))
                rests = self.grew()
                self.assertEqual(self.content(rests)["action"], {"kind": "nothing"})
                asked = len(self.stand_in.asked)
                self.assertEqual([self.happened("a") for _ in range(3)], [[rests]] * 3)
                self.assertEqual(len(self.stand_in.asked), asked)
                self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))
                self.happened("b")  # the same once more, with one wake among them that is due
                node = self.grew()
                self.happened = lambda _kind, happened=self.happened: happened("b")
        # The model changed an object in one of the wakes there, and all of them are at one time, by which nothing is kept
        # apart, so what grows when it asks for nothing does not rest.
        self.assertEqual((triggered, self.action(self.grew())), (LAST, "wake"))
        self.assertGreater(counts[1], counts[0])
        self.assertEqual(counts[0], expected)

    def test_a_grown_node_inherits(self):
        begun = self.threshold(LAST)
        self.signal_of("/App/terminal")
        [wake] = self.ended[-1:]
        strength = situation.came(self.content(wake.record)["situation"])[0]["value"]
        new = self.threshold(self.grew(wake))
        self.assertEqual(new, thresholds.inherited(begun, (None, NOT_BELOW), ("signal that arrived", NOT_BELOW), self.w.drawn(f"{wake.record} 0"), [strength]))
        self.assertNotEqual(new, begun)
        self.assertLessEqual(abs(new - begun), 0.1 * begun + 1e-9)

    def test_after_many_wakes_for_nothing_at_the_same_time_and_a_month_all_that_is_new_wakes_the_model(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: release.wait() and Reply()  # as long as it takes: that is not what is looked at
        for _ in range(20):
            self.happen("a")
        self.assertEqual(len(self.go.wakes), 20)
        release.set()
        self.settled()
        self.assertEqual(sorted(wake.due for wake in self.ended), [False] * 19 + [True])
        self.pass_days(30)
        self.assertEqual(self.happened("b"), [LAST])
        self.assertIn(LAST, self.said())
        with mock.patch.object(signals, "received", lambda whole, distance: {0: whole, 1: LEAST_RECEIVED}.get(distance, 0)):
            self.assertEqual(self.signal_of("/App/terminal"), [LAST])
        self.assertLess(self.threshold(LAST), LEAST_RECEIVED)

    def test_what_a_node_of_whatever_came_is_does_not_depend_on_where_it_is(self):
        own = self.add({"kind": "leaf", "condition": [{"item": "cause", "direction": NOT_BELOW}], "action": self.content(LAST)["action"]}, position=0)
        kind = WHATEVER, NOT_BELOW
        for node in (own, LAST):
            begun = self.content(node)
            with self.w._changing():
                self.w._change(self.w.resolve(node), begun | {"condition": [begun["condition"][0] | {"threshold": 0.05}]})
        self.assertEqual(self.happened("a"), [own])  # it handles all, so nothing grows, and the model was not due
        self.assertEqual((self.ended[-1].due, self.threshold(own)), (False, not_due(0.05, *kind)))
        with mock.patch.object(nodes, "holds", lambda condition, now, holds=nodes.holds: condition != self.content(own)["condition"] and holds(condition, now)):
            self.assertEqual(self.happened("b"), [LAST])
        self.assertEqual((self.ended[-1].due, self.threshold(LAST)), (True, thresholds.after_wake(thresholds.triggered(0.05, *kind), *kind, True)))
        self.pass_days(1000)
        self.assertLess(max(map(self.threshold, (own, LAST))), LEAST_RECEIVED)
        self.assertEqual(self.happened("c"), [own])

    def test_a_node_of_an_event_that_does_not_come_for_a_year_is_not_triggered_any_more(self):
        self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))
        self.assertEqual(self.happened("a"), [LAST])
        node = self.grew()
        self.pass_days(100)
        self.assertEqual(self.happened("a"), [node])
        self.pass_days(365)
        self.assertGreater(self.threshold(node), MOST)
        self.assertEqual(self.happened("a"), [LAST])


class SignalTests(TerminalCase):
    def test_the_first_node_is_triggered_by_the_weakest_signal_and_so_is_what_grows_from_it(self):
        for draw in (0.0, 0.999):
            with self.subTest(draw), mock.patch("harness_agent.world.objects.World.drawn", lambda _world, _name, draw=draw: draw):
                self.tearDownWorld()
                self.assertAlmostEqual(self.threshold(LAST), 0.04 + 0.02 * draw)
                self.assertEqual(self.arrives(LEAST_RECEIVED), (LAST, True))
                self.assertEqual(self.arrives(LEAST_RECEIVED), (self.grew(self.ended[0]), False))

    def test_a_node_that_got_easier_is_put_back_before_the_next_tick(self):
        """Because the model was due it comes to hold for a weaker signal of the same object, for which another result is recorded."""
        self.acts[60] = self.ACT
        kind, begun = (NAMED, NOT_BELOW), 45
        acting = self.of_terminal(50, self.content(LAST)["action"])

        def put(threshold):
            own = self.content(acting)
            with self.w._changing():
                self.w._change(self.w.resolve(acting), own | {"condition": [own["condition"][0] | {"threshold": threshold}]})

        self.assertEqual(self.arrives(60), (acting, True))
        put(50)
        self.assertEqual(self.arrives(40), (LAST, True))
        put(begun)
        self.assertLess(thresholds.after_wake(thresholds.triggered(begun, *kind), *kind, True), 40)
        self.assertGreater(thresholds.triggered(begun, *kind), 40)  # so it is the wake that does it
        self.assertEqual(self.arrives(60), (acting, True))
        self.assertTrue(self.ended[-1].due)
        self.assertEqual(self.threshold(acting), 50)
        self.assertNotEqual(self.arrives(40)[0], acting)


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
            self.assertLess(low, high)
            for _ in range(100):
                for case in cases[:2]:
                    self.assertEqual(case.happened("a"), [node])
            # Their worlds were the same all the while, so they were triggered alike, and still they are not at the same place.
            self.assertLess(easy.threshold(node, 1), hard.threshold(node, 1))
            self.assertLess(hard.threshold(node, 1), low)


if __name__ == "__main__":
    unittest.main()

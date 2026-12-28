"""How the thresholds of the nodes of the Agent change (harness_agent.agent): by triggers, by the time that passes, by whether the model was due to
be woken, and what a node begins with; and that nodes are triggered differently because of it."""

from __future__ import annotations

import contextlib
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
from test_world_agent_tick import ADA, happens, judged, leaf, of_most
from test_world_agent_wake import call, one_after_another

DAY = 86400.0
KINDS = [(what, direction, given) for direction in (NOT_BELOW, NOT_ABOVE) for what, given in ((None, of_most(40)), ("remaining quota", 99), ("clock", 5e6), (None, 0), (None, MOST))]


def nothing(condition):
    return {"kind": "leaf", "condition": condition, "action": {"kind": "nothing"}}


WHATEVER, NAMED = None, "signal that arrived"
LEAST = LEAST_RECEIVED / MOST  # the hardness of a threshold that is the least strength there is


def hardness(threshold, what, direction):
    return thresholds._hardness(threshold, what, direction)


def with_hardness(number, direction):
    """A threshold for a strength, from how hard it is: 1 is that of the greatest strength there is."""
    return number * MOST if direction == NOT_BELOW else MOST - number * MOST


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
                if what is not None or hardness(begun, what, direction) < 1:  # there is no way left for one of whatever came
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
                    self.assertTrue(of(before) < of(threshold) < LEAST)
                    self.assertTrue(of(threshold) < of(thresholds.passed(threshold, WHATEVER, direction, 30 * DAY)) < LEAST)
                for _ in range(2000):
                    threshold = not_due(threshold, WHATEVER, direction)
                    self.assertLess(of(threshold), LEAST)
                self.assertLess(of(thresholds.passed(threshold, WHATEVER, direction, 1e6 * DAY)), LEAST)
                # Wakes at the same time: all triggers come before what the wakes do.
                threshold = thresholds.passed(begun, WHATEVER, direction, 365 * DAY)
                for _ in range(20):
                    threshold = thresholds.triggered(threshold, WHATEVER, direction)
                for number in range(20):
                    threshold = thresholds.after_wake(threshold, WHATEVER, direction, number == 0)
                self.assertLess(of(threshold), LEAST)

    def test_one_of_whatever_came_that_was_given_harder_goes_towards_the_greatest_value(self):
        for direction in thresholds.DIRECTIONS:
            with self.subTest(direction):
                of = lambda threshold: hardness(threshold, WHATEVER, direction)
                threshold = begun = thresholds.initial(WHATEVER, direction, 0.5, with_hardness(0.3, direction))
                for _ in range(20):
                    before, threshold = threshold, not_due(threshold, WHATEVER, direction)
                    self.assertTrue(of(before) < of(threshold) < 1)
                for _ in range(2000):
                    threshold = not_due(threshold, WHATEVER, direction)
                    self.assertLess(of(threshold), 1)
                self.assertGreater(of(threshold), 0.99)
                self.assertLess(of(thresholds.triggered(begun, WHATEVER, direction)), 0.3)
                self.assertTrue(0.3 < of(thresholds.passed(begun, WHATEVER, direction, DAY)) < of(thresholds.passed(begun, WHATEVER, direction, 1e6 * DAY)) < 1)
                beyond = with_hardness(1.05, direction)  # of a world that began with an earlier version
                self.assertEqual(thresholds.passed(beyond, WHATEVER, direction, 30 * DAY), beyond)
                self.assertLessEqual(of(not_due(beyond, WHATEVER, direction)), 1.05 + 1e-9)

    def test_one_that_says_of_what_it_is_leads_beyond_every_value(self):
        for item, what in (("cause", WHATEVER), ({"what": NAMED, "object": None}, NAMED), (nodes.any_of([{"what": NAMED, "object": "/App"}, {"what": NAMED, "in": "/a"}]), NAMED)):
            self.assertEqual(nodes.kind_of({"item": item, "direction": NOT_BELOW}), (what, NOT_BELOW))  # also if it is of whatever object
        for direction, greatest in ((NOT_BELOW, MOST), (NOT_ABOVE, 0)):
            with self.subTest(direction):
                of = lambda threshold: hardness(threshold, NAMED, direction)
                threshold = thresholds.initial(NAMED, direction, 0.5)
                for _ in range(200):
                    threshold = not_due(threshold, NAMED, direction)
                self.assertFalse(thresholds.holds(threshold, NAMED, direction, greatest))
                self.assertLess(of(threshold), 1.2)
                after = [thresholds.holds(thresholds.passed(with_hardness(0, direction), NAMED, direction, days * DAY), NAMED, direction, greatest) for days in (154, 156, 365)]
                self.assertEqual(after, [True, False, False])
                rests = with_hardness(1.05, direction)
                self.assertTrue(1.04999 < of(thresholds.passed(rests, NAMED, direction, 30 * DAY)) < 1.2)

    def test_one_of_the_clock_gets_harder_with_the_time_as_far_as_its_scale_goes(self):
        begun = thresholds.initial("clock", NOT_BELOW, 0.5, 1e9, 3600)
        self.assertAlmostEqual(hardness(thresholds.passed(begun, "clock", NOT_BELOW, 1e6 * DAY), "clock", NOT_BELOW), 1, places=5)
        for _ in range(200):
            begun = not_due(begun, "clock")
        self.assertGreater(hardness(begun, "clock", NOT_BELOW), 1)
        self.assertEqual(thresholds.passed(begun, "clock", NOT_BELOW, 30 * DAY), begun)

    def test_wherever_a_threshold_is(self):
        dice = random.Random(0)
        for _ in range(20000):
            what, direction = dice.choice((WHATEVER, NAMED)), dice.choice(thresholds.DIRECTIONS)
            low = what is WHATEVER and dice.random() < 0.5
            # One of whatever came that a trigger takes below the least there is stays there, so the first tenth above that is left out.
            at = LEAST * dice.uniform(1e-5, 0.999) if low else dice.uniform(LEAST / 0.9 + 1e-8, 0.999) if what is WHATEVER else 10 ** dice.uniform(-8, 0.05)
            threshold, seconds = with_hardness(at, direction), dice.uniform(60, 400 * DAY)
            of = lambda one: hardness(one, what, direction)
            at, triggered = of(threshold), thresholds.triggered(threshold, what, direction)
            due, harder, later = thresholds.after_wake(triggered, what, direction, True), not_due(threshold, what, direction), thresholds.passed(threshold, what, direction, seconds)
            with self.subTest(what=what, direction=direction, at=at, seconds=seconds):
                self.assertTrue(0 < of(due) < of(triggered) < at < min(of(harder), of(later)))
                if what is WHATEVER:
                    self.assertLess(max(of(harder), of(later)), LEAST if low else 1)
                value = dice.uniform(LEAST_RECEIVED, 0.999 * MOST)
                target = (what if low else NAMED, dice.choice(thresholds.DIRECTIONS))
                draws = dice.random(), dice.random()
                new = [thresholds.inherited(threshold, (what, direction), target, draw, [value]) for draw in draws]
                self.assertNotEqual(*new)
                self.assertTrue(all(thresholds.holds(one, *target, value) for one in new))
                if target[0] is WHATEVER:
                    self.assertLess(max(hardness(one, *target) for one in new), LEAST)

    def test_a_new_node_inherits_how_easy_it_is_to_hold(self):
        for draw in (0.0, 0.3, 0.999):
            old, value = of_most(60), of_most(57.3)
            new = thresholds.inherited(old, (None, NOT_BELOW), ("signal that arrived", NOT_BELOW), draw)
            self.assertLessEqual(abs(new - old), (0.1 + 1e-9) * old)
            self.assertAlmostEqual(thresholds.inherited(old, (None, NOT_BELOW), ("remaining quota", NOT_ABOVE), draw), 100 - 100 * new / MOST)
            covers = thresholds.inherited(old, (None, NOT_BELOW), (None, NOT_BELOW), draw, iter([value]))
            self.assertTrue(value * (0.9 / 1.1 - 1e-9) <= covers <= value)
        clock = ("clock", NOT_BELOW)
        self.assertTrue(thresholds.holds(thresholds.inherited(thresholds.initial("clock", NOT_BELOW, 0, 5e6), clock, clock, 0.999, [4.99e6]), *clock, 4.99e6))
        far = 5e6 - thresholds.CLOCK_RANGE  # easier than the easy end of the scale
        self.assertEqual(thresholds.inherited(thresholds.initial("clock", NOT_BELOW, 0, 5e6), clock, clock, 0.5, [far])["at"], far)

    def test_what_it_begins_with_is_below_all_that_can_come_and_is_perturbed(self):
        for what in (WHATEVER, NAMED):
            for direction in thresholds.DIRECTIONS:
                begun = [hardness(thresholds.initial(what, direction, draw), what, direction) / LEAST for draw in (0.0, 0.5, 0.999)]
                self.assertEqual([round(one, 3) for one in begun], [0.4, 0.5, 0.6])
        self.assertTrue(thresholds.holds(thresholds.initial(WHATEVER, NOT_BELOW, 0.999), WHATEVER, NOT_BELOW, LEAST_RECEIVED))

    def test_it_follows_the_least_strength_there_is_and_that_of_the_clock_does_not(self):
        clock = lambda: [growth._of_time(thresholds.NOT_ABOVE, 1e9, 1800.0, draw) for draw in (0.0, 0.5, 0.999)]
        before = clock()
        with mock.patch.object(signals, "LEAST_RECEIVED", LEAST_RECEIVED / 10):
            self.assertAlmostEqual(thresholds.initial(WHATEVER, NOT_BELOW, 0.5) / LEAST_RECEIVED, 0.05)
            threshold = thresholds.initial(WHATEVER, NOT_BELOW, 0.999)
            for _ in range(100):
                threshold = not_due(threshold, WHATEVER)
            self.assertLess(threshold, LEAST_RECEIVED / 10)
            self.assertEqual(clock(), before)
        self.assertEqual(len({one["threshold"]["at"] for one in before}), 3)

    def test_how_many_wakes_for_nothing_it_takes(self):
        counts = {value: [not_due_until_it_rests(thresholds.initial(NAMED, NOT_BELOW, draw), NAMED, of_most(value)) for draw in (0.0, 0.5, 0.999)] for value in (43, 100)}
        self.assertEqual(counts, {43: [9] * 3, 100: [35] * 3})

    def test_no_operation_knows_which_node_it_is_for(self):
        for name in ("initial", "holds", "triggered", "after_wake", "passed", "inherited"):
            self.assertLessEqual(set(inspect.signature(getattr(thresholds, name)).parameters),
                                 {"threshold", "what", "direction", "draw", "number", "value", "due", "seconds", "source", "target", "values"})


# Ways to compute strengths, as far as thresholds know of them: the greatest strength and the least that is received. The first is the one that the others are compared with.
RANGES = ((100.0, 0.1), (30.0, 0.0001), (1.0, 0.000001), (1000.0, 0.1))


class RangeTests(unittest.TestCase):
    """A threshold does the same however large the strengths are: a judgment holds for a share of the greatest strength, and not for a number."""

    @staticmethod
    @contextlib.contextmanager
    def range(most, least):
        with mock.patch.multiple(signals, MOST=most, LEAST_RECEIVED=least), mock.patch.multiple(situation, MOST=most, EVENT=most):
            yield

    def test_a_threshold_that_is_given_is_that_number(self):
        for most, least in RANGES:
            with self.subTest(most=most, least=least), self.range(most, least):
                for direction in thresholds.DIRECTIONS:
                    for what in (WHATEVER, NAMED, "external event probe/a"):
                        for given in (0.0, 0.18, 0.6, 1.0):
                            self.assertEqual(thresholds.initial(what, direction, 0.5, given * most), given * most)
                        self.assertEqual(thresholds.initial(what, direction, 0.5, 2 * most if direction == NOT_BELOW else -most), most if direction == NOT_BELOW else 0)
                    for what, greatest in (("remaining quota", 100), ("time of day", 24)):  # these are no strengths
                        for given in (0, greatest / 2, greatest):
                            self.assertEqual(thresholds.initial(what, direction, 0.5, given), given)
                        self.assertEqual(thresholds.initial(what, direction, 0.5, 200 if direction == NOT_BELOW else -1), greatest if direction == NOT_BELOW else 0)
                    self.assertEqual(thresholds.initial("clock", direction, 0.5, 1e9), {"at": 1e9, "given": 1e9})

    def test_what_a_node_begins_with_holds_for_the_weakest_signal_whatever_happened(self):
        for most, least in RANGES:
            with self.subTest(most=most, least=least), self.range(most, least):
                threshold = thresholds.initial(WHATEVER, NOT_BELOW, 0.999)
                for _ in range(50):
                    self.assertTrue(thresholds.holds(threshold, WHATEVER, NOT_BELOW, least))
                    threshold = thresholds.passed(not_due(threshold, WHATEVER), WHATEVER, NOT_BELOW, 30 * DAY)
                self.assertTrue(thresholds.holds(threshold, WHATEVER, NOT_BELOW, least))

    def test_a_node_that_is_never_due_stops_after_as_many_wakes(self):
        counts = []
        for most, least in RANGES:
            with self.range(most, least):
                counts.append(not_due_until_it_rests(0.43 * most, NAMED, most))
        self.assertEqual(counts, [27] * len(RANGES))

    def test_the_same_that_happens_does_the_same_in_every_range(self):
        """Whatever happens one after another, and with the least that is received the same share of the greatest."""
        dice = random.Random(2)
        for _ in range(300):
            what, direction, began = dice.choice((WHATEVER, NAMED)), dice.choice(thresholds.DIRECTIONS), dice.choice((None, dice.random()))
            draw, steps = dice.random(), []
            for _ in range(40):
                kind = dice.choice(("triggered", "due", "not due", "passed", "inherited"))
                target = (dice.choice((WHATEVER, NAMED)), dice.choice(thresholds.DIRECTIONS))
                steps.append((kind, dice.uniform(60, 60 * DAY), dice.random(), target, dice.random(), dice.uniform(0.001, 1)))
            seen = []
            for most in (100.0, 30.0, 1.0, 1000.0, 37.3):
                with self.range(most, most / 1000):
                    of, one = (what, direction), []
                    threshold = thresholds.initial(*of, draw, None if began is None else began * most)
                    for kind, seconds, drawn, target, covers, value in steps:
                        if kind == "triggered":
                            threshold = thresholds.triggered(threshold, *of)
                        elif kind == "passed":
                            threshold = thresholds.passed(threshold, *of, seconds)
                        elif kind == "inherited":
                            threshold, of = thresholds.inherited(threshold, of, target, drawn, [covers * most]), target
                        else:
                            threshold = thresholds.after_wake(threshold, *of, kind == "due")
                        one.append((threshold / most, thresholds.holds(threshold, *of, value * most)))
                    seen.append(one)
            for other in seen[1:]:
                self.assertEqual([held for _, held in other], [held for _, held in seen[0]])
                self.assertLess(max(abs(share - first) for (share, _), (first, _) in zip(other, seen[0])), 1e-12)


class ThresholdCase(GrowthCase):
    AT = FAR = "/a"

    def pass_days(self, days):
        self.world_clock.now += days * DAY


class TriggerTests(ThresholdCase):
    def test_a_node_that_is_triggered_near_is_then_triggered_farther_away_and_after_a_long_time_nowhere(self):
        browser = self.w.resolve("/App/browser")
        near, far = (self.w.received(browser, self.w.resolve(path)) for path in ("/App", "/"))
        self.assertGreater(near, far)
        node = self.add(nothing(judged("signal that arrived", "/App/browser", near)))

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
        often, never = (self.add(nothing(judged(f"external event probe/{kind}", threshold=of_most(40)))) for kind in "ab")
        begun, seen = self.threshold(often), []
        for _ in range(25):
            self.pass_days(1)
            for _ in range(3):
                self.assertEqual(self.happened("a"), [often])
            seen.append(self.threshold(often))
        self.assertLess(max(seen[-10:]) - min(seen[-10:]), of_most(1))
        self.assertLess(seen[-1], begun / 2)
        self.assertGreater(self.threshold(never), begun)

    def test_each_node_changes_whichever_it_is(self):
        self.happened("a", "/App/chat")
        self.happened("b")
        self.said()
        self.add({"kind": "Selector", "condition": judged("external event probe/c", threshold=of_most(40)), "children": [leaf("ok", 1, judged("remaining quota", threshold=60, direction="not above"))]})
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
                    self.assertLess(hard(three), 1)

    def test_only_a_tick_lets_the_time_pass(self):
        self.signal_of("/App/terminal")
        still, before = self.disk(), self.last()
        self.pass_days(10)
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
                self.w._change(self.w.resolve(node), begun | {"condition": [begun["condition"][0] | {"threshold": LEAST_RECEIVED / 2}]})
        self.assertEqual(self.happened("a"), [own])  # it handles all, so nothing grows, and the model was not due
        self.assertEqual((self.ended[-1].due, self.threshold(own)), (False, not_due(LEAST_RECEIVED / 2, *kind)))
        with mock.patch.object(nodes, "holds", lambda condition, now, holds=nodes.holds: condition != self.content(own)["condition"] and holds(condition, now)):
            self.assertEqual(self.happened("b"), [LAST])
        self.assertEqual((self.ended[-1].due, self.threshold(LAST)), (True, thresholds.after_wake(thresholds.triggered(LEAST_RECEIVED / 2, *kind), *kind, True)))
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
                self.assertAlmostEqual(self.threshold(LAST) / LEAST_RECEIVED, 0.4 + 0.2 * draw)
                self.assertEqual(self.arrives(100 * LEAST), (LAST, True))
                self.assertEqual(self.arrives(100 * LEAST), (self.grew(self.ended[0]), False))

    def test_a_node_that_got_easier_is_put_back_before_the_next_tick(self):
        """Because the model was due it comes to hold for a weaker signal of the same object, for which another result is recorded."""
        self.acts[60] = self.ACT
        kind, begun = (NAMED, NOT_BELOW), of_most(45)
        acting = self.of_terminal(50, self.content(LAST)["action"])

        def put(threshold):
            own = self.content(acting)
            with self.w._changing():
                self.w._change(self.w.resolve(acting), own | {"condition": [own["condition"][0] | {"threshold": threshold}]})

        self.assertEqual(self.arrives(60), (acting, True))
        put(of_most(50))
        self.assertEqual(self.arrives(40), (LAST, True))
        put(begun)
        self.assertLess(thresholds.after_wake(thresholds.triggered(begun, *kind), *kind, True), of_most(40))
        self.assertGreater(thresholds.triggered(begun, *kind), of_most(40))  # so it is the wake that does it
        self.assertEqual(self.arrives(60), (acting, True))
        self.assertTrue(self.ended[-1].due)
        self.assertEqual(self.level(acting), 50)
        self.assertNotEqual(self.arrives(40)[0], acting)


class TwoAgentsTests(ThresholdCase):
    def another(self, seed):
        case = type(self)("test_two_agents")
        case.SEED = seed
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_two_agents(self):
        with mock.patch.object(signals, "strengths", lambda creations, _seed, _others: [of_most(90)] * len(creations)):  # so that all signals are the same for them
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

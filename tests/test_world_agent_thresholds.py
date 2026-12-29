"""How the thresholds of the nodes of the Agent change (harness_agent.agent): by triggers, by the time that passes, by whether the model was due to
be woken, and what a node begins with; and that nodes are triggered differently because of it."""

from __future__ import annotations

import contextlib
import inspect
import itertools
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
from test_world_agent_tick import happens, judged, leaf, of_most
from test_world_agent_wake import call, one_after_another

DAY = 86400.0
KINDS = [(what, direction, given) for direction in (NOT_BELOW, NOT_ABOVE) for what, given in ((None, of_most(40)), ("remaining quota", 99), ("clock", 5e6), (None, 0), (None, MOST))]


def nothing(condition):
    return {"kind": "leaf", "condition": condition, "action": {"kind": "nothing"}}


WHATEVER, NAMED = None, "signal that arrived"
LEAST = LEAST_RECEIVED / MOST  # the hardness of a threshold that is the least strength there is
WEAK = max(of_most(3), LEAST_RECEIVED)  # a weak signal, and none is weaker than the least that is received


def hardness(threshold, what, direction):
    return thresholds._hardness(threshold, what, direction)


def with_hardness(number, direction):
    """A threshold for a strength, from how hard it is: 1 is that of the greatest strength there is."""
    return number * MOST if direction == NOT_BELOW else MOST - number * MOST


def not_due(threshold, what, direction=NOT_BELOW):
    """After a trigger, and the wake that it began and for which the model was not due."""
    return thresholds.after_wake(thresholds.triggered(threshold, what, direction), what, direction, False, threshold)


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
                due, not_due = (thresholds.after_wake(once, what, direction, one, begun) for one in (True, False))
                later = thresholds.passed(once, what, direction, 30 * DAY)
                if hardness(begun, what, direction) > 0:  # else every value holds already
                    self.assertGreater(self.easier(once, begun, direction), 0)
                    self.assertGreater(self.easier(due, once, direction), 0)
                self.assertGreater(self.easier(begun, not_due, direction), 0)  # than before the trigger, whatever that did
                self.assertGreater(self.easier(once, later, direction), 0)
                halves = thresholds.passed(thresholds.passed(once, what, direction, 10 * DAY), what, direction, 20 * DAY)
                self.assertAlmostEqual(self.easier(halves, later, direction), 0, places=3)
                self.assertEqual(thresholds.passed(once, what, direction, -5), once)

    def test_one_of_whatever_came_changes_as_one_that_says_of_what_it_is(self):
        dice = random.Random(1)
        for direction in thresholds.DIRECTIONS:
            for given in (None, 0, 0.3 * MOST, MOST):
                with self.subTest(direction=direction, given=given):
                    both = [thresholds.initial(what, direction, 0.7, given) for what in (WHATEVER, NAMED)]
                    was, seen = list(both), []
                    for _ in range(300):
                        kind, seconds, draw, value = dice.choice(("triggered", "due", "not due", "not due", "passed", "inherited")), dice.uniform(60, 60 * DAY), dice.random(), dice.uniform(0, MOST)
                        for place, what in enumerate((WHATEVER, NAMED)):
                            threshold, of = both[place], (what, direction)
                            if kind == "triggered":
                                was[place], both[place] = threshold, thresholds.triggered(threshold, *of)
                            elif kind == "passed":
                                both[place] = thresholds.passed(threshold, *of, seconds)
                            elif kind == "inherited":
                                both[place] = thresholds.inherited(threshold, of, of, draw, [value])
                            else:
                                both[place] = thresholds.after_wake(threshold, *of, kind == "due", was[place])
                        self.assertEqual(*both)
                        seen.append(hardness(both[0], WHATEVER, direction))
                    self.assertGreater(max(seen), LEAST)

    def test_after_a_wake_for_nothing_just_what_its_trigger_took_away_is_given_back(self):
        for what, direction, given in KINDS:
            with self.subTest(what=what, direction=direction, given=given), mock.patch.object(thresholds, "NOT_DUE", 0.0):
                was = thresholds.initial(what, direction, 0.5, given)
                once = thresholds.triggered(was, what, direction)
                taken = hardness(was, what, direction) - hardness(once, what, direction)
                later = thresholds.passed(once, what, direction, 10 * DAY)  # it is somewhere else when the wake ends
                self.assertAlmostEqual(hardness(thresholds.after_wake(later, what, direction, False, was), what, direction) - hardness(later, what, direction), taken)
                if hardness(was, what, direction) > 0:  # and if it is not known where it was, as if it were there still
                    self.assertAlmostEqual(hardness(thresholds.after_wake(once, what, direction, False), what, direction), hardness(was, what, direction))

    def test_every_one_leads_beyond_every_value(self):
        for item, what in (("cause", WHATEVER), ({"what": NAMED, "object": None}, NAMED), (nodes.any_of([{"what": NAMED, "object": "/App"}, {"what": NAMED, "in": "/a"}]), NAMED)):
            self.assertEqual(nodes.kind_of({"item": item, "direction": NOT_BELOW}), (what, NOT_BELOW))
        for what, (direction, greatest) in itertools.product((WHATEVER, NAMED), ((NOT_BELOW, MOST), (NOT_ABOVE, 0))):
            with self.subTest(what=what, direction=direction):
                of = lambda threshold: hardness(threshold, what, direction)
                threshold = thresholds.initial(what, direction, 0.5)
                for _ in range(200):
                    threshold = not_due(threshold, what, direction)
                self.assertFalse(thresholds.holds(threshold, what, direction, greatest))
                self.assertLess(of(threshold), 1.2)
                after = [thresholds.holds(thresholds.passed(with_hardness(0, direction), what, direction, days * DAY), what, direction, greatest) for days in (154, 156, 365)]
                self.assertEqual(after, [True, False, False])
                rests = with_hardness(1.05, direction)
                self.assertTrue(1.04999 < of(thresholds.passed(rests, what, direction, 30 * DAY)) < 1.2)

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
            threshold, seconds = with_hardness(10 ** dice.uniform(-8, 0.05), direction), dice.uniform(60, 400 * DAY)
            of = lambda one: hardness(one, what, direction)
            at, triggered = of(threshold), thresholds.triggered(threshold, what, direction)
            due, harder, later = thresholds.after_wake(triggered, what, direction, True, threshold), not_due(threshold, what, direction), thresholds.passed(threshold, what, direction, seconds)
            with self.subTest(what=what, direction=direction, at=at, seconds=seconds):
                self.assertTrue(0 < of(due) < of(triggered) < at < min(of(harder), of(later)))
                value = dice.uniform(LEAST_RECEIVED, 0.999 * MOST)
                target = (dice.choice((WHATEVER, NAMED)), dice.choice(thresholds.DIRECTIONS))
                draws = dice.random(), dice.random()
                new = [thresholds.inherited(threshold, (what, direction), target, draw, [value]) for draw in draws]
                self.assertNotEqual(*new)
                self.assertTrue(all(thresholds.holds(one, *target, value) for one in new))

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
            self.assertEqual(clock(), before)
        self.assertEqual(len({one["threshold"]["at"] for one in before}), 3)

    def test_how_many_wakes_for_nothing_it_takes(self):
        counts = {value: [not_due_until_it_rests(thresholds.initial(NAMED, NOT_BELOW, draw), NAMED, of_most(value)) for draw in (0.0, 0.5, 0.999)] for value in (43, 100)}
        self.assertEqual(counts, {43: [9] * 3, 100: [35] * 3})

    def test_one_that_has_to_hold_for_the_least_gets_harder_and_easier_and_holds_for_it_always(self):
        """Whatever happens, one after another, and however large the strengths are."""
        dice, of = random.Random(3), (WHATEVER, NOT_BELOW)
        for most, least in RANGES:
            with self.subTest(most=most, least=least), RangeTests.range(most, least):
                was = threshold = thresholds.initial(*of, dice.random())
                for _ in range(2000):
                    kind = dice.choice(("triggered", "due", "not due", "not due", "passed", "passed"))
                    if kind == "triggered":
                        was, threshold = threshold, thresholds.triggered(threshold, *of)
                        self.assertLess(threshold, was)
                        continue
                    before, given = threshold, dice.choice((was, None))
                    threshold = thresholds.passed(threshold, *of, dice.uniform(60, 400 * DAY), for_the_least=True) if kind == "passed" else thresholds.after_wake(threshold, *of, kind == "due", given, for_the_least=True)
                    self.assertTrue(threshold < before if kind == "due" else before < threshold or before > 0.999999 * least)
                    self.assertTrue(0 < threshold < least)
                    self.assertTrue(thresholds.holds(threshold, *of, least))
                self.assertGreater(thresholds.passed(threshold, *of, 400 * DAY), least)  # as every other, if it does not have to
                self.assertEqual(thresholds.passed(2 * least, *of, DAY, for_the_least=True), 2 * least)  # what is beyond the end stays

    def test_no_operation_knows_which_node_it_is_for(self):
        for name in ("initial", "set_to", "holds", "triggered", "after_wake", "passed", "inherited"):
            self.assertLessEqual(set(inspect.signature(getattr(thresholds, name)).parameters),
                                 {"threshold", "what", "direction", "draw", "number", "was", "value", "due", "seconds", "paired", "below", "above", "source", "target", "values", "for_the_least"})


# Ways to compute strengths, as far as thresholds know of them: the greatest strength and the least that is received. The first is the one that the others are compared with.
RANGES = ((100.0, 0.1), (30.0, 0.0001), (1.0, 0.000001), (1000.0, 0.1))


class RangeTests(unittest.TestCase):
    """A threshold does the same however large the strengths are: a judgment holds for a share of the greatest strength, and not for a number."""

    @staticmethod
    @contextlib.contextmanager
    def range(most, least):
        with mock.patch.multiple(signals, MOST=most, LEAST_RECEIVED=least), mock.patch.multiple(situation, MOST=most, EVENT=most):
            yield

    DRAWS = (0.0, 0.25, 0.5, 0.75, 0.999)
    ALL = (WHATEVER, NAMED, "external event probe/a", "remaining quota", "time of day")

    def drawn(self, what, direction, number, **more):
        """The thresholds that begin with a number, by what is drawn, and how hard they are. Each is another one."""
        found = [thresholds.initial(what, direction, draw, number, **more) for draw in self.DRAWS]
        self.assertEqual(len(set(found)), len(found))
        return found, [hardness(one, what, direction) for one in found]

    def ranges(self):
        for most, least in RANGES:
            for direction in thresholds.DIRECTIONS:
                for what in self.ALL:
                    with self.subTest(most=most, least=least, what=what, direction=direction), self.range(most, least):
                        yield what, direction, situation.greatest(what)

    def test_a_threshold_that_is_given_begins_near_that_number_and_on_the_scale(self):
        for what, direction, greatest in self.ranges():
            for share in (0.0005, 0.03, 0.18, 0.6, 0.995, 1.0, 2.0):
                number = share * greatest if direction == NOT_BELOW else greatest - share * greatest
                _, hard = self.drawn(what, direction, number)
                share = min(share, 1)
                most = min(0.2 * share, 1 / 96 if what == "time of day" else 0.02)
                self.assertTrue(all(share - most - 1e-9 <= one <= min(share + most, 1) + 1e-9 for one in hard), hard)
                self.assertAlmostEqual(hard[0], share - most)
            easiest = 0 if direction == NOT_BELOW else greatest  # it begins as one without a number
            for draw in self.DRAWS:
                for given in (easiest, -greatest if direction == NOT_BELOW else 2 * greatest):  # also if it is easier than all
                    self.assertEqual(thresholds.initial(what, direction, draw, given), thresholds.initial(what, direction, draw))

    def test_one_of_whatever_came_that_is_given_below_the_least_there_is_stays_below(self):
        for most, least in RANGES:
            with self.range(most, least):
                for share in (0.01, 0.9, 0.9999999999):
                    found, _ = self.drawn(WHATEVER, NOT_BELOW, share * least)
                    self.assertTrue(all(thresholds.holds(one, WHATEVER, NOT_BELOW, least) and one < least for one in found))

    def test_an_event_still_holds_if_the_greatest_value_is_given(self):
        for given in (99, 100, 250):
            found, _ = self.drawn("external event probe/a", NOT_BELOW, of_most(given))
            self.assertTrue(all(thresholds.holds(one, "external event probe/a", NOT_BELOW, situation.EVENT) for one in found))

    def test_two_of_a_pair_hold_for_all_that_they_were_given_for(self):
        for what, direction, greatest in self.ranges():
            if direction == NOT_ABOVE:
                continue
            for low, high in ((0, 0), (0, 0.3), (0.4, 0.4), (0.4, 0.41), (0.2, 0.9), (0.7, 1), (1, 1)):
                for given, other in ((low, NOT_BELOW), (high, NOT_ABOVE)):
                    found, hard = self.drawn(what, other, given * greatest, paired=True)
                    self.assertTrue(all(thresholds.holds(one, what, other, value * greatest) for one in found for value in (low, (low + high) / 2, high)))
                    self.assertNotIn(given * greatest, found)
                    self.assertGreaterEqual(min(hard), max(0, hardness(given * greatest, what, other)) - 0.02 - 1e-9)

    def test_one_that_is_between_two_values_is_near_the_middle(self):
        for what, direction, greatest in self.ranges():
            for below, above in ((0.4, 0.6), (0.4, 0.41), (0.001, 0.002), (0, 1), (0.999, 1)):
                found, _ = self.drawn(what, direction, None, below=below * greatest, above=above * greatest)
                self.assertTrue(all(abs(one / greatest - (below + above) / 2) <= min(0.02, (above - below) / 4) + 1e-9 for one in found), found)
                self.assertTrue(all(below * greatest < one < above * greatest for one in found))

    def test_one_of_the_clock_begins_near_the_time_that_is_given(self):
        for direction, sign in ((NOT_BELOW, 1), (NOT_ABOVE, -1)):
            for paired, last in ((False, 900), (True, 0)):
                found = [thresholds.initial("clock", direction, draw, 1e9, paired=paired) for draw in (0.0, 0.5, 1 - 1e-6)]
                self.assertEqual({one["given"] for one in found}, {1e9})
                for one, later in zip(found, (-900, (last - 900) / 2, last)):
                    self.assertAlmostEqual((one["at"] - 1e9) * sign, later, delta=0.01)

    def test_one_that_is_there_already_is_set_to_what_is_given(self):
        for what, direction, greatest in self.ranges():
            for share in (0, 0.18, 1):
                self.assertEqual(thresholds.set_to(what, direction, share * greatest, greatest / 3), share * greatest)
            beyond, read, later = ((share if direction == NOT_BELOW else 1 - share) * greatest for share in (2, 1.05, 1.06))
            self.assertAlmostEqual(hardness(thresholds.set_to(what, direction, beyond), what, direction), 1)
            self.assertEqual(thresholds.set_to(what, direction, read, later), read)
            easiest, easier, read = ((share if direction == NOT_BELOW else 1 - share) * greatest for share in (0, -0.5, -0.0001))
            self.assertEqual(thresholds.set_to(what, direction, easier, greatest / 3), easiest)
            self.assertEqual(thresholds.set_to(what, direction, read, read), read)  # as one of a pair can have it
        was = thresholds.initial("clock", NOT_BELOW, 0.5, 1e9, 3600)
        later = thresholds.passed(was, "clock", NOT_BELOW, DAY)
        self.assertEqual(thresholds.set_to("clock", NOT_BELOW, was, later), was)
        self.assertEqual(thresholds.set_to("clock", NOT_BELOW, 2e9, later), {"at": 2e9, "given": 2e9})
        for wrong in ("low", True, float("nan"), {"at": 1e9}, was | {"at": "low"}, was | {"given": 5}):
            with self.assertRaises(ValueError):
                thresholds.set_to("clock", NOT_BELOW, wrong, later)

    def test_what_a_node_begins_with_holds_for_the_weakest_signal(self):
        for most, least in RANGES:
            with self.subTest(most=most, least=least), self.range(most, least):
                self.assertTrue(thresholds.holds(thresholds.initial(WHATEVER, NOT_BELOW, 0.999), WHATEVER, NOT_BELOW, least))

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
                    was = threshold = thresholds.initial(*of, draw, None if began is None else began * most)
                    for kind, seconds, drawn, target, covers, value in steps:
                        if kind == "triggered":
                            was, threshold = threshold, thresholds.triggered(threshold, *of)
                        elif kind == "passed":
                            threshold = thresholds.passed(threshold, *of, seconds)
                        elif kind == "inherited":
                            threshold, of = thresholds.inherited(threshold, of, target, drawn, [covers * most]), target
                            was = threshold
                        else:
                            threshold = thresholds.after_wake(threshold, *of, kind == "due", was)
                        one.append((threshold / most, thresholds.holds(threshold, *of, value * most)))
                    seen.append(one)
            for other in seen[1:]:
                self.assertEqual([held for _, held in other], [held for _, held in seen[0]])
                self.assertLess(max(abs(share - first) for (share, _), (first, _) in zip(other, seen[0])), 1e-12)


class ThresholdCase(GrowthCase):
    AT = FAR = "/a"

    def pass_days(self, days):
        self.world_clock.now += days * DAY

    def weak_signal_of(self, path, strength=WEAK):
        """The signal of an object arrives, and is so weak where the Agent is."""
        with mock.patch.object(signals, "received", lambda whole, distance: whole if distance == 0 else strength if distance == 1 else 0.0):
            return self.signal_of(path)

    def assertTheLeastWakesTheModel(self, path):
        """The signal of an object that nothing is there for arrives, the weakest that is received. It comes to the last node, and the model was due."""
        asked = len(self.stand_in.asked)
        self.assertEqual(self.weak_signal_of(path, LEAST_RECEIVED), [LAST])
        self.assertEqual((len(self.stand_in.asked), self.ended[-1].node, self.ended[-1].due), (asked + 1, LAST, True))


class TriggerTests(ThresholdCase):
    def test_a_node_that_is_triggered_near_is_then_triggered_farther_away_and_after_a_long_time_nowhere(self):
        browser = self.w.resolve("/App/browser")
        near, far = (self.w.received(browser, self.w.resolve(path)) for path in ("/App", "/"))
        self.assertGreater(near, far)
        node = self.add_exactly(nothing(judged("signal that arrived", "/App/browser", near)))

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
        self.assertEqual((self.ended[-1].due, self.threshold(LAST)), (False, thresholds.after_wake(thresholds.triggered(begun, *kind), *kind, False, begun, for_the_least=True)))
        self.assertGreater(self.threshold(LAST), begun)

    def test_a_node_that_wakes_the_model_for_nothing_is_not_triggered_any_more(self):
        """The model added it. One that grows does nothing at once."""
        counts = []
        for kind, due_at in (("a", None), ("b", 10)):
            node, count = self.add({"kind": "leaf", "condition": happens(kind), "action": self.content(LAST)["action"]}), 0
            expected = not_due_until_it_rests(self.threshold(node), f"external event probe/{kind}", MOST)
            while count < 200:
                self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1)) if count == due_at else lambda given, stopped: Reply()
                before = self.threshold(node)
                [triggered] = self.happened(kind)
                if triggered != node:
                    break
                self.assertEqual((self.ended[-1].node, self.ended[-1].due, self.threshold(node) < before), (node, count == due_at, count == due_at))
                count += 1
            counts.append(count)
            if due_at is None:
                self.assertEqual(count, expected)
            self.assertEqual((triggered, self.ended[-1].node), (LAST, LAST))
            rests = self.grew()
            self.assertEqual(self.content(rests)["action"], {"kind": "nothing"})
            asked = len(self.stand_in.asked)
            self.assertEqual([self.happened(kind) for _ in range(3)], [[rests]] * 3)
            self.assertEqual(len(self.stand_in.asked), asked)
        self.assertGreater(counts[1], counts[0])

    def test_a_grown_node_inherits(self):
        begun = self.threshold(LAST)
        self.signal_of("/App/terminal")
        [wake] = self.ended[-1:]
        strength = situation.came(self.content(wake.record)["situation"])[0]["value"]
        new = self.threshold(self.grew(wake))
        self.assertEqual(new, thresholds.inherited(begun, (None, NOT_BELOW), ("signal that arrived", NOT_BELOW), self.w.drawn(f"{wake.record} 0"), [strength]))
        self.assertNotEqual(new, begun)
        self.assertLessEqual(abs(new - begun), 0.1 * begun + 1e-9)

    def test_after_many_wakes_for_nothing_at_the_same_time_what_is_new_wakes_the_model(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: release.wait() and Reply()  # as long as it takes: that is not what is looked at
        for _ in range(20):
            self.happen("a")
        self.assertEqual(len(self.go.wakes), 20)
        release.set()
        self.settled()
        self.assertEqual(sorted(wake.due for wake in self.ended), [False] * 19 + [True])
        self.assertTheLeastWakesTheModel("/App/terminal")

    def test_what_the_trigger_took_away_is_known_only_of_a_judgment_that_is_there_still(self):
        """While the model executes the node that woke it gets another condition: of its judgments one is the same, but for its threshold, and one is another."""
        action, event = self.content(LAST)["action"], "external event probe/a"
        node = self.add({"kind": "leaf", "condition": judged(event, threshold=of_most(50)) + judged("remaining quota", threshold=40), "action": action})
        begun = self.threshold(node)

        def answer(_given, _stopped):
            own = self.content(node)
            with self.w._changing():
                self.w._change(self.w.resolve(node), own | {"condition": [own["condition"][0] | {"threshold": of_most(20)}, *judged(event, threshold=of_most(30))]})
            return Reply()

        self.stand_in.answer = answer
        self.assertEqual(self.happened("a"), [node])
        self.assertFalse(self.ended[-1].due)
        self.assertEqual([self.threshold(node, place) for place in (0, 1)], [
            thresholds.after_wake(of_most(20), event, NOT_BELOW, False, begun), thresholds.after_wake(of_most(30), event, NOT_BELOW, False)])

    def test_the_last_node_gets_harder_to_trigger_when_nothing_comes_and_easier_by_what_is_new(self):
        seen = [self.threshold(LAST)]
        for days in (1, 2, 30, 300):
            self.pass_days(days)
            seen.append(self.threshold(LAST))
        self.assertEqual(seen, sorted(set(seen)))
        seen = seen[-1:]
        for kind in "abc":
            self.assertEqual(self.happened(kind), [LAST])
            self.assertTrue(self.ended[-1].due)
            seen.append(self.threshold(LAST))
        self.assertEqual(seen, sorted(set(seen), reverse=True))
        self.assertTheLeastWakesTheModel("/App/browser")

    def test_however_long_nothing_came_the_least_that_is_new_wakes_the_model(self):
        for days, path in ((1, "/App/terminal"), (20, "/App/browser"), (157, "/App/chat"), (365, "/App/probe")):
            self.pass_days(days)
            self.assertTheLeastWakesTheModel(path)

    def test_the_last_node_stays_easy_when_something_new_comes_each_day(self):
        for day in range(40):
            self.pass_days(1)
            self.assertLess(self.threshold(LAST), WEAK)
            self.assertEqual(self.happened(f"new {day}"), [LAST])
        self.pass_days(1)
        self.assertEqual(self.weak_signal_of("/App/terminal"), [LAST])

    def test_after_a_year_in_which_nothing_came_the_last_node_is_triggered_by_the_least(self):
        self.pass_days(365)
        self.assertTheLeastWakesTheModel("/App/terminal")

    def test_after_a_year_every_other_node_is_triggered_by_nothing(self):
        """Also one that wakes the model for whatever came, but is not the last."""
        event = self.add(nothing(happens("a")))
        own = self.add({"kind": "leaf", "condition": [{"item": "cause", "direction": NOT_BELOW}], "action": self.content(LAST)["action"]}, position=0)
        self.assertEqual(self.happened("a"), [own])
        self.pass_days(365)
        self.assertGreater(min(self.threshold(event), self.threshold(own)), MOST)
        self.assertEqual((self.happened("a"), self.happened("b")), ([LAST], [LAST]))

    def test_a_threshold_that_is_given_easier_than_all_begins_at_the_easy_end(self):
        node = self.add(nothing(judged("external event probe/a", threshold=of_most(-50))))
        self.assertTrue(0 < self.threshold(node) < LEAST_RECEIVED)
        for again in (False, True):
            if again:  # the same of a judgment that is there already
                self.do("/Agent/behavior_tree", "change", node=node, condition=judged("external event probe/a", threshold=of_most(-50)))
                self.assertEqual(self.threshold(node), 0)
                self.pass_days(1)
            before = self.threshold(node)
            self.assertGreater(before, 0)
            self.assertEqual(self.happened("a"), [node])
            self.assertEqual(self.threshold(node), thresholds.triggered(before, "external event probe/a", NOT_BELOW))
            self.assertLess(self.threshold(node), before)

    def test_a_wake_changes_a_node_of_whatever_came_wherever_it_is(self):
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

    def test_a_node_of_an_event_that_does_not_come_for_a_year_is_not_triggered_any_more(self):
        self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))
        self.assertEqual(self.happened("a"), [LAST])
        node = self.grew()
        self.pass_days(100)
        self.assertEqual(self.happened("a"), [node])
        for number in range(37):  # something else that is new comes every ten days
            self.pass_days(10)
            self.assertEqual(self.happened(f"new {number}"), [LAST])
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

    def test_a_node_that_got_easier_leaves_the_weaker_signal_to_another_before_the_next_tick(self):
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
        self.do("/Agent/behavior_tree", "remove", node=self.grew())  # so that none is there for it
        put(begun)
        self.assertLess(thresholds.after_wake(thresholds.triggered(begun, *kind), *kind, True), of_most(40))
        self.assertGreater(thresholds.triggered(begun, *kind), of_most(40))  # so it is the wake that does it
        self.assertEqual(self.arrives(60), (acting, True))
        self.assertTrue(self.ended[-1].due)
        rests, wakes = self.parts(acting)
        self.assertLess(self.level(wakes), 40)
        self.assertEqual((self.arrives(40), self.arrives(60)), ((rests, False), (wakes, True)))


class GivenTests(ThresholdCase):
    """Nodes with thresholds that somebody gives."""

    def read(self, node):
        [found] = self.do("/Agent/behavior_tree", "read", node=node)
        return found["condition"]

    def test_what_is_given_back_as_it_was_read_stays(self):
        item = lambda what, number, direction=NOT_BELOW: judged(what, threshold=number, direction=direction)
        node = self.add(nothing([*happens("a"), *item("remaining quota", 30), *item("remaining quota", 70, NOT_ABOVE), *item("clock", 5e6), *item("time of day", 9)]))
        read = self.read(node)
        self.pass_days(1)
        self.assertNotEqual(self.read(node), read)
        self.do("/Agent/behavior_tree", "change", node=node, condition=read, action=leaf("ok", 1, [])["action"])
        self.assertEqual((self.content(node)["condition"], self.content(node)["action"]["kind"]), (read, "call"))

    def test_another_number_is_kept_as_it_is_and_a_new_judgment_begins_near_it(self):
        node = self.add(nothing(happens("a")))
        self.do("/Agent/behavior_tree", "change", node=node, condition=[happens("a")[0] | {"threshold": of_most(33)}, *judged("remaining quota", threshold=33)])
        there, new = (one["threshold"] for one in self.content(node)["condition"])
        self.assertEqual(there, of_most(33))
        self.assertTrue(new != 33 and 31 <= new <= 35, new)

    def test_the_judgments_of_a_pair_are_only_made_easier(self):
        node = self.add(nothing([*judged("remaining quota", threshold=50), *judged("remaining quota", threshold=50, direction=NOT_ABOVE)]))
        low, high = (one["threshold"] for one in self.content(node)["condition"])
        self.assertTrue(48 <= low < 50 < high <= 52, (low, high))

    def test_what_a_node_gets_by_itself_keeps_all_that_is_recorded_where_it_is(self):
        """Also what is between the two outcomes and of which the outcome is not known."""
        item = {"what": NAMED, "object": "/App/terminal"}
        now = lambda value: {"items": [situation.item(NAMED, of_most(value), "/App/terminal")]}
        for direction, mine, other, unknown, below, above in ((NOT_BELOW, 60, 40, 50.5, 50.5, 60), (NOT_BELOW, 50.5, 40, 60, 40, 50.5), (NOT_ABOVE, 40, 60, 50, 40, 50)):
            apart = growth._Apart([now(other)], [now(unknown)], [], [item], False, True, lambda _side: False)
            begun = [apart.condition([now(mine)], lambda _name, draw=draw: draw) for draw in (0.0, 0.999)]
            self.assertEqual([[one["direction"] for one in found] for found in begun], [[direction]] * 2)
            low, high = (100 * found[0]["threshold"] / MOST for found in begun)
            self.assertTrue(below < low != high and high < above and low < above and below < high, (low, high))


class GivenTwoAgentsTests(TerminalCase):
    """Two Agents to which the same comes, and the same node is added."""

    def another(self, seed):
        case = type(self)("test_only_one_is_triggered_and_they_stay_at_different_places")
        case.SEED = seed
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_only_one_is_triggered_and_they_stay_at_different_places(self):
        cases = [self.another(seed) for seed in (1, 2, 1)]
        [node] = {case.of_terminal(40, {"kind": "nothing"}) for case in cases}
        begun = [case.level(node) for case in cases]
        self.assertEqual(begun[0], begun[2])
        self.assertNotEqual(begun[0], begun[1])
        self.assertTrue(all(38 <= one <= 42 for one in begun), begun)
        easy, hard = sorted(cases[:2], key=lambda case: case.level(node))
        between = sum(begun[:2]) / 2
        self.assertEqual((easy.arrives(between)[0], hard.arrives(between)[0]), (node, LAST))
        for _ in range(20):
            for case in (easy, hard):
                case.world_clock.now += DAY
                case.arrives(80)
        self.assertNotEqual(easy.threshold(node), hard.threshold(node))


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

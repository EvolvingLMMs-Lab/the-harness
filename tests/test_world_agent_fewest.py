"""How the condition of a node of the Agent is determined (harness_agent.agent.growth): the fewest judgments that hold for every situation that is recorded in which the node does what was to be done, and for none in
which another thing was."""

from __future__ import annotations

import itertools
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, growth, initial, nodes, situation, thresholds
from harness_agent.agent.records import CHANGED_NOTHING, Did, Point, outcome_of
from harness_agent.app import ANYONE, having
from harness_agent.world import CLOCK_EVENT
from test_world_agent_growth import LAST, NOTHING, TerminalCase
from test_world_agent_tick import happens, judged, of_most
from test_world_agent_wake import call, calls_in, one_after_another
from test_world_programs import source

DAY = 86400.0
ARRIVED, QUOTA, CLOCK = situation.ARRIVED, situation.QUOTA, situation.CLOCK
TERMINAL = {"what": ARRIVED, "object": "/App/terminal"}
CHANGED = outcome_of([call("/App/probe", "ok", n=1)])
NOT_BELOW, NOT_ABOVE = thresholds.NOT_BELOW, thresholds.NOT_ABOVE


def recorded(number, outcome, strength, quota=None, clock=None):
    """A situation in which the signal of the Terminal arrived, so strong, as it is recorded. With None as the outcome it is not known."""
    items = [(ARRIVED, "/App/terminal", strength, None), (QUOTA, None, quota, None), (CLOCK, None, clock, None)]
    return Point(tuple(one for one in items if one[2] is not None), {"/n": Did(outcome, record=number)}, number)


def of(item, direction, threshold):
    return {"item": item, "direction": direction, "threshold": threshold}


HAD = [of(TERMINAL, NOT_BELOW, of_most(0.05))]


class FewestTests(unittest.TestCase):
    """All of it from records that are given."""

    def conditions(self, mine, others, had=HAD, **how):
        """Those of a node that does nothing, one for each group."""
        points = [recorded(number, outcome, *one) for number, (one, outcome) in enumerate([*((one, CHANGED_NOTHING) for one in mine), *((one, CHANGED) for one in others)])]
        apart = growth._Apart.of(points, growth._Does(CHANGED_NOTHING), had, **how)
        situations = [point.situation() for point in points[:len(mine)]]
        dice = random.Random(1)
        groups = apart.groups(situations)
        return groups and [apart.condition([situations[place] for place in group], lambda _name: dice.random()) for group in groups]

    def directions(self, condition):
        return [(one["item"]["what"], one["direction"]) for one in condition]

    def test_the_condition_for_some_records(self):
        s, q = of_most, QUOTA
        for mine, others, expected in (
                ([(s(63), 50)], [], [[(ARRIVED, NOT_BELOW)]]),
                ([(s(40), 50)], [(s(80), 50)], [[(ARRIVED, NOT_ABOVE)]]),
                ([(s(60), 90), (s(60), 85)], [(s(60), 20)], [[(ARRIVED, NOT_BELOW), (q, NOT_BELOW)]]),
                ([(s(50), 50)], [(s(40), 50), (s(60), 50)], [[(ARRIVED, NOT_BELOW), (ARRIVED, NOT_ABOVE)]]),
                ([(s(40), 50), (s(60), 50)], [(s(50), 50)], [[(ARRIVED, NOT_ABOVE)], [(ARRIVED, NOT_BELOW)]]),
                ([(s(60), 50, 2000.0)], [(s(60), 50, 1000.0)], [[(ARRIVED, NOT_BELOW), (CLOCK, NOT_BELOW)]]),
                ([(s(60), 90, 2000.0)], [(s(60), 50, 1000.0)], [[(ARRIVED, NOT_BELOW), (q, NOT_BELOW)]]),  # the clock is the last that is used
                ([(s(60), 50, 1000.0)], [(s(60), None, 1000.0)], [[(ARRIVED, NOT_BELOW), (q, NOT_BELOW)]]),  # that it is there at all
                ([(s(60), 50, 1000.0)], [(s(60), 50)], [[(ARRIVED, NOT_BELOW), (CLOCK, NOT_BELOW)]])):
            with self.subTest(mine=mine, others=others):
                self.assertEqual([self.directions(one) for one in self.conditions(mine, others)], expected)
        self.assertIsNone(self.conditions([(s(60), 50, 1000.0)], [(s(60), 50, 1000.0)]))
        self.assertIsNone(self.conditions([(s(60), 50)], [(s(60), 50, 1000.0)]))

    def test_each_judgment_is_needed_and_no_fewer_would_do(self):
        dice, seen = random.Random(3), set()
        for _ in range(400):
            values = lambda: (of_most(dice.randrange(10, 100, 15)), dice.randrange(0, 100, 20), 1e6 + 100 * dice.randrange(20))
            mine, others = [values() for _ in range(dice.randrange(1, 5))], [values() for _ in range(dice.randrange(0, 5))]
            found = self.conditions(mine, others)
            if found is None:
                continue
            hold = lambda condition, one: nodes.holds(condition, recorded(0, None, *one).situation())
            for one in mine:
                self.assertTrue(any(hold(condition, one) for condition in found))
            for condition in found:
                seen.add(len(condition))
                own = [one for one in mine if hold(condition, one)]
                self.assertTrue(own and not any(hold(condition, one) for one in others))
                for place, judgment in enumerate(condition):
                    without = condition[:place] + condition[place + 1:]
                    if any(one["item"] == TERMINAL for one in without):
                        self.assertTrue(any(hold(without, one) for one in others), condition)
                if len(found) == 1:  # the nearest that hold for all of these: with fewer of them some other is covered
                    sides = [(number, direction, (min if direction == NOT_BELOW else max)(one[number] for one in mine)) for number in (0, 1) for direction in (NOT_BELOW, NOT_ABOVE)]
                    passes = lambda some, one: all(one[number] >= most if direction == NOT_BELOW else one[number] <= most for number, direction, most in some)
                    if any(one["item"]["what"] == CLOCK for one in condition):
                        self.assertTrue(any(passes(sides, one) for one in others))
                        continue
                    for some in itertools.combinations(sides, len(condition) - 1):
                        if any(number == 0 for number, *_ in some):
                            self.assertTrue(any(passes(some, one) for one in others), (condition, some))
        self.assertLessEqual({1, 2, 3}, seen)

    def test_a_judgment_that_is_not_needed_any_more_is_gone(self):
        had = [of(TERMINAL, NOT_BELOW, of_most(30)), of({"what": QUOTA, "object": None}, NOT_ABOVE, 70)]
        mine, others = [(of_most(60), 50)], [(of_most(40), 50), (of_most(60), 90), (of_most(40), 90)]
        [condition] = self.conditions(mine, others, had)
        self.assertEqual(self.directions(condition), [(ARRIVED, NOT_BELOW), (QUOTA, NOT_ABOVE)])
        self.assertEqual(condition[1], had[1])  # it keeps apart what it has to, and stays where it is
        [condition] = self.conditions(mine, [(of_most(40), 50), (of_most(40), 90)], had)
        self.assertEqual(self.directions(condition), [(ARRIVED, NOT_BELOW)])
        [condition] = self.conditions(mine, [(of_most(40), 50)], had, rewritten={"records": -1, "covered": {"condition": had, "before": []}})
        self.assertEqual(self.directions(condition), [(ARRIVED, NOT_BELOW), (QUOTA, NOT_ABOVE)])  # what somebody wrote stays

    def test_a_threshold_is_between_the_two_that_are_the_nearest(self):
        def bounds(moved, unknown=()):
            points = [recorded(1, CHANGED_NOTHING, of_most(60)), recorded(2, CHANGED, of_most(40)), *(recorded(3, None, of_most(one)) for one in unknown)]
            apart = growth._Apart.of(points, growth._Does(CHANGED_NOTHING), HAD, moved=lambda _side: moved)
            return [100 * apart.condition([points[0].situation()], lambda _name, draw=draw: draw)[0]["threshold"] / of_most(100) for draw in (0.0, 0.999)]

        self.assertEqual(bounds(True), [50, 50])  # that of the same node goes to the middle
        for unknown, middle in (((), 50), ((50,), 55)):
            low, high = bounds(False, unknown)
            self.assertTrue(middle - 2.1 < low < middle < high < middle + 2.1, (low, high))

    def test_each_situation_is_gone_through_once_however_much_is_in_it(self):
        """Each of very many things that came at once has a node of its own, and each of these looks at all that is recorded."""
        asked, counts = nodes.asked, []
        for many in (10, 1000):
            items = tuple((situation.RECEIVED, f"/{number}", 1.0, None) for number in range(many))
            for others in (0, 3):
                points = [Point((*recorded(number, None, of_most(60), quota).items, *items), {"/n": Did(outcome, record=number)}, number)
                          for number, (quota, outcome) in enumerate([(90, CHANGED_NOTHING), *[(20, CHANGED)] * others, (50, None)])]
                with mock.patch.object(nodes, "asked", side_effect=asked) as counted:
                    condition = growth._Apart.of(points, growth._Does(CHANGED_NOTHING), HAD).condition([points[0].situation()], lambda _name: 0.5)
                self.assertEqual(self.directions(condition), [(ARRIVED, NOT_BELOW), *([(QUOTA, NOT_BELOW)] if others else [])])
                counts.append(counted.call_count)
        self.assertEqual(counts[:2], counts[2:])

    def test_another_thing_that_came_is_the_same_if_an_earlier_record_does_not_say_its_id(self):
        def point(number, outcome, id, strength):
            return Point((*recorded(number, None, of_most(60)).items, (ARRIVED, "/App/browser", of_most(strength), id)), {"/n": Did(outcome, record=number)}, number)

        for id, expected in ((None, 45), ("1", 45), ("2", None)):  # with another id it was not there
            points = [point(1, CHANGED_NOTHING, "1", 50), point(2, CHANGED, id, 40)]
            [_, judgment] = growth._Apart.of(points, growth._Does(CHANGED_NOTHING), HAD).condition([points[0].situation()], lambda _name: 0.5)
            self.assertEqual(judgment["item"], {"what": ARRIVED, "object": "/App/browser", "id": "1"})
            if expected is not None:
                self.assertAlmostEqual(judgment["threshold"], of_most(expected))

    def test_one_of_the_clock_stays_between_the_two_however_often_it_is_triggered(self):
        for mine, others, direction in ((1100.0, 1000.0, NOT_BELOW), (1000.0, 1100.0, NOT_ABOVE)):
            [[_, judgment]] = self.conditions([(of_most(60), 50, mine)], [(of_most(60), 50, others)])
            self.assertEqual(judgment["direction"], direction)
            for _ in range(500):
                judgment = judgment | {"threshold": thresholds.triggered(judgment["threshold"], CLOCK, direction)}
                self.assertEqual([nodes.holds_for(judgment, one) for one in (mine, others)], [True, False])


class AnewTests(TerminalCase):
    """In a world: one record is enough, and what comes of it for the tree."""

    USE = call("/tool", "use")

    def acts_before(self, *more):
        """A node before all others that changes something when the signal of the Terminal arrives and `more` holds."""
        return self.add({"kind": "leaf", "condition": [*judged(ARRIVED, "/App/terminal"), *more], "action": {"kind": "call"} | self.ACT}, position=0)

    def left(self, value):
        remaining = self.model.remaining
        return mock.patch.object(self.model, "remaining", lambda: remaining()._replace(left=value))

    def rests(self, strength=60):
        """The node that grows when nothing was to be done."""
        self.assertEqual(self.arrives(strength), (LAST, True))
        return self.grew()

    def judges(self, path):
        return [(one["item"]["what"], one["direction"]) for one in self.content(path)["condition"]]

    def level_to(self, path, hundredths):
        """The first threshold of a node is this, as if the time had made it so."""
        with self.w._changing():
            own = self.content(path)
            self.w._change(self.w.resolve(path), own | {"condition": [own["condition"][0] | {"threshold": of_most(hundredths)}, *own["condition"][1:]]})

    def test_one_record_of_another_result_is_enough(self):
        with self.subTest("the strength"):
            node, count = self.rests(), len(self.children())
            other = self.acts_before(*judged(ARRIVED, "/App/terminal", of_most(45), NOT_ABOVE))
            self.assertEqual(self.arrives(40), (other, False))
            self.assertEqual((self.judges(node), self.level(node)), ([(ARRIVED, NOT_BELOW)], 50))
            self.do("/Agent/behavior_tree", "remove", node=other)
            self.assertEqual((self.arrives(60), len(self.children())), ((node, False), count))  # nothing grew for what it covers no longer, and what was removed is not there again
            self.assertEqual(self.arrives(40)[0], LAST)
            self.tearDownWorld()
        with self.subTest("the remaining quota"):
            with self.left(90):
                node = self.rests()
            other = self.acts_before(*judged(QUOTA, threshold=50, direction=NOT_ABOVE))
            with self.left(20):
                self.assertEqual(self.arrives(60), (other, False))
            self.assertEqual(self.judges(node), [(ARRIVED, NOT_BELOW), (QUOTA, NOT_BELOW)])
            self.assertTrue(20 < self.threshold(node, 1) < 90)
            self.tearDownWorld()
        with self.subTest("only the time"), self.left(50):
            node, before = self.rests(), self.world_clock.now
            self.world_clock.now += DAY
            other = self.acts_before()
            self.assertEqual(self.arrives(60), (other, False))
            self.assertEqual(self.judges(node), [(ARRIVED, NOT_BELOW), (CLOCK, NOT_ABOVE)])
            self.assertTrue(before < self.threshold(node, 1)["at"] < self.world_clock.now)

    def between(self, by_quota=False):
        """A node that does nothing for two, and between them something changed. Gives its parts, and the threshold it had."""
        if by_quota:
            with self.left(90):
                node = self.rests()
            with self.left(10):
                self.assertEqual(self.arrives(60), (node, False))
            band = judged(QUOTA, threshold=30) + judged(QUOTA, threshold=70, direction=NOT_ABOVE)
        else:
            with self.left(50):
                node = self.rests(40)
                self.assertEqual(self.arrives(60), (node, False))
            band = judged(ARRIVED, "/App/terminal", of_most(45)) + judged(ARRIVED, "/App/terminal", of_most(55), NOT_ABOVE)
        other, was = self.acts_before(*band), self.threshold(node)
        with self.left(50):
            self.assertEqual(self.arrives(50 if not by_quota else 60), (other, False))
        self.do("/Agent/behavior_tree", "remove", node=other)
        self.assertEqual((self.content(node)["kind"], [self.action(path) for path in self.parts(node)]), ("Selector", ["nothing"] * 2))
        return self.parts(node), was

    def test_what_is_between_splits_it(self):
        (one, two), _ = self.between()
        self.assertEqual((self.arrives(40), self.arrives(60)), ((one, False), (two, False)))
        self.assertEqual(self.arrives(50), (LAST, True))

    def test_each_part_inherits_the_thresholds_and_changes_by_itself(self):
        parts, was = self.between(by_quota=True)
        levels = [self.threshold(path) for path in parts]
        self.assertTrue(levels[0] != levels[1] and all(abs(one - was) <= 0.11 * was for one in levels), (was, levels))
        with self.left(90):
            self.assertEqual(self.arrives(60), (parts[0], False))
        self.assertTrue(self.threshold(parts[0]) < levels[0] and self.threshold(parts[1]) == levels[1])
        with self.left(10):
            self.assertEqual(self.arrives(60), (parts[1], False))

    def test_the_part_that_is_for_it_is_determined_anew_when_both_are_too_hard(self):
        (one, two), _ = self.between()
        self.world_clock.now += 60
        for path, level in ((one, -10), (two, 119)):  # the first does not hold above its threshold
            self.level_to(path, level)
        condition, count = self.content(one)["condition"], len(self.children())
        self.assertEqual((self.arrives(60), self.ended[-1].grown), ((LAST, True), [two]))
        self.assertEqual((self.content(one)["condition"], len(self.children())), (condition, count))
        self.assertEqual((self.arrives(60), self.arrives(50)), ((two, False), (LAST, True)))

    def by_itself(self, given, _stopped):
        """The model changes something by a tool of its own, which no node can do again."""
        if not calls_in(given):
            self.stand_in.call.did({"own_tool": "edit", "title": "a.txt", "paths": []}, changed_by=[{"path": "/a.txt", "program": "write", "changed": ["/App/probe"]}])
        return Reply()

    def test_what_rests_after_something_was_done_has_no_end(self):
        self.stand_in.answer = self.by_itself
        with self.left(50):
            self.assertEqual(self.arrives(60), (LAST, True))
            then = self.grew()
            condition = self.content(then)["condition"]
            self.stand_in.answer = lambda _given, _stopped: Reply()
            self.world_clock.now += DAY
            node = self.rests()
            self.assertEqual(self.judges(node), [(ARRIVED, NOT_BELOW), (CLOCK, NOT_BELOW)])
            for _ in range(30):
                self.world_clock.now += DAY
                self.assertEqual(self.arrives(60), (node, False))
            self.assertEqual((self.content(then)["condition"], self.determined()), (condition, []))  # what is there only for one time stays

    def test_one_that_grows_leaves_what_rests_to_the_other(self):
        node = self.rests(60)
        self.level_to(node, 50)
        self.acts[40] = self.ACT
        self.assertEqual(self.arrives(40), (LAST, True))
        acting = self.grew()
        self.assertEqual((self.action(acting), self.judges(acting)), ("call", [(ARRIVED, NOT_ABOVE)]))
        self.assertEqual((self.arrives(60), self.arrives(40)), ((node, False), (acting, False)))

    def test_the_same_that_comes_seldom_does_not_add_a_node(self):
        node = self.rests()
        count = len(self.children())
        for strength in (55, 60, 58):
            self.world_clock.now += DAY
            self.level_to(node, 119)
            self.assertEqual((self.arrives(strength), self.ended[-1].due, self.grew()), ((LAST, True), True, node))
            self.world_clock.now += DAY
            self.assertEqual((self.arrives(strength), len(self.children()), len(self.judges(node))), ((node, False), count, 1))
        self.level_to(node, 119)
        determined = len(self.determined())
        for _ in range(3):  # only the time passes
            self.world_clock.now += DAY
            self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual(len(self.determined()), determined)

    def test_if_it_is_not_known_what_was_to_be_done_the_one_that_was_there_stays(self):
        node = self.rests()
        self.world_clock.now += DAY
        self.level_to(node, 119)
        condition = self.content(node)["condition"]
        self.stand_in.answer = mock.Mock(side_effect=OSError("no network"))
        self.assertEqual(self.arrives(60)[0], LAST)
        self.assertEqual((self.content(node)["condition"], self.judges(self.grew())[1]), (condition, (CLOCK, NOT_ABOVE)))

    def test_what_the_model_wrote_is_determined_anew_only_for_what_it_was_written_for(self):
        wakes = self.content(LAST)["action"]
        for action, acts in ((NOTHING, None), (wakes, self.ACT)):
            with self.subTest(action["kind"]):
                node = self.of_terminal(50, action)
                self.level_to(node, 119)
                condition, self.acts = self.content(node)["condition"], dict.fromkeys((30, 60), acts)
                self.assertEqual(self.arrives(30), (LAST, True))
                self.assertNotEqual(self.grew(), node)
                self.assertEqual(self.content(node)["condition"], condition)
                self.assertEqual(self.judges(self.grew()), [(ARRIVED, NOT_BELOW)])
                self.do("/Agent/behavior_tree", "remove", node=self.grew())
                self.assertEqual((self.arrives(60), self.grew()), ((LAST, True), node))
                self.assertEqual(self.arrives(60), (node, action is wakes))
                self.tearDownWorld()

    # A node that wakes the model.

    def waking(self, condition=None):
        return self.add({"kind": "leaf", "condition": condition or judged(ARRIVED, "/App/terminal"), "action": self.content(LAST)["action"]})

    def test_one_that_wakes_the_model_is_not_split_by_what_changed(self):
        node = self.waking()
        for number in range(10):
            self.world_clock.now += 60
            self.acts[60] = call("/App/probe", "make", name=f"x{number}")
            self.assertEqual(self.arrives(60), (node, True))
        self.assertEqual((self.content(node)["kind"], self.determined()), ("leaf", []))

    def test_a_wake_that_was_stopped_says_nothing(self):
        node = self.waking()
        self.acts[60] = self.ACT
        self.arrives(60)

        def stopped(_given, _stopped):
            self.go.stop(self.go.wakes[0])
            return Reply()

        self.stand_in.answer = stopped
        self.assertEqual(self.arrives(40)[0], node)
        self.assertEqual((self.content(node)["kind"], self.determined()), ("leaf", []))

    def test_one_that_wakes_the_model_leaves_what_nothing_came_of_to_one_that_does_nothing(self):
        node, there = self.waking(), None
        self.acts[60] = self.ACT
        with self.left(90):
            self.assertEqual(self.arrives(60), (node, True))
        self.acts.clear()
        with self.left(20):
            self.assertEqual(self.arrives(60), (node, True))
        rests, wakes = self.parts(node)
        self.assertEqual([self.action(path) for path in (rests, wakes)], ["nothing", "wake"])
        self.assertEqual((self.judges(rests), self.judges(wakes)), ([(ARRIVED, NOT_BELOW), (QUOTA, NOT_ABOVE)], [(ARRIVED, NOT_BELOW)]))
        self.assertEqual({one["object"]: one.get("id") for one in self.named(rests)[:1]}, {"/App/terminal": self.w.resolve("/App/terminal").id})
        self.acts[60], there = self.ACT, self.parts(node)
        for _ in range(4):
            with self.left(20):
                self.assertEqual(self.arrives(60), (rests, False))
            with self.left(90):
                self.assertEqual(self.arrives(60), (wakes, True))
        self.assertEqual(self.parts(node), there)
        # Another one is put beside the first, in the same Selector; and the first is determined anew if it is only too hard.
        self.level_to(rests, 119)
        self.acts.clear()
        with self.left(20):
            self.assertEqual((self.arrives(60), self.arrives(60)), ((wakes, True), (rests, False)))
        self.assertEqual(self.parts(node), there)
        with self.left(99):
            self.assertEqual(self.arrives(60), (wakes, True))
            new = [path for path in self.parts(node) if path not in there]
            self.assertEqual((self.parts(node), self.arrives(60)), ([rests, *new, wakes], (new[0], False)))

    def test_one_that_judges_nothing_that_came_is_not_split(self):
        hour = situation.time_of_day(self.world_clock.now)
        node = self.waking(judged(situation.TIME_OF_DAY, threshold=max(hour - 1, 0)))
        for calls in ((self.ACT,), ()):
            self.stand_in.answer = one_after_another(*calls)
            self.world_clock.now += 60
            self.w.event_occurred(CLOCK_EVENT)
            self.settled()
        self.assertEqual((self.content(node)["kind"], [one.node for one in self.ended[-2:]]), ("leaf", [node] * 2))
        asked = len(self.stand_in.asked)
        self.assertEqual((self.happened("a"), len(self.stand_in.asked)), ([node], asked + 1))

    # A node that does something again.

    def tool(self, works):
        with self.w._changing():
            if "tool" not in self.names():
                self.w._create(None, "tool", {"works": works, "count": 0} | having(use=(source("me.change(me.content() | {'count': me.content()['count'] + 1 // me.content()['works']})"), ANYONE)))
            else:
                self.w._change(self.w.resolve("/tool"), self.content("/tool") | {"works": works})
        self.w.begin()

    def test_when_it_failed_and_the_model_does_the_same_it_stays(self):
        self.tool(1)
        self.settled()
        self.does(self.USE)
        self.assertEqual(self.happened("a"), [LAST])
        node = self.grew()
        self.assertEqual(self.happened("a"), [node])
        condition, there = self.named(node), self.children()
        self.tool(0)

        def mends(given, _stopped):
            if not calls_in(given):
                self.tool(1)
                return Reply([self.USE])
            return Reply()

        self.world_clock.now += 60
        self.stand_in.answer = mends
        self.assertEqual(self.happened("a"), [node, LAST])
        self.assertEqual((self.named(node), self.children(), self.ended[-1].grown, self.ended[-1].due), (condition, there, [], True))
        self.assertEqual((self.happened("a"), self.content("/tool")["count"]), ([node], 4))
        # If it does another thing the node leaves it to one that does that.
        self.tool(0)
        self.world_clock.now += 60
        self.does(self.ACT)
        self.assertEqual(self.happened("a"), [node, LAST])
        other = self.grew()
        self.assertEqual((self.action(other), len(self.children())), ("call", len(there) + 1))
        self.assertGreater(len(self.named(node)), len(condition))
        self.assertEqual(self.happened("a"), [other])

    def does(self, *calls):
        self.stand_in.answer = one_after_another(*calls)

    # Worlds of an earlier version, and records of one.

    def test_what_held_only_until_some_time_after_it_grew_has_no_end_any_more(self):
        node = self.rests()
        self.stand_in.answer = mock.Mock(side_effect=OSError("no network"))
        self.assertEqual(self.happened("b"), [LAST])
        then = self.grew()  # until a time in its wake
        until = growth._of_time(NOT_ABOVE, self.world_clock.now + 540, 100, 0.5)
        added = self.add({"kind": "leaf", "condition": [*happens("c"), *judged(CLOCK, threshold=self.world_clock.now + 540, direction=NOT_ABOVE)], "action": NOTHING})
        with self.w._changing():
            own = self.content(node)
            self.w._change(self.w.resolve(node), own | {"condition": [*own["condition"], until]})
            self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: 9})
        self.world_clock.now += DAY
        before = [self.content(path)["condition"] for path in (then, added)]
        self.open()
        self.w.begin()
        self.assertEqual(self.arrives(60), (node, False))
        self.assertEqual((self.judges(node), [self.content(path)["condition"] for path in (then, added)]), ([(ARRIVED, NOT_BELOW)], before))
        self.assertEqual(self.content("/Agent")[initial.BROUGHT], initial.VERSION)
        self.assertEqual((self.happened("b"), self.happened("c")), ([LAST], [LAST]))

    def test_what_grew_in_place_of_a_node_that_was_removed_keeps_its_end(self):
        node = self.waking(judged(QUOTA, threshold=50))

        def removes(given, _stopped):
            self.world_clock.now += 10
            return Reply([] if calls_in(given) else [call("/Agent/behavior_tree", "remove", node=node)])

        self.stand_in.answer = removes
        self.world_clock.now += 60
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        grown = next(wake for wake in self.ended if wake.node == node).grown[0]
        self.assertIn((CLOCK, NOT_ABOVE), self.judges(grown))
        with self.w._changing():
            self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: 9})
        self.world_clock.now += DAY
        before = self.content(grown)["condition"]
        self.open()
        self.w.begin()
        self.assertEqual((self.happened("a"), self.content(grown)["condition"]), ([LAST], before))
        self.assertEqual(self.content("/Agent")[initial.BROUGHT], initial.VERSION)

    def test_a_record_without_the_clock(self):
        self.stand_in.answer = self.by_itself
        self.arrives(60)
        record = self.w.resolve(self.ended[-1].record)
        with self.w._changing():
            own = self.w.content(record)
            self.w._change(record, own | {"situation": {"items": [one for one in own["situation"]["items"] if one["what"] not in (CLOCK, situation.TIME_OF_DAY)]}})
        self.go._records = None  # they are read again
        self.stand_in.answer = mock.Mock(side_effect=OSError("no network"))
        self.world_clock.now += DAY
        self.assertEqual(self.arrives(60)[0], LAST)
        self.assertEqual(self.judges(self.grew())[1], (CLOCK, NOT_ABOVE))
        self.stand_in.answer = lambda _given, _stopped: Reply()
        self.world_clock.now += DAY
        node = self.rests()
        self.assertEqual(self.arrives(60), (node, False))


if __name__ == "__main__":
    unittest.main()

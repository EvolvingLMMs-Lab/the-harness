"""The behavior tree of the Agent is rewritten by programs that the model and the nodes call (harness_agent.agent): what can change, what stays as it is, what
the tree does with a node after that, and who may do it. A stand-in takes the place of the model."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, growth, initial, nodes, situation, thresholds
from harness_agent.agent.thresholds import NOT_ABOVE, NOT_BELOW
from harness_agent.app.calendar import CALENDAR
from harness_agent.world import Failed, WorldError
from harness_agent.world.signals import LEAST_RECEIVED, MOST
from test_world_agent_growth import LAST, NOTHING, TerminalCase
from test_world_agent_signals import CHATTING, PROBING, TEXT, TREE, WORKING, SignalCase, TextTests
from test_world_agent_tick import ADA, CAUSED, FIRST, happens, judged, leaf, of_most
from test_world_agent_wake import BOB, call, calls_in, cause_in
from test_world_objects import execute

MEMORY = "/Agent/memory"
ACT = call(PROBING, "ok", n=1)
RECORDS = {"kind": "call"} | call(MEMORY, "create", text="it was so")


def change(node, **parts):
    return call(TREE, "change", node=node, **parts)


def remove(node):
    return call(TREE, "remove", node=node)


def add(node, **where):
    return call(TREE, "add", **node, **where)


def nothing(condition):
    return {"kind": "leaf", "condition": condition, "action": NOTHING}


def without_threshold(condition):
    return [{name: value for name, value in one.items() if name != "threshold"} for one in condition]


class RewriteCase(TerminalCase):
    """The model does for each event of the probe what `on` says of its kind, one call after another; and for the signal of the Terminal what `acts` says."""

    def setUp(self):
        self.on = {}
        super().setUp()
        self.answers()

    def answers(self):
        def answer(given, _stopped):
            cause = cause_in(given)
            asked = next((calls for kind, calls in self.on.items() if f"probe/{kind}," in cause), None)
            if asked is None:
                asked = [self.acts[self.strength]] if "about /App/terminal" in cause and self.strength in self.acts else []
            return Reply(asked[len(calls_in(given)):][:1])

        self.stand_in.answer = answer

    def asks(self, *calls):
        """The model makes these calls in a wake for something new. Gives what came of them."""
        self.number = getattr(self, "number", 0) + 1
        self.on[f"new{self.number}"] = list(calls)
        self.happen(f"new{self.number}")
        self.settled()
        made = calls_in(self.stand_in.asked[-1])
        self.assertEqual(len(made), len(calls))
        for one in made:
            self.assertNotIn("failed", one)
        return [one["result"] for one in made]

    def refused(self, asked, why=""):
        """It is refused, and the tree is as it was."""
        before = self.tree()
        with self.assertRaisesRegex(Failed, why):
            self.do(asked["path"], asked["program"], **asked["arguments"])
        self.assertEqual(self.tree(), before)

    def tree(self):
        return self.do(TREE, "read")

    def wakes(self, condition):
        """A node that wakes the model as the first one does."""
        return {"kind": "leaf", "condition": condition, "action": self.content(LAST)["action"]}

    def acted_at_40_and_not_at_60(self):
        """The model acted on the signal of the Terminal when it was 40, and not when it was 60. It had added a node that wakes it for both, and that has become two: one that does nothing for the latter, and one that wakes it, which is given."""
        self.acts = {40: ACT}
        acting = self.of_terminal(5, self.content(LAST)["action"])
        self.assertEqual(self.arrives(40), (acting, True))
        self.assertEqual(self.arrives(60), (acting, True))
        rests, wakes = self.parts(acting)
        self.assertEqual((self.action(rests), self.action(wakes)), ("nothing", "wake"))
        return wakes

    def with_a_quota(self):
        self.quota, real = 90, self.model.remaining
        patch = mock.patch.object(self.model, "remaining", lambda: real()._replace(left=self.quota))
        patch.start()
        self.addCleanup(patch.stop)


class ChangeTests(RewriteCase):
    def one_among_others(self):
        """A node that woke the model for an event three times each with much and with little left of the quota."""
        self.with_a_quota()
        self.others = [self.add(nothing(happens(kind))) for kind in "xy"]
        node = self.add(self.wakes(judged("external event probe/c", threshold=of_most(40))))
        self.on["c"] = [ACT]
        for self.quota in (90, 10) * 3:
            self.assertEqual(self.happened("c"), [node])
            self.assertTrue(self.ended[-1].due)
        return node

    def wrapped(self, node, **parts):
        """It becomes a Selector of two in one call: with little left of the quota a program of the memory is called, and else it is as it was."""
        left = {"kind": "leaf", "condition": [*happens("c"), *judged("remaining quota", threshold=30, direction=NOT_ABOVE)], "action": RECORDS}
        return change(node, kind="Selector", children=[left, {"node": node} | parts])

    def alternate(self, left, right, rounds):
        for _ in range(rounds):
            for self.quota, expected in ((10, left), (90, right)):
                texts, asked, log = len([one for one in self.records() if "text" in one]), len(self.stand_in.asked), len(self.log())
                self.assertEqual(self.happened("c"), [expected])
                here = expected == left
                self.assertEqual((len([one for one in self.records() if "text" in one]) - texts, len(self.stand_in.asked) > asked, len(self.log()) - log),
                                 (1, False, 0) if here else (0, True, 1))

    def test_a_leaf_becomes_a_small_tree_in_its_place_by_one_call(self):
        node = self.one_among_others()
        before, others = self.content(node), [self.content(path) for path in self.others]
        threshold, order = self.threshold(node), self.children()
        given = [one["text"][:18] for one in self.stand_in.asked[-2] if one["from"] == "node"]
        [created] = self.asks(self.wrapped(node))
        left, right = self.parts(node)
        self.assertEqual((created, self.content(node)["kind"], self.content(node)["condition"], set(order) <= set(self.children())), ([left, right], "Selector", [], True))
        self.assertEqual([self.content(path) for path in self.others], others)
        condition = self.content(left)["condition"]  # also after the wake
        self.assertEqual(without_threshold(condition), without_threshold([*happens("c"), *judged("remaining quota", direction=NOT_ABOVE)]))
        self.assertAlmostEqual(condition[1]["threshold"], 30, delta=2)
        self.assertEqual((self.content(right)["action"], without_threshold(self.content(right)["condition"])), (before["action"], without_threshold(before["condition"])))
        inherited = self.threshold(right)
        self.assertNotEqual(inherited, threshold)
        self.assertLessEqual(abs(inherited - threshold), 0.1 * threshold)
        self.quota = 90
        self.assertEqual(self.happened("c"), [right])
        self.assertEqual([one["text"][:18] for one in self.stand_in.asked[-2] if one["from"] == "node"], given)
        self.alternate(left, right, 8)
        self.assertEqual(self.happened("y"), [self.others[1]])
        self.assertEqual(self.parts(node), [left, right])

    def test_another_number_for_a_judgment_that_the_node_had_is_that_number(self):
        node = self.one_among_others()
        self.asks(self.wrapped(node, condition=judged("external event probe/c", threshold=of_most(17))))
        self.assertEqual(self.threshold(self.parts(node)[1]), of_most(17))

    def test_a_node_that_wraps_the_one_that_woke_the_model_leaves_the_wake_to_end(self):
        node = self.one_among_others()
        self.on["c"] = [self.wrapped(node)]
        there = self.children()
        self.assertEqual(self.happened("c")[0], node)
        wake = self.ended[-1]
        self.assertEqual((wake.ended, wake.due, self.content(wake.record)["result"]["due"], self.content("/Agent")["contexts"]), ("done", True, True, {}))
        self.assertEqual((self.w.unfinished(), self.children(), len(self.parts(node))), ([], there, 2))

    def test_what_is_no_node_is_refused_as_when_one_is_added(self):
        node = self.add(leaf("ok", 1, happens("a")))
        for parts in ({"condition": []}, {"action": {"kind": "start"}}, {"action": {"kind": "call", "path": "/Agent", "program": "wake"}}, {"fixed": True},
                      {"condition": [happens("a")[0] | {"fixed": True}]}, {"condition": judged("weather")}, {"kind": "Selector"}, {"kind": "Selector", "children": []},
                      {"kind": "Selector", "children": [nothing([])]}, {"children": [nothing(CAUSED)]}, {"kind": "Selector", "children": [{"node": LAST}]},
                      {"kind": "Selector", "children": [{"node": node}, {"node": node}]}, {"kind": "Selector", "children": [{"node": FIRST}]}):
            with self.subTest(str(parts)):
                self.refused(change(node, **parts))
        self.refused(change(f"{FIRST}/99", action=NOTHING), "no such node")
        self.refused(add(nothing([happens("a")[0] | {"fixed": True}])))

    def test_the_quota_is_not_among_several_and_a_node_where_it_is_already_stays(self):
        """It has a range of its own, as the clock and the time of day have."""
        event = {"what": "external event probe/c", "object": None}
        for what in ("remaining quota", "clock", "time of day"):
            with self.subTest(what):
                several = [{"item": {"any": [event, {"what": what}]}, "direction": NOT_BELOW, "threshold": 5}]
                self.refused(add(nothing(several)), "among the items for several")
        node = self.add(nothing(happens("c")))
        several = [{"item": nodes.any_of([event, {"what": "remaining quota", "object": None}]), "direction": NOT_BELOW, "threshold": of_most(50)}]
        with self.w._changing():  # as an earlier version let somebody add it
            self.w._change(self.w.resolve(node), self.content(node) | {"condition": several})
        self.open()
        self.w.begin()
        [read] = [one for one in self.do(TREE, "read") if one["node"] == node]
        self.assertEqual(read["condition"], several)
        self.assertEqual(self.happened("c"), [node])
        self.assertLess(self.threshold(node), of_most(50))
        selector, other = self.add({"kind": "Selector", "children": [leaf("ok", 1, happens("a"))]}), self.threshold(node)
        self.do(TREE, "change", node=node, action={"kind": "call"} | ACT)
        self.do(TREE, "change", node=selector, children=[{"node": self.parts(selector)[0]}, {"node": node}])
        moved = self.parts(selector)[1]
        self.assertEqual((without_threshold(self.content(moved)["condition"]), self.threshold(moved), self.action(moved)), (without_threshold(several), other, "call"))
        self.assertEqual(self.happened("c"), [moved])

    def test_a_number_is_a_threshold_that_changes_as_any_other(self):
        self.acted_at_40_and_not_at_60()
        node = self.of_terminal(70, NOTHING)
        self.asks(change(node, condition=judged("signal that arrived", WORKING, of_most(30))))
        self.assertEqual(self.threshold(node), of_most(30))
        self.assertEqual(self.arrives(40), (node, False))
        now = self.threshold(node)
        self.assertLess(now, of_most(30))
        self.asks(change(node, action={"kind": "call"} | ACT))
        self.assertEqual(self.threshold(node), now)
        self.do(TREE, "change", node=node, condition=without_threshold(self.content(node)["condition"]))  # nor when it is not said what it is to be
        self.assertEqual((self.threshold(node), self.action(node)), (now, "call"))

    def test_a_node_moves_with_its_habits(self):
        node, other = self.of_terminal(50, NOTHING), self.add({"kind": "Selector", "children": [leaf("ok", 1, happens("a")), leaf("ok", 2, happens("b"))]})
        self.assertEqual(self.arrives(60)[0], node)
        threshold, [first, second] = self.threshold(node), self.parts(other)
        self.do(TREE, "change", node=other, children=[{"node": second}, {"node": node}, {"node": first}])
        moved = self.parts(other)[1]
        self.assertEqual((self.parts(other), self.threshold(moved), self.content(moved)["action"]), ([second, moved, first], threshold, NOTHING))
        self.assertNotIn(node, self.children())
        self.assertEqual(self.arrives(60), (moved, False))


class ArgumentTests(RewriteCase):
    """The arguments of a call are looked at when the node is given, by what the program says that it takes, and not only when the call is made."""

    COMPONENTS = (*RewriteCase.COMPONENTS, CALENDAR)

    def lamp(self, **content):
        self.do("/Agent", "create", name="lamp", content={"programs": {"turn": "def run(me, arguments):\n    return arguments"}} | content)
        self.settled()  # also what the Agent does for its signal

    def call(self, path, program, **arguments):
        return {"kind": "call", "path": path, "program": program, "arguments": arguments}

    def test_it_is_said_which_one_is_wrong(self):
        there = self.add(leaf("ok", 1, happens("a")))
        entry, in_order = {"text": "tea", "time": 2_000_000_000}, lambda *calls: self.call("/Agent", "call_in_order", calls=list(calls))
        wrong = self.call("/App/calendar", "create", **entry, repeat="monthly")
        for action, why in ((self.call("/App/calendar", "create", **entry, lasts="an hour"), "the call of /App/calendar: 'create' does not take this: `lasts` is a number or null, above 0, not \"an hour\""),
                            (wrong, "`repeat` is one of daily, weekly, null, not \"monthly\""), (self.call("/App/calendar", "create", text="tea"), "'create' needs time"),
                            (self.call("/App/calendar", "create", **entry, where="here"), "'create' takes text, time, repeat, lasts, kind, not where"),
                            (self.call("/App/chat", "send", participant="ada", content="hi"), "`participant` is named fields, not \"ada\""),
                            (self.call("/Agent/memory", "create", text=""), "`text` is empty"), ({"kind": "wake", "before": [self.call("/Agent", "write_facts") | {}, wrong]}, "a call has the fields"),
                            ({"kind": "wake", "before": [{name: value for name, value in wrong.items() if name != "kind"}]}, "`repeat` is one of"),
                            (in_order(), "`calls` is empty"), (in_order({"path": "/Agent"}), r"`calls\[0\]` needs program"),
                            (in_order({name: value for name, value in wrong.items() if name != "kind"}), "`repeat` is one of")):
            with self.subTest(why):
                self.refused(add(leaf("ok", 1, happens("b")) | {"action": action}), why)
                self.refused(change(there, action=action), why)
                self.refused(add({"kind": "Sequence", "condition": [], "children": [leaf("ok", 1, happens("b")) | {"action": action}]}), why)

    def test_what_is_not_known_is_not_refused(self):
        """The object is not there yet, the program says nothing of what it takes, or the path goes from where the Agent is then."""
        self.lamp()
        for action in (self.call("/later", "create", text=3), self.call("/lamp", "turn", on="perhaps"), self.call("App/calendar", "create", text=3), self.call("/App/calendar", "later", text=3)):
            with self.subTest(action["path"]):
                node = self.add(leaf("ok", 1, happens("b")) | {"action": action})
                self.assertEqual(self.content(node)["action"], action)

    def test_an_object_says_it_of_its_own_program(self):
        self.lamp(parameters={"turn": {"on": {"required": True, "about": "whether", "schema": {"type": "boolean"}}}})
        self.refused(add(leaf("ok", 1, happens("b")) | {"action": self.call("/lamp", "turn", on="perhaps")}), "`on` is true or false, not \"perhaps\"")
        self.add(leaf("ok", 1, happens("b")) | {"action": self.call("/lamp", "turn", on=True)})

    def test_what_a_node_does_already_is_not_looked_at_again(self):
        """The program takes something else since. The rest of the node can be changed all the same."""
        self.lamp()
        node = self.add(leaf("ok", 1, happens("b")) | {"action": self.call("/lamp", "turn", on="perhaps")})
        with self.w._changing():
            lamp = self.w.resolve("/lamp")
            self.w._change(lamp, self.w.content(lamp) | {"parameters": {"turn": {"on": {"required": True, "about": "whether", "schema": {"type": "boolean"}}}}})
        self.do(TREE, "change", node=node, condition=happens("a"))
        self.assertEqual(self.content(node)["condition"][0]["item"]["what"], "external event probe/a")


class EvidenceTests(RewriteCase):
    """What was recorded before a node was rewritten."""

    def test_an_added_node_is_not_put_right_by_what_was_before(self):
        self.acted_at_40_and_not_at_60()
        [node] = self.asks(add(nothing(judged("signal that arrived", WORKING, of_most(30)))))
        self.assertAlmostEqual(self.level(node), 30, delta=2)
        self.assertEqual(len(self.content(node)["condition"]), 1)
        self.assertEqual(self.arrives(40), (node, False))

    def test_an_older_record_that_is_covered_only_later_counts(self):
        acting = self.acted_at_40_and_not_at_60()
        [node] = self.asks(add(nothing(judged("signal that arrived", WORKING, of_most(50)))))
        self.assertAlmostEqual(self.level(node), 50, delta=2)
        self.assertEqual(self.until_moved(node, 60)[-1], 50)
        self.assertEqual(self.arrives(40), (acting, True))

    def test_when_what_contains_a_node_changes_it_is_for_something_else_too(self):
        self.acted_at_40_and_not_at_60()
        outer = self.add({"kind": "Selector", "condition": judged("signal that arrived", "/App/browser"), "children": [nothing([CAUSED[0] | {"threshold": of_most(10)}])]})
        [inner] = self.parts(outer)
        self.asks(change(outer, condition=judged("signal that arrived", WORKING)))
        self.assertAlmostEqual(self.level(inner), 10, delta=2)
        self.assertEqual(self.arrives(40), (inner, False))

    def test_what_a_node_covers_is_what_the_walk_comes_to_it_for(self):
        """Only the browser is what it is for, and only the signal of the Terminal came."""
        acting = self.acted_at_40_and_not_at_60()
        outer = self.add({"kind": "Selector", "condition": judged("signal that arrived", "/App/browser"), "children": [nothing([CAUSED[0] | {"threshold": of_most(10)}])]})
        [inner] = self.parts(outer)
        self.acts = {41: ACT}
        self.assertEqual((self.arrives(41), self.arrives(61)[1]), ((acting, True), False))  # after it was added
        self.assertAlmostEqual(self.level(inner), 10, delta=2)
        self.assertEqual(len(self.content(inner)["condition"]), 1)

    def test_a_node_in_another_is_still_determined_anew(self):
        self.acts = {40: ACT}
        outer = self.add({"kind": "Selector", "condition": judged("signal that arrived", WORKING), "children": [nothing([CAUSED[0] | {"threshold": of_most(50)}])]})
        [inner] = self.parts(outer)
        self.assertEqual((self.arrives(40), self.arrives(60)), ((LAST, True), (inner, False)))
        self.assertGreater(self.until_moved(inner, 60)[-1], 40)
        self.assertNotIn(outer, self.determined())

    def test_only_another_order_leaves_everything_as_it_was(self):
        node, other = self.of_terminal(50, NOTHING), self.add(nothing(happens("a")))
        self.do(TREE, "change", node=FIRST, children=[{"node": path} for path in (other, node, LAST)])
        self.assertEqual(self.children(), [other, node, LAST])
        self.assertEqual(self.arrives(60)[0], node)
        before = self.content(node)
        self.do(TREE, "change", node=FIRST, children=[{"node": path} for path in (node, other, LAST)])
        self.assertEqual((self.children(), self.content(node)), ([node, other, LAST], before))

    def test_only_its_place_changes(self):
        """Whoever moves a node names no other but the one it comes before, so that one they do not know of stays."""
        first, second = self.add(nothing(happens("a"))), self.add(nothing(happens("a")))
        self.happened("a")
        self.assertEqual([one["node"] for one in self.happen("a").result["triggered"]], [first])
        self.settled()
        unseen = self.add(nothing(happens("b")))
        there, rewrites = {path: self.content(path) for path in (first, second, unseen, LAST)}, self.content(TREE)["rewrites"]
        for node, before, order in ((second, first, [second, first, unseen, LAST]), (second, LAST, [first, unseen, second, LAST]), (unseen, first, [unseen, first, second, LAST]),
                                    (first, second, [unseen, first, second, LAST])):  # it is there already
            with self.subTest(node=node, before=before):
                self.assertEqual(self.do(TREE, "change", node=node, before=before), [])
                self.assertEqual(self.children(), order)
        self.assertEqual(({path: self.content(path) for path in there}, self.content(TREE)["rewrites"]), (there, rewrites + 4))
        self.do(TREE, "change", node=second, before=first)
        self.assertEqual([one["node"] for one in self.happen("a").result["triggered"]], [second])

    def test_a_node_gets_another_place_in_any_that_contains_nodes(self):
        for kind in ("Selector", "Sequence", "Parallel"):
            with self.subTest(kind):
                outer = self.add({"kind": kind, "children": [nothing(happens(name)) for name in "abc"]})
                one, two, three = self.parts(outer)
                self.do(TREE, "change", node=one, before=None)
                self.assertEqual(self.parts(outer), [two, three, one])
                self.do(TREE, "change", node=three, before=two)
                self.assertEqual(self.parts(outer), [three, two, one])

    def test_a_node_changes_and_gets_another_place_in_one_call(self):
        first, second = self.add(nothing(happens("a"))), self.add(nothing(happens("b")))
        self.do(TREE, "change", node=second, action=ACT | {"kind": "call"}, before=first)
        self.assertEqual((self.children(), self.action(second), self.named(second)), ([second, first, LAST], "call", self.named(second)))
        self.refused(change(second, action=NOTHING, before=LAST + "9"), "beside")
        self.do(TREE, "change", node=first, kind="Selector", children=[{"node": first}, nothing(happens("c"))], before=second)
        self.assertEqual((self.children(), len(self.parts(first))), ([first, second, LAST], 2))

    def test_a_new_node_comes_before_one(self):
        """Where it is does not depend on how many nodes there are by then."""
        first = self.add(nothing(happens("a")))
        second = self.add(nothing(happens("b")) | {"before": first})
        third = self.add(nothing(happens("c")) | {"before": LAST, "under": FIRST})
        self.assertEqual(self.children(), [second, first, third, LAST])
        for kind in ("Selector", "Sequence", "Parallel"):
            with self.subTest(kind):
                outer = self.add({"kind": kind, "children": [nothing(happens("a")), nothing(happens("b"))], "before": first})
                one, two = self.parts(outer)
                between = self.add(nothing(happens("c")) | {"before": two})  # and so in what contains that one
                end = self.add(nothing(happens("d")) | {"under": outer, "before": None})
                self.assertEqual(self.parts(outer), [one, between, two, end])

    def test_where_a_new_node_cannot_be(self):
        first = self.add(nothing(happens("a")))
        outer = self.add({"kind": "Sequence", "children": [nothing(happens("b"))]})
        [inner], gone, there = self.parts(outer), self.add(nothing(happens("c"))), self.children()
        self.do(TREE, "remove", node=gone)
        new = nothing(happens("d"))
        for where, why in (({"before": gone}, "is no node of the behavior tree"), ({"before": "/App"}, "is no node of the behavior tree"), ({"before": FIRST}, "contains all others"),
                           ({"before": first, "under": outer}, "is not in"), ({"before": inner, "under": FIRST}, "is not in"), ({"before": first, "position": 0}, "not by both"),
                           ({"before": None, "position": 0}, "not by both"), ({"before": None}, "no node that handles what no other does")):
            with self.subTest(str(where)):
                self.refused({"path": TREE, "program": "add", "arguments": new | where}, why)
        self.assertEqual(self.children(), [one for one in there if one != gone])

    def test_where_a_node_cannot_be(self):
        outer = self.add({"kind": "Selector", "children": [nothing(happens("a")), nothing(happens("b"))]})
        node, [inner, other] = self.add(nothing(happens("c"))), self.parts(outer)
        for asked, why in ((change(node, before=inner), "beside"), (change(inner, before=node), "beside"), (change(node, before=node), "beside"), (change(node, before=FIRST), "beside"),
                           (change(node, before=f"{FIRST}/99"), "beside"), (change(FIRST, before=node), "beside"), (change(FIRST, before=None), "beside"),
                           (change(outer, children=[{"node": inner}, {"node": other}, {"node": node}], before=node), "beside"),  # it is in it now
                           (change(node, before=None), "no node that handles what no other does"), (change(LAST, before=node), "no node that handles what no other does")):
            with self.subTest(str(asked)):
                self.refused(asked, why)

    def test_the_same_grows_again_when_it_was_removed(self):
        self.assertEqual(self.happened("a"), [LAST])
        grown = self.grew()
        self.assertEqual(self.action(grown), "nothing")
        self.do(TREE, "remove", node=grown)
        self.assertEqual(self.happened("a"), [LAST])
        again = self.grew()
        self.assertEqual((self.action(again), self.happened("a")), ("nothing", [again]))


class RemoveTests(RewriteCase):
    def test_the_node_that_woke_the_model_is_removed_in_the_wake(self):
        node = self.add(self.wakes(happens("a")))
        self.on["a"] = [remove(node)]
        self.assertEqual([one["node"] for one in self.happen("a").result["triggered"]][-1], node)
        self.settled()
        wake, new = self.ended[-1], self.grew()
        self.assertEqual((wake.ended, wake.due, self.content(wake.record)["result"]["ended"], self.content("/Agent")["contexts"], self.w.unfinished()), ("done", True, "done", {}, []))
        self.assertNotEqual(new, node)
        self.assertEqual(self.children(), [new, LAST])
        self.assertEqual(self.do(MEMORY, "find", node=new)["records"], [])
        found = self.do(MEMORY, "find", node=node)["records"]
        self.assertEqual([one["record"] for one in found], [wake.record])
        self.do(TREE, "remove", node=new)
        self.assertNotIn(self.add(nothing(happens("b"))), (node, new))

    def refuse_all(self):
        rest = {"node": LAST}
        for asked in (remove(LAST), remove(FIRST), change(LAST, action=NOTHING), change(LAST, condition=[*self.content(LAST)["condition"], *judged("remaining quota")]),
                      change(FIRST, condition=happens("a")), change(FIRST, kind="Sequence"), change(FIRST, kind="Parallel"),
                      change(FIRST, children=[{"kind": "Sequence", "children": [nothing(happens("a")), {"kind": "Selector", "children": [rest]}]}]),
                      change(FIRST, children=[rest, nothing(happens("a"))]), change(FIRST, children=[nothing(happens("a"))])):
            with self.subTest(str(asked)):
                self.refused(asked, "no node that handles what no other does")

    def test_there_is_always_a_node_that_handles_the_rest(self):
        self.add(leaf("ok", 1, happens("b")))
        self.refuse_all()
        self.on["a"] = [ACT]
        self.happened("a")
        self.assertEqual(self.action(self.grew()), "call")
        self.refuse_all()

    def test_a_selector_without_nodes_is_refused(self):
        outer = self.add({"kind": "Selector", "condition": happens("a"), "children": [leaf("ok", 1)]})
        self.refused(remove(self.parts(outer)[0]), f"no node in {outer}")
        self.do(TREE, "remove", node=outer)
        self.assertNotIn(outer, self.children())

    def test_another_node_can_take_the_place_of_the_one_that_handles_the_rest(self):
        self.asks(change(FIRST, children=[nothing(happens("a")), self.wakes([{"item": "cause", "direction": NOT_BELOW}])]))
        rests, *_, last = self.children()
        self.assertNotIn(LAST, self.children())
        self.assertEqual((self.happened("a"), self.happened("b")), ([rests], [last]))
        grown = self.grew()
        self.assertEqual((self.children()[-1], self.happened("b")), (last, [grown]))


class LastNodeTests(RewriteCase):
    """Whichever node handles what no other does is always triggered by the least that can come, and only that one is."""

    WHATEVER = {"item": "cause", "direction": NOT_BELOW}
    WHY = "would not be triggered by the weakest signal"

    def year(self):
        self.world_clock.now += 365 * 86400

    def becomes_the_last(self, node):
        self.do(TREE, "change", node=FIRST, children=[{"node": path} for path in (*(path for path in self.parts(FIRST) if path != node), node)])

    def test_it_is_refused_that_it_holds_for_less(self):
        for number in (100, 2 * LEAST_RECEIVED):
            for asked in (change(LAST, condition=[self.WHATEVER | {"threshold": of_most(number)}]), add(self.wakes([self.WHATEVER | {"threshold": of_most(number)}]), position=len(self.parts(FIRST)))):
                with self.subTest(str(asked)):
                    self.refused(asked, self.WHY)
        self.do(TREE, "change", node=LAST, condition=[self.WHATEVER | {"threshold": LEAST_RECEIVED}])
        self.assertEqual((self.threshold(LAST), self.arrives(100 * LEAST_RECEIVED / MOST)), (LEAST_RECEIVED, (LAST, True)))

    def test_another_one_takes_its_place(self):
        new = self.add(self.wakes([self.WHATEVER]), position=len(self.parts(FIRST)))
        self.year()
        self.assertGreater(self.threshold(LAST), MOST)
        self.assertLess(self.threshold(new), LEAST_RECEIVED)
        self.assertEqual(self.arrives(100 * LEAST_RECEIVED / MOST), (new, True))
        for asked in (remove(new), change(FIRST, children=[{"node": path} for path in (new, LAST)])):  # the other one would be the last again
            self.refused(asked, self.WHY)
        self.do(TREE, "change", node=LAST, condition=[self.WHATEVER | {"threshold": LEAST_RECEIVED / 2}])
        self.becomes_the_last(LAST)
        self.year()
        self.assertGreater(self.threshold(new), MOST)
        self.assertLess(self.threshold(LAST), LEAST_RECEIVED)

    def test_the_time_until_then_counts_as_for_what_it_was_then(self):
        node = self.add(self.wakes([self.WHATEVER]), position=0)
        self.world_clock.now += 1200
        before = self.threshold(node)
        self.becomes_the_last(node)
        self.assertEqual(self.threshold(node), before)
        self.year()
        self.assertLess(self.threshold(node), LEAST_RECEIVED)

    def test_it_is_put_into_another_selector_after_a_long_time(self):
        """There it is a new node, and as easy to trigger as it has to be, whatever is drawn."""
        for draw in (0.0, 0.999):
            with self.subTest(draw):
                self.tearDownWorld()
                self.world_clock.now += 20 * 365 * 86400
                with mock.patch("harness_agent.world.objects.World.drawn", lambda _world, _name, draw=draw: draw):
                    self.do(TREE, "change", node=LAST, kind="Selector", children=[nothing(happens("a")), {"node": LAST}])
                self.assertEqual(self.arrives(100 * LEAST_RECEIVED / MOST), (self.parts(LAST)[-1], True))


class ByNodeTests(RewriteCase):
    def test_a_node_rewrites_the_tree_for_the_next_tick(self):
        both = self.add({"kind": "Parallel", "condition": happens("a"), "children": [nothing(happens("a")), leaf("ok", "before", happens("a"))]})
        first, node = self.parts(both)
        wrap = change(node, kind="Selector", children=[leaf("ok", "after", happens("a")), {"node": node}])
        self.do(TREE, "change", node=first, action={"kind": "call"} | wrap)
        self.happened("a")
        self.assertEqual((self.log(), self.content(node)["kind"]), (["before"], "Selector"))
        self.do(TREE, "remove", node=first)
        self.happened("a")
        self.assertEqual(self.log(), ["before", "after"])

    def test_a_node_that_wakes_the_model_is_wrapped_just_before(self):
        both = self.add({"kind": "Parallel", "condition": happens("a"), "children": [nothing(happens("a")), self.wakes(happens("a"))]})
        first, node = self.parts(both)
        self.do(TREE, "change", node=first, action={"kind": "call"} | change(node, kind="Selector", children=[leaf("ok", "after", happens("a")), {"node": node}]))
        self.happened("a")
        wake = self.ended[-1]
        self.assertEqual((wake.node, wake.ended, self.log(), self.content(node)["kind"], self.w.unfinished()), (node, "done", [], "Selector", []))

    def test_a_node_removes_itself(self):
        node = self.add(leaf("ok", 1, happens("a")))
        self.do(TREE, "change", node=node, action={"kind": "call"} | remove(node))
        tick = self.happen("a")
        self.assertEqual((tick.result["result"], self.children(), self.w.unfinished()), ("success", [LAST], []))
        [record] = [one for one in self.records() if one.get("node") == node]
        self.assertEqual((record["result"]["returned"], record["result"]["failed"]), ("success", 0))

    def test_a_node_removes_what_contains_it(self):
        outer = self.add({"kind": "Sequence", "condition": happens("a"), "children": [leaf("ok", 1), leaf("ok", 2)]})
        self.add(leaf("ok", 3, happens("a")))
        self.do(TREE, "change", node=self.parts(outer)[0], action={"kind": "call"} | remove(outer))
        first, second = self.parts(outer)
        tick = self.happen("a")
        self.assertEqual((self.log(), tick.result["result"], self.w.unfinished()), ([3], "success", []))
        self.assertEqual({one["node"]: one["result"]["returned"] for one in self.records() if one.get("node") in (outer, first, second)}, {outer: "failure", first: "success"})
        self.assertNotIn(outer, self.children())
        self.assertNotIn(second, [one["node"] for one in tick.result["triggered"]])


class MeanwhileTests(RewriteCase):
    """The tree is rewritten between when it is found what changes by itself and when that is done."""

    def once_found(self, name, do, of=lambda *_given: True):
        """When this function of `growth` has found something for the first time, for what it is given, it is done."""
        find, done = getattr(growth, name), []

        def found(*given):
            result = find(*given)
            if result is not None and not done and of(*given):
                done.append(True)
                do()
            return result

        patch = mock.patch.object(growth, name, found)
        patch.start()
        self.addCleanup(patch.stop)

    def test_what_grows_is_found_again(self):
        node = self.add(nothing(happens("b")))
        self.once_found("grown", lambda: self.do(TREE, "change", node=node, condition=happens("a")))
        self.assertEqual(self.happened("a"), [LAST])
        self.assertEqual((self.ended[-1].grown, self.children()), ([], [node, LAST]))

    def test_what_is_determined_anew_is_found_again(self):
        self.acts = {40: ACT}
        self.arrives(40)
        node = self.add(nothing(judged("signal that arrived", WORKING, of_most(50))), position=0)
        self.once_found("determined", lambda: self.do(TREE, "remove", node=node), lambda _world, _tree, unit, *_: unit.path == node)
        for _ in range(4):
            if node in self.children():
                self.assertEqual(self.arrives_at_the_node(60), node)
        self.assertEqual((node in self.children(), self.w.unfinished()), (False, []))

    def arrives_at_the_node(self, strength):
        [tick] = self.ticks(self.arrives_only(strength))
        return tick.result["triggered"][-1]["node"]

    def arrives_only(self, strength):
        before = self.last()
        with mock.patch.object(self, "triggered", lambda _tick: [None]):
            self.arrives(strength)
        return before


class ShapeTests(RewriteCase):
    """The Selector in which nodes grow and the node that handles the rest are known by how they are, not by their paths."""

    def test_the_selector_is_put_into_another(self):
        self.on["a"] = [ACT]
        self.do(TREE, "change", node=FIRST, children=[self.wakes(happens("a")), {"node": FIRST}])
        first, inner = self.children()
        self.assertEqual((self.content(inner)["kind"], len(self.parts(inner))), ("Selector", 2))  # with that for what a wake that goes on brings about
        _, last = self.parts(inner)
        count = len(self.tree())
        for _ in range(2):
            self.assertEqual(self.happened("a"), [first])
        self.assertEqual((len(self.tree()), self.ended[-1].grown), (count, []))
        self.assertEqual(self.arrives(60)[0], last)
        self.assertEqual(self.parts(inner)[1:], [self.grew(), last])
        self.assertEqual((self.arrives(60)[0], self.children()), (self.parts(inner)[1], [first, inner]))
        self.assertEqual(self.add(nothing(happens("b"))).rpartition("/")[0], inner)


class ShareTests(SignalCase):
    def test_what_is_left_is_judged_by_the_tree_that_is_then(self):
        rests = nothing(judged("signal that arrived", WORKING))
        self.add(leaf("ok", 1, judged("signal that arrived", CHATTING)) | {"action": {"kind": "call"} | add(rests)})
        tick = {"events": [{"event": "signal", "value": {"object": {"path": path}, "strength": of_most(50)}} for path in (CHATTING, WORKING)]}
        before = self.last()
        given, _ = self.woken(lambda: (self.do("/Agent", "tick", **tick), self.settled()))
        first, second = self.ticks(before)
        [added] = [path for path in self.children() if self.action(path) == "nothing"]
        self.assertEqual((self.came(first), self.came(second), self.triggered(second), given), ([CHATTING], [WORKING], [added], []))


class PermissionTests(RewriteCase):
    CALLS = {"programs": {"go": "def run(me, arguments):\n    return me.call(arguments['path'], arguments['program'], arguments['arguments'])"}}

    def by_the_probe(self, asked):
        """Another object calls."""
        return execute(self.w, self.w.resolve(PROBING), "ask", {"path": asked["path"], "program": asked["program"], "with": asked["arguments"]})

    def new(self, name):
        """One that the Agent creates now."""
        self.do("/Agent", "create", name=name, content=self.CALLS)
        self.settled()

    def goes(self, name, asked):
        return execute(self.w, self.w.resolve(f"/{name}"), "go", asked)

    def not_let(self, does, *given):
        self.settled()
        before = self.tree()
        with self.assertRaisesRegex(WorldError, "does not let"):
            does(*given)
        self.assertEqual(self.tree(), before)

    def test_who_may_rewrite_the_tree(self):
        node = self.add(leaf("ok", 1, happens("a")))
        self.by_the_probe(change(node, action=NOTHING))
        self.assertEqual(self.content(node)["action"], NOTHING)
        added = self.by_the_probe(add(leaf("ok", 2, happens("b"))))
        self.assertIn(added, [one["node"] for one in self.tree()])
        self.by_the_probe(remove(added))
        self.assertNotIn(added, [one["node"] for one in self.tree()])
        self.new("early")
        self.goes("early", change(node, condition=happens("c")))
        for path, program in ((TREE, "grow"), (TREE, "plant"), (TREE, "permit"), (TREE, "read"), (node, "change"), (node, "insert"), (node, "remove"), (node, "trigger")):
            with self.subTest(path=path, program=program):
                self.not_let(self.by_the_probe, call(path, program))

    def test_the_node_that_handles_the_rest_is_not_removed_by_another_either(self):
        before = self.tree()
        with self.assertRaisesRegex(WorldError, "there would be no node that handles what no other does"):
            self.by_the_probe(remove(LAST))
        self.assertEqual(self.tree(), before)

    def test_the_agent_says_which_objects_may(self):
        node = self.add(leaf("ok", 1, happens("a")))
        self.new("early")
        self.goes("early", change(node, action=NOTHING))
        self.asks(call(TREE, "permit", permissions=dict.fromkeys(("add", "change", "remove"), {"*": False})))
        self.new("late")  # it was not there when that was said
        for asked in (change(node, condition=happens("b")), add(leaf("ok", 2, happens("b"))), remove(node)):
            with self.subTest(asked["program"]):
                self.not_let(self.by_the_probe, asked)
                self.not_let(self.goes, "early", asked)
                self.not_let(self.goes, "late", asked)
        self.asks(change(node, condition=happens("b")))  # itself it always may
        self.asks(call(TREE, "permit", permissions={"change": {PROBING: True}}))
        self.by_the_probe(change(node, condition=happens("c")))
        self.not_let(self.by_the_probe, remove(node))
        self.asks(call(TREE, "permit", permissions={"change": {PROBING: False, "*": True}}))
        self.not_let(self.by_the_probe, change(node, condition=happens("d")))
        self.goes("early", change(node, condition=happens("d")))

    def test_the_agent_says_for_which_participants(self):
        node = self.add(leaf("ok", 1, happens("a")))
        for_one = lambda asked, who: asked | {"arguments": asked["arguments"] | {"participant": who}}
        self.asks(call(TREE, "permit", participants={"change": {"test:bob": False}}))
        self.by_the_probe(for_one(change(node, action=NOTHING), ADA))
        self.assertEqual(self.content(node)["action"], NOTHING)
        self.not_let(self.by_the_probe, for_one(change(node, condition=happens("b")), BOB))
        self.by_the_probe(for_one(remove(self.by_the_probe(for_one(add(leaf("ok", 2, happens("b"))), BOB))), BOB))  # these are other programs
        self.asks(call(TREE, "permit", participants={"change": {"*": False, "test:bob": True}}))
        self.by_the_probe(for_one(change(node, condition=happens("b")), BOB))
        self.not_let(self.by_the_probe, for_one(change(node, condition=happens("c")), ADA))
        with self.assertRaisesRegex(WorldError, "no participant"):
            self.by_the_probe(for_one(change(node, condition=happens("c")), "test:ada"))

    def test_what_cannot_be_said(self):
        for wrong in ({}, {"permissions": {"read": {"*": True}}}, {"permissions": {"permit": {"*": True}}}, {"permissions": {"add": {"/Agent": False}}}, {"permissions": {"add": {"/nobody": True}}},
                      {"permissions": {"add": {"*": 1}}}, {"participants": {"read": {"*": False}}}, {"object": PROBING, "allowed": True}):
            with self.subTest(wrong):
                before = self.content(TREE)
                with self.assertRaises(WorldError):
                    self.do(TREE, "permit", **wrong)
                self.assertEqual(self.content(TREE), before)

    def test_the_model_does_not_change_a_node_but_by_the_tree(self):
        node = self.add(leaf("ok", 1, happens("a")))
        self.on["b"] = [call(node, "change", fields={"kind": "leaf"}, time=0), call(FIRST, "remove", name="1"), call(FIRST, "insert", content={}, position=0)]
        self.happened("b")
        self.assertTrue(all("does not let" in one["failed"] for one in calls_in(self.stand_in.asked[-1])))
        self.assertEqual((self.content(node)["action"]["kind"], LAST in self.children()), ("call", True))


class TimeOfDayTests(RewriteCase):
    HOUR, WHAT = 3600.0, "time of day"
    BEGINS = datetime(2027, 1, 1).timestamp()  # so that no years pass before the first of these days, in which nothing comes

    def at(self, day, hour):
        """The clock shows this hour of a day, as the computer that the world is on has it."""
        self.world_clock.now = datetime(2027, 1, 1 + day, int(hour), int(hour % 1 * 60)).timestamp()

    def test_what_it_is(self):
        self.at(0, 6.5)
        self.assertEqual(situation.time_of_day(self.world_clock.now), 6.5)
        self.happened("a")
        self.assertIn((self.WHAT, None, 6.5), self.blackboard())

    def test_a_threshold_stays_in_the_range(self):
        early = thresholds.initial(self.WHAT, NOT_ABOVE, 0.5, 6)
        self.assertAlmostEqual(thresholds.triggered(early, self.WHAT, NOT_ABOVE), 7.8)
        late = thresholds.initial(self.WHAT, NOT_BELOW, 0.5, 23)
        for days in (60, 10_000):
            self.assertTrue(23 < thresholds.passed(late, self.WHAT, NOT_BELOW, days * 86400.0) < 24)
            self.assertTrue(0 < thresholds.passed(early, self.WHAT, NOT_ABOVE, days * 86400.0) < 6)
        for _ in range(300):
            early, late = thresholds.triggered(early, self.WHAT, NOT_ABOVE), thresholds.triggered(late, self.WHAT, NOT_BELOW)
        self.assertTrue(0 < late < early < 24)
        at_noon = thresholds.initial(self.WHAT, NOT_BELOW, 0.5, 10)  # a node that only judges this and wakes the model for nothing stops
        for _ in range(300):
            at_noon = thresholds.after_wake(thresholds.triggered(at_noon, self.WHAT, NOT_BELOW), self.WHAT, NOT_BELOW, False)
        self.assertFalse(thresholds.holds(at_noon, self.WHAT, NOT_BELOW, 24))

    def of_a_part_of_the_day(self, node):
        """Two nodes for a part of the day that goes over midnight, and the node as it was."""
        def part(hour, direction):
            return {"kind": "leaf", "condition": [*happens("c"), *judged(self.WHAT, threshold=hour, direction=direction)], "action": RECORDS}

        return change(node, kind="Selector", children=[part(23, NOT_BELOW), part(5, NOT_ABOVE), {"node": node}])

    def test_the_night_for_thirty_days(self):
        self.on["c"] = [ACT]
        self.at(0, 0)
        node = self.add(self.wakes(happens("c")))
        for day in range(2):
            for hour in (2, 9, 14, 20, 23.5):
                self.at(day, hour)
                self.assertEqual(self.happened("c"), [node])
        self.asks(self.of_a_part_of_the_day(node))
        for path in self.parts(node):  # what was recorded in the day before this version has no time of day
            self.assertEqual(self.content(path)["kind"], "leaf")
        for day in range(2, 30):
            for hour in (2, 9, 14, 20, 23.5):
                self.at(day, hour)
                asked = len(self.stand_in.asked)
                self.happened("c")
                self.assertEqual(len(self.stand_in.asked) > asked, 5 < hour < 23, (day, hour, [self.content(path)["condition"] for path in self.parts(node)]))
        late, early = ([one["threshold"] for one in self.content(path)["condition"]][1] for path in self.parts(node)[:2])
        self.assertTrue(20 < late <= 23.5 and 2 <= early < 9, (late, early))


class OnceTests(TextTests):
    """What an earlier version did not have is brought to a world once."""

    def setUp(self):
        super().setUp()
        self.as_of_an_earlier_version()
        with self.w._changing():
            for path in (TREE, FIRST, LAST):
                own = self.content(path)
                self.w._change(self.w.resolve(path), own | {"programs": {name: value for name, value in own["programs"].items() if name not in ("change", "remove", "permit")}})

    def opened(self):
        self.open()
        self.answers()
        self.w.begin()

    def test_what_was_removed_is_not_put_back(self):
        self.opened()
        self.happened("a")
        self.assertEqual(self.content("/Agent")[initial.BROUGHT], initial.VERSION)
        action = self.content(LAST)["action"]
        less = [one for one in action["before"] if one["program"] != "write_wakes"]
        self.do(TREE, "change", node=LAST, action=action | {"before": less})
        self.do(TREE, "remove", node=self.WRITER)
        self.assertEqual(self.do(MEMORY, "find", text=TEXT)["records"][0]["text"], TEXT)
        for _ in range(2):
            self.opened()
            [given], _ = self.woken(self.happened, f"b{_}")
            self.assertNotIn(TEXT, given[0]["text"])
            self.assertEqual((self.content(TREE)["children"], self.content(LAST)["action"]["before"]), (["1"], less))


for _name in [name for name in dir(TextTests) if name.startswith("test_")]:
    setattr(OnceTests, _name, None)
del TextTests


class WhoMayFromBeforeTests(RewriteCase):
    def test_every_object_may_in_a_world_from_before_but_whom_the_agent_does_not_let(self):
        self.from_before(12)

    def test_from_before_the_last_node_was_as_it_is_too(self):
        self.from_before(11)
        last = self.content(LAST)
        self.assertTrue(last[nodes.HANDLES_REST])
        self.assertTrue(nodes.holds_for_the_least(last["condition"]))

    def from_before(self, version):
        """A world as this version had it, in which the Agent said it of one object after another."""
        node = self.add(leaf("ok", 1, happens("a")))
        agent, probe, app = (self.w.resolve(path).id for path in ("/Agent", PROBING, "/App"))
        with self.w._changing():
            own, only_it = self.content(TREE), {"*": False, agent: True}
            self.w._change(self.w.resolve(TREE), own | {"permissions": own["permissions"] | {"add": only_it, "change": only_it | {probe: False}, "remove": only_it | {app: True}}})
            if version < 12:
                last = {name: value for name, value in self.content(LAST).items() if name != nodes.HANDLES_REST}
                self.w._change(self.w.resolve(LAST), last | {"condition": [last["condition"][0] | {"threshold": 5.0}]})
            self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: version})
        self.open()
        self.answers()
        self.w.begin()
        self.assertEqual({name: who for name, who in self.content(TREE)["permissions"].items() if name in ("add", "change", "remove")}, {
            "add": {"*": True, agent: True}, "change": {"*": True, agent: True, probe: False}, "remove": {"*": True, agent: True, app: True}})
        ask = lambda asked: execute(self.w, self.w.resolve(PROBING), "ask", {"path": asked["path"], "program": asked["program"], "with": asked["arguments"]})
        with self.assertRaisesRegex(WorldError, "does not let"):
            ask(change(node, action=NOTHING))
        ask(remove(node))
        self.do(TREE, "permit", permissions={"add": {"*": False}})
        self.open()  # that is not one from before any more
        self.assertEqual(self.content(TREE)["permissions"]["add"], {"*": False, agent: True})


if __name__ == "__main__":
    unittest.main()

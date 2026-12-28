"""The action of a leaf can take longer than a tick (harness_agent.agent, spec 6.1). The leaf is running until that is over, returns once what it came to, and is stopped if the walk leaves it: the rules of every
behavior tree. A stand-in takes the place of the model, and the clock is set by the test."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, situation
from test_world_agent_tick import happens, judged, leaf
from test_world_agent_waiting import BROWSER, SECOND, WaitingCase

TREE = "/Agent/behavior_tree"
ALWAYS = judged("remaining quota")
NEAR = judged(situation.RECEIVED, BROWSER)  # holds as long as the Agent is where the signal of the browser is received


def long(n, condition=ALWAYS):
    return leaf("long", n, condition)


def short(n, condition=ALWAYS):
    return leaf("ok", n, condition)


def of(kind, *children, **fields):
    return {"kind": kind, "children": list(children)} | fields


class GoingOnCase(WaitingCase):
    AT = "/App"

    def tick(self, times=1):
        """So many seconds pass, and the world looks at the clock in each. Gives the ticks that did something."""
        return self.later(SECOND, times)

    def over(self, n, **how):
        """The latest execution that the leaf with this number began ends."""
        [*_, last] = [one for one in self.w.unfinished() if one.record.program == "long" and one.record.arguments == {"n": n}]
        last.end(**how)

    def results(self, node):
        """What the records of a node have as its result, the first that was written first."""
        there = self.w.resolve("/Agent/memory")
        found = [self.w.content(record) for _, record in sorted(self.w.components(there), key=lambda one: int(one[0]))]
        return [one["result"] for one in found if one.get("node") == node]

    def children_of(self, node):
        return [f"{node}/{name}" for name in self.content(node)["children"]]


class SequenceTests(GoingOnCase):
    def test_the_next_step_is_done_once_the_action_is_over(self):
        self.add(of("Sequence", long("A"), short("B")))
        self.tick(3)
        self.assertEqual(self.log(), ["A"])
        self.over("A")
        self.tick()
        self.assertEqual(self.log(), ["A", "B"])
        self.tick()  # and from the beginning
        self.assertEqual(self.log(), ["A", "B", "A"])

    def test_each_of_several_long_steps_is_done_once(self):
        self.add(of("Sequence", long("A"), long("B"), short("C")))
        for n in "AB":
            self.tick(3)
            self.over(n)
        self.tick()
        self.assertEqual(self.log(), ["A", "B", "C"])
        self.tick()
        self.assertEqual(self.log(), ["A", "B", "C", "A"])

    def test_the_action_goes_on_when_the_world_is_opened_again(self):
        self.add(of("Sequence", long("A"), short("B")))
        self.tick()
        self.open()
        self.w.begin()
        self.tick(3)
        self.assertEqual(self.log(), ["A"])
        self.over("A")
        self.tick()
        self.assertEqual(self.log(), ["A", "B"])

    def test_a_step_that_succeeded_is_not_done_again_while_the_next_goes_on(self):
        self.add(of("Sequence", short("A"), long("B"), short("C")))
        self.tick(5)
        self.assertEqual(self.log(), ["A", "B"])
        self.over("B")
        self.tick()
        self.assertEqual(self.log(), ["A", "B", "C"])

    def test_the_conditions_of_the_steps_before_are_looked_at_in_each_tick(self):
        """From test_11_standard_bt_three_state_selector_sequence_parallel_decorators_and_halt, of the engine there was before."""
        node = self.add(of("Sequence", short("ready", NEAR), long("ship")))
        self.tick(2)
        self.assertEqual(self.log(), ["ready", "ship"])
        self.go_to(self.FAR)
        self.tick()
        self.assertEqual((self.log(), self.results(self.children_of(node)[1])[0]["ended"]), (["ready", "ship"], "stopped"))
        self.go_to("/App")
        self.tick()
        self.assertEqual(self.log(), ["ready", "ship", "ready"])  # from the beginning, and what still goes on is waited for

    def test_a_wake_does_not_keep_the_first_step_from_being_done_again(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.settled()
        self.stand_in.asked.clear()
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        written = {"kind": "leaf", "condition": ALWAYS, "action": {"kind": "call", "path": "/Agent", "program": "write", "arguments": {"text": "written first"}}}
        self.add(of("Sequence", written, short("A"), {"kind": "leaf", "condition": ALWAYS, "action": {"kind": "wake", "before": []}}))
        self.tick()
        release.set()
        self.settled()
        self.tick()
        self.settled()
        self.assertEqual((self.log(), [[one["text"] for one in given] for given in self.stand_in.asked]), (["A", "A"], [["written first"]] * 2))


class LeafTests(GoingOnCase):
    def test_two_leaves_with_the_same_call_have_an_execution_each(self):
        self.add(of("Parallel", long("same"), long("same")))
        self.tick(3)
        self.assertEqual(self.log(), ["same", "same"])

    def test_a_leaf_whose_condition_does_not_hold_any_more_is_stopped(self):
        node = self.add(of("Sequence", long("A", NEAR), short("B")))
        self.tick()
        self.go_to(self.FAR)
        self.tick()
        self.over("A")
        self.tick(2)
        self.go_to("/App")
        self.tick()
        self.assertEqual(self.log(), ["A", "A"])  # what it came to while nobody waited does not count
        self.over("A")
        self.tick()
        self.assertEqual(self.log(), ["A", "A", "B"])
        self.assertEqual([(one["returned"], one.get("ended")) for one in self.results(self.children_of(node)[0])], [("running", "stopped"), ("success", None)])

    def test_what_a_selector_comes_to_first_stops_what_is_running_after_it_and_that_is_waited_for_again(self):
        """From test_11_standard_bt_three_state_selector_sequence_parallel_decorators_and_halt, of the engine there was before."""
        node = self.add(of("Selector", short("urgent", happens("emergency")), of("Sequence", long("job"), short("then"))))
        job = self.children_of(self.children_of(node)[1])[0]
        self.assertEqual([one.result["result"] for one in self.tick(2)], ["running"])
        self.assertEqual(self.results(job), [None])
        tick = self.happen("emergency").result
        self.assertEqual((tick["result"], self.log()), ("success", ["job", "urgent"]))
        self.assertEqual([one["ended"] for one in self.results(job)], ["stopped"])
        self.assertEqual([one.result["result"] for one in self.tick(3)], ["running"])  # one tick has it waited for again, and in the others nothing is new
        self.over("job")
        self.tick()
        self.assertEqual(self.log(), ["job", "urgent", "then"])
        self.assertEqual([(one["returned"], one.get("ended")) for one in self.results(job)], [("success", None)])

    def test_the_record_has_the_result_when_the_action_is_over_and_the_threshold_changes_once(self):
        node = self.add(long("A"))
        self.tick()
        self.assertEqual(self.results(node), [None])
        triggered = lambda: len(list(self.w.executions(object=self.w.resolve(node), program="trigger")))
        [going_on] = [one for one in self.w.unfinished() if one.record.program == "long"]
        going_on.change(going_on.content() | {"more": True})
        going_on.create("made")
        self.settled()
        self.tick()
        going_on.end()
        self.tick()
        self.assertEqual((self.results(node), triggered()), ([{
            "calls": [{"path": "/App/probe", "program": "long", "arguments": {"n": "A"}}], "failed": 0,
            "changed_by": [{"path": "/App/probe", "program": "long", "changed": ["/App/probe"], "created": ["/App/probe/made"]}], "returned": "success"}], 1))

    def test_an_action_that_ends_in_failure_fails(self):
        sequence = self.add(of("Selector", of("Sequence", long("A"), short("B")), short("C")))
        self.tick()
        self.over("A", failed="it broke off")
        self.tick()
        self.assertEqual(self.log(), ["A", "C"])
        [result] = self.results(self.children_of(self.children_of(sequence)[0])[0])
        self.assertEqual((result["returned"], result["reason"], result["failed"], result["calls"][0]["failed"]), ("failure", "it broke off", 1, "it broke off"))

    def test_a_node_that_has_another_action_now_or_is_gone_does_not_have_the_result_of_the_one_before(self):
        node = self.add(of("Sequence", long("A"), short("B")))
        first = self.children_of(node)[0]
        self.tick()
        self.do(TREE, "change", node=first, action=long("other")["action"])
        self.over("A")
        self.tick()
        self.assertEqual((self.log(), [one and one["ended"] for one in self.results(first)]), (["A", "other"], ["stopped", None]))
        self.do(TREE, "remove", node=node)
        self.tick()
        self.assertEqual(([one["ended"] for one in self.results(first)], self.content("/Agent")["going_on"]), (["stopped"] * 2, {}))


class ParallelTests(GoingOnCase):
    def test_other_nodes_go_on_handling_what_comes(self):
        self.add(of("Parallel", long("A"), short("came", happens("a")), succeeds="one"))
        self.tick()
        self.happen("a")
        self.happen("a")
        self.assertEqual(self.log(), ["A", "came", "came"])

    def test_what_is_running_in_one_that_failed_is_waited_for(self):
        self.add(of("Parallel", of("Sequence", long("A"), short("B")), short("never", happens("a"))))
        self.tick(3)
        self.over("A")
        self.tick()
        self.assertEqual(self.log(), ["A", "B"])

    def test_one_with_a_condition_is_triggered_once_and_its_record_says_what_it_came_to(self):
        node = self.add(of("Sequence", long("A"), short("B"), condition=ALWAYS))
        self.tick(3)
        self.assertEqual(self.results(node), [{"returned": "running"}])
        self.over("A")
        self.tick()
        self.assertEqual((self.log(), self.results(node)), (["A", "B"], [{"returned": "success"}]))


class ClockTests(GoingOnCase):
    def test_nothing_is_written_while_an_action_goes_on_and_its_end_is_seen_within_a_second(self):
        self.add(of("Sequence", long("A"), short("B")))
        self.tick()
        self.settled()
        still = self.disk()
        self.assertEqual((self.tick(20), self.disk()), ([], still))
        self.over("A")
        self.assertEqual((len(self.tick()), self.log()), (1, ["A", "B"]))

    def test_that_a_leaf_is_stopped_is_written_once(self):
        self.add(long("A", NEAR))
        self.tick()
        self.go_to(self.FAR)
        self.tick()
        self.assertEqual([one["stopped"] for one in self.content("/Agent")["going_on"].values()], [True])
        still = self.disk()
        self.assertEqual((self.tick(5), self.disk()), ([], still))


if __name__ == "__main__":
    unittest.main()

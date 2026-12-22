"""Earned skills, guard precedence and wake-level evidence in the agent kernel."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _path = str(_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from harness_agent.places.world_substrate import WorldEvent
from harness_agent.tree.skill_growth import (
    BehaviorTreeAndSkillGrowth,
    GrowthCommittedError,
)

_CAUSE = {"kind": "wake", "ref_id": "wake-earn"}
_TRIGGER = {"input": {"codec": "utf8", "strict": True}}
_STEPS = [{"action": "normalize", "args": {"mode": "canonical"}}, {"action": "render"}]
_EVIDENCE = ["failure", "lookup", "recovery"]
_NOISE = ["idle-1", "idle-2", "idle-3"]


def _receipt(ok, exit_code=None):
    data = {} if exit_code is None else {"exit_code": exit_code}
    return {"receipt": {"ok": ok, "data": data}, "data": data}


def _trajectory():
    failure = WorldEvent(
        seq=1, ts=1, kind="object.invoked", actor_id="a", source_id="processor",
        event_id="failure", action="render", caused_by=_CAUSE, payload=_receipt(False, 2),
    )
    lookup = WorldEvent(
        seq=2, ts=2, kind="object.invoked", actor_id="a", source_id="reference",
        event_id="lookup", action="inspect", uris=("https://example.org/codec",),
        caused_by={"kind": "event", "ref_id": "failure"}, payload=_receipt(True),
    )
    recovery = replace(
        failure, seq=3, ts=3, event_id="recovery",
        caused_by={"kind": "event", "ref_id": "lookup"}, payload=_receipt(True, 0),
    )
    return failure, lookup, recovery


class _Drive:
    def __init__(self):
        self.weight = 0.1
        self.calls = []

    def slow_weight(self, node_id, now):
        self.calls.append((node_id, now))
        return self.weight


class _Memory:
    def __init__(self):
        self.records = [{"memory_id": "guard", "kind": "boundary", "active": True}]

    def recall_by_topology(self, cues, topology, now, **kwargs):
        return {"memories": self.records}


class SkillGrowthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "tree_growth_log.jsonl"
        self.tree = BehaviorTreeAndSkillGrowth(self.root, clock=lambda: 10.0)
        self.memory = _Memory()
        self.drive = _Drive()
        self.initial = self.tree.record_initial_snapshot(0.0)

    def records(self, kind):
        rows = [json.loads(line) for line in self.log.read_bytes().splitlines()]
        return [row for row in rows if row["kind"] == kind]

    def learn(self, evidence=_EVIDENCE):
        return self.tree.crystallize_skill("Render text", _TRIGGER, _STEPS, evidence, now=4.0, caused_by=_CAUSE)

    def observe(self):
        for event in _trajectory():
            self.tree.observe_event(event)

    def guard(self):
        return self.tree.crystallize_boundary_rule("guard", {"audience": "outside"}, "publish", now=6.0)

    def dispatch(self, wake, signal, node="processor"):
        return self.tree.try_zero_llm_reflex(node, signal, self.memory, self.drive, 10.0, wake_id=wake)

    def test_initial_snapshot_precedes_earned_skill_and_next_run_lists_existing_ids(self):
        snapshot = self.root / "tree_initial_snapshot.json"
        before = snapshot.read_bytes()
        self.assertEqual(len(self.records("run_init_snapshot")), 1)
        for key in ("skill_ids", "rule_ids", "boundary_rule_ids"):
            self.assertEqual(self.initial[key], [])
            self.assertEqual(json.loads(before)[key], [])
        self.observe()
        skill = self.learn()
        noise = self.tree.crystallize_noise_filter("processor", 0.4, evidence_wake_ids=_NOISE, now=5.0)
        guard = self.guard()
        self.tree.save()
        self.assertTrue((self.root / "skill_growth_state.json").is_file())
        self.assertEqual(snapshot.read_bytes(), before)
        prefix = self.log.read_bytes()
        tree = BehaviorTreeAndSkillGrowth(self.root)
        tree.load()
        current = tree.active_skills_and_rules()
        self.assertEqual([s["skill_id"] for s in current["skills"]], [skill.skill_id])
        self.assertEqual([r["rule_id"] for r in current["noise_filters"]], [noise.rule_id])
        self.assertEqual([r["rule_id"] for r in current["boundary_rules"]], [guard.rule_id])
        self.assertEqual(self.log.read_bytes(), prefix)
        new = tree.record_initial_snapshot(11.0, label="second")
        self.assertEqual(new["skill_ids"], [skill.skill_id])
        self.assertEqual(new["rule_ids"], [noise.rule_id])
        self.assertEqual(new["boundary_rule_ids"], [guard.rule_id])
        self.assertEqual(len(self.records("run_init_snapshot")), 2)
        self.assertTrue(self.log.read_bytes().startswith(prefix))

    def test_verified_skill_records_full_body_and_reuses_without_lookup(self):
        self.observe()
        skill = self.learn()
        row, = self.records("skill_crystallized")
        self.assertEqual(row["skill_id"], skill.skill_id)
        self.assertEqual(row["name"], "Render text")
        self.assertEqual(row["ts"], 4.0)
        self.assertEqual(row["trigger_signature"], _TRIGGER)
        self.assertEqual(row["steps"], _STEPS)
        self.assertEqual(row["evidence_event_ids"], _EVIDENCE)
        self.assertEqual(row["caused_by"], _CAUSE)
        # The document and extra features change, while the learned nested signature is preserved.
        variant = {"input": {"codec": "utf8", "strict": True, "document": "other"}, "size": 12}
        result = self.dispatch("wake-variant", variant)
        self.assertTrue(result.handled)
        self.assertEqual(result.action, "skill_reuse")
        self.assertEqual(result.skill_id, skill.skill_id)
        self.assertEqual(result.payload["steps"], _STEPS)
        reuse, = self.records("skill_reused")
        self.assertEqual(reuse["reuse_web_queries"], 0)
        self.assertEqual(reuse["wake_id"], "wake-variant")
        self.assertEqual(reuse["node_id"], "processor")
        self.assertEqual(reuse["skill_id"], skill.skill_id)

    def test_incomplete_reordered_and_invented_evidence_do_not_teach(self):
        self.observe()
        for evidence in ([], ["failure", "recovery"], ["failure", "missing", "recovery"],
                         ["lookup", "failure", "recovery"], ["failure", "lookup", "lookup"]):
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                self.learn(evidence)
        self.assertEqual(self.records("skill_crystallized"), [])
        self.assertEqual(self.tree.active_skills_and_rules()["skills"], [])

    def test_observe_event_requires_lookup_in_the_retry_lineage(self):
        failure, lookup, recovery = _trajectory()
        retry = replace(recovery, caused_by={"kind": "event", "ref_id": failure.event_id})
        self.assertIsNone(self.tree.observe_event(failure))
        self.assertIsNone(self.tree.observe_event(retry))
        observed = [row["event"]["event_id"] for row in self.records("event_observed")]
        self.assertEqual(observed, ["failure", "recovery"])

        # A lookup elsewhere in the log does not count unless the retry depends on it.
        for label, end, expected in (("sibling", retry, None), ("linked", recovery, tuple(_EVIDENCE))):
            with self.subTest(lineage=label):
                tree = BehaviorTreeAndSkillGrowth(self.root / label)
                tree.record_initial_snapshot(0.0)
                self.assertIsNone(tree.observe_event(failure))
                self.assertIsNone(tree.observe_event(lookup))
                self.assertEqual(tree.observe_event(end), expected)

    def test_unrelated_successes_are_not_recovery(self):
        fail, lookup, success = _trajectory()
        cases = {
            "no failure": (replace(fail, payload=_receipt(True, 0)), lookup, success),
            "no lookup": (fail, replace(lookup, uris=()), success),
            "failed lookup": (fail, replace(lookup, payload=_receipt(False)), success),
            "broken lookup parent": (fail, replace(lookup, caused_by=_CAUSE), success),
            "broken recovery parent": (fail, lookup, replace(success, caused_by=_CAUSE)),
            "another researcher": (fail, replace(lookup, actor_id="b"), success),
            "another actor": (fail, lookup, replace(success, actor_id="b")),
            "another operation": (fail, lookup, replace(success, action="inspect")),
            "another object": (fail, lookup, replace(success, source_id="unrelated")),
            "failed exit": (fail, lookup, replace(success, payload=_receipt(True, 2))),
        }
        for i, (label, events) in enumerate(cases.items()):
            with self.subTest(case=label):
                tree = BehaviorTreeAndSkillGrowth(self.root / str(i))
                tree.record_initial_snapshot(0.0)
                for event in events:
                    tree.observe_event(event)
                with self.assertRaises(ValueError):
                    tree.crystallize_skill("not learned", _TRIGGER, _STEPS, _EVIDENCE, now=4.0, caused_by=_CAUSE)
                self.assertEqual(tree.active_skills_and_rules()["skills"], [])

    def test_nonzero_exit_is_an_obstacle_even_when_dispatch_succeeded(self):
        fail, lookup, success = _trajectory()
        for event in (replace(fail, payload=_receipt(True, 2)), lookup, success):
            self.tree.observe_event(event)
        skill = self.learn()
        self.assertEqual(self.records("skill_crystallized")[0]["skill_id"], skill.skill_id)

    def test_priority_and_wake_joins_survive_equal_evaluation_times(self):
        self.observe()
        skill = self.learn()
        noise = self.tree.crystallize_noise_filter("processor", 0.4, "react", evidence_wake_ids=_NOISE, now=5.0)
        guard = self.guard()
        features = {**_TRIGGER, "action_kind": "publish", "audience": "outside"}
        blocked = self.dispatch("w1", features)
        self.assertTrue(blocked.handled)
        self.assertEqual((blocked.action, blocked.rule_id), ("boundary_block", guard.rule_id))
        self.memory.records[0]["active"] = False
        filtered = self.dispatch("w2", features)
        self.assertTrue(filtered.handled)
        self.assertEqual((filtered.action, filtered.rule_id), ("react", noise.rule_id))
        self.drive.weight = 0.4
        reused = self.dispatch("w3", features)
        self.assertTrue(reused.handled)
        self.assertEqual((reused.action, reused.skill_id), ("skill_reuse", skill.skill_id))
        self.assertIn(("processor", 10.0), self.drive.calls)
        miss = self.dispatch("w4", {"audience": "outside"})
        self.assertFalse(miss.handled)
        self.assertEqual(miss.action, "escalate_llm")
        for kind, wake, key, value in (
            ("boundary_block", "w1", "rule_id", guard.rule_id),
            ("zero_llm_filter_hit", "w2", "rule_id", noise.rule_id),
            ("skill_reused", "w3", "skill_id", skill.skill_id),
        ):
            row, = self.records(kind)
            self.assertEqual((row["wake_id"], row["node_id"], row[key], row["ts"]), (wake, "processor", value, 10.0))

    def test_filter_scope_action_and_strict_threshold(self):
        rule = self.tree.crystallize_noise_filter("processor", 0.4, evidence_wake_ids=_NOISE, now=5.0)
        row, = self.records("noise_filter_crystallized")
        self.assertEqual(row["rule_id"], rule.rule_id)
        self.assertEqual(row["source_id"], "processor")
        self.assertEqual(row["min_slow_weight_threshold"], 0.4)
        self.assertEqual(row["default_action"], "silent")
        self.assertEqual(row["evidence_wake_ids"], _NOISE)
        self.assertEqual(self.dispatch("elsewhere", {}, "other").action, "escalate_llm")
        for weight in (0.4, 0.9):
            self.drive.weight = weight
            self.assertEqual(self.dispatch("above", {}).action, "escalate_llm")
        self.drive.weight = 0.39
        for k in range(3):
            self.assertEqual(self.dispatch(f"quiet-{k}", {}).action, "silent")
        hits = self.records("zero_llm_filter_hit")
        self.assertEqual([r["wake_id"] for r in hits], ["quiet-0", "quiet-1", "quiet-2"])
        self.tree.crystallize_noise_filter("other", 0.7, "set_presence", evidence_wake_ids=_NOISE, now=11.0)
        result = self.tree.try_zero_llm_reflex("other", {}, self.memory, self.drive, 12.0, wake_id="attention")
        self.assertEqual(result.action, "set_presence")

    def test_guard_requires_exact_active_boundary_and_proposed_action(self):
        rule = self.guard()
        row, = self.records("boundary_rule_crystallized")
        self.assertEqual(row["rule_id"], rule.rule_id)
        self.assertEqual(row["boundary_memory_id"], "guard")
        self.assertEqual(row["pattern_spec"], {"audience": "outside"})
        self.assertEqual(row["blocked_action_kind"], "publish")
        proposal = {"action_kind": "publish", "audience": "outside"}
        self.assertEqual(self.dispatch("read", {**proposal, "action_kind": "read"}).action, "escalate_llm")
        self.assertEqual(self.dispatch("inside", {**proposal, "audience": "inside"}).action, "escalate_llm")
        self.assertEqual(self.dispatch("unspecified", {"audience": "outside"}).action, "escalate_llm")
        boundary = self.memory.records[0]
        for records in ([], [{**boundary, "active": False}], [{**boundary, "kind": "fact"}],
                        [{**boundary, "memory_id": "different"}]):
            with self.subTest(records=records):
                self.memory.records = records
                self.assertEqual(self.dispatch("miss", proposal).action, "escalate_llm")
        self.assertEqual(self.records("boundary_block"), [])

    def test_signature_must_match_nested_keys_and_boolean_types(self):
        self.observe()
        self.learn()
        for value in ({}, {"input": {}}, {"input": {"codec": "utf8", "strict": 1}},
                      {"input": {"codec": "utf16", "strict": True}}, {"codec": "utf8", "strict": True}):
            with self.subTest(features=value):
                result = self.dispatch("mismatch", value)
                self.assertFalse(result.handled)
                self.assertEqual(result.action, "escalate_llm")
        self.assertEqual(self.records("skill_reused"), [])

    def test_reflex_checks_the_selected_action_and_all_learnt_steps(self):
        self.observe()
        self.learn()
        for action in ("skill_reuse", "normalize", "render"):
            self.memory.records = [{"memory_id": action, "active": True, "kind": "boundary"}]
            guard = self.tree.crystallize_boundary_rule(action, {"action_kind": action}, action, now=6.0)
            result = self.dispatch(action, {**_TRIGGER, "action_kind": "different"})
            self.assertEqual((result.action, result.rule_id), ("boundary_block", guard.rule_id))
        self.assertEqual(self.records("skill_reused"), [])

    def test_bad_step_and_repeating_the_lookup_are_not_zero_query_procedures(self):
        self.observe()
        for step in ({"action": "publish", "action_kind": "read"}, {"action": "inspect"}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                self.tree.crystallize_skill("invalid", _TRIGGER, [step], _EVIDENCE, now=4.0)
        self.assertFalse(self.records("skill_crystallized"))

    def test_filtered_nodes_names_exactly_what_a_reflex_would_absorb(self):
        """The read-only query the kernel passes to SDH as low_signal_nodes agrees with dispatch, writes nothing."""
        self.tree.crystallize_noise_filter("processor", 0.4, evidence_wake_ids=_NOISE, now=5.0)
        for weight, absorbed in ((0.05, False), (0.1, True), (0.39, True), (0.4, False), (0.9, False)):
            with self.subTest(weight=weight):
                self.drive.weight = weight
                before = self.log.read_bytes()
                names = self.tree.filtered_nodes(self.drive, 6.0)
                self.assertEqual(before, self.log.read_bytes())
                self.assertEqual(names, frozenset({"processor"}) if absorbed else frozenset())
                self.assertNotIn("reference", names)
                self.assertEqual(self.drive.calls[-1], ("processor", 6.0))
                result = self.tree.try_zero_llm_reflex(
                    "processor", {}, self.memory, self.drive, 6.0, wake_id=f"filter-{weight}",
                )
                self.assertEqual(result.action, "silent" if absorbed else "escalate_llm")

    def test_replayed_wake_cannot_escalate_or_reissue_a_hit(self):
        self.tree.crystallize_noise_filter("processor", 0.4, evidence_wake_ids=_NOISE, now=5.0)
        before = self.log.read_bytes()
        with self.assertRaises(ValueError):
            self.dispatch("", {})
        self.assertEqual(before, self.log.read_bytes())
        self.assertEqual(self.dispatch("already", {}).action, "silent")
        self.tree = BehaviorTreeAndSkillGrowth(self.root)
        for weight in (1.0, 0.1):
            self.drive.weight = weight
            with self.assertRaises(ValueError):
                self.dispatch("already", {})
        self.assertEqual(len(self.records("zero_llm_filter_hit")), 1)

    def test_unsafe_complete_filter_record_is_never_replayed(self):
        self.tree.crystallize_noise_filter("processor", 0.4, evidence_wake_ids=_NOISE, now=5.0)
        raw = self.log.read_bytes().replace(b'"default_action":"silent"', b'"default_action":"publish"')
        self.log.write_bytes(raw)
        with self.assertRaises(ValueError):
            BehaviorTreeAndSkillGrowth(self.root)
        self.assertEqual(self.log.read_bytes(), raw)

    def test_duplicate_observations_and_explicit_ancestry_survive_restart(self):
        failed, lookup, recovery = _trajectory()
        self.tree.observe_event(failed)
        self.tree.observe_event(lookup)
        prefix = self.log.read_bytes()
        self.log.write_bytes(prefix + b'{"seq":')
        self.tree = BehaviorTreeAndSkillGrowth(self.root)
        self.assertIsNone(self.tree.observe_event(lookup))
        self.assertEqual(self.log.read_bytes(), prefix)
        self.assertEqual(self.tree.observe_event(recovery), tuple(_EVIDENCE))
        self.assertIsNone(self.tree.observe_event(recovery))
        self.learn()
        with self.assertRaises(ValueError):
            self.learn()
        self.assertEqual(len(self.records("skill_crystallized")), 1)

    def test_a_plain_retry_without_a_lookup_is_not_a_recovery(self):
        failure, lookup, recovery = _trajectory()
        retry = replace(recovery, seq=2, ts=2, event_id="retry", caused_by={"kind": "event", "ref_id": "failure"})
        idle = replace(lookup, event_id="idle", uris=(), payload=_receipt(True))  # a success that read nothing
        retry_after_idle = replace(recovery, caused_by={"kind": "event", "ref_id": "idle"})
        for trail in ((failure, retry), (failure, idle, retry_after_idle)):
            with self.subTest(trail=[e.event_id for e in trail]):
                tree = BehaviorTreeAndSkillGrowth(self.root / f"t{len(trail)}", clock=lambda: 10.0)
                results = [tree.observe_event(event) for event in trail]
                self.assertEqual(results, [None] * len(trail))
        self.assertEqual(self.tree.observe_event(failure), None)
        self.assertEqual(self.tree.observe_event(lookup), None)
        self.assertEqual(self.tree.observe_event(recovery), tuple(_EVIDENCE))  # the lookup is what makes it one

    def test_wake_siblings_require_shared_task_and_matching_operation(self):
        failed, lookup, recovery = _trajectory()
        for event in (failed, lookup, recovery):
            self.tree.observe_event(replace(event, caused_by=_CAUSE, target_ids=("work-1",)))
        self.learn()
        for index, change in enumerate((
            {"target_ids": ("unrelated",)}, {"caused_by": {"kind": "wake", "ref_id": "other"}},
            {"payload": _receipt(True, 3)}, {"payload": {"ok": True, "data": {"bytes": 2}}},
        )):
            with self.subTest(change=change):
                tree = BehaviorTreeAndSkillGrowth(self.root / f"other-{index}")
                tree.record_initial_snapshot(0.0)
                for event in (failed, lookup, recovery):
                    sibling = replace(event, caused_by=_CAUSE, target_ids=("work-1",))
                    tree.observe_event(replace(sibling, **change) if event is lookup else sibling)
                with self.assertRaises(ValueError):
                    tree.crystallize_skill("no", _TRIGGER, _STEPS, _EVIDENCE, now=4.0)

    def test_boundary_on_selected_filter_and_complete_memory_port(self):
        class Memory:
            def active_boundary_ids(self):
                return frozenset({"guard"})

        self.memory = Memory()
        self.tree.crystallize_noise_filter("processor", 0.4, "react", evidence_wake_ids=_NOISE, now=5.0)
        self.tree.crystallize_boundary_rule("guard", {}, "react", now=6.0)
        result = self.dispatch("guarded", {})
        self.assertEqual(result.action, "boundary_block")
        self.assertEqual(result.payload["caused_by"], {"kind": "wake", "ref_id": "guarded"})
        self.assertFalse(self.records("zero_llm_filter_hit"))

    def test_tree_port_receives_detached_definitions_and_projections_rebuild(self):
        class Port:
            def register_reflex(self, record):
                registrations.append(record["kind"])
                record.clear()

        self.observe()
        registrations = []
        skill = self.tree.crystallize_skill("test", _TRIGGER, _STEPS, _EVIDENCE, now=4.0, tree_port=Port())
        self.assertEqual(registrations, ["skill_crystallized"])
        skill.steps[0].clear()
        self.tree.active_skills_and_rules()["skills"][0]["steps"][0].clear()
        self.dispatch("w1", _TRIGGER).payload["steps"].clear()
        self.assertEqual(self.dispatch("w2", _TRIGGER).payload["steps"], _STEPS)
        self.tree.save()
        snapshot = self.root / "tree_initial_snapshot.json"
        expected = snapshot.read_bytes()
        snapshot.unlink()
        state = self.root / "skill_growth_state.json"
        last = state.read_bytes()
        state.write_bytes(b"{")
        BehaviorTreeAndSkillGrowth(self.root)
        self.assertEqual(snapshot.read_bytes(), expected)
        self.assertEqual(state.read_bytes(), last)

    def test_hidden_or_contradictory_receipts_cannot_teach(self):
        failed, lookup, passed = _trajectory()
        tree = BehaviorTreeAndSkillGrowth(self.root, agent_id="a")
        tree.observe_event(failed)
        self.assertIsNone(tree.observe_event(replace(lookup, vis=("b",))))
        self.assertIsNone(tree.observe_event(passed))
        with self.assertRaises(ValueError):
            tree.crystallize_skill("hidden", _TRIGGER, _STEPS, _EVIDENCE, now=4.0)
        payload = {**passed.payload, "data": {"exit_code": 4}}
        with self.assertRaises(ValueError):
            tree.observe_event(replace(passed, event_id="inconsistent", seq=4, payload=payload))

    def test_separate_writers_recover_rules_after_interrupted_projection(self):
        other = BehaviorTreeAndSkillGrowth(self.root)
        with (
            patch("harness_agent.tree.skill_growth.atomic_write", side_effect=OSError),
            self.assertRaises(GrowthCommittedError) as raised,
        ):
            self.guard()
        self.assertTrue(raised.exception.committed)
        self.tree = other
        self.assertEqual(self.dispatch("protected", {"action": "publish", "audience": "outside"}).action,
                         "boundary_block")
        restored = BehaviorTreeAndSkillGrowth(self.root)
        self.assertEqual(len(restored.active_skills_and_rules()["boundary_rules"]), 1)
        self.assertEqual(len(self.records("boundary_rule_crystallized")), 1)

    def test_publication_failure_keeps_exactly_one_recoverable_definition(self):
        class Fault:
            def register_reflex(self, row):
                row.clear()
                raise OSError("tree unavailable")

        with self.assertRaises(GrowthCommittedError) as caught:
            self.tree.crystallize_boundary_rule("guard", {}, "publish", now=1, tree_port=Fault())
        self.assertEqual(caught.exception.seq, 2)
        current = BehaviorTreeAndSkillGrowth(self.root).active_skills_and_rules()
        self.assertEqual(len(current["boundary_rules"]), 1)
        self.assertEqual(len(self.records("boundary_rule_crystallized")), 1)

    def test_invalid_inputs_and_failed_append_leave_no_new_definition(self):
        before = self.log.read_bytes()
        with patch.object(self.tree, "_append", side_effect=OSError), self.assertRaises(OSError):
            self.guard()
        for threshold, action, wakes in ((float("nan"), "silent", _NOISE), (1.5, "react", _NOISE),
                                         (0.75, "other", _NOISE), (0.6, "silent", ["dup", "dup"])):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.tree.crystallize_noise_filter("p", threshold, action, evidence_wake_ids=wakes, now=6)
        self.assertEqual(before, self.log.read_bytes())
        self.assertFalse(any(self.tree.active_skills_and_rules().values()))


if __name__ == "__main__":
    unittest.main()

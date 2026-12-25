"""Tree evolution operators: the two contracts growth rests on.

(a) A counterexample split is `keep = phi and not psi`, `exception = phi and psi`, verified with
    the tree's own evaluator: the positive event stays on the zero-model leaf, the counterexample
    goes back to `wake`, on a real tree. A `psi` cut from a one-off literal is refused.
(b) Dead-leaf selection does not depend on a weight that recovers by itself: a branch whose
    stored weight is under the floor is still selected after its recovered weight is back at baseline.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest import TestCase

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "packages" / "app"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.memory.state import Identity  # noqa: E402
from harness_agent.tree.dynamics import CognitiveDynamics  # noqa: E402
from harness_agent.tree.evolution import (  # noqa: E402
    SplitPlan,
    plan_counterexample_split,
    select_prunable_soft_leaves,
)
from harness_agent.tree.reactions import SEED_NODE_NAMES, Tree, check_condition, holds  # noqa: E402

FREE = {
    "asleep": False, "paused": False, "busy": False, "chat_busy": False, "place_thread_busy": False,
    "proactive_mode": "on", "pace_ok": True, "learning_mode": "off", "chat_others": False,
    "has_pending_work": False, "calendar_active_block": False, "free_slot_minutes": 60,
    "idle_settled": False, "fault_backoff_active": False, "idle_backoff_ok": True,
}
PING_LEAF = {
    "name": "quiet_ping", "kind": "leaf", "invariant": "soft", "parent": "awake_own",
    "when": {"event": "world.ping"}, "do": {"nothing": True},
}
ROUTINE = {"kind": "world.ping", "scope": "world", "place": "commons",
           "data": {"severity": "info", "tags": ["routine"]}}
URGENT = {"kind": "world.ping", "scope": "world", "place": "commons",
          "data": {"severity": "critical", "tags": ["routine"], "request_id": "r-5521"}}


def _view(event: dict) -> dict:
    return {"event": {**event, "own": False}, "facts": dict(FREE), "now": 1_000.0,
            "action": {"name": "wake", "verb": "wake"}}


class CounterexampleSplitTests(TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="evo-ops-"))
        self._old_env = {k: os.environ.get(k) for k in ("HARNESS_HOME", "HARNESS_DATA", "HARNESS_CACHE")}
        for key in self._old_env:
            os.environ[key] = str(self.root / key.lower())

    def tearDown(self) -> None:
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        shutil.rmtree(self.root, ignore_errors=True)

    def test_split_separates_the_two_events_on_a_real_tree(self):
        plan = plan_counterexample_split(PING_LEAF, ROUTINE, URGENT)
        self.assertTrue(plan.ok, plan.reason)
        # the inferred psi skipped the one-off request id and took the generalizable field
        self.assertEqual(plan.discriminating_when, {"event": "world.ping", "match": {"severity": "critical"}})
        keep, exc = check_condition(plan.keep_when), check_condition(plan.exception_when)
        self.assertTrue(holds(keep, _view(ROUTINE)) and not holds(exc, _view(ROUTINE)))
        self.assertTrue(holds(exc, _view(URGENT)) and not holds(keep, _view(URGENT)))

        tree = Tree(Identity("evo-ops"))
        tree.add("quiet_ping", when=plan.keep_when, do=PING_LEAF["do"], parent="awake_own",
                 before="paced_own", kind="leaf", about="routine ping", authority="own")
        tree.add("quiet_ping_exception", when=plan.exception_when, do={"wake": True}, parent="awake_own",
                 before="quiet_ping", kind="leaf", about="ping that needs a look", authority="own")

        def taken(event: dict) -> list[tuple[str, dict]]:
            tick = tree.judge_tick({"event": {**event, "time": 1_000.0}, "facts": dict(FREE),
                                    "now": 1_000.0, "loops": []})
            return [(t["node"], t.get("answer") or {}) for t in tick.taken]

        self.assertEqual(taken(ROUTINE), [("quiet_ping", {"nothing": True})])
        self.assertEqual(taken(URGENT), [("quiet_ping_exception", {"wake": True})])
        # a third event of the routine class stays zero-model, a third urgent one wakes
        self.assertEqual(taken({**ROUTINE, "data": {"severity": "debug"}})[0][0], "quiet_ping")
        self.assertEqual(taken({**URGENT, "data": {"severity": "critical"}})[0][0], "quiet_ping_exception")

    def test_one_off_literals_and_non_separating_predicates_are_refused(self):
        one_offs = (
            {"event": "world.ping", "match": {"request_id": "r-5521"}},                       # id key
            {"event": "world.ping", "match": {"ref": "9b2d6c1e-0f4a-4c1b-8a57-3e1d2c4b5a69"}},  # uuid
            {"event": "world.ping", "match": {"source": "C:\\Users\\someone\\note.txt"}},      # absolute path
            {"event": "world.ping", "match": {"source": "/tmp/run-1/out.json"}},
            {"event": "world.ping", "match": {"seen": "2026-12-19T23:00:00Z"}},               # timestamp
            {"event": "world.ping", "match": {"seen": 1797741106.05}},                         # epoch
            {"event": "world.ping", "match": {"digest": "3c303054c1018322aa10"}},              # hash
        )
        for psi in one_offs:
            plan = plan_counterexample_split(PING_LEAF, ROUTINE, URGENT, discriminating_when=psi)
            self.assertFalse(plan.ok, psi)
            self.assertIsNone(plan.keep_when)
            self.assertIn("non-generalizable", plan.reason)
        # a predicate that holds on the positive event does not separate anything
        same_side = plan_counterexample_split(
            PING_LEAF, ROUTINE, URGENT, discriminating_when={"event": "world.ping", "match": {"tags": {"contains": "routine"}}},
        )
        self.assertFalse(same_side.ok)
        # events that differ only in a one-off field have no generalizable split
        twin = {**ROUTINE, "data": {**ROUTINE["data"], "request_id": "r-9"}}
        self.assertEqual(
            plan_counterexample_split(PING_LEAF, ROUTINE, twin),
            SplitPlan(False, None, None, None, "no generalizable discriminating predicate separates the two events"),
        )
        # the counterexample must be an event the leaf actually took, and the leaf must be zero-model
        stranger = {"kind": "world.other", "place": "commons", "data": {"severity": "critical"}}
        self.assertFalse(plan_counterexample_split(PING_LEAF, ROUTINE, stranger).ok)
        self.assertFalse(plan_counterexample_split({**PING_LEAF, "do": {"wake": True}}, ROUTINE, URGENT).ok)


class DeadLeafSelectionTests(TestCase):
    T0 = 5_000_000.0
    DAY = 86_400.0

    @staticmethod
    def _leaf(name: str, **over) -> dict:
        return {"name": name, "kind": "leaf", "invariant": "soft", "parent": "paced_own",
                "when": {"event": "world.idle"}, "do": {"wake": True}, "enabled": True, **over}

    def test_a_branch_stored_under_the_floor_is_selected_after_its_weight_recovered(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "tree-dynamics.json"
            dyn = CognitiveDynamics(path=path)
            dyn.set_slow_weight("vain_branch", 0.1, now=self.T0 + 7)
            dyn.set_slow_weight("earning_branch", 1.08, now=self.T0)
            later = self.T0 + 2 * self.DAY
            # the weight the dispatcher sees has drifted back to baseline: a rule reading it never fires
            self.assertGreater(dyn.current_weight("vain_branch", now=later), 0.99)
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            self.assertLess(snapshot["states"]["vain_branch"]["slow_weight"], 0.25)
            nodes = [self._leaf("vain_branch"), self._leaf("earning_branch")]
            usage = {"vain_branch": {"uses": 8, "last": self.T0 + 7},
                     "earning_branch": {"uses": 1, "last": self.T0}}
            self.assertEqual(
                select_prunable_soft_leaves(nodes, dynamics_state=snapshot, leaf_usage=usage, now=later),
                ["vain_branch"],
            )
            # still firing inside the window: left to the competition, not removed
            self.assertEqual(
                select_prunable_soft_leaves(nodes, dynamics_state=snapshot, leaf_usage=usage,
                                            now=self.T0 + 0.5 * self.DAY),
                [],
            )

    def test_usage_rules_and_protection(self):
        now = self.T0 + 3 * self.DAY
        old = self.T0
        nodes = [
            self._leaf("never_matched", do={"nothing": True}),
            self._leaf("keeps_failing", do={"skill": "s"}),
            self._leaf("rare_but_useful", do={"skill": "s"}),
            self._leaf("just_grown", do={"nothing": True}),
            self._leaf("age_unknown", do={"nothing": True}),
            self._leaf("owner_made", origin={"by": "owner"}),
            self._leaf("guard", invariant="hard"),
            self._leaf("switched_off", enabled=False),
            {"name": "a_selector", "kind": "selector", "invariant": "soft", "enabled": True},
            self._leaf(sorted(SEED_NODE_NAMES)[0]),
        ]
        usage = {
            "never_matched": {"uses": 0, "created": old},
            "keeps_failing": {"uses": 5, "done": 1, "failed": 4, "last": old + 100.0},
            "rare_but_useful": {"uses": 4, "done": 4, "failed": 0, "last": old},
            "just_grown": {"uses": 0, "created": now - 600.0},
            "age_unknown": {"uses": 0},
            "owner_made": {"uses": 0, "created": old},
            "guard": {"uses": 0, "created": old},
            "switched_off": {"uses": 0, "created": old},
            "a_selector": {"uses": 0, "created": old},
            sorted(SEED_NODE_NAMES)[0]: {"uses": 0, "created": old},
        }
        self.assertEqual(
            select_prunable_soft_leaves(nodes, dynamics_state=None, leaf_usage=usage, now=now),
            ["never_matched", "keeps_failing"],
        )
        # a low stored weight alone condemns an idle leaf, in either accepted state shape
        for state in ({"states": {"rare_but_useful": {"slow_weight": 0.2, "updated_at": old}}},
                      {"rare_but_useful": {"slow_weight": 0.2, "updated_at": old}}):
            self.assertIn(
                "rare_but_useful",
                select_prunable_soft_leaves(nodes, dynamics_state=state, leaf_usage=usage, now=now),
            )
        self.assertNotIn(
            "rare_but_useful",
            select_prunable_soft_leaves(nodes, dynamics_state={"rare_but_useful": {"slow_weight": 0.2}},
                                        leaf_usage=usage, now=now, min_weight=0.1),
        )

    def test_origin_time_and_max_birth_timestamp(self):
        # fable #668: tree_evolve writes origin={"by": ..., "chat": ..., "time": ...} without origin.at.
        t0 = self.T0
        leaf_time = self._leaf(
            "tree_evolve_leaf",
            parent="context_assembly",
            when={"action": "custom_skill"},
            do={"inject": {"text": "note"}},
            origin={"by": "agent", "chat": "main", "time": t0},
        )
        # Under 24h: must not be pruned.
        self.assertEqual(
            select_prunable_soft_leaves([leaf_time], dynamics_state=None, leaf_usage={}, now=t0 + 78 * 60.0),
            [],
        )
        # At or past 24h: prunable via origin.time even without origin.at or leaf_usage.
        self.assertEqual(
            select_prunable_soft_leaves([leaf_time], dynamics_state=None, leaf_usage={}, now=t0 + self.DAY + 1.0),
            ["tree_evolve_leaf"],
        )
        # Birth time takes max(created, origin.time): a stale created timestamp cannot cause
        # early pruning of a freshly recreated leaf with a newer origin.time.
        now = t0 + 2 * self.DAY
        recreated = self._leaf(
            "recreated_leaf",
            do={"nothing": True},
            origin={"by": "agent", "chat": "main", "time": now - 78 * 60.0},
        )
        self.assertEqual(
            select_prunable_soft_leaves(
                [recreated],
                dynamics_state=None,
                leaf_usage={"recreated_leaf": {"uses": 0, "created": t0}},
                now=now,
            ),
            [],
        )
        # Conversely, a newer created timestamp also protects via max(created, origin.time).
        older_origin = self._leaf(
            "older_origin_leaf",
            do={"nothing": True},
            origin={"by": "agent", "chat": "main", "time": t0},
        )
        self.assertEqual(
            select_prunable_soft_leaves(
                [older_origin],
                dynamics_state=None,
                leaf_usage={"older_origin_leaf": {"uses": 0, "created": now - 78 * 60.0}},
                now=now,
            ),
            [],
        )
        # When both created and origin.time are past TTL, the leaf is pruned.
        self.assertEqual(
            select_prunable_soft_leaves(
                [older_origin],
                dynamics_state=None,
                leaf_usage={"older_origin_leaf": {"uses": 0, "created": t0 + 10.0}},
                now=now,
            ),
            ["older_origin_leaf"],
        )

"""Evolution closure on real objects: Life + CommonsSpace (one manual clock), EquilibriumDynamics,
ModulatedTreeDispatcher and MaintenanceEngine.

1. A misfiring zero-model leaf splits in place: the positive case stays zero-model, the
   counterexample goes back to a wake.
2. Growing a leaf over a class of events moves it off the model while the total wake rate stays
   near lambda* and the active wakes keep their share.
3. Growth never silences self-paced waking, and prunes a dead leaf by its stored weight.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401

from harness.runtime.decision.model import AgentChoice
from harness_agent.memory import state
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life, MAIN
from harness_agent.world.model import Remaining


class _ManualClock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self._now = float(start)

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        self._now += float(seconds)
        return self._now


def _no_model(_req) -> str:
    return ""


class TestEvolutionClosureInvariants(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._closables: list = []
        patch = mock.patch.dict(os.environ, {"HARNESS_HOME": self._tmp.name, "HARNESS_DATA": self._tmp.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self._close_all)
        self.clock = _ManualClock()
        self.commons = CommonsSpace(self.root / "commons", clock=self.clock)
        self._closables.append(self.commons)

    def _close_all(self) -> None:
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()

    def _life(self, ident) -> Life:
        choice = AgentChoice({"model": "gemini-3-pro", "agent": "acp:antigravity"})
        life = Life(ident, model=lambda *_a, **_k: choice, clock=self.clock, orient_on_start=False)
        life.start()
        life.paused = True
        life.attach_commons(self.commons, connect_place=False)
        self._closables.append(life)
        return life

    # 1 -------------------------------------------------------------------------------------
    # 2 -------------------------------------------------------------------------------------
    # 3 -------------------------------------------------------------------------------------
    # -------------------------------------------------------------------------------------
    def test_01_misfiring_zero_model_leaf_splits_in_place(self) -> None:
        life = self._life(state.create("closure-four"))
        sol = life.maintenance.solidify_one_shot(
            node_name="absorb_ops_heartbeat", when={"event": "world.heartbeat", "place": "ops"},
            do={"nothing": True}, about="ops heartbeat needs no model", parent="awake_own",
        )
        self.assertTrue(sol.ok, sol.reason)
        routine = {"kind": "world.heartbeat", "place": "ops", "scope": "world", "own": False, "data": {"level": "routine"}}
        critical = {"kind": "world.heartbeat", "place": "ops", "scope": "world", "own": False, "data": {"level": "critical"}}
        taken = {"node": "absorb_ops_heartbeat", "answer": {"nothing": True}}
        life._handle_soft_leaf_execution(MAIN, taken, routine, True)
        life._handle_soft_leaf_execution(MAIN, taken, critical, False)

        res_pos = life.tree.judge_tick(life._view(routine, chat=MAIN, now=self.clock()))
        self.assertNotIn("wake", res_pos.primary.get("answer") or {}, "the positive case stays zero-model")
        res_neg = life.tree.judge_tick(life._view(critical, chat=MAIN, now=self.clock()))
        self.assertIn("wake", res_neg.primary.get("answer") or {}, "the counterexample goes back to a wake")

    # -------------------------------------------------------------------------------------
    def test_02_absorption_moves_class_off_model_and_total_rate_holds(self) -> None:
        life = self._life(state.create("closure-five"))
        tree, dyn = life.tree, life.tree.dynamics
        # Resource-bound phase: the quota lets three executions come back an hour, and none is there.
        life.world_model.remaining = lambda: Remaining(1, 0, 3.0)
        free = dict(life._view(chat=MAIN, now=self.clock())["facts"])
        free.update({"quota_left": 100, "paused": False, "busy": False, "chat_busy": False,
                     "proactive_mode": "on", "idle_settled": False})
        t0 = self.clock()
        wakes: list[tuple[float, str, str]] = []
        last_act = [t0 - 3600.0]
        flip = [None]

        def loops(now: float) -> list[dict]:
            return [{"status": "incubating", "created_at": last_act[0], "salience": 0.42, "tau_seconds": 600.0,
                     "tags": ["idle", "body", "rest", "world", "explore"]}]

        def note(now: float, taken, via: str) -> None:
            for t in taken:
                if "wake" in (t.get("answer") or {}):
                    wakes.append((now - t0, t["node"], via))
                    last_act[0] = now

        def run(minutes: int) -> None:
            for _ in range(minutes):
                now = self.clock.advance(60.0)
                if int((now - t0) / 60) % 4 == 0:
                    ev = {"kind": "world.changed", "scope": "world", "place": "commons", "data": {"topic": "digest"}, "time": now}
                    note(now, tree.judge_tick({"event": ev, "facts": dict(free), "now": now, "loops": loops(now)}).taken, "event")
                sit = {"event": None, "facts": dict(free), "now": now, "loops": loops(now)}
                note(now, tree.judge_situations(sit, set()), "active")
                if flip[0] is not None and now >= flip[0]:
                    idle = {"kind": "world.idle", "scope": "internal", "place": "main", "time": now, "data": {}}
                    note(now, tree.judge_tick({**sit, "event": idle}).taken, "active")
                flip[0] = tree.next_flip_time(now=now, loops=loops(now))

        run(6 * 60)
        sol = life.maintenance.solidify_one_shot(
            node_name="absorb_digest_change", parent="awake_own", before="paced_own",
            when={"event": "world.changed", "match": {"topic": "digest"}}, do={"nothing": True},
            about="digest changes need no model",
        )
        self.assertTrue(sol.ok, sol.reason)
        split = self.clock() - t0
        run(12 * 60)

        after = [w for w in wakes if w[0] >= split]
        self.assertFalse([w for w in after if w[2] == "event"], "the absorbed class no longer reaches the model")
        settled_from = split + 6 * 3600.0  # gamma relaxes slowly; judge the second half of the window
        tail = [w for w in after if w[0] >= settled_from]
        lam_star_per_h = dyn.equilibrium_state(self.clock())["lambda_star"] * 3600.0
        rate = len(tail) / 6.0
        self.assertGreater(rate, 0.5 * lam_star_per_h, f"wake rate {rate:.2f}/h vs lambda* {lam_star_per_h:.2f}/h")
        self.assertLess(rate, 2.0 * lam_star_per_h, f"wake rate {rate:.2f}/h vs lambda* {lam_star_per_h:.2f}/h")

    # Regressions from the stage-2 review (ghost-in-the-shell seq 361) -----------------------
    def test_03_self_paced_wakes_are_never_silenced(self) -> None:
        life = self._life(state.create("closure-seven"))
        idle = {"kind": "world.idle", "scope": "internal", "place": "main", "own": True, "data": {"idle_seconds": 900}}
        # Growth pass: an unanswered exploration wake on world.idle must not become a quiet leaf,
        # whether the model seats it in the exploration selector or under awake_own.
        for name, parent in (("quiet_idle_probe", "cognitive_branches"), ("quiet_idle_own", "awake_own")):
            life._record_settled_turn_episode(
                MAIN, SimpleNamespace(kind="wake", data={"node": "cognitive_world_probe"}), [idle], [],
                has_substantive_work=False, ended_silently=True,
            )
            self.clock.advance(400.0)
            reply = json.dumps({"wake_verdict": "wasted", "target_branch": "cognitive_world_probe",
                                "action": "solidify_reflex", "node_name": name, "parent": parent,
                                "when": {"event": "world.idle"}, "do": {"nothing": True}, "about": "idle"})
            def runner(*_args, _reply=reply, **_kw) -> str:
                return _reply

            res = life.maintenance.maintain_from_settled_episodes(blank_runner=runner)
            self.assertFalse(res.get("solidified"), res.get("reason"))
            self.assertEqual(res.get("reason"), "self_paced_wake_not_silenced")
            self.assertIsNone(life.tree.node(name))

    def test_04_dead_leaf_pruned_after_its_weight_recovers(self) -> None:
        # A leaf whose stored weight is below the floor
        # and that is idle past the TTL must be pruned, even though its recovered weight is back up.
        life = self._life(state.create("closure-eight"))
        dyn = life.tree.dynamics
        sol = life.maintenance.solidify_one_shot(
            node_name="absorb_ops_noise", when={"event": "world.heartbeat", "place": "ops"},
            do={"nothing": True}, about="ops noise needs no model", parent="awake_own",
        )
        self.assertTrue(sol.ok, sol.reason)
        dyn.ensure_node("absorb_ops_noise", now=self.clock())
        dyn.set_slow_weight("absorb_ops_noise", 0.2, now=self.clock())
        self.clock.advance(90000.0)
        self.assertGreater(dyn.current_weight("absorb_ops_noise", now=self.clock()),
                           dyn.state_of("absorb_ops_noise").slow_weight, "the recovered weight is back up")
        self.assertIn("absorb_ops_noise", life.maintenance.prune_dead_soft_leaves())
        self.assertIsNone(life.tree.node("absorb_ops_noise"))

    def test_05_a_split_narrows_the_kept_leaf(self) -> None:
        life = self._life(state.create("closure-nine"))
        sol = life.maintenance.solidify_one_shot(
            node_name="ack_ops_ticket", when={"event": "world.ticket", "place": "ops"},
            do={"nothing": True}, about="routine ops ticket", parent="awake_own",
        )
        self.assertTrue(sol.ok, sol.reason)
        routine = {"kind": "world.ticket", "place": "ops", "scope": "world", "own": False, "data": {"sev": "p3"}}
        urgent = {"kind": "world.ticket", "place": "ops", "scope": "world", "own": False, "data": {"sev": "p0"}}
        split = life.maintenance.split_on_counterexample(
            leaf_name="ack_ops_ticket", positive_event=routine, counterexample_event=urgent,
        )
        self.assertTrue(split.ok, split.reason)
        res = life.tree.judge_tick(life._view(routine, chat=MAIN, now=self.clock()))
        self.assertEqual(res.primary["node"], "ack_ops_ticket", "the positive case stays zero-model")
        from harness_agent.tree.evolution import normalize_event_view
        from harness_agent.tree.reactions import holds

        kept = life.tree.node("ack_ops_ticket")["when"]
        self.assertFalse(holds(kept, normalize_event_view(urgent)), "the kept leaf is narrowed to phi and not psi")
        self.assertTrue(holds(kept, normalize_event_view(routine)))



if __name__ == "__main__":
    unittest.main()

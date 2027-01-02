"""Phase D2 verification tests: global KKT conservation flywheel, transparent blackboard
`modulated` competition, passive/proactive decoupling with per-node backoff isolation,
and causal precursor reinforcement (`skill` + non-default custom `inject`).

Covers spec clauses 8.1, 8.3, 8.4, 9.1, 9.2, 9.3, and 9.5 (test matrix D2-T1..T7).
"""

from __future__ import annotations

import copy
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any, Callable, Mapping, Sequence
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "avatar"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.tree.tree_git import V2_DEFAULT_INJECT_NODE_NAMES, V2_T_MIN_NODES
from harness_agent.world import (
    AdaptationStrategy,
    AgentWorldRuntime,
    CognitiveDynamicsPolicy,
    DynamicsSnapshot,
    ModelCall,
    ModelOutput,
    NodeDriveView,
    QuotaPolicy,
    validate_adaptation_strategy,
    validate_dynamics_snapshot,
)


class _RecordingOracleBackend:
    """Thread-safe test ModelBackend capturing invocation contexts."""

    def __init__(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        self._lock = threading.Lock()
        self._handler = handler
        self.contexts: list[dict[str, Any]] = []

    @property
    def call_count(self) -> int:
        with self._lock:
            return len(self.contexts)

    def set_handler(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        with self._lock:
            self._handler = handler

    def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()
        snap = copy.deepcopy(context)
        with self._lock:
            self.contexts.append(snap)
            fn = self._handler
        if fn is not None:
            return fn(snap, cancellation)
        return ModelOutput(text="ok", usage={"calls": 1.0})


def _exec_as(
    rt: AgentWorldRuntime,
    *,
    caller_path: str | None,
    target_path: str,
    program_name: str,
    args: dict[str, Any] | None = None,
):
    caller_id = rt.world.resolve_path(caller_path) if caller_path is not None else None
    target_id = rt.world.resolve_path(target_path)
    assert target_id is not None, f"Missing target path {target_path!r}"
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="test_d2",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


class _MinimalThreeMethodDynamicsPolicy:
    """Strict 3-method contrast DynamicsPolicy (NO record_wake_usage) for clause 9.5 swap verification."""

    def __init__(self, drives: Mapping[str, float], *, base_interval: float = 120.0) -> None:
        self.drives: dict[str, float] = {str(k): float(v) for k, v in drives.items()}
        self._base_interval = float(base_interval)
        self.fired: list[str] = []
        self.outcomes: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "minimal_three_method_contrast"

    def evaluate(
        self,
        *,
        now: float,
        nodes: Sequence[Mapping[str, Any]],
        local_field: Mapping[str, Any],
        quota_snapshot: Mapping[str, Any],
        oracle_configured: bool,
        tensions: Sequence[Mapping[str, Any]] = (),
    ) -> DynamicsSnapshot:
        del local_field, tensions
        t_now = float(now)
        quota_ok = bool((quota_snapshot or {}).get("available", True))
        node_views: dict[str, NodeDriveView] = {}
        next_flip: float | None = None
        proactive_ready = False

        for raw in nodes:
            if not isinstance(raw, Mapping) or not raw.get("name"):
                continue
            n = str(raw["name"])
            drive = self.drives.get(n, 0.5)
            is_proactive = (
                bool(raw.get("enabled", True))
                and isinstance(raw.get("do"), Mapping)
                and "wake" in raw["do"]
                and (
                    "dynamics_flip" in str(raw.get("when") or "")
                    or "proactive" in [str(t).lower() for t in (raw.get("tags") or ())]
                )
            )
            gate_open = drive >= 0.6
            ready_at: float | None = None
            if oracle_configured and quota_ok and is_proactive:
                if gate_open:
                    proactive_ready = True
                ready_at = t_now + self._base_interval
                if next_flip is None or ready_at < next_flip:
                    next_flip = ready_at
            node_views[n] = NodeDriveView(
                node_name=n,
                slow_weight=max(0.1, min(2.0, drive)),
                fast_activation=0.0,
                fatigue=0.0,
                tension=0.0,
                field_drive=0.0,
                gate_drive=drive,
                recovery_drive=1.0,
                refractory_ok=True,
                gate_open=gate_open,
                ready_at=ready_at,
            )

        snap = DynamicsSnapshot(
            now=t_now,
            global_threshold=0.6,
            wake_rate=0.0,
            shadow_price=0.0,
            capacity_rate=0.02,
            marginal_cost=0.15,
            regime="opportunity_bound",
            local_field_boost=0.0,
            proactive_ready=proactive_ready,
            next_flip_at=next_flip,
            nodes=node_views,
        )
        return validate_dynamics_snapshot(snap, max_local_field_strength=0.0)

    def record_fire(
        self,
        node_name: str,
        *,
        now: float,
        refractory_seconds: float | None = None,
    ) -> None:
        del now, refractory_seconds
        self.fired.append(node_name)

    def record_wake_outcome(
        self,
        node_name: str,
        *,
        now: float,
        effective: bool,
        precursors: Sequence[str] = (),
    ) -> dict[str, Any]:
        rec = {
            "node_name": node_name,
            "now": float(now),
            "effective": bool(effective),
            "precursors": list(precursors),
        }
        self.outcomes.append(rec)
        return rec


class _TinyRetentionPolicy:
    @property
    def name(self) -> str:
        return "tiny_d2_retention"

    def prune(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [copy.deepcopy(dict(r)) for r in records][-20:]


class TestWorldPhaseD2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world_phase_d2_")
        self.tmp_root = Path(self._tmp.name)
        self._runtimes: list[AgentWorldRuntime] = []

    def tearDown(self) -> None:
        for rt in self._runtimes:
            try:
                rt.stop()
            except Exception:
                pass
        self._tmp.cleanup()

    def _new_runtime(
        self,
        name: str,
        *,
        model_backend: Any = None,
        initial_time: float = 10_000.0,
        quota_policy: QuotaPolicy | None = None,
        adaptation_strategy: AdaptationStrategy | None = None,
        adaptation_seed: int | None = None,
        extra_handlers: Mapping[str, Any] | None = None,
        max_oracle_steps: int = 1,
    ) -> AgentWorldRuntime:
        rt = AgentWorldRuntime(
            world_id=f"w_{name}",
            root_dir=self.tmp_root / name,
            participant_id=f"agent_{name}",
            model_backend=model_backend,
            initial_time=initial_time,
            quota_policy=quota_policy or QuotaPolicy(unit="calls", limit=500.0, window_seconds=None),
            adaptation_strategy=adaptation_strategy,
            adaptation_seed=adaptation_seed,
            extra_handlers=extra_handlers,
            max_oracle_steps=max_oracle_steps,
        )
        rt.start(connect_app=False)
        self._runtimes.append(rt)
        return rt

    # ------------------------------------------------------------------
    # D2-T1: Seed tree passive/proactive decoupling & per-node backoff isolation
    # ------------------------------------------------------------------

    def test_d2_t1_seed_tree_passive_proactive_decoupling_and_backoff_isolation(self) -> None:
        # 1. Verify symmetric V2_T_MIN_NODES split with zero human-privilege hard nodes.
        by_name = {n["name"]: n for n in V2_T_MIN_NODES}
        self.assertIn("wake_on_local_field", by_name)
        self.assertIn("proactive_dispatch", by_name)
        self.assertIn("wake_on_proactive_flip", by_name)
        self.assertEqual(by_name["wake_on_local_field"]["parent"], "dispatch")
        self.assertEqual(by_name["proactive_dispatch"]["parent"], "dispatch")
        self.assertEqual(by_name["proactive_dispatch"]["kind"], "selector")
        self.assertEqual(by_name["proactive_dispatch"]["selection"], "modulated")
        self.assertEqual(by_name["wake_on_proactive_flip"]["parent"], "proactive_dispatch")
        self.assertIn("proactive", by_name["wake_on_proactive_flip"].get("tags", ()))
        hard_nodes = {n["name"] for n in V2_T_MIN_NODES if n.get("invariant") == "hard"}
        self.assertEqual(hard_nodes, {"root"})

        # 2. Run 3 consecutive quiet redundant proactive flips -> only wake_on_proactive_flip backs off.
        backend = _RecordingOracleBackend(
            lambda ctx, c=None: ModelOutput(text="quiet", calls=(), usage={"calls": 1.0})
        )
        rt = self._new_runtime("d2_t1", model_backend=backend, initial_time=20_000.0)
        init_snap = rt.adaptation_strategy.dynamics.evaluate(
            now=20_000.0,
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 500.0, "remaining": 500.0, "window_seconds": None},
            oracle_configured=True,
        )
        passive_w0 = init_snap.nodes["wake_on_local_field"].slow_weight

        proactive_weights: list[float] = []
        intervals: list[float] = []
        for _ in range(3):
            disp = rt.advance_to_next_flip(raise_on_error=True)
            self.assertIsNotNone(disp)
            now_t = rt.clock.now()
            nxt = rt.clock.next_timer_at()
            self.assertIsNotNone(nxt)
            assert nxt is not None
            intervals.append(nxt - now_t)
            snap = rt.adaptation_strategy.dynamics.evaluate(
                now=now_t,
                nodes=list(rt.behavior_tree.data["nodes"]),
                local_field={"location": None, "entries": {}},
                quota_snapshot={"available": True, "limit": 500.0, "remaining": 490.0, "window_seconds": None},
                oracle_configured=True,
            )
            proactive_weights.append(snap.nodes["wake_on_proactive_flip"].slow_weight)
            # Passive leaf must remain completely isolated from proactive quiet backoff.
            self.assertEqual(snap.nodes["wake_on_local_field"].slow_weight, passive_w0)

        self.assertGreater(proactive_weights[0], proactive_weights[1])
        self.assertGreater(proactive_weights[1], proactive_weights[2])
        self.assertLess(intervals[0], intervals[1])
        self.assertLess(intervals[1], intervals[2])

        proactive_w_after_quiet = proactive_weights[-1]
        proactive_streak_before_passive = rt.adaptation_strategy.dynamics._node_redundant_streak.get(
            "wake_on_proactive_flip", 0
        )
        proactive_waste_before_passive = rt.adaptation_strategy.dynamics._node_waste_pressure.get(
            "wake_on_proactive_flip", 0.0
        )
        self.assertEqual(proactive_streak_before_passive, 3)
        self.assertGreater(proactive_waste_before_passive, 0.0)
        self.assertEqual(
            rt.adaptation_strategy.dynamics._node_waste_pressure.get("wake_on_local_field", 0.0),
            0.0,
        )

        # 3. External local_field_changed wakes wake_on_local_field immediately and does NOT
        #    clear wake_on_proactive_flip's quiet redundant backoff.
        backend.set_handler(
            lambda ctx, c=None: ModelOutput(
                text="handle_passive",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": "passive_reply", "value": {"ok": True}},
                    ),
                ),
                usage={"calls": 1.0},
            )
        )
        res_passive = rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        taken_names = [t["node"] for t in res_passive["taken"]]
        self.assertIn("wake_on_local_field", taken_names)
        self.assertNotIn("wake_on_proactive_flip", taken_names)
        self.assertTrue(res_passive["wake_effective"])
        self.assertGreater(
            res_passive["dynamics"]["nodes"]["wake_on_local_field"]["slow_weight"],
            passive_w0,
        )
        # Proactive quiet backoff remains intact after passive wake!
        self.assertEqual(
            rt.adaptation_strategy.dynamics._node_redundant_streak.get("wake_on_proactive_flip", 0),
            3,
        )
        self.assertAlmostEqual(
            rt.adaptation_strategy.dynamics._node_waste_pressure.get("wake_on_proactive_flip", 0.0),
            proactive_waste_before_passive,
            places=6,
        )
        self.assertLessEqual(
            res_passive["dynamics"]["nodes"]["wake_on_proactive_flip"]["slow_weight"],
            proactive_w_after_quiet + 1e-4,
        )

    # ------------------------------------------------------------------
    # D2-T2: Transparent blackboard-driven `modulated` multi-proactive competition
    # ------------------------------------------------------------------

    def test_d2_t2_transparent_blackboard_modulated_proactive_competition(self) -> None:
        backend = _RecordingOracleBackend(
            lambda ctx, c=None: ModelOutput(
                text="work",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": "proactive_work", "value": {"ok": True}},
                    ),
                ),
                usage={"calls": 1.0},
            )
        )
        rt = self._new_runtime("d2_t2", model_backend=backend, initial_time=30_000.0)
        # Confirm v2 tree has NO internal dynamics engine coupled to it.
        self.assertEqual(rt.behavior_tree.profile, "v2")
        self.assertFalse(rt.behavior_tree.use_dynamics)
        self.assertIsNone(rt.behavior_tree.dynamics)

        # Replace default proactive leaf with two competing siblings: proactive_a (order 10) vs proactive_b (order 20).
        _, exc_dis = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="启停节点",
            args={"name": "wake_on_proactive_flip", "enabled": False},
        )
        self.assertIsNone(exc_dis)
        for pname, order in (("proactive_a", 10.0), ("proactive_b", 20.0)):
            _, exc_add = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="添加节点",
                args={
                    "name": pname,
                    "parent": "proactive_dispatch",
                    "order": order,
                    "tags": ["proactive"],
                    "when": {
                        "all": [
                            {"fact": "trigger.kind", "is": "dynamics_flip"},
                            {"fact": f"dynamics.nodes.{pname}.gate_open", "is": True},
                            {"fact": f"dynamics.nodes.{pname}.refractory_ok", "is": True},
                        ]
                    },
                    "do": {"wake": True},
                },
            )
            self.assertIsNone(exc_add)

        # Reinforce proactive_b so its blackboard gate_drive strictly exceeds proactive_a
        # even though proactive_b has a later `order` (20.0 > 10.0).
        rt.adaptation_strategy.dynamics.record_wake_outcome(
            "proactive_b", now=rt.clock.now(), effective=True
        )
        rt.adaptation_strategy.dynamics.record_wake_outcome(
            "proactive_b", now=rt.clock.now(), effective=True
        )
        snap_before_1 = rt.adaptation_strategy.dynamics.evaluate(
            now=rt.clock.now(),
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 500.0, "remaining": 490.0, "window_seconds": None},
            oracle_configured=True,
        )
        self.assertGreater(
            snap_before_1.nodes["proactive_b"].gate_drive,
            snap_before_1.nodes["proactive_a"].gate_drive,
        )

        # Trigger dynamics_flip -> proactive_b must beat proactive_a purely by blackboard gate_drive!
        res_1 = rt.tick_agent(
            trigger={"kind": "dynamics_flip", "source": "host_metric"},
            raise_on_error=True,
        )
        self.assertEqual(res_1["trace"]["wake_node"], "proactive_b")
        self.assertIn("proactive_b", [t["node"] for t in res_1["taken"]])
        self.assertNotIn("proactive_a", [t["node"] for t in res_1["taken"]])

        # Now apply fatigue & redundant outcomes to proactive_b so its gate_drive drops below proactive_a.
        rt.advance_clock(10.0, raise_on_error=True)
        for _ in range(3):
            rt.adaptation_strategy.dynamics.record_fire("proactive_b", now=rt.clock.now())
            rt.adaptation_strategy.dynamics.record_wake_outcome(
                "proactive_b", now=rt.clock.now(), effective=False
            )

        snap_before_2 = rt.adaptation_strategy.dynamics.evaluate(
            now=rt.clock.now(),
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 500.0, "remaining": 480.0, "window_seconds": None},
            oracle_configured=True,
        )
        self.assertGreater(
            snap_before_2.nodes["proactive_a"].gate_drive,
            snap_before_2.nodes["proactive_b"].gate_drive,
        )
        # Healthy sibling proactive_a must stay unpenalized (waste_pressure == 0, gate_open == True).
        self.assertEqual(
            rt.adaptation_strategy.dynamics._node_waste_pressure.get("proactive_a", 0.0),
            0.0,
        )
        self.assertTrue(snap_before_2.nodes["proactive_a"].gate_open)

        # Trigger dynamics_flip again -> proactive_a takes over automatically!
        res_2 = rt.tick_agent(
            trigger={"kind": "dynamics_flip", "source": "host_metric"},
            raise_on_error=True,
        )
        self.assertEqual(res_2["trace"]["wake_node"], "proactive_a")
        self.assertIn("proactive_a", [t["node"] for t in res_2["taken"]])
        self.assertNotIn("proactive_b", [t["node"] for t in res_2["taken"]])

    # ------------------------------------------------------------------
    # D2-T3: Global KKT conservation flywheel simulation (noise absorption -> proactive budget)
    # ------------------------------------------------------------------

    def test_d2_t3_global_kkt_conservation_flywheel_simulation(self) -> None:
        # Both worlds share the exact same finite window QuotaPolicy (lambda_cap = limit / window)
        # and identical default CognitiveDynamicsPolicy parameters & event stream.
        quota_limit = 8.0
        window_s = 3600.0

        def _make_backend(counter: dict[str, int]) -> _RecordingOracleBackend:
            def _handler(ctx, c=None):
                counter["n"] += 1
                return ModelOutput(
                    text=f"act_{counter['n']}",
                    calls=(
                        ModelCall(
                            path="/Agent/记忆",
                            program_name="写记录",
                            args={"key": f"work_{counter['n']}", "value": {"step": counter["n"]}},
                        ),
                    ),
                    usage={"calls": 1.0},
                )
            return _RecordingOracleBackend(_handler)

        cnt_a = {"n": 0}
        cnt_b = {"n": 0}
        rt_a = self._new_runtime(
            "d2_t3_world_a",
            model_backend=_make_backend(cnt_a),
            initial_time=50_000.0,
            quota_policy=QuotaPolicy(unit="calls", limit=quota_limit, window_seconds=window_s),
            adaptation_strategy=AdaptationStrategy(
                name="d2_t3_a",
                version="1.0",
                dynamics=CognitiveDynamicsPolicy(
                    path=self.tmp_root / "d2_t3_a_dyn.json",
                    initial_quiet_seconds=180.0,
                ),
                retention=_TinyRetentionPolicy(),
            ),
        )
        rt_b = self._new_runtime(
            "d2_t3_world_b",
            model_backend=_make_backend(cnt_b),
            initial_time=50_000.0,
            quota_policy=QuotaPolicy(unit="calls", limit=quota_limit, window_seconds=window_s),
            adaptation_strategy=AdaptationStrategy(
                name="d2_t3_b",
                version="1.0",
                dynamics=CognitiveDynamicsPolicy(
                    path=self.tmp_root / "d2_t3_b_dyn.json",
                    initial_quiet_seconds=180.0,
                ),
                retention=_TinyRetentionPolicy(),
            ),
        )

        # In World B, the behavior tree has grown a zero-cost `nothing` noise absorber wrapping
        # `wake_on_local_field` for `trigger.tag == "noise_ping"`.
        _, exc_wrap = _exec_as(
            rt_b,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="包裹节点",
            args={
                "target": "wake_on_local_field",
                "wrapper_name": "passive_noise_guard",
                "kind": "selector",
            },
        )
        self.assertIsNone(exc_wrap)
        _, exc_abs = _exec_as(
            rt_b,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "absorb_noise_ping",
                "parent": "passive_noise_guard",
                "before": "wake_on_local_field",
                "when": {"fact": "trigger.tag", "is": "noise_ping"},
                "do": {"nothing": True},
                "about": "absorb repetitive noise pings at zero model cost",
            },
        )
        self.assertIsNone(exc_abs)

        # Run identical 3200s event stream (16 cycles x 200s) with passive noise pings + proactive flips.
        def _simulate(rt: AgentWorldRuntime) -> dict[str, Any]:
            passive_wakes = 0
            proactive_wakes = 0
            proactive_rewards: list[float] = []
            max_shadow = 0.0
            costs: list[float] = []
            wake_rates: list[float] = []

            for cycle in range(16):
                # 1. Advance virtual time by 200s, firing any scheduled dynamics_flip timers along the way.
                target_t = rt.clock.now() + 200.0
                while True:
                    nxt = rt.clock.next_timer_at()
                    if nxt is None or nxt > target_t:
                        break
                    dt = max(0.0, nxt - rt.clock.now())
                    disp = rt.advance_clock(dt, raise_on_error=True)
                    for rec in disp.records:
                        for sub in (rec.result or {}).get("results", ()):
                            if isinstance(sub, Mapping) and sub.get("invocations"):
                                if (sub.get("trace") or {}).get("wake_node") == "wake_on_proactive_flip":
                                    proactive_wakes += 1
                                    for fb in sub.get("wake_feedback", ()):
                                        if isinstance(fb, Mapping) and "reward" in fb:
                                            proactive_rewards.append(float(fb["reward"]))
                if rt.clock.now() < target_t:
                    rt.advance_clock(target_t - rt.clock.now(), raise_on_error=True)

                # 2. Deliver passive noise_ping event.
                res = rt.tick_agent(
                    trigger={"kind": "local_field_changed", "source": "local_field", "tag": "noise_ping", "seq": cycle},
                    raise_on_error=True,
                )
                if res.get("invocations"):
                    passive_wakes += 1
                dyn = res.get("dynamics") or {}
                max_shadow = max(max_shadow, float(dyn.get("shadow_price", 0.0)))
                costs.append(float(dyn.get("marginal_cost", 0.0)))
                wake_rates.append(float(dyn.get("wake_rate", 0.0)))

            final_dyn = rt.adaptation_strategy.dynamics.evaluate(
                now=rt.clock.now(),
                nodes=list(rt.behavior_tree.data["nodes"]),
                local_field={"location": None, "entries": {}},
                quota_snapshot=rt._host_metrics_snapshot()["quota"],
                oracle_configured=True,
            )
            return {
                "passive_wakes": passive_wakes,
                "proactive_wakes": proactive_wakes,
                "total_wakes": passive_wakes + proactive_wakes,
                "max_shadow": max_shadow,
                "final_shadow": final_dyn.shadow_price,
                "mean_cost": sum(costs) / max(1, len(costs)),
                "final_cost": final_dyn.marginal_cost,
                "final_wake_rate": final_dyn.wake_rate,
                "final_capacity_rate": final_dyn.capacity_rate,
                "mean_proactive_reward": (
                    sum(proactive_rewards) / len(proactive_rewards) if proactive_rewards else 0.0
                ),
            }

        stats_a = _simulate(rt_a)
        stats_b = _simulate(rt_b)

        # World A: noise saturates finite window quota -> shadow_price & marginal_cost rise,
        # total wakes stay conserved <= quota_limit, proactive branch is suppressed.
        self.assertGreater(stats_a["passive_wakes"], 0)
        self.assertLessEqual(stats_a["total_wakes"], int(quota_limit))
        self.assertGreater(stats_a["max_shadow"], 0.0)

        # World B: grown BT absorbs all passive noise at 0 model cost -> lower shadow price & cost,
        # total wakes stay conserved within quota_limit, freed budget flows into MORE proactive wakes
        # with higher net reward per effective wake!
        self.assertEqual(stats_b["passive_wakes"], 0)
        self.assertLessEqual(stats_b["total_wakes"], int(quota_limit))
        self.assertGreater(stats_b["proactive_wakes"], stats_a["proactive_wakes"])
        self.assertLess(stats_b["max_shadow"], stats_a["max_shadow"])
        self.assertLess(stats_b["mean_cost"], stats_a["mean_cost"])
        self.assertGreater(stats_b["mean_proactive_reward"], 0.0)

    # ------------------------------------------------------------------
    # D2-T4: Multi-step wake usage feedback into KKT conservation
    # ------------------------------------------------------------------

    def test_d2_t4_multistep_wake_usage_feeds_kkt_conservation(self) -> None:
        # World 1: each of 3 effective wakes executes 4 model steps (12s/step).
        # World 2: each of 3 effective wakes completes in 1 model step (3s/step).
        step_counter = {"w1": 0}

        def _handler_4step(ctx, c=None):
            step_counter["w1"] += 1
            step_in_wake = ((step_counter["w1"] - 1) % 4) + 1
            return ModelOutput(
                text=f"step_{step_in_wake}",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": f"m4_{step_counter['w1']}", "value": {"step": step_in_wake}},
                    ),
                ),
                usage={"calls": 1.0, "duration_seconds": 12.0, "cost_usd": 0.04},
                metadata={"continue": step_in_wake < 4},
            )

        def _handler_1step(ctx, c=None):
            return ModelOutput(
                text="fast_1step",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": "m1", "value": {"fast": True}},
                    ),
                ),
                usage={"calls": 1.0, "duration_seconds": 3.0, "cost_usd": 0.01},
                metadata={"continue": False},
            )

        rt_heavy = self._new_runtime(
            "d2_t4_heavy",
            model_backend=_RecordingOracleBackend(_handler_4step),
            initial_time=60_000.0,
            quota_policy=QuotaPolicy(unit="calls", limit=30.0, window_seconds=3600.0),
            max_oracle_steps=4,
        )
        rt_light = self._new_runtime(
            "d2_t4_light",
            model_backend=_RecordingOracleBackend(_handler_1step),
            initial_time=60_000.0,
            quota_policy=QuotaPolicy(unit="calls", limit=30.0, window_seconds=3600.0),
            max_oracle_steps=4,
        )

        last_heavy = None
        last_light = None
        for idx in range(3):
            if idx > 0:
                rt_heavy.advance_clock(10.0, raise_on_error=True)
                rt_light.advance_clock(10.0, raise_on_error=True)
            last_heavy = rt_heavy.tick_agent(
                trigger={"kind": "local_field_changed", "source": "local_field", "seq": idx},
                raise_on_error=True,
            )
            last_light = rt_light.tick_agent(
                trigger={"kind": "local_field_changed", "source": "local_field", "seq": idx},
                raise_on_error=True,
            )
            self.assertEqual(last_heavy["invocations"][0]["steps_executed"], 4)
            self.assertEqual(last_light["invocations"][0]["steps_executed"], 1)

        assert last_heavy is not None and last_light is not None
        dyn_heavy = last_heavy["dynamics"]
        dyn_light = last_light["dynamics"]
        self.assertGreater(dyn_heavy["wake_rate"], dyn_light["wake_rate"])
        self.assertGreater(dyn_heavy["marginal_cost"], dyn_light["marginal_cost"])
        # Multi-step usage feedback must be recorded cleanly in wake_feedback.
        self.assertEqual(last_heavy["wake_feedback"][0]["usage_feedback"]["extra_steps_recorded"], 3)

    # ------------------------------------------------------------------
    # D2-T5: Causal precursor reinforcement (`skill` + custom `inject`, excluding defaults & failures)
    # ------------------------------------------------------------------

    def test_d2_t5_causal_precursor_reinforcement_and_redundant_isolation(self) -> None:
        backend = _RecordingOracleBackend(
            lambda ctx, c=None: ModelOutput(
                text="effective_proactive",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": "plan_result", "value": {"done": True}},
                    ),
                ),
                usage={"calls": 1.0},
            )
        )
        rt = self._new_runtime("d2_t5", model_backend=backend, initial_time=70_000.0)

        # Seed a memory record for our skill to fetch deterministically.
        _, exc_mem = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="写记录",
            args={"key": "project_brief", "value": {"topic": "conservation"}},
        )
        self.assertIsNone(exc_mem)

        # 1. Add a non-default custom inject leaf AND a failing inject leaf under context_assembly.
        _, exc_ci = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "inject_custom_mem",
                "parent": "context_assembly",
                "order": 60.0,
                "when": {"fact": "trigger.kind", "is": "dynamics_flip"},
                "do": {"inject": {"key": "custom_mem", "memory_keys": ["project_brief"]}},
                "about": "custom memory slice for proactive planning",
            },
        )
        self.assertIsNone(exc_ci)
        _, exc_fi = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "inject_failing_obj",
                "parent": "context_assembly",
                "order": 70.0,
                "when": {"fact": "trigger.kind", "is": "dynamics_flip"},
                "do": {"inject": {"key": "missing_obj", "object_paths": ["/NoSuchObject/Missing"]}},
                "about": "failing inject must never receive causal credit",
            },
        )
        self.assertIsNone(exc_fi)

        # 2. Wrap wake_on_proactive_flip into a sequence: skill_prefetch -> wake_on_proactive_flip.
        _, exc_wrap = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="包裹节点",
            args={
                "target": "wake_on_proactive_flip",
                "wrapper_name": "proactive_plan_seq",
                "kind": "sequence",
            },
        )
        self.assertIsNone(exc_wrap)
        _, exc_sk = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "skill_prefetch",
                "parent": "proactive_plan_seq",
                "before": "wake_on_proactive_flip",
                "when": {"fact": "trigger.kind", "is": "dynamics_flip"},
                "do": {"skill": {"path": "/Agent/记忆", "program": "读记录", "args": {"key": "project_brief"}}},
                "about": "prefetch project brief before proactive wake",
            },
        )
        self.assertIsNone(exc_sk)

        snap_init = rt.adaptation_strategy.dynamics.evaluate(
            now=rt.clock.now(),
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 500.0, "remaining": 500.0, "window_seconds": None},
            oracle_configured=True,
        )
        w0 = {n: snap_init.nodes[n].slow_weight for n in snap_init.nodes}

        # Positive: Effective proactive wake -> wake_on_proactive_flip, skill_prefetch, AND
        # inject_custom_mem all gain positive slow_weight; default injects & failing inject stay flat!
        res_eff = rt.tick_agent(
            trigger={"kind": "dynamics_flip", "source": "host_metric"},
            raise_on_error=True,
        )
        self.assertTrue(res_eff["wake_effective"])
        w_after_eff = {n: v["slow_weight"] for n, v in res_eff["dynamics"]["nodes"].items()}
        self.assertGreater(w_after_eff["wake_on_proactive_flip"], w0["wake_on_proactive_flip"])
        self.assertGreater(w_after_eff["skill_prefetch"], w0["skill_prefetch"])
        self.assertGreater(w_after_eff["inject_custom_mem"], w0["inject_custom_mem"])
        # Default seed observation injects must NOT be spammed with precursor weights.
        for default_inj in V2_DEFAULT_INJECT_NODE_NAMES:
            self.assertEqual(w_after_eff[default_inj], w0[default_inj])
        # Failing inject must NOT receive precursor weight.
        self.assertEqual(w_after_eff["inject_failing_obj"], w0["inject_failing_obj"])

        # Counterexample: Redundant wake (y=0) penalizes ONLY the wake leaf and must NOT
        # collateral-damage shared skill_prefetch or inject_custom_mem.
        rt.advance_clock(3600.0, raise_on_error=True)
        backend.set_handler(
            lambda ctx, c=None: ModelOutput(text="nothing_done", calls=(), usage={"calls": 1.0})
        )
        res_red = rt.tick_agent(
            trigger={"kind": "dynamics_flip", "source": "host_metric"},
            raise_on_error=True,
        )
        self.assertFalse(res_red["wake_effective"])
        w_after_red = {n: v["slow_weight"] for n, v in res_red["dynamics"]["nodes"].items()}
        self.assertLess(w_after_red["wake_on_proactive_flip"], w_after_eff["wake_on_proactive_flip"])
        self.assertGreaterEqual(w_after_red["skill_prefetch"], w_after_eff["skill_prefetch"] - 1e-6)
        self.assertGreaterEqual(w_after_red["inject_custom_mem"], w_after_eff["inject_custom_mem"] - 1e-6)

    # ------------------------------------------------------------------
    # D2-T6: Zero-change dynamics plugin swap (3-method plugin driving modulated competition)
    # ------------------------------------------------------------------

    def test_d2_t6_zero_change_dynamics_plugin_swap_drives_modulated_competition(self) -> None:
        contrast_dyn = _MinimalThreeMethodDynamicsPolicy(
            drives={"proactive_a": 0.85, "proactive_b": 1.45},
            base_interval=120.0,
        )
        self.assertFalse(hasattr(contrast_dyn, "record_wake_usage"))
        alt_strategy = AdaptationStrategy(
            name="d2_minimal_contrast",
            version="0.1",
            dynamics=contrast_dyn,
            retention=_TinyRetentionPolicy(),
        )
        validate_adaptation_strategy(alt_strategy)

        step_num = {"k": 0}

        def _multistep_handler(ctx, c=None):
            step_num["k"] += 1
            is_first = (step_num["k"] % 2) == 1
            return ModelOutput(
                text=f"swap_step_{step_num['k']}",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": f"swap_{step_num['k']}", "value": {"ok": True}},
                    ),
                ),
                usage={"calls": 1.0, "duration_seconds": 4.0},
                metadata={"continue": is_first},
            )

        rt = self._new_runtime(
            "d2_t6",
            model_backend=_RecordingOracleBackend(_multistep_handler),
            initial_time=80_000.0,
            adaptation_strategy=alt_strategy,
            max_oracle_steps=2,
        )

        # Disable default leaf and add proactive_a (order 10) & proactive_b (order 20) under proactive_dispatch.
        _, exc_dis = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="启停节点",
            args={"name": "wake_on_proactive_flip", "enabled": False},
        )
        self.assertIsNone(exc_dis)
        for pname, order in (("proactive_a", 10.0), ("proactive_b", 20.0)):
            _, exc_add = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="添加节点",
                args={
                    "name": pname,
                    "parent": "proactive_dispatch",
                    "order": order,
                    "tags": ["proactive"],
                    "when": {"fact": "trigger.kind", "is": "dynamics_flip"},
                    "do": {"wake": True},
                },
            )
            self.assertIsNone(exc_add)

        # Even with 2-step wake execution and NO record_wake_usage method, no TypeError occurs,
        # and proactive_b wins solely from the contrast plugin's blackboard gate_drive!
        res_b = rt.tick_agent(
            trigger={"kind": "dynamics_flip", "source": "host_metric"},
            raise_on_error=True,
        )
        self.assertEqual(res_b["trace"]["wake_node"], "proactive_b")
        self.assertEqual(res_b["invocations"][0]["steps_executed"], 2)

        # Flip the plugin's drives -> proactive_a wins with zero tree/world edits!
        contrast_dyn.drives["proactive_a"] = 1.60
        contrast_dyn.drives["proactive_b"] = 0.70
        res_a = rt.tick_agent(
            trigger={"kind": "dynamics_flip", "source": "host_metric"},
            raise_on_error=True,
        )
        self.assertEqual(res_a["trace"]["wake_node"], "proactive_a")

    # ------------------------------------------------------------------
    # D2-T7: Dual-Agent natural differentiation & 100% same-seed reproducibility
    # ------------------------------------------------------------------

    def test_d2_t7_dual_agent_differentiation_and_same_seed_reproducibility(self) -> None:
        def _run_agent(tag: str, *, seed: int, favor: str) -> dict[str, Any]:
            # Backend rewards wakes matching `favor` branch and returns empty (redundant) on the other.
            def _oracle(ctx, c=None):
                # Inspect blackboard dynamics snapshot to see which branch is currently leading,
                # or use the branch name injected via custom text.
                branch_tag = ""
                for ent in ctx.get("entries", ()):
                    content = ent.get("content")
                    if isinstance(content, Mapping) and content.get("text"):
                        branch_tag = str(content["text"])
                if branch_tag == favor:
                    return ModelOutput(
                        text=f"effective_{favor}",
                        calls=(
                            ModelCall(
                                path="/Agent/记忆",
                                program_name="写记录",
                                args={"key": f"done_{favor}", "value": {"branch": favor}},
                            ),
                        ),
                        usage={"calls": 1.0},
                    )
                return ModelOutput(text="redundant", calls=(), usage={"calls": 1.0})

            rt = self._new_runtime(
                tag,
                model_backend=_RecordingOracleBackend(_oracle),
                initial_time=90_000.0,
                adaptation_seed=seed,
            )
            _, exc_dis = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="启停节点",
                args={"name": "wake_on_proactive_flip", "enabled": False},
            )
            self.assertIsNone(exc_dis)

            # Two symmetric proactive sequence branches: [inject_tag, wake_branch].
            for bname, order in (("proactive_alpha", 10.0), ("proactive_beta", 20.0)):
                _, exc_s = _exec_as(
                    rt,
                    caller_path="/Agent",
                    target_path="/Agent/行为树",
                    program_name="添加节点",
                    args={
                        "name": f"seq_{bname}",
                        "parent": "proactive_dispatch",
                        "order": order,
                        "kind": "sequence",
                        "when": {"fact": "trigger.kind", "is": "dynamics_flip"},
                    },
                )
                self.assertIsNone(exc_s)
                _, exc_i = _exec_as(
                    rt,
                    caller_path="/Agent",
                    target_path="/Agent/行为树",
                    program_name="添加节点",
                    args={
                        "name": f"tag_{bname}",
                        "parent": f"seq_{bname}",
                        "order": 10.0,
                        "when": {"always": True},
                        "do": {"inject": {"key": "active_branch", "text": bname}},
                    },
                )
                self.assertIsNone(exc_i)
                _, exc_w = _exec_as(
                    rt,
                    caller_path="/Agent",
                    target_path="/Agent/行为树",
                    program_name="添加节点",
                    args={
                        "name": bname,
                        "parent": f"seq_{bname}",
                        "order": 20.0,
                        "tags": ["proactive"],
                        "when": {
                            "all": [
                                {"fact": "trigger.kind", "is": "dynamics_flip"},
                                {"fact": f"dynamics.nodes.{bname}.gate_open", "is": True},
                                {"fact": f"dynamics.nodes.{bname}.refractory_ok", "is": True},
                            ]
                        },
                        "do": {"wake": True},
                    },
                )
                self.assertIsNone(exc_w)

            # Apply distinct initial experience before letting modulated competition select autonomously.
            if favor == "proactive_alpha":
                rt.adaptation_strategy.dynamics.record_wake_outcome("proactive_alpha", now=rt.clock.now(), effective=True)
                rt.adaptation_strategy.dynamics.record_wake_outcome("proactive_beta", now=rt.clock.now(), effective=False)
            else:
                rt.adaptation_strategy.dynamics.record_wake_outcome("proactive_beta", now=rt.clock.now(), effective=True)
                rt.adaptation_strategy.dynamics.record_wake_outcome("proactive_alpha", now=rt.clock.now(), effective=False)

            # Sync flip timer to the updated branches, then run 3 autonomous zero-polling flips.
            rt.tick_agent(trigger={"kind": "noop"}, raise_on_error=True)
            winners: list[str] = []
            last_sub: Mapping[str, Any] | None = None
            for _ in range(3):
                disp = rt.advance_to_next_flip(raise_on_error=True)
                self.assertIsNotNone(disp)
                assert disp is not None
                for rec in disp.records:
                    for sub in (rec.result or {}).get("results", ()):
                        if isinstance(sub, Mapping) and isinstance(sub.get("trace"), Mapping):
                            last_sub = sub
                            winners.append(str(sub["trace"].get("wake_node")))

            assert last_sub is not None
            return {
                "winners": winners,
                "alpha_w": last_sub["dynamics"]["nodes"]["proactive_alpha"]["slow_weight"],
                "beta_w": last_sub["dynamics"]["nodes"]["proactive_beta"]["slow_weight"],
                "next_flip_at": last_sub["next_flip_at"],
            }

        run_a1 = _run_agent("d2_t7_a1", seed=111, favor="proactive_alpha")
        run_a2 = _run_agent("d2_t7_a2", seed=111, favor="proactive_alpha")
        run_b = _run_agent("d2_t7_b", seed=222, favor="proactive_beta")

        # 100% deterministic reproduction for identical seed + experience.
        self.assertEqual(run_a1, run_a2)
        # Distinct seeds & experiences naturally diverge in winning routes and learned slow weights.
        self.assertNotEqual(run_a1["winners"], run_b["winners"])
        self.assertEqual(run_a1["winners"][0], "proactive_alpha")
        self.assertEqual(run_b["winners"][0], "proactive_beta")
        self.assertGreater(
            run_a1["winners"].count("proactive_alpha"),
            run_a1["winners"].count("proactive_beta"),
        )
        self.assertGreater(
            run_b["winners"].count("proactive_beta"),
            run_b["winners"].count("proactive_alpha"),
        )
        self.assertGreater(run_a1["alpha_w"], run_a1["beta_w"])
        self.assertGreater(run_b["beta_w"], run_b["alpha_w"])


if __name__ == "__main__":
    unittest.main()

"""Layer 5 verification tests: pluggable generic transparent dynamics, flip-clock
proactivity, effective/redundant wake homeostasis, pure generic traces & model wrap,
zero-coupling strategy swap, and Group C end-to-end loop (clauses 9.1-9.5).
"""

from __future__ import annotations

import ast
import copy
import math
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
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.tree.dynamics import (
    DEFAULT_THRESHOLD_MAX,
    DEFAULT_THRESHOLD_MIN,
    SLOW_WEIGHT_MAX,
    SLOW_WEIGHT_MIN,
    CognitiveDynamics,
)
from harness_agent.world import (
    AdaptationStrategy,
    AgentWorldRuntime,
    BoundedWindowRetentionPolicy,
    CognitiveDynamicsPolicy,
    DynamicsSnapshot,
    ModelCall,
    ModelOutput,
    NodeDriveView,
    ProgramSpec,
    QuotaPolicy,
    default_adaptation_strategy,
)
from harness_agent.world.app_objects import _safe_child_name, build_app_handlers


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _RecordingOracleBackend:
    """Deterministic programmable ModelBackend for Layer 5 tests."""

    def __init__(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self.contexts: list[Any] = []

    @property
    def call_count(self) -> int:
        with self._lock:
            return len(self.contexts)

    def set_handler(self, handler: Callable[[Any, Any], ModelOutput] | None) -> None:
        with self._lock:
            self._handler = handler

    def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
        with self._lock:
            self.contexts.append(copy.deepcopy(context))
            fn = self._handler
        if fn is not None:
            return fn(context, cancellation)
        return ModelOutput(text="idle", usage={"calls": 1.0})


def _exec_as(
    rt: AgentWorldRuntime,
    *,
    caller_path: str,
    target_path: str,
    program_name: str,
    args: dict[str, Any] | None = None,
):
    caller_id = rt.world.resolve_path(caller_path)
    target_id = rt.world.resolve_path(target_path)
    assert caller_id is not None and target_id is not None
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="test_layer5",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


def _chat_append_with_mark_read_handler() -> dict[str, Any]:
    """Wrap standard conversation.append_message in tests so message objects carry a
    standard ``标已读`` program (zero modification to locked app_objects.py)."""
    base = build_app_handlers(lambda: None)["app.conversation.append_message"]

    def _wrapped(ctx, args):
        msg = args.get("message")
        if not isinstance(msg, Mapping):
            return base(ctx, args)
        msg_dict = copy.deepcopy(dict(msg))
        raw_id = msg_dict.get("id") or msg_dict.get("msg_id")
        count = int(ctx.read_data("message_count", 0))
        if not raw_id:
            raw_id = f"msg_{count + 1}"
            msg_dict["id"] = raw_id
        msg_name = _safe_child_name(raw_id, "msg")
        msg_path = f"{ctx.self_path}/{msg_name}"
        if args.get("thread_id") and not ctx.read_data("thread_id"):
            ctx.write_data("thread_id", str(args["thread_id"]))
        created = False
        try:
            exists = ctx.resolve_path(msg_path) is not None
        except Exception:
            exists = False
        if not exists:
            ctx.create_child(
                msg_name,
                data=msg_dict,
                programs={
                    "标已读": ProgramSpec(
                        name="标已读",
                        mode="script",
                        source="ctx.write_data('unread', False)\nresult = {'marked_read': True, 'id': ctx.read_data('id')}\n",
                    ),
                },
            )
            ctx.write_data("message_count", count + 1)
            created = True
        ctx.write_data("last_message_id", str(raw_id))
        return {"message_path": msg_path, "created": created, "message": msg_dict}

    return {"app.conversation.append_message": _wrapped}


# ---------------------------------------------------------------------------
# Minimal Contrast Dynamics & Retention Plugin for Clause 9.5 Swap Proof
# ---------------------------------------------------------------------------


class _MinimalLinearDynamicsPolicy:
    """Minimal bounded contrast DynamicsPolicy (zero dependency on tree/dynamics.py)."""

    def __init__(
        self,
        *,
        base_interval: float = 120.0,
        refractory_seconds: float = 30.0,
    ) -> None:
        self._base_interval = float(base_interval)
        self._refractory_seconds = float(refractory_seconds)
        self._weights: dict[str, float] = {}
        self._last_fire: dict[str, float] = {}
        self._redundant_streak: int = 0
        self._threshold: float = 0.50

    @property
    def name(self) -> str:
        return "minimal_linear_contrast"

    def _is_proactive_wake(self, node: Mapping[str, Any]) -> bool:
        if not bool(node.get("enabled", True)):
            return False
        do = node.get("do")
        if not isinstance(do, Mapping) or "wake" not in do:
            return False
        when_str = str(node.get("when") or "")
        return "dynamics_flip" in when_str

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
        del tensions
        t_now = float(now)
        entries = local_field.get("entries") if isinstance(local_field, Mapping) else {}
        peak = 0.0
        if isinstance(entries, Mapping):
            for item in entries.values():
                if isinstance(item, Mapping):
                    s = float(item.get("received_strength", 0.0))
                    if s > peak:
                        peak = s
        boost = 0.0 if peak <= 0.0 else min(0.4, 0.2 * peak)
        quota_ok = bool((quota_snapshot or {}).get("available", True))

        node_views: dict[str, NodeDriveView] = {}
        next_flip: float | None = None
        proactive_ready = False

        interval = min(3600.0, self._base_interval * (1.5 ** min(self._redundant_streak, 10)))

        for node in nodes:
            if not isinstance(node, Mapping) or not node.get("name"):
                continue
            n = str(node["name"])
            w = self._weights.setdefault(n, 1.0)
            last_t = self._last_fire.get(n)
            if last_t is None:
                fatigue = 0.0
                refractory_ok = True
            else:
                elapsed = max(0.0, t_now - last_t)
                refractory_ok = elapsed >= self._refractory_seconds - 1e-9
                fatigue = 0.0 if refractory_ok else max(0.0, min(1.0, 1.0 - elapsed / self._refractory_seconds))

            gate_drive = w - 0.5 * fatigue + boost
            recovery_drive = 1.0 - 0.5 * fatigue
            gate_open = refractory_ok and (gate_drive >= self._threshold - 1e-9)

            ready_at: float | None = None
            if oracle_configured and quota_ok and self._is_proactive_wake(node):
                if gate_open:
                    proactive_ready = True
                wait_dt = interval if last_t is None else max(interval, self._refractory_seconds - max(0.0, t_now - last_t))
                ready_at = t_now + max(1.0, wait_dt)
                if next_flip is None or ready_at < next_flip:
                    next_flip = ready_at

            node_views[n] = NodeDriveView(
                node_name=n,
                slow_weight=round(w, 6),
                fast_activation=0.0,
                fatigue=round(fatigue, 6),
                tension=0.0,
                field_drive=round(boost, 6),
                gate_drive=round(gate_drive, 6),
                recovery_drive=round(recovery_drive, 6),
                refractory_ok=refractory_ok,
                gate_open=gate_open,
                ready_at=ready_at,
            )

        return DynamicsSnapshot(
            now=t_now,
            global_threshold=round(self._threshold, 6),
            wake_rate=0.0,
            shadow_price=round(max(0.0, self._threshold - 0.50), 6),
            capacity_rate=0.01,
            marginal_cost=0.2,
            regime="resource_bound" if self._threshold > 0.50 else "opportunity_bound",
            local_field_boost=round(boost, 6),
            proactive_ready=proactive_ready,
            next_flip_at=next_flip,
            nodes=node_views,
        )

    def record_fire(
        self,
        node_name: str,
        *,
        now: float,
        refractory_seconds: float | None = None,
    ) -> None:
        del refractory_seconds
        self._weights.setdefault(node_name, 1.0)
        self._last_fire[node_name] = float(now)

    def record_wake_outcome(
        self,
        node_name: str,
        *,
        now: float,
        effective: bool,
        precursors: Sequence[str] = (),
    ) -> dict[str, Any]:
        del now, precursors
        w = self._weights.setdefault(node_name, 1.0)
        if effective:
            self._redundant_streak = 0
            self._threshold = max(0.50, self._threshold - 0.05)
            w = min(2.0, w + 0.08)
        else:
            self._redundant_streak += 1
            self._threshold = min(0.95, self._threshold + 0.08)
            w = max(0.2, w - 0.06)
        self._weights[node_name] = w
        return {"effective": bool(effective), "slow_weight": w, "threshold": self._threshold}


class _TinyRetentionPolicy:
    """Minimal contrast RecordRetentionPolicy keeping only the last 5 trace records."""

    @property
    def name(self) -> str:
        return "tiny_window_5"

    def prune(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [copy.deepcopy(dict(r)) for r in records[-5:]]


# ---------------------------------------------------------------------------
# Layer 5 Test Suite (Clauses 9.1 - 9.5 + Group C)
# ---------------------------------------------------------------------------


class WorldLayer5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="harness_world_l5_")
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
        model_backend=None,
        quota_policy: QuotaPolicy | None = None,
        initial_time: float = 10_000.0,
        initial_tree_nodes=None,
        adaptation_strategy: AdaptationStrategy | None = None,
        adaptation_seed: int | None = None,
        extra_handlers=None,
    ) -> AgentWorldRuntime:
        rt = AgentWorldRuntime(
            world_id=f"w_{name}",
            root_dir=self.tmp_root / name,
            participant_id=f"agent_{name}",
            model_backend=model_backend,
            quota_policy=quota_policy or QuotaPolicy(unit="calls", limit=100.0),
            initial_time=initial_time,
            initial_tree_nodes=initial_tree_nodes,
            adaptation_strategy=adaptation_strategy,
            adaptation_seed=adaptation_seed,
            extra_handlers=extra_handlers,
        )
        rt.start(connect_app=False)
        self._runtimes.append(rt)
        return rt

    # ------------------------------------------------------------------
    # 9.1 Pluggable generic dynamics module reusing tree/dynamics.py
    # ------------------------------------------------------------------

    def test_9_1_reused_dynamics_pluggable_module_wiring(self) -> None:
        # 1. Default CognitiveDynamicsPolicy reuses CognitiveDynamics with zero legacy Life/App imports.
        policy = CognitiveDynamicsPolicy(path=self.tmp_root / "dyn_9_1.json")
        self.assertIsInstance(policy.dynamics, CognitiveDynamics)

        world_dir = _ROOT / "packages" / "agent" / "harness_agent" / "world"
        for fname in ("adaptation_types.py", "adaptation_policy.py"):
            src = (world_dir / fname).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("harness_app"), f"Forbidden import {alias.name} in {fname}")
                        self.assertFalse(alias.name.startswith("harness_agent.runtime"), f"Forbidden import {alias.name} in {fname}")
                        self.assertFalse(alias.name.startswith("harness_agent.memory"), f"Forbidden import {alias.name} in {fname}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith("harness_app"), f"Forbidden import {node.module} in {fname}")
                    self.assertFalse(node.module.startswith("harness_agent.runtime"), f"Forbidden import {node.module} in {fname}")
                    self.assertFalse(node.module.startswith("harness_agent.memory"), f"Forbidden import {node.module} in {fname}")

        # 2. B2 unified quota changes live-update capacity_rate (zero special reserve).
        nodes = [
            {"name": "alpha_branch", "kind": "leaf", "enabled": True, "tags": ["explore"], "when": {"always": True}, "do": {"nothing": True}},
            {"name": "beta_wake", "kind": "leaf", "enabled": True, "tags": ["explore"], "when": {"fact": "trigger.kind", "is": "dynamics_flip"}, "do": {"wake": True}},
        ]
        snap_wide = policy.evaluate(
            now=1000.0,
            nodes=nodes,
            local_field={"location": None, "entries": {}},
            quota_snapshot={"unit": "calls", "limit": 60.0, "used": 0.0, "remaining": 60.0, "window_seconds": 3600.0, "available": True},
            oracle_configured=True,
        )
        snap_tight = policy.evaluate(
            now=1001.0,
            nodes=nodes,
            local_field={"location": None, "entries": {}},
            quota_snapshot={"unit": "calls", "limit": 60.0, "used": 54.0, "remaining": 6.0, "window_seconds": 3600.0, "available": True},
            oracle_configured=True,
        )
        snap_empty = policy.evaluate(
            now=1002.0,
            nodes=nodes,
            local_field={"location": None, "entries": {}},
            quota_snapshot={"unit": "calls", "limit": 60.0, "used": 60.0, "remaining": 0.0, "window_seconds": 3600.0, "available": False},
            oracle_configured=True,
        )
        self.assertGreater(snap_wide.capacity_rate, snap_tight.capacity_rate)
        self.assertGreater(snap_tight.capacity_rate, snap_empty.capacity_rate)
        self.assertIsNone(snap_empty.next_flip_at)

        # 3. B3 local spatial-field intensity: zero signal -> strictly 0.0; active signal -> > 0.0.
        snap_zero_empty = policy.evaluate(
            now=1010.0,
            nodes=nodes,
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 100.0, "window_seconds": None},
            oracle_configured=True,
        )
        snap_zero_val = policy.evaluate(
            now=1010.0,
            nodes=nodes,
            local_field={"location": None, "entries": {"obj_1": {"received_strength": 0.0}}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 100.0, "window_seconds": None},
            oracle_configured=True,
        )
        snap_signal = policy.evaluate(
            now=1010.0,
            nodes=nodes,
            local_field={"location": None, "entries": {"obj_1": {"received_strength": 0.8}}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 100.0, "window_seconds": None},
            oracle_configured=True,
        )
        self.assertEqual(snap_zero_empty.local_field_boost, 0.0)
        self.assertEqual(snap_zero_val.local_field_boost, 0.0)
        for view in snap_zero_empty.nodes.values():
            self.assertEqual(view.field_drive, 0.0)
        self.assertGreater(snap_signal.local_field_boost, 0.0)
        for n in ("alpha_branch", "beta_wake"):
            self.assertIn(n, snap_signal.nodes)
            self.assertAlmostEqual(snap_signal.nodes[n].field_drive, snap_signal.local_field_boost, places=6)
            self.assertGreater(snap_signal.nodes[n].gate_drive, snap_zero_empty.nodes[n].gate_drive)

        # 4. Optional generic tensions smoothly lift gate_drive; /Agent/记忆 has zero forced table schema.
        tensions = [
            {"status": "active", "created_at": 0.0, "salience": 0.6, "tau_seconds": 600.0, "tags": ["explore"]},
        ]
        snap_with_tension = policy.evaluate(
            now=1010.0,
            nodes=nodes,
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 100.0, "window_seconds": None},
            oracle_configured=True,
            tensions=tensions,
        )
        self.assertGreater(snap_with_tension.nodes["alpha_branch"].tension, 0.0)
        self.assertGreater(
            snap_with_tension.nodes["alpha_branch"].gate_drive,
            snap_zero_empty.nodes["alpha_branch"].gate_drive,
        )

        # Confirm /Agent/记忆 imposes no forced schema at boot.
        rt = self._new_runtime("t91_mem")
        mem_obj = rt.world.get_object_by_path("/Agent/记忆")
        self.assertEqual(mem_obj.data.get("records"), {})
        self.assertNotIn("open_items", mem_obj.data)

    # ------------------------------------------------------------------
    # 9.2 Blackboard exposure, exact flip clock proactivity & anti-livelock
    # ------------------------------------------------------------------

    def test_9_2_blackboard_exposure_exact_flip_clock_and_anti_livelock(self) -> None:
        backend = _RecordingOracleBackend(lambda ctx, c=None: ModelOutput(text="proactive_ok", usage={"calls": 1.0}))
        rt = self._new_runtime("t92_proactive", model_backend=backend, initial_time=20_000.0)

        # Standard ordered BT never enables hidden modulated reordering.
        self.assertFalse(rt.behavior_tree.use_dynamics)
        self.assertIsNone(rt.behavior_tree.dynamics)

        # 1. Positive (quiet-world exact flip proactivity, zero polling, byte-identical before flip).
        first_flip = rt.clock.next_timer_at()
        self.assertIsNotNone(first_flip)
        assert first_flip is not None
        self.assertGreater(first_flip, rt.clock.now())

        quiet_bytes = rt.world.state_bytes()
        # A max_advance cap shorter than the flip distance does NOT poll or mutate world bytes.
        skipped = rt.advance_to_next_flip(max_advance=1.0, raise_on_error=True)
        self.assertIsNone(skipped)
        self.assertEqual(rt.world.state_bytes(), quiet_bytes)
        self.assertEqual(backend.call_count, 0)

        # Single exact jump to next_flip_at autonomously wakes Oracle.
        disp = rt.advance_to_next_flip(raise_on_error=True)
        self.assertIsNotNone(disp)
        self.assertAlmostEqual(rt.clock.now(), first_flip, places=6)
        self.assertEqual(backend.call_count, 1)

        # Dynamics measurements are transparently stored on /Agent/黑板 with valid provenance.
        bb_audit, exc_a = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="审计",
            args={},
        )
        self.assertIsNone(exc_a)
        self.assertTrue(bb_audit.result["all_valid"])
        bb_read, exc_r = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="读",
            args={"key": "dynamics"},
        )
        self.assertIsNone(exc_r)
        self.assertTrue(bb_read.result["found"])
        self.assertEqual(bb_read.result["entry"]["source"], "agent_state")
        self.assertIn("global_threshold", bb_read.result["entry"]["value"])
        self.assertIn("wake_on_local_field", bb_read.result["entry"]["value"]["nodes"])

        # 2. Counterexample (anti-livelock): 1,000 rapid high-frequency fires stay strictly bounded
        #    and zero signal never misfires a suppressed/refractory branch.
        stress_policy = CognitiveDynamicsPolicy(path=self.tmp_root / "dyn_stress.json")
        stress_nodes = [
            {"name": "hot_branch", "kind": "leaf", "enabled": True, "when": {"fact": "trigger.kind", "is": "dynamics_flip"}, "do": {"wake": True}},
        ]
        t_cur = 50_000.0
        for i in range(1000):
            t_cur += 0.5
            stress_policy.record_fire("hot_branch", now=t_cur)
            stress_policy.record_wake_outcome("hot_branch", now=t_cur, effective=(i % 2 == 0))

        snap_after_1000 = stress_policy.evaluate(
            now=t_cur,
            nodes=stress_nodes,
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 1000.0, "remaining": 500.0, "window_seconds": 3600.0},
            oracle_configured=True,
        )
        hot = snap_after_1000.nodes["hot_branch"]
        self.assertTrue(math.isfinite(hot.slow_weight))
        self.assertGreaterEqual(hot.slow_weight, SLOW_WEIGHT_MIN)
        self.assertLessEqual(hot.slow_weight, SLOW_WEIGHT_MAX)
        self.assertGreaterEqual(hot.fatigue, 0.0)
        self.assertLessEqual(hot.fatigue, 1.5)
        self.assertGreaterEqual(hot.fast_activation, -1.0)
        self.assertLessEqual(hot.fast_activation, 1.0)
        self.assertGreaterEqual(snap_after_1000.global_threshold, DEFAULT_THRESHOLD_MIN)
        self.assertLessEqual(snap_after_1000.global_threshold, DEFAULT_THRESHOLD_MAX)
        # Zero signal: boost == 0.0 and fatigued branch does NOT misfire.
        self.assertEqual(snap_after_1000.local_field_boost, 0.0)
        self.assertEqual(hot.field_drive, 0.0)
        self.assertFalse(hot.refractory_ok)
        self.assertFalse(hot.gate_open)

        # 3. Soft refractory yields naturally to sibling branch under standard ordered Selector.
        sibling_seed = [
            {"name": "root", "parent": None, "order": 0.0, "kind": "parallel", "policy": "collect", "invariant": "hard", "about": "root", "when": {"always": True}, "do": None},
            {"name": "dispatch", "parent": "root", "order": 10.0, "kind": "selector", "selection": "ordered", "invariant": "soft", "about": "ordered selector", "when": {"always": True}, "do": None},
            {
                "name": "branch_a",
                "parent": "dispatch",
                "order": 10.0,
                "kind": "leaf",
                "invariant": "soft",
                "about": "sibling A",
                "when": {
                    "all": [
                        {"fact": "trigger.kind", "is": "pulse"},
                        {"fact": "dynamics.nodes.branch_a.refractory_ok", "is": True},
                    ]
                },
                "do": {"skill": {"path": "/Counter", "program": "bump", "args": {"who": "a"}}},
            },
            {
                "name": "branch_b",
                "parent": "dispatch",
                "order": 20.0,
                "kind": "leaf",
                "invariant": "soft",
                "about": "sibling B",
                "when": {
                    "all": [
                        {"fact": "trigger.kind", "is": "pulse"},
                        {"fact": "dynamics.nodes.branch_b.refractory_ok", "is": True},
                    ]
                },
                "do": {"skill": {"path": "/Counter", "program": "bump", "args": {"who": "b"}}},
            },
            {"name": "idle_noop", "parent": "dispatch", "order": 90.0, "kind": "leaf", "invariant": "soft", "about": "noop", "when": {"always": True}, "do": {"nothing": True}},
        ]
        rt_sib = self._new_runtime("t92_siblings", initial_tree_nodes=sibling_seed, initial_time=60_000.0)
        _, exc_c = _exec_as(
            rt_sib,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建顶层对象",
            args={
                "name": "Counter",
                "data": {"hits": []},
                "programs": {
                    "bump": ProgramSpec(
                        name="bump",
                        mode="script",
                        source="h = list(ctx.read_data('hits', []))\nh.append(args.get('who'))\nctx.write_data('hits', h)\nresult = {'hits': h}\n",
                    ).to_dict(),
                },
            },
        )
        self.assertIsNone(exc_c)

        r1 = rt_sib.tick_agent(trigger={"kind": "pulse"}, raise_on_error=True)
        r2 = rt_sib.tick_agent(trigger={"kind": "pulse"}, raise_on_error=True)
        taken_r1 = [t["node"] for t in r1["taken"]]
        taken_r2 = [t["node"] for t in r2["taken"]]
        self.assertIn("branch_a", taken_r1)
        self.assertNotIn("branch_a", taken_r2)
        self.assertIn("branch_b", taken_r2)
        self.assertEqual(rt_sib.world.get_object_by_path("/Counter").data["hits"], ["a", "b"])

    # ------------------------------------------------------------------
    # 9.3 Effective vs redundant wake judgment (excludes auto-log) & homeostasis
    # ------------------------------------------------------------------

    def test_9_3_effective_vs_redundant_wake_excludes_auto_log_and_homeostasis(self) -> None:
        backend = _RecordingOracleBackend(lambda ctx, c=None: ModelOutput(text="nothing_done", calls=(), usage={"calls": 1.0}))
        rt = self._new_runtime("t93_homeo", model_backend=backend, initial_time=30_000.0)

        # Counterexample 1a: Empty calls=() MUST be judged redundant even though auto-trace writes /Agent/记忆.
        res_empty = rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        self.assertFalse(res_empty["substantive_world_change"])
        self.assertFalse(res_empty["tree_evolved_by_oracle"])
        self.assertFalse(res_empty["wake_effective"])
        mem_traces, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "execution_traces"},
        )
        self.assertTrue(mem_traces.result["found"])
        self.assertGreaterEqual(len(mem_traces.result["value"]), 1)
        self.assertFalse(mem_traces.result["value"][-1]["wake_effective"])

        # Counterexample 1b: Read-only ModelCalls MUST also be judged redundant.
        backend.set_handler(
            lambda ctx, c=None: ModelOutput(
                text="just_reading",
                calls=(
                    ModelCall(path="/Agent/记忆", program_name="读记录", args={"key": "execution_traces"}),
                    ModelCall(path="/Agent/黑板", program_name="读", args={}),
                ),
                usage={"calls": 1.0},
            )
        )
        res_readonly = rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        self.assertFalse(res_readonly["substantive_world_change"])
        self.assertFalse(res_readonly["tree_evolved_by_oracle"])
        self.assertFalse(res_readonly["wake_effective"])

        # Counterexample 2: Quiet world with 3 consecutive redundant flips -> proactive slow_weight drops,
        # global_threshold rises, and next flip interval strictly increases (dt_1 < dt_2 < dt_3),
        # while passive wake_on_local_field stays isolated from proactive quiet backoff.
        backend_quiet = _RecordingOracleBackend(lambda ctx, c=None: ModelOutput(text="quiet", calls=(), usage={"calls": 1.0}))
        rt_q = self._new_runtime("t93_quiet_backoff", model_backend=backend_quiet, initial_time=40_000.0)
        passive_init_w = rt_q.adaptation_strategy.dynamics.evaluate(
            now=40_000.0,
            nodes=list(rt_q.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 90.0, "window_seconds": None},
            oracle_configured=True,
        ).nodes["wake_on_local_field"].slow_weight
        weights: list[float] = []
        thresholds: list[float] = []
        intervals: list[float] = []

        for _ in range(3):
            disp = rt_q.advance_to_next_flip(raise_on_error=True)
            self.assertIsNotNone(disp)
            now_t = rt_q.clock.now()
            next_t = rt_q.clock.next_timer_at()
            self.assertIsNotNone(next_t)
            assert next_t is not None
            intervals.append(next_t - now_t)
            snap = rt_q.adaptation_strategy.dynamics.evaluate(
                now=now_t,
                nodes=list(rt_q.behavior_tree.data["nodes"]),
                local_field={"location": None, "entries": {}},
                quota_snapshot={"available": True, "limit": 100.0, "remaining": 90.0, "window_seconds": None},
                oracle_configured=True,
            )
            weights.append(snap.nodes["wake_on_proactive_flip"].slow_weight)
            thresholds.append(snap.global_threshold)
            self.assertEqual(snap.nodes["wake_on_local_field"].slow_weight, passive_init_w)

        self.assertEqual(backend_quiet.call_count, 3)
        self.assertGreater(weights[0], weights[1])
        self.assertGreater(weights[1], weights[2])
        self.assertLess(thresholds[0], thresholds[1])
        self.assertLess(thresholds[1], thresholds[2])
        self.assertLess(intervals[0], intervals[1])
        self.assertLess(intervals[1], intervals[2])

        # Positive: Substantive world mutation -> effective == True & wake_on_local_field slow_weight rises.
        w_before = passive_init_w
        backend_quiet.set_handler(
            lambda ctx, c=None: ModelOutput(
                text="writing_note",
                calls=(
                    ModelCall(
                        path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": "insight", "value": {"summary": "substantive"}},
                    ),
                ),
                usage={"calls": 1.0},
            )
        )
        res_eff_obj = rt_q.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        self.assertTrue(res_eff_obj["substantive_world_change"])
        self.assertTrue(res_eff_obj["wake_effective"])
        w_after_obj = res_eff_obj["dynamics"]["nodes"]["wake_on_local_field"]["slow_weight"]
        self.assertGreater(w_after_obj, w_before)

        # Positive: Behavior Tree evolution by Oracle -> tree_evolved_by_oracle == True & wake_effective == True.
        backend_quiet.set_handler(
            lambda ctx, c=None: ModelOutput(
                text="add_helper_leaf",
                calls=(
                    ModelCall(
                        path="/Agent/行为树",
                        program_name="添加节点",
                        args={
                            "name": "noted_ping",
                            "parent": "dispatch",
                            "order": 50.0,
                            "when": {"fact": "trigger.kind", "is": "noop_ping"},
                            "do": {"nothing": True},
                            "about": "test evolved leaf",
                        },
                    ),
                ),
                usage={"calls": 1.0},
            )
        )
        res_eff_tree = rt_q.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        self.assertTrue(res_eff_tree["tree_evolved_by_oracle"])
        self.assertTrue(res_eff_tree["wake_effective"])
        self.assertGreater(
            res_eff_tree["dynamics"]["nodes"]["wake_on_local_field"]["slow_weight"],
            w_after_obj,
        )

    # ------------------------------------------------------------------
    # 9.4 Pure generic traces, natural Alice emergence & model wrap + Git rollback
    # ------------------------------------------------------------------

    def test_9_4_generic_traces_natural_alice_flow_and_model_wrap_rollback(self) -> None:
        # 1. Static zero-special-case gate across Layer 5 / Agent / Blackboard source files.
        world_dir = _ROOT / "packages" / "agent" / "harness_agent" / "world"
        forbidden_patches = (
            "seen_revisions",
            "unseen_payload",
            "propose_silence_wrap",
            "open_items",
            "GrowthPolicy",
            "SituationSnapshot",
        )
        for fname in ("adaptation_types.py", "adaptation_policy.py", "agent_objects.py", "blackboard.py"):
            src = (world_dir / fname).read_text(encoding="utf-8")
            for bad in forbidden_patches:
                self.assertNotIn(bad, src, f"Forbidden business special-case {bad!r} found in {fname}")

        # 2. Natural emergence Alice scenario (zero engine special-case code).
        phase = {"step": 1}

        def _alice_model(ctx, cancellation=None):
            if phase["step"] == 1:
                # Model reads m_1 ("哈哈") and marks it read (unread=False).
                return ModelOutput(
                    text="read_and_mark_m1",
                    calls=(
                        ModelCall(path="/App/聊天/alice/m_1", program_name="标已读", args={}),
                    ),
                    usage={"calls": 1.0},
                )
            if phase["step"] == 2:
                # Model sees m_2, marks it read, and evolves tree in-place via wrap + add!
                return ModelOutput(
                    text="handle_m2_and_wrap",
                    calls=(
                        ModelCall(path="/App/聊天/alice/m_2", program_name="标已读", args={}),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="包裹节点",
                            args={
                                "target": "wake_on_local_field",
                                "wrapper_name": "local_router",
                                "kind": "selector",
                                "about": "model-grown local router",
                            },
                        ),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="添加节点",
                            args={
                                "name": "mute_noise_tag",
                                "parent": "local_router",
                                "before": "wake_on_local_field",
                                "when": {"fact": "trigger.tag", "is": "noise"},
                                "do": {"nothing": True},
                                "about": "absorb noise tag locally",
                            },
                        ),
                    ),
                    usage={"calls": 1.0},
                )
            return ModelOutput(text="followup", calls=(), usage={"calls": 1.0})

        backend = _RecordingOracleBackend(_alice_model)
        rt = self._new_runtime(
            "t94_alice",
            model_backend=backend,
            initial_time=50_000.0,
            extra_handlers=_chat_append_with_mark_read_handler(),
        )
        initial_head = rt.behavior_tree.git_status()["head"]

        # Alice sends "哈哈" (unread=True) -> B3 edge wakes Oracle (call_count == 1).
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_1", "text": "哈哈", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 1)
        self.assertFalse(rt.world.get_object_by_path("/App/聊天/alice/m_1").data["unread"])

        # Static/read m_1 produces zero repeated wakes while world stays quiet.
        settled_bytes = rt.world.state_bytes()
        self.assertEqual(backend.call_count, 1)
        self.assertEqual(rt.world.state_bytes(), settled_bytes)

        # Alice sends a brand new message m_2 (unread=True) -> B3 new edge wakes Oracle (call_count == 2).
        phase["step"] = 2
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_2", "text": "帮我看下日程", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 2)
        self.assertFalse(rt.world.get_object_by_path("/App/聊天/alice/m_2").data["unread"])

        # Verify model's wrap + add took immediate effect in standard ordered BT without harming unrelated branches.
        phase["step"] = 3
        self.assertEqual(rt.behavior_tree.node("wake_on_local_field")["parent"], "local_router")
        r_noise = rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field", "tag": "noise"},
            raise_on_error=True,
        )
        self.assertIn("mute_noise_tag", [t["node"] for t in r_noise["taken"]])
        self.assertEqual(backend.call_count, 2)  # noise absorbed at zero model cost!

        r_real = rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field", "tag": "urgent"},
            raise_on_error=True,
        )
        self.assertIn("wake_on_local_field", [t["node"] for t in r_real["taken"]])
        self.assertEqual(backend.call_count, 3)

        # Verify objective execution traces stored in /Agent/记忆 and Git worktree stays 100% clean.
        mem_traces, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "execution_traces"},
        )
        self.assertTrue(mem_traces.result["found"])
        self.assertGreaterEqual(len(mem_traces.result["value"]), 4)

        git_st = rt.behavior_tree.git_status()
        self.assertTrue(git_st["clean"])
        self.assertNotEqual(git_st["head"], initial_head)
        tree_base = rt.root_dir / ".world" / "agent_tree"
        self.assertTrue((tree_base / "tree-dynamics.json").is_file())
        self.assertFalse((rt.behavior_tree.repo_dir / "tree-dynamics.json").exists())
        self.assertFalse((rt.behavior_tree.repo_dir / "tree-stats.json").exists())

        # Roll back model's grown branch via native Git `回滚提交` (git revert) -> `noise` wakes Oracle again!
        head_add = git_st["head"]
        _, exc_rev = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": head_add},
        )
        self.assertIsNone(exc_rev)
        self.assertIsNone(rt.behavior_tree.node("mute_noise_tag"))
        self.assertTrue(rt.behavior_tree.git_status()["clean"])
        rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field", "tag": "noise"},
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 4)

    # ------------------------------------------------------------------
    # 9.5 Zero-coupling strategy swap & individual differentiation / reproducibility
    # ------------------------------------------------------------------

    def test_9_5_zero_coupling_strategy_swap_and_agent_differentiation(self) -> None:
        # 1. Swap entire AdaptationStrategy to minimal linear contrast plugin (zero kernel/field/BT changes).
        alt_strategy = AdaptationStrategy(
            name="minimal_contrast_bundle",
            version="0.1",
            dynamics=_MinimalLinearDynamicsPolicy(base_interval=120.0, refractory_seconds=30.0),
            retention=_TinyRetentionPolicy(),
        )
        alt_backend = _RecordingOracleBackend(lambda ctx, c=None: ModelOutput(text="alt_empty", calls=(), usage={"calls": 1.0}))
        rt_alt = self._new_runtime(
            "t95_swap",
            model_backend=alt_backend,
            initial_time=70_000.0,
            adaptation_strategy=alt_strategy,
        )

        # Quiet flip proactivity & redundant interval backoff work identically under swapped plugin.
        dts: list[float] = []
        for _ in range(3):
            disp = rt_alt.advance_to_next_flip(raise_on_error=True)
            self.assertIsNotNone(disp)
            nxt = rt_alt.clock.next_timer_at()
            self.assertIsNotNone(nxt)
            assert nxt is not None
            dts.append(nxt - rt_alt.clock.now())
        self.assertEqual(alt_backend.call_count, 3)
        self.assertLess(dts[0], dts[1])
        self.assertLess(dts[1], dts[2])

        # Retention plugin pruning applies (capped at 5 records even after 8 ticks).
        for _ in range(5):
            rt_alt.tick_agent(trigger={"kind": "noop"}, raise_on_error=True)
        traces_res, _ = _exec_as(
            rt_alt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "execution_traces"},
        )
        self.assertEqual(len(traces_res.result["value"]), 5)

        # Model wrap & Git rollback work seamlessly under swapped plugin.
        head_before = rt_alt.behavior_tree.git_status()["head"]
        alt_backend.set_handler(
            lambda ctx, c=None: ModelOutput(
                text="alt_wrap",
                calls=(
                    ModelCall(
                        path="/Agent/行为树",
                        program_name="包裹节点",
                        args={"target": "wake_on_local_field", "wrapper_name": "alt_router", "kind": "selector"},
                    ),
                ),
                usage={"calls": 1.0},
            )
        )
        res_alt_wrap = rt_alt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        self.assertTrue(res_alt_wrap["tree_evolved_by_oracle"])
        self.assertTrue(res_alt_wrap["wake_effective"])
        self.assertEqual(rt_alt.behavior_tree.node("wake_on_local_field")["parent"], "alt_router")
        _, exc_rev = _exec_as(
            rt_alt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="重置版本",
            args={"ref": head_before},
        )
        self.assertIsNone(exc_rev)
        self.assertEqual(rt_alt.behavior_tree.node("wake_on_local_field")["parent"], "dispatch")

        # 2. Individual differentiation (seed 101 vs seed 202) and 100% same-seed reproducibility.
        def _run_trajectory(tag: str, seed: int, *, active_experience: bool) -> dict[str, Any]:
            if active_experience:
                def _fn(ctx, c=None):
                    return ModelOutput(
                        text="evolve",
                        calls=(
                            ModelCall(
                                path="/Agent/行为树",
                                program_name="添加节点",
                                args={
                                    "name": "habit_shortcut",
                                    "parent": "dispatch",
                                    "order": 40.0,
                                    "when": {"fact": "trigger.kind", "is": "custom_shortcut"},
                                    "do": {"nothing": True},
                                },
                            ),
                        ),
                        usage={"calls": 1.0},
                    )
                bk = _RecordingOracleBackend(_fn)
            else:
                bk = _RecordingOracleBackend(lambda ctx, c=None: ModelOutput(text="idle", calls=(), usage={"calls": 1.0}))

            rt_i = self._new_runtime(tag, model_backend=bk, initial_time=80_000.0, adaptation_seed=seed)
            init_snap = rt_i.adaptation_strategy.dynamics.evaluate(
                now=80_000.0,
                nodes=list(rt_i.behavior_tree.data["nodes"]),
                local_field={"location": None, "entries": {}},
                quota_snapshot={"available": True, "limit": 100.0, "remaining": 100.0, "window_seconds": None},
                oracle_configured=True,
            )
            r_tick = rt_i.tick_agent(
                trigger={"kind": "local_field_changed", "source": "local_field"},
                raise_on_error=True,
            )
            return {
                "init_weight": init_snap.nodes["wake_on_local_field"].slow_weight,
                "post_weight": r_tick["dynamics"]["nodes"]["wake_on_local_field"]["slow_weight"],
                "post_threshold": r_tick["dynamics"]["global_threshold"],
                "next_flip_at": r_tick["next_flip_at"],
                "node_names": sorted(n["name"] for n in rt_i.behavior_tree.data["nodes"]),
            }

        run_a1 = _run_trajectory("t95_diff_a1", seed=101, active_experience=True)
        run_a2 = _run_trajectory("t95_diff_a2", seed=101, active_experience=True)
        run_b = _run_trajectory("t95_diff_b", seed=202, active_experience=False)

        # Same seed + same input sequence -> 100% exact reproduction.
        self.assertEqual(run_a1, run_a2)
        # Different seeds & experiences -> distinct initial micro-perturbation, final slow weights, and tree structure.
        self.assertNotEqual(run_a1["init_weight"], run_b["init_weight"])
        self.assertNotEqual(run_a1["post_weight"], run_b["post_weight"])
        self.assertNotEqual(run_a1["node_names"], run_b["node_names"])
        self.assertIn("habit_shortcut", run_a1["node_names"])
        self.assertNotIn("habit_shortcut", run_b["node_names"])

    # ------------------------------------------------------------------
    # Group C: End-to-End Proactivity, Homeostasis, Zero-Special-Case & Swap Loop
    # ------------------------------------------------------------------

    def test_group_c_proactivity_generic_adaptation_and_zero_special_case_loop(self) -> None:
        mode = {"phase": "quiet_redundant"}

        def _oracle(ctx, cancellation=None):
            p = mode["phase"]
            if p == "quiet_redundant":
                return ModelOutput(text="nothing_to_do", calls=(), usage={"calls": 1.0})
            if p == "alice_m1":
                return ModelOutput(
                    text="mark_m1_read",
                    calls=(ModelCall(path="/App/聊天/alice/m_1", program_name="标已读", args={}),),
                    usage={"calls": 1.0},
                )
            if p == "alice_m2_wrap":
                return ModelOutput(
                    text="mark_m2_and_wrap",
                    calls=(
                        ModelCall(path="/App/聊天/alice/m_2", program_name="标已读", args={}),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="包裹节点",
                            args={"target": "wake_on_local_field", "wrapper_name": "gc_router", "kind": "selector"},
                        ),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="添加节点",
                            args={
                                "name": "gc_ignore_ping",
                                "parent": "gc_router",
                                "before": "wake_on_local_field",
                                "when": {"fact": "trigger.tag", "is": "ignore_me"},
                                "do": {"nothing": True},
                            },
                        ),
                    ),
                    usage={"calls": 1.0},
                )
            return ModelOutput(text="done", calls=(), usage={"calls": 1.0})

        backend = _RecordingOracleBackend(_oracle)
        rt = self._new_runtime(
            "tgc_default",
            model_backend=backend,
            initial_time=100_000.0,
            adaptation_seed=42,
            extra_handlers=_chat_append_with_mark_read_handler(),
        )
        base_head = rt.behavior_tree.git_status()["head"]

        # Step 1: Quiet world exact flip proactivity (0 polls & byte-identical before flip).
        bytes_before_flip = rt.world.state_bytes()
        self.assertIsNone(rt.advance_to_next_flip(max_advance=5.0, raise_on_error=True))
        self.assertEqual(rt.world.state_bytes(), bytes_before_flip)
        self.assertEqual(backend.call_count, 0)

        # Step 2: 3 consecutive quiet redundant wakes strictly lengthen flip intervals & exclude auto-log.
        dts: list[float] = []
        for _ in range(3):
            self.assertIsNotNone(rt.advance_to_next_flip(raise_on_error=True))
            nxt = rt.clock.next_timer_at()
            self.assertIsNotNone(nxt)
            assert nxt is not None
            dts.append(nxt - rt.clock.now())
        self.assertEqual(backend.call_count, 3)
        self.assertLess(dts[0], dts[1])
        self.assertLess(dts[1], dts[2])

        traces, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "execution_traces"},
        )
        self.assertTrue(all(t["wake_effective"] is False for t in traces.result["value"][-3:]))

        # Step 2b: High-frequency 1,000 triggers stay bounded & soft refractory yields to sibling branch.
        pol_gc = CognitiveDynamicsPolicy(path=self.tmp_root / "gc_stress.json")
        t_s = 10_000.0
        for idx in range(1000):
            t_s += 0.25
            pol_gc.record_fire("fast_a", now=t_s)
            pol_gc.record_wake_outcome("fast_a", now=t_s, effective=(idx % 3 == 0))
        snap_gc = pol_gc.evaluate(
            now=t_s,
            nodes=[
                {"name": "fast_a", "kind": "leaf", "enabled": True, "when": {"always": True}, "do": {"nothing": True}},
                {"name": "sib_b", "kind": "leaf", "enabled": True, "when": {"always": True}, "do": {"nothing": True}},
            ],
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 50.0, "window_seconds": 3600.0},
            oracle_configured=True,
        )
        self.assertLessEqual(snap_gc.nodes["fast_a"].slow_weight, SLOW_WEIGHT_MAX)
        self.assertGreaterEqual(snap_gc.nodes["fast_a"].slow_weight, SLOW_WEIGHT_MIN)
        self.assertLessEqual(snap_gc.nodes["fast_a"].fatigue, 1.5)
        self.assertEqual(snap_gc.local_field_boost, 0.0)
        self.assertFalse(snap_gc.nodes["fast_a"].refractory_ok)
        self.assertTrue(snap_gc.nodes["sib_b"].refractory_ok)

        # Step 3: Natural Alice "哈哈" read-silence + m_2 wake + model wrap + Git rollback.
        mode["phase"] = "alice_m1"
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_1", "text": "哈哈", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 4)
        self.assertFalse(rt.world.get_object_by_path("/App/聊天/alice/m_1").data["unread"])

        mode["phase"] = "alice_m2_wrap"
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_2", "text": "明天开会", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 5)
        self.assertEqual(rt.behavior_tree.node("wake_on_local_field")["parent"], "gc_router")

        # Grown branch absorbs ignore_me immediately; Git reset restores original tree.
        mode["phase"] = "after"
        r_abs = rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field", "tag": "ignore_me"},
            raise_on_error=True,
        )
        self.assertIn("gc_ignore_ping", [t["node"] for t in r_abs["taken"]])
        self.assertEqual(backend.call_count, 5)

        _, exc_rev = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": rt.behavior_tree.git_status()["head"]},
        )
        self.assertIsNone(exc_rev)
        self.assertTrue(rt.behavior_tree.git_status()["clean"])
        rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field", "tag": "ignore_me"},
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 6)

        # Step 4: Repeat core loop with swapped minimal contrast strategy (zero kernel/field/BT changes).
        mode["phase"] = "quiet_redundant"
        alt_backend = _RecordingOracleBackend(_oracle)
        rt_swap = self._new_runtime(
            "tgc_swap",
            model_backend=alt_backend,
            initial_time=200_000.0,
            adaptation_strategy=AdaptationStrategy(
                name="gc_minimal_contrast",
                version="1.0",
                dynamics=_MinimalLinearDynamicsPolicy(base_interval=100.0, refractory_seconds=20.0),
                retention=_TinyRetentionPolicy(),
            ),
            extra_handlers=_chat_append_with_mark_read_handler(),
        )
        swap_dts: list[float] = []
        for _ in range(3):
            self.assertIsNotNone(rt_swap.advance_to_next_flip(raise_on_error=True))
            nxt = rt_swap.clock.next_timer_at()
            assert nxt is not None
            swap_dts.append(nxt - rt_swap.clock.now())
        self.assertLess(swap_dts[0], swap_dts[1])
        self.assertLess(swap_dts[1], swap_dts[2])

        mode["phase"] = "alice_m1"
        rt_swap.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_1", "text": "哈哈", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(alt_backend.call_count, 4)
        self.assertFalse(rt_swap.world.get_object_by_path("/App/聊天/alice/m_1").data["unread"])

        mode["phase"] = "alice_m2_wrap"
        rt_swap.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_2", "text": "新消息", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(alt_backend.call_count, 5)
        self.assertEqual(rt_swap.behavior_tree.node("wake_on_local_field")["parent"], "gc_router")


if __name__ == "__main__":
    unittest.main()

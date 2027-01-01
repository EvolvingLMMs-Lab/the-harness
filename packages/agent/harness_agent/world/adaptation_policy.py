"""Default replaceable generic dynamics and record-retention strategy (clauses 9.1-9.5).

REPLACEABLE STRATEGY DECLARATION (Spec Clause 9.5):
This module provides the default pluggable strategy bundle:
- ``CognitiveDynamicsPolicy``: thin, transparent wrapper reusing
  ``harness_agent.tree.dynamics.CognitiveDynamics`` wired to Layer 3 local spatial-field
  strength, Layer 2 unified world quota, optional generic tensions, exact zero-polling
  flip-clock solving, and bounded seeded initial perturbation.
- ``BoundedWindowRetentionPolicy``: bounded sliding-window retention for objective
  execution trace records.

The world kernel, spatial signal field, and Standard Behavior Tree engine depend strictly
on ``adaptation_types.py`` protocols and never on this module. Swapping the entire plugin
requires zero changes to those components.
"""

from __future__ import annotations

import copy
import math
from pathlib import Path
import threading
from typing import Any, Mapping, Sequence

from harness_agent.tree.dynamics import (
    DEFAULT_FLIP_HORIZON,
    DEFAULT_TAU_FATIGUE,
    REFRACTORY_THRESHOLD,
    CognitiveDynamics,
)
from harness_agent.world.adaptation_types import (
    AdaptationStrategy,
    DynamicsSnapshot,
    NodeDriveView,
    validate_dynamics_snapshot,
)
from harness_agent.world.errors import WorldError

_GENERIC_TENSION_TAG = "__generic_tension__"


def _max_local_field_strength(local_field: Mapping[str, Any]) -> float:
    entries = local_field.get("entries") if isinstance(local_field, Mapping) else None
    if not isinstance(entries, Mapping) or not entries:
        return 0.0
    peak = 0.0
    for item in entries.values():
        if not isinstance(item, Mapping):
            continue
        raw = item.get("received_strength", 0.0)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        val = float(raw)
        if math.isfinite(val) and val > peak:
            peak = val
    return peak


def _when_references_dynamics_flip(when: Any) -> bool:
    if not isinstance(when, Mapping):
        return False
    if when.get("fact") == "trigger.kind":
        if when.get("is") == "dynamics_flip":
            return True
        in_vals = when.get("in")
        if isinstance(in_vals, (list, tuple)) and "dynamics_flip" in in_vals:
            return True
    for branch_key in ("all", "any"):
        sub = when.get(branch_key)
        if isinstance(sub, (list, tuple)):
            if any(_when_references_dynamics_flip(item) for item in sub):
                return True
    if isinstance(when.get("not"), Mapping):
        return _when_references_dynamics_flip(when["not"])
    return False


def _is_proactive_wake_candidate(node: Mapping[str, Any]) -> bool:
    if not bool(node.get("enabled", True)):
        return False
    kind = str(node.get("kind") or ("leaf" if node.get("do") is not None else "selector"))
    if kind != "leaf":
        return False
    do = node.get("do")
    if not isinstance(do, Mapping) or "wake" not in do:
        return False
    if _when_references_dynamics_flip(node.get("when")):
        return True
    raw_tags = node.get("tags")
    if isinstance(raw_tags, (list, tuple, set, frozenset)):
        if any(str(t).strip().lower() == "proactive" for t in raw_tags):
            return True
    wake_val = do.get("wake")
    if isinstance(wake_val, Mapping) and bool(wake_val.get("proactive", False)):
        return True
    return False


def _declared_refractory_seconds(node: Mapping[str, Any]) -> float | None:
    dec = node.get("decorator")
    if not isinstance(dec, Mapping):
        return None
    raw = dec.get("refractory")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    if math.isfinite(val) and val > 0.0:
        return val
    return None


def _prepare_eval_node_and_tensions(
    node: Mapping[str, Any],
    tensions: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], tuple[dict[str, Any], ...]]:
    if not tensions:
        return dict(node), ()
    prepared_loops: list[dict[str, Any]] = []
    has_untagged = False
    for item in tensions:
        if not isinstance(item, Mapping):
            continue
        lp = dict(item)
        raw_tags = lp.get("tags")
        tags = (
            [str(t).strip().lower() for t in raw_tags if str(t).strip()]
            if isinstance(raw_tags, (list, tuple, set, frozenset))
            else []
        )
        if not tags or "*" in tags:
            has_untagged = True
            lp["tags"] = [*[t for t in tags if t != "*"], _GENERIC_TENSION_TAG]
        else:
            lp["tags"] = tags
        prepared_loops.append(lp)

    eval_node = dict(node)
    if has_untagged:
        existing_tags = eval_node.get("tags")
        tag_list = (
            [str(t).strip() for t in existing_tags if str(t).strip()]
            if isinstance(existing_tags, (list, tuple, set, frozenset))
            else []
        )
        if _GENERIC_TENSION_TAG not in tag_list:
            tag_list.append(_GENERIC_TENSION_TAG)
        eval_node["tags"] = tag_list
    return eval_node, tuple(prepared_loops)


class CognitiveDynamicsPolicy:
    """Default replaceable DynamicsPolicy wrapping ``harness_agent.tree.dynamics.CognitiveDynamics``."""

    def __init__(
        self,
        *,
        path: Path | None = None,
        seed: int | None = None,
        init_jitter: float = 0.03,
        field_scale: float = 0.25,
        field_cap: float = 0.50,
        initial_quiet_seconds: float = 300.0,
        redundant_fatigue_penalty: float = 0.20,
        wake_learning_rate: float = 0.10,
        waste_pressure_max: float = 0.38,
        waste_pressure_rate: float = 0.45,
        max_backoff_tau_multiplier: float = 3.0,
        backoff_tau_rate: float = 0.35,
        flip_horizon_seconds: float = DEFAULT_FLIP_HORIZON,
        dynamics: CognitiveDynamics | None = None,
    ) -> None:
        if field_scale < 0.0 or not math.isfinite(field_scale):
            raise WorldError(f"field_scale must be finite and >= 0, got {field_scale!r}", code="invalid_adaptation_policy")
        if field_cap < 0.0 or not math.isfinite(field_cap):
            raise WorldError(f"field_cap must be finite and >= 0, got {field_cap!r}", code="invalid_adaptation_policy")
        if initial_quiet_seconds <= 0.0 or not math.isfinite(initial_quiet_seconds):
            raise WorldError(
                f"initial_quiet_seconds must be finite and > 0, got {initial_quiet_seconds!r}",
                code="invalid_adaptation_policy",
            )

        self._lock = threading.RLock()
        self.field_scale: float = float(field_scale)
        self.field_cap: float = float(field_cap)
        self.initial_quiet_seconds: float = float(initial_quiet_seconds)
        self.redundant_fatigue_penalty: float = max(0.0, float(redundant_fatigue_penalty))
        self.wake_learning_rate: float = max(1e-4, float(wake_learning_rate))
        self.waste_pressure_max: float = max(0.0, min(0.39, float(waste_pressure_max)))
        self.waste_pressure_rate: float = max(1e-4, float(waste_pressure_rate))
        self.max_backoff_tau_multiplier: float = max(0.0, min(4.0, float(max_backoff_tau_multiplier)))
        self.backoff_tau_rate: float = max(1e-4, float(backoff_tau_rate))
        self.flip_horizon_seconds: float = max(60.0, float(flip_horizon_seconds))

        effective_jitter = max(0.0, float(init_jitter)) if seed is not None else 0.0
        self._dynamics: CognitiveDynamics = (
            dynamics
            if dynamics is not None
            else CognitiveDynamics(
                path=path,
                seed=seed,
                init_jitter=effective_jitter,
            )
        )
        self._node_redundant_streak: dict[str, int] = {}
        self._node_waste_pressure: dict[str, float] = {}
        self._node_base_tau: dict[str, float] = {}

    @property
    def name(self) -> str:
        return "cognitive_dynamics_v2"

    @property
    def dynamics(self) -> CognitiveDynamics:
        """Read-only access to the underlying CognitiveDynamics engine."""
        return self._dynamics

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
        t_now = float(now)
        quota_map = dict(quota_snapshot) if isinstance(quota_snapshot, Mapping) else {}
        quota_available = bool(quota_map.get("available", True))
        max_strength = _max_local_field_strength(local_field)
        local_field_boost = (
            0.0 if max_strength <= 0.0 else min(self.field_cap, self.field_scale * max_strength)
        )

        with self._lock:
            eq = self._dynamics.sync_world_quota(t_now, quota_snapshot=quota_map, persist=False)

            parsed_nodes: list[tuple[str, Mapping[str, Any], bool]] = []
            proactive_names: set[str] = set()
            for raw_node in nodes:
                if not isinstance(raw_node, Mapping):
                    continue
                node_name = str(raw_node.get("name") or "").strip()
                if not node_name:
                    continue
                is_proactive = _is_proactive_wake_candidate(raw_node)
                if is_proactive:
                    proactive_names.add(node_name)
                parsed_nodes.append((node_name, raw_node, is_proactive))

            # Order-independent proactive floor: a single redundant proactive branch backs off
            # on its own threshold_offset without dragging down healthy siblings or passive nodes;
            # top-level threshold rises only when all active proactive branches share backoff.
            proactive_waste_floor = (
                min(self._node_waste_pressure.get(n, 0.0) for n in proactive_names)
                if proactive_names
                else 0.0
            )
            eff_threshold = min(
                self._dynamics.threshold_max,
                max(self._dynamics.threshold_min, float(eq["gamma"]) + proactive_waste_floor),
            )
            eff_shadow = max(0.0, eff_threshold - self._dynamics.threshold_min)
            eff_regime = "resource_bound" if eff_shadow > 1e-9 else str(eq["regime"])

            node_views: dict[str, NodeDriveView] = {}
            earliest_flip: float | None = None

            for node_name, raw_node, is_proactive in parsed_nodes:
                node_waste = self._node_waste_pressure.get(node_name, 0.0)
                self._dynamics.ensure_node(node_name, now=t_now)
                eval_node, eval_loops = _prepare_eval_node_and_tensions(raw_node, tensions)
                snap = self._dynamics.node_snapshot(
                    eval_node,
                    now=t_now,
                    loops=eval_loops,
                    field_boost=local_field_boost,
                    threshold_offset=node_waste,
                )

                ready_at: float | None = None
                if oracle_configured and quota_available and is_proactive:
                    ready_at = self._solve_proactive_ready_at_unlocked(
                        raw_node,
                        eval_node,
                        eval_loops=eval_loops,
                        now=t_now,
                        snap=snap,
                        waste=node_waste,
                    )
                    if ready_at is not None and ready_at > t_now:
                        if earliest_flip is None or ready_at < earliest_flip:
                            earliest_flip = ready_at

                node_views[node_name] = NodeDriveView(
                    node_name=node_name,
                    slow_weight=float(snap["slow_weight"]),
                    fast_activation=float(snap["fast_activation"]),
                    fatigue=float(snap["fatigue"]),
                    tension=float(snap["tension"]),
                    field_drive=float(snap["field_drive"]),
                    gate_drive=float(snap["gate_drive"]),
                    recovery_drive=float(snap["recovery_drive"]),
                    refractory_ok=bool(snap["refractory_ok"]),
                    gate_open=bool(snap["gate_open"]),
                    ready_at=ready_at,
                )

            proactive_ready = bool(
                oracle_configured
                and quota_available
                and any(
                    node_views[n].gate_open and node_views[n].refractory_ok
                    for n in proactive_names
                    if n in node_views
                )
            )

            snapshot = DynamicsSnapshot(
                now=t_now,
                global_threshold=round(eff_threshold, 6),
                wake_rate=round(float(eq["lambda"]), 8),
                shadow_price=round(eff_shadow, 6),
                capacity_rate=round(float(eq["lambda_cap"]), 8),
                marginal_cost=round(float(eq["cost"]), 6),
                regime=eff_regime,
                local_field_boost=round(local_field_boost, 6),
                proactive_ready=proactive_ready,
                next_flip_at=earliest_flip,
                nodes=node_views,
            )

        return validate_dynamics_snapshot(snapshot, max_local_field_strength=max_strength)

    def _solve_proactive_ready_at_unlocked(
        self,
        raw_node: Mapping[str, Any],
        eval_node: Mapping[str, Any],
        *,
        eval_loops: Sequence[Mapping[str, Any]],
        now: float,
        snap: Mapping[str, Any],
        waste: float,
    ) -> float | None:
        t_rec: float | None = None
        if not bool(snap["refractory_ok"]):
            t_rec = self._dynamics.next_threshold_crossing(
                eval_node,
                now=now,
                threshold=REFRACTORY_THRESHOLD,
                loops=eval_loops,
                horizon_seconds=self.flip_horizon_seconds,
                include_activation=False,
            )
            if t_rec is None:
                return None

        t_gate = self._dynamics.next_threshold_crossing(
            eval_node,
            now=now,
            threshold=None,
            loops=eval_loops,
            horizon_seconds=self.flip_horizon_seconds,
            not_before=t_rec,
            threshold_offset=waste,
            field_boost=0.0,
        )

        if t_gate is not None:
            candidate = t_gate
        elif t_rec is not None:
            candidate = t_rec
        else:
            # At initial rest (gate already open and recovered), schedule a deterministic first check-in.
            declared = _declared_refractory_seconds(raw_node)
            quiet_dt = declared if declared is not None else self.initial_quiet_seconds
            candidate = now + max(1.0, quiet_dt)

        # Guarantee strict future timestamp and avoid floating-point boundary under-shooting on arrival.
        candidate = max(candidate, now + 1e-3)
        for _ in range(5):
            check = self._dynamics.node_snapshot(
                eval_node,
                now=candidate,
                loops=eval_loops,
                field_boost=0.0,
                threshold_offset=waste,
            )
            if check["gate_open"] and check["refractory_ok"]:
                break
            candidate += 1e-2
        return candidate

    def record_fire(
        self,
        node_name: str,
        *,
        now: float,
        refractory_seconds: float | None = None,
    ) -> None:
        with self._lock:
            self._dynamics.record_activation(
                node_name,
                now=float(now),
                refractory=refractory_seconds,
                persist=True,
            )
            st = self._dynamics.state_of(node_name)
            if st is not None and refractory_seconds is not None and refractory_seconds > 0.0:
                self._node_base_tau[node_name] = max(DEFAULT_TAU_FATIGUE, float(st.tau_fatigue))

    def record_wake_outcome(
        self,
        node_name: str,
        *,
        now: float,
        effective: bool,
        precursors: Sequence[str] = (),
    ) -> dict[str, Any]:
        t_now = float(now)
        with self._lock:
            eq = self._dynamics.record_wake(t_now, woke=True, node_name=node_name, persist=False)
            reward = self._dynamics.net_reward(1 if effective else 0, now=t_now)

            st = self._dynamics.state_of(node_name)
            if node_name not in self._node_base_tau:
                self._node_base_tau[node_name] = (
                    max(DEFAULT_TAU_FATIGUE, float(st.tau_fatigue))
                    if st is not None
                    else DEFAULT_TAU_FATIGUE
                )
            base_tau = self._node_base_tau[node_name]

            if effective:
                self._node_redundant_streak[node_name] = 0
                self._node_waste_pressure[node_name] = 0.0
                self._dynamics.set_node_tau_fatigue(node_name, base_tau, now=t_now, persist=False)
                weights = self._dynamics.reinforce_chain(
                    [node_name, *precursors],
                    reward=reward,
                    now=t_now,
                    learning_rate=self.wake_learning_rate,
                    persist=True,
                )
            else:
                streak = self._node_redundant_streak.get(node_name, 0) + 1
                self._node_redundant_streak[node_name] = streak
                node_waste = self.waste_pressure_max * (
                    1.0 - math.exp(-self.waste_pressure_rate * streak)
                )
                self._node_waste_pressure[node_name] = node_waste
                backed_tau = base_tau * (
                    1.0
                    + self.max_backoff_tau_multiplier
                    * (1.0 - math.exp(-self.backoff_tau_rate * streak))
                )
                self._dynamics.set_node_tau_fatigue(node_name, backed_tau, now=t_now, persist=False)
                weights = self._dynamics.reinforce_chain(
                    [node_name, *precursors],
                    reward=reward,
                    now=t_now,
                    learning_rate=self.wake_learning_rate,
                    fatigue_delta=self.redundant_fatigue_penalty,
                    persist=True,
                )

            return {
                "node_name": node_name,
                "effective": bool(effective),
                "reward": round(float(reward), 6),
                "weights": copy.deepcopy(weights),
                "redundant_streak": self._node_redundant_streak.get(node_name, 0),
                "waste_pressure": round(self._node_waste_pressure.get(node_name, 0.0), 6),
                "equilibrium": copy.deepcopy(eq),
            }

    def record_wake_usage(
        self,
        node_name: str,
        *,
        now: float,
        steps: int = 1,
        duration_seconds: float | None = None,
        cost_usd: float | None = None,
    ) -> dict[str, Any]:
        """Feed real multi-step call load, turn duration, and cost back into KKT conservation."""
        t_now = float(now)
        total_steps = max(1, int(steps))
        extra_steps = max(0, total_steps - 1)
        dur_val = (
            float(duration_seconds)
            if isinstance(duration_seconds, (int, float))
            and not isinstance(duration_seconds, bool)
            and math.isfinite(float(duration_seconds))
            and float(duration_seconds) > 0.0
            else None
        )
        cost_val = (
            float(cost_usd)
            if isinstance(cost_usd, (int, float))
            and not isinstance(cost_usd, bool)
            and math.isfinite(float(cost_usd))
            and float(cost_usd) > 0.0
            else None
        )
        with self._lock:
            eq = self._dynamics.equilibrium_state(t_now)
            for _ in range(extra_steps):
                eq = self._dynamics.record_wake(
                    t_now,
                    woke=True,
                    node_name=node_name,
                    persist=False,
                )
            if dur_val is not None or cost_val is not None:
                eq = self._dynamics.record_turn_metrics(
                    t_now,
                    duration_seconds=dur_val,
                    cost_usd=cost_val,
                    persist=True,
                )
            elif extra_steps > 0:
                self._dynamics.persist(now=t_now)
            return {
                "node_name": node_name,
                "steps": total_steps,
                "extra_steps_recorded": extra_steps,
                "duration_seconds": dur_val,
                "cost_usd": cost_val,
                "equilibrium": copy.deepcopy(eq),
            }


class BoundedWindowRetentionPolicy:
    """Default replaceable RecordRetentionPolicy keeping the latest N objective trace records."""

    def __init__(self, max_records: int = 200) -> None:
        if isinstance(max_records, bool) or not isinstance(max_records, int) or max_records < 1:
            raise WorldError(
                f"max_records must be an integer >= 1, got {max_records!r}",
                code="invalid_adaptation_policy",
            )
        self.max_records: int = max_records

    @property
    def name(self) -> str:
        return "bounded_window_retention"

    def prune(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        clean = [copy.deepcopy(dict(rec)) for rec in records if isinstance(rec, Mapping)]
        if len(clean) <= self.max_records:
            return clean
        return clean[-self.max_records :]


def default_adaptation_strategy(
    *,
    path: Path | None = None,
    seed: int | None = None,
    max_records: int = 200,
    **dynamics_kwargs: Any,
) -> AdaptationStrategy:
    """Construct the default replaceable AdaptationStrategy bundle (clause 9.5)."""
    return AdaptationStrategy(
        name="cognitive_dynamics_default",
        version="1.0",
        dynamics=CognitiveDynamicsPolicy(path=path, seed=seed, **dynamics_kwargs),
        retention=BoundedWindowRetentionPolicy(max_records=max_records),
    )

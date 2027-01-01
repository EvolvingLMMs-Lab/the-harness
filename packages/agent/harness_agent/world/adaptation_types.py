"""Replaceable generic dynamics and record-retention strategy contracts (clauses 9.1-9.5).

This module defines the invariant-checked protocol boundary between the Agent world runtime
and any pluggable dynamics / record-retention strategy. The world kernel, spatial signal
field, and Standard Behavior Tree engine never depend on any concrete strategy implementation
and require zero modifications when a strategy is swapped (clause 9.5).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from harness_agent.world.errors import WorldError

VALID_DYNAMICS_REGIMES: frozenset[str] = frozenset({"opportunity_bound", "resource_bound"})


def _require_finite(value: Any, *, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WorldError(
            f"{name} must be a finite number, got {type(value).__name__}",
            code="invalid_adaptation_policy",
        )
    num = float(value)
    if not math.isfinite(num):
        raise WorldError(
            f"{name} must be finite, got {value!r}",
            code="invalid_adaptation_policy",
        )
    return num


def _require_non_negative(value: Any, *, name: str) -> float:
    num = _require_finite(value, name=name)
    if num < 0.0:
        raise WorldError(
            f"{name} must be >= 0, got {num!r}",
            code="invalid_adaptation_policy",
        )
    return num


@dataclass(frozen=True)
class NodeDriveView:
    """Transparent bounded continuous state of one Behavior Tree node exposed on /Agent/黑板."""

    node_name: str
    slow_weight: float
    fast_activation: float
    fatigue: float
    tension: float
    field_drive: float
    gate_drive: float
    recovery_drive: float
    refractory_ok: bool
    gate_open: bool
    ready_at: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.node_name, str) or not self.node_name.strip():
            raise WorldError("NodeDriveView.node_name must be a non-empty string", code="invalid_adaptation_policy")
        object.__setattr__(self, "node_name", self.node_name.strip())
        object.__setattr__(self, "slow_weight", _require_finite(self.slow_weight, name="slow_weight"))
        object.__setattr__(self, "fast_activation", _require_finite(self.fast_activation, name="fast_activation"))
        object.__setattr__(self, "fatigue", _require_non_negative(self.fatigue, name="fatigue"))
        object.__setattr__(self, "tension", _require_non_negative(self.tension, name="tension"))
        object.__setattr__(self, "field_drive", _require_non_negative(self.field_drive, name="field_drive"))
        object.__setattr__(self, "gate_drive", _require_finite(self.gate_drive, name="gate_drive"))
        object.__setattr__(self, "recovery_drive", _require_finite(self.recovery_drive, name="recovery_drive"))
        object.__setattr__(self, "refractory_ok", bool(self.refractory_ok))
        object.__setattr__(self, "gate_open", bool(self.gate_open))
        if self.ready_at is not None:
            object.__setattr__(self, "ready_at", _require_finite(self.ready_at, name="ready_at"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_name": self.node_name,
            "slow_weight": self.slow_weight,
            "fast_activation": self.fast_activation,
            "fatigue": self.fatigue,
            "tension": self.tension,
            "field_drive": self.field_drive,
            "gate_drive": self.gate_drive,
            "recovery_drive": self.recovery_drive,
            "refractory_ok": self.refractory_ok,
            "gate_open": self.gate_open,
            "ready_at": self.ready_at,
        }


@dataclass(frozen=True)
class DynamicsSnapshot:
    """Immutable transparent dynamics measurement written to /Agent/黑板 before BT evaluation."""

    now: float
    global_threshold: float
    wake_rate: float
    shadow_price: float
    capacity_rate: float
    marginal_cost: float
    regime: str
    local_field_boost: float
    proactive_ready: bool
    next_flip_at: float | None
    nodes: Mapping[str, NodeDriveView]

    def __post_init__(self) -> None:
        now_val = _require_finite(self.now, name="now")
        object.__setattr__(self, "now", now_val)
        object.__setattr__(self, "global_threshold", _require_non_negative(self.global_threshold, name="global_threshold"))
        object.__setattr__(self, "wake_rate", _require_non_negative(self.wake_rate, name="wake_rate"))
        object.__setattr__(self, "shadow_price", _require_non_negative(self.shadow_price, name="shadow_price"))
        object.__setattr__(self, "capacity_rate", _require_non_negative(self.capacity_rate, name="capacity_rate"))
        mc = _require_finite(self.marginal_cost, name="marginal_cost")
        if mc < 0.0 or mc > 1.0:
            raise WorldError(f"marginal_cost must lie in [0, 1], got {mc!r}", code="invalid_adaptation_policy")
        object.__setattr__(self, "marginal_cost", mc)
        if not isinstance(self.regime, str) or self.regime not in VALID_DYNAMICS_REGIMES:
            raise WorldError(
                f"regime must be one of {sorted(VALID_DYNAMICS_REGIMES)}, got {self.regime!r}",
                code="invalid_adaptation_policy",
            )
        object.__setattr__(self, "local_field_boost", _require_non_negative(self.local_field_boost, name="local_field_boost"))
        object.__setattr__(self, "proactive_ready", bool(self.proactive_ready))
        if self.next_flip_at is not None:
            flip = _require_finite(self.next_flip_at, name="next_flip_at")
            if flip <= now_val:
                raise WorldError(
                    f"next_flip_at ({flip!r}) must be strictly greater than now ({now_val!r})",
                    code="invalid_adaptation_policy",
                )
            object.__setattr__(self, "next_flip_at", flip)

        if not isinstance(self.nodes, Mapping):
            raise WorldError("DynamicsSnapshot.nodes must be a mapping", code="invalid_adaptation_policy")
        cleaned: dict[str, NodeDriveView] = {}
        for k in sorted(self.nodes.keys()):
            view = self.nodes[k]
            if not isinstance(view, NodeDriveView):
                raise WorldError(
                    f"DynamicsSnapshot.nodes[{k!r}] must be a NodeDriveView",
                    code="invalid_adaptation_policy",
                )
            if view.node_name != str(k):
                raise WorldError(
                    f"DynamicsSnapshot.nodes key {k!r} mismatches NodeDriveView.node_name {view.node_name!r}",
                    code="invalid_adaptation_policy",
                )
            cleaned[str(k)] = view
        object.__setattr__(self, "nodes", MappingProxyType(cleaned))

    def to_dict(self) -> dict[str, Any]:
        return {
            "now": self.now,
            "global_threshold": self.global_threshold,
            "wake_rate": self.wake_rate,
            "shadow_price": self.shadow_price,
            "capacity_rate": self.capacity_rate,
            "marginal_cost": self.marginal_cost,
            "regime": self.regime,
            "local_field_boost": self.local_field_boost,
            "proactive_ready": self.proactive_ready,
            "next_flip_at": self.next_flip_at,
            "nodes": {name: view.to_dict() for name, view in self.nodes.items()},
        }


@dataclass(frozen=True)
class ExecutionTraceRecord:
    """Objective per-decision execution trace appended to /Agent/记忆 (clauses 9.3, 9.4)."""

    record_id: str
    timestamp: float
    trigger_kind: str
    location_path: str
    taken_nodes: tuple[str, ...]
    status: str
    woke_oracle: bool
    wake_node: str | None
    wake_effective: bool | None
    substantive_world_change: bool
    tree_evolved_by_oracle: bool
    error: Mapping[str, Any] | None = None
    trigger_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.record_id, str) or not self.record_id.strip():
            raise WorldError("ExecutionTraceRecord.record_id must be non-empty", code="invalid_adaptation_policy")
        object.__setattr__(self, "record_id", self.record_id.strip())
        object.__setattr__(self, "timestamp", _require_finite(self.timestamp, name="timestamp"))
        object.__setattr__(self, "trigger_kind", str(self.trigger_kind or "manual"))
        object.__setattr__(self, "location_path", str(self.location_path or "/"))
        object.__setattr__(self, "taken_nodes", tuple(str(n) for n in self.taken_nodes))
        object.__setattr__(self, "status", str(self.status or "FAILURE"))
        object.__setattr__(self, "woke_oracle", bool(self.woke_oracle))
        object.__setattr__(self, "wake_node", str(self.wake_node) if self.wake_node else None)
        if self.wake_effective is not None:
            object.__setattr__(self, "wake_effective", bool(self.wake_effective))
        object.__setattr__(self, "substantive_world_change", bool(self.substantive_world_change))
        object.__setattr__(self, "tree_evolved_by_oracle", bool(self.tree_evolved_by_oracle))
        if self.error is not None:
            object.__setattr__(self, "error", MappingProxyType(copy.deepcopy(dict(self.error))))
        raw_tpaths = self.trigger_paths
        if isinstance(raw_tpaths, (str, bytes)):
            cleaned_tpaths = (str(raw_tpaths).strip(),) if str(raw_tpaths).strip() else ()
        elif isinstance(raw_tpaths, Sequence):
            cleaned_tpaths = tuple(str(p).strip() for p in raw_tpaths if isinstance(p, str) and p.strip())
        else:
            cleaned_tpaths = ()
        object.__setattr__(self, "trigger_paths", cleaned_tpaths)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "timestamp": self.timestamp,
            "trigger_kind": self.trigger_kind,
            "location_path": self.location_path,
            "taken_nodes": list(self.taken_nodes),
            "status": self.status,
            "woke_oracle": self.woke_oracle,
            "wake_node": self.wake_node,
            "wake_effective": self.wake_effective,
            "substantive_world_change": self.substantive_world_change,
            "tree_evolved_by_oracle": self.tree_evolved_by_oracle,
            "error": copy.deepcopy(dict(self.error)) if self.error is not None else None,
            "trigger_paths": list(self.trigger_paths),
        }


@runtime_checkable
class DynamicsPolicy(Protocol):
    """Replaceable generic continuous dynamics plugin protocol (clauses 9.1, 9.2, 9.5)."""

    @property
    def name(self) -> str: ...

    def evaluate(
        self,
        *,
        now: float,
        nodes: Sequence[Mapping[str, Any]],
        local_field: Mapping[str, Any],
        quota_snapshot: Mapping[str, Any],
        oracle_configured: bool,
        tensions: Sequence[Mapping[str, Any]] = (),
    ) -> DynamicsSnapshot: ...

    def record_fire(
        self,
        node_name: str,
        *,
        now: float,
        refractory_seconds: float | None = None,
    ) -> None: ...

    def record_wake_outcome(
        self,
        node_name: str,
        *,
        now: float,
        effective: bool,
        precursors: Sequence[str] = (),
    ) -> dict[str, Any]: ...


@runtime_checkable
class RecordRetentionPolicy(Protocol):
    """Replaceable execution trace retention policy protocol (clauses 9.4, 9.5)."""

    @property
    def name(self) -> str: ...

    def prune(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class AdaptationStrategy:
    """Bundled replaceable adaptation strategy injected into AgentWorldRuntime (clause 9.5)."""

    name: str
    version: str
    dynamics: DynamicsPolicy
    retention: RecordRetentionPolicy


def validate_adaptation_strategy(strategy: AdaptationStrategy) -> None:
    """Validate that a supplied AdaptationStrategy satisfies the protocol contracts."""
    if not isinstance(strategy, AdaptationStrategy):
        raise WorldError(
            f"adaptation_strategy must be an AdaptationStrategy, got {type(strategy).__name__}",
            code="invalid_adaptation_policy",
        )
    if not isinstance(strategy.name, str) or not strategy.name.strip():
        raise WorldError("AdaptationStrategy.name must be a non-empty string", code="invalid_adaptation_policy")
    if not isinstance(strategy.version, str) or not strategy.version.strip():
        raise WorldError("AdaptationStrategy.version must be a non-empty string", code="invalid_adaptation_policy")
    if not isinstance(strategy.dynamics, DynamicsPolicy):
        raise WorldError(
            "AdaptationStrategy.dynamics must implement DynamicsPolicy",
            code="invalid_adaptation_policy",
        )
    if not isinstance(strategy.retention, RecordRetentionPolicy):
        raise WorldError(
            "AdaptationStrategy.retention must implement RecordRetentionPolicy",
            code="invalid_adaptation_policy",
        )


def validate_dynamics_snapshot(
    snapshot: DynamicsSnapshot,
    *,
    max_local_field_strength: float = 0.0,
) -> DynamicsSnapshot:
    """Enforce universal dynamics safety invariants on any pluggable DynamicsPolicy output."""
    if not isinstance(snapshot, DynamicsSnapshot):
        raise WorldError(
            f"DynamicsPolicy.evaluate() must return DynamicsSnapshot, got {type(snapshot).__name__}",
            code="invalid_adaptation_policy",
        )
    max_str = _require_non_negative(max_local_field_strength, name="max_local_field_strength")
    if max_str <= 0.0:
        if snapshot.local_field_boost != 0.0:
            raise WorldError(
                f"Zero local-field signal must yield local_field_boost == 0.0, got {snapshot.local_field_boost!r}",
                code="invalid_adaptation_policy",
            )
        for name, view in snapshot.nodes.items():
            if view.field_drive != 0.0:
                raise WorldError(
                    f"Zero local-field signal must yield field_drive == 0.0 on node {name!r}, got {view.field_drive!r}",
                    code="invalid_adaptation_policy",
                )
    return snapshot

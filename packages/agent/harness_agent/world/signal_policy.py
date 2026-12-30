"""Default replaceable signal-field strategy implementations (clause 5.5).

REPLACEABLE STRATEGY DECLARATION (Spec Clause 5.5):
The formulas in this module implement the researched default strategy (E2 + G3 + A1):
- E2: StateFeatureEmissionPolicy (bounded state-feature rule mapping)
- G3: ExcessNoisyOrAggregationPolicy (excess-activity Noisy-OR subtree aggregation)
- A1: ExponentialAttenuationPolicy (shortest-path exponential attenuation with cutoff)

Every other kernel and runtime module depends strictly on `signal_types.py` and never
on the internal formulas or parameters defined here. The entire bundle may be swapped
by passing any invariant-compliant `SignalFieldStrategy` into `World` or `AgentWorldRuntime`.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from harness_agent.world.errors import SignalPolicyError
from harness_agent.world.signal_types import (
    AggregationOutput,
    ChildAggregateInput,
    EmissionOutput,
    ObjectReadView,
    Scalar,
    SignalFieldStrategy,
    SignalPayload,
)

# Storage keys that objects might write to attempt spoofing signal strength (clause 5.1).
_FORBIDDEN_STRENGTH_KEYS: frozenset[str] = frozenset(
    {
        "s0",
        "base_strength",
        "effective_strength",
        "emission_strength",
        "signal_strength",
        "strength",
        "received_strength",
    }
)

_ARCHIVED_STATES: frozenset[str] = frozenset({"archived", "deleted", "disabled", "closed"})
_UNREAD_STATES: frozenset[str] = frozenset({"unread", "pending", "open_unclaimed"})
_ACTIVE_STATES: frozenset[str] = frozenset({"running", "active", "in_progress"})
_ALERT_STATES: frozenset[str] = frozenset({"error", "failed", "due", "alert"})

_SUMMARY_WHITELIST_KEYS: tuple[str, ...] = (
    "capability",
    "status",
    "priority",
    "unread",
    "alert",
    "lifecycle",
    "title",
    "sender_id",
    "thread_id",
    "participant_id",
)

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = ("token", "secret", "password", "key")


def _to_plain_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _to_plain_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain_json(item) for item in value]
    return value


def _is_scalar(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


# ---------------------------------------------------------------------------
# E2: Bounded state-feature rule mapping
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StateFeatureEmissionPolicy:
    """Default replaceable emission policy E(o) (E2: bounded state-feature mapping)."""

    s_base: float = 0.20
    s_max: float = 2.00
    w_unread: float = 0.80
    w_active: float = 0.50
    w_alert: float = 0.60
    w_priority: float = 0.50
    max_summary_keys: int = 8
    max_summary_bytes: int = 256

    def __post_init__(self) -> None:
        for name in ("s_base", "s_max", "w_unread", "w_active", "w_alert", "w_priority"):
            val = getattr(self, name)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0.0:
                raise SignalPolicyError(f"{name} must be finite and >= 0, got {val!r}")
        if self.s_max <= 0.0 or self.s_base > self.s_max:
            raise SignalPolicyError(f"Invalid emission bounds: s_base={self.s_base!r}, s_max={self.s_max!r}")
        if self.max_summary_keys < 0 or self.max_summary_bytes < 2:
            raise SignalPolicyError("Invalid summary limits on StateFeatureEmissionPolicy")

    def compute_emission(self, view: ObjectReadView) -> EmissionOutput:
        storage = view.storage
        meta = view.meta

        raw_lifecycle = storage.get("lifecycle")
        lifecycle = raw_lifecycle.strip().lower() if isinstance(raw_lifecycle, str) else ""
        raw_status = storage.get("status")
        status = raw_status.strip().lower() if isinstance(raw_status, str) else ""

        is_archived = (
            lifecycle in _ARCHIVED_STATES
            or status in _ARCHIVED_STATES
            or storage.get("archived") is True
            or storage.get("disabled") is True
        )

        if is_archived:
            base_strength = 0.0
            state = "archived"
        else:
            phi_unread = 1.0 if (storage.get("unread") is True or status in _UNREAD_STATES) else 0.0
            phi_active = 1.0 if status in _ACTIVE_STATES else 0.0
            phi_alert = 1.0 if (status in _ALERT_STATES or storage.get("alert") is True) else 0.0

            raw_priority = storage.get("priority")
            priority = raw_priority.strip().lower() if isinstance(raw_priority, str) else ""
            if priority == "urgent":
                phi_priority = 1.0
            elif priority == "high":
                phi_priority = 0.5
            else:
                phi_priority = 0.0

            raw_strength = (
                self.s_base
                + self.w_unread * phi_unread
                + self.w_active * phi_active
                + self.w_alert * phi_alert
                + self.w_priority * phi_priority
            )
            base_strength = min(self.s_max, raw_strength)

            if phi_alert > 0.0:
                state = "alert"
            elif phi_unread > 0.0:
                state = "unread"
            elif phi_active > 0.0:
                state = "active"
            else:
                state = "idle"

        raw_kind = storage.get("kind")
        if isinstance(raw_kind, str) and raw_kind.strip():
            kind = raw_kind.strip()
        elif meta.child_count > 0:
            kind = "container"
        else:
            kind = "object"

        # Deterministic digest computed over sanitized objective storage + kernel metadata.
        sanitized_storage = {
            k: _to_plain_json(v)
            for k, v in storage.items()
            if k not in _FORBIDDEN_STRENGTH_KEYS and k != "revision"
        }
        digest_input = {
            "meta": {
                "revision": meta.revision,
                "child_count": meta.child_count,
                "link_count": meta.link_count,
                "program_count": meta.program_count,
            },
            "storage": sanitized_storage,
        }
        digest_bytes = json.dumps(
            digest_input,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        digest = hashlib.sha256(digest_bytes).hexdigest()[:16]

        summary = self._build_summary(storage)

        payload = SignalPayload(
            kind=kind,
            state=state,
            revision=meta.revision,
            digest=digest,
            summary=summary,
        )
        return EmissionOutput(base_strength=base_strength, payload=payload)

    def _build_summary(self, storage: Mapping[str, Any]) -> Mapping[str, Scalar]:
        if self.max_summary_keys <= 0:
            return MappingProxyType({})
        summary: dict[str, Scalar] = {}
        for key in _SUMMARY_WHITELIST_KEYS:
            if len(summary) >= self.max_summary_keys:
                break
            if key not in storage:
                continue
            if key in _FORBIDDEN_STRENGTH_KEYS or key == "revision" or _is_sensitive_key(key):
                continue
            val = storage[key]
            if not _is_scalar(val):
                continue
            candidate = {**summary, key: val}
            encoded = json.dumps(
                candidate,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            if len(encoded) <= self.max_summary_bytes:
                summary[key] = val
        return MappingProxyType(summary)


# ---------------------------------------------------------------------------
# G3: Excess-activity Noisy-OR subtree aggregation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExcessNoisyOrAggregationPolicy:
    """Default replaceable container subtree aggregation policy G (G3: Excess Noisy-OR)."""

    s_base: float = 0.20
    s_max: float = 2.00
    gamma: float = 0.80

    def __post_init__(self) -> None:
        if isinstance(self.s_base, bool) or not isinstance(self.s_base, (int, float)) or not math.isfinite(self.s_base) or self.s_base < 0.0:
            raise SignalPolicyError(f"s_base must be finite and >= 0, got {self.s_base!r}")
        if isinstance(self.s_max, bool) or not isinstance(self.s_max, (int, float)) or not math.isfinite(self.s_max) or self.s_max <= self.s_base:
            raise SignalPolicyError(f"s_max must be finite and > s_base, got {self.s_max!r}")
        if isinstance(self.gamma, bool) or not isinstance(self.gamma, (int, float)) or not math.isfinite(self.gamma) or not (0.0 < self.gamma <= 1.0):
            raise SignalPolicyError(f"gamma must be in (0, 1], got {self.gamma!r}")

    def aggregate_subtree(
        self,
        own: EmissionOutput,
        children: Sequence[ChildAggregateInput],
    ) -> AggregationOutput:
        if not children:
            return AggregationOutput(effective_strength=own.base_strength)

        delta_max = self.s_max - self.s_base
        s0 = own.base_strength
        s0_floor = min(s0, self.s_base)
        q0 = min(1.0, max(0.0, s0 - self.s_base) / delta_max)

        active_qs: list[float] = []
        max_child_eff = 0.0
        for child in children:
            cs = child.effective_strength
            if cs > max_child_eff:
                max_child_eff = cs
            if cs > self.s_base:
                q_u = min(1.0, (cs - self.s_base) / delta_max)
                if q_u > 0.0:
                    active_qs.append(q_u)

        # Sort descending for strict permutation invariance and deterministic float reduction.
        active_qs.sort(reverse=True)
        quiet_prob = 1.0 - q0
        for q_u in active_qs:
            quiet_prob *= 1.0 - self.gamma * q_u
        q_eff = 1.0 - quiet_prob
        s_eff = min(self.s_max, max(0.0, s0_floor + delta_max * q_eff))

        return AggregationOutput(
            effective_strength=s_eff,
            summary_patch=MappingProxyType(
                {
                    "active_children": len(active_qs),
                    "subtree_peak": round(max_child_eff, 6),
                }
            ),
        )


# ---------------------------------------------------------------------------
# A1: Shortest-path exponential attenuation with cutoff
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExponentialAttenuationPolicy:
    """Default replaceable attenuation policy A(s, d) (A1: exponential decay + cutoff)."""

    decay: float = 0.60
    cutoff_threshold: float = 0.05

    def __post_init__(self) -> None:
        if isinstance(self.decay, bool) or not isinstance(self.decay, (int, float)) or not math.isfinite(self.decay) or not (0.0 < self.decay < 1.0):
            raise SignalPolicyError(f"decay must be in (0, 1), got {self.decay!r}")
        if (
            isinstance(self.cutoff_threshold, bool)
            or not isinstance(self.cutoff_threshold, (int, float))
            or not math.isfinite(self.cutoff_threshold)
            or self.cutoff_threshold <= 0.0
        ):
            raise SignalPolicyError(f"cutoff_threshold must be finite and > 0, got {self.cutoff_threshold!r}")

    def attenuate(self, source_strength: float, distance: int | float) -> float:
        if isinstance(source_strength, bool) or not isinstance(source_strength, (int, float)):
            raise SignalPolicyError(f"source_strength must be numeric, got {source_strength!r}")
        if isinstance(distance, bool) or not isinstance(distance, (int, float)):
            raise SignalPolicyError(f"distance must be numeric, got {distance!r}")
        if source_strength <= 0.0 or not math.isfinite(source_strength):
            return 0.0
        if math.isnan(distance) or distance < 0 or math.isinf(distance):
            return 0.0
        raw = float(source_strength) * (self.decay ** int(distance))
        if raw < self.cutoff_threshold:
            return 0.0
        return raw

    def max_hops(self, source_strength: float) -> int:
        if isinstance(source_strength, bool) or not isinstance(source_strength, (int, float)):
            raise SignalPolicyError(f"source_strength must be numeric, got {source_strength!r}")
        if not math.isfinite(source_strength) or source_strength < self.cutoff_threshold:
            return -1
        hops = int(math.floor(math.log(source_strength / self.cutoff_threshold) / math.log(1.0 / self.decay)))
        if hops < 0:
            hops = 0
        while hops >= 0 and self.attenuate(source_strength, hops) < self.cutoff_threshold:
            hops -= 1
        while self.attenuate(source_strength, hops + 1) >= self.cutoff_threshold:
            hops += 1
        return hops


def default_signal_field_strategy() -> SignalFieldStrategy:
    """Return the default replaceable signal-field strategy (E2 + G3 + A1)."""
    return SignalFieldStrategy(
        name="e2-g3-a1-default",
        version="1.0",
        emission=StateFeatureEmissionPolicy(),
        aggregation=ExcessNoisyOrAggregationPolicy(),
        attenuation=ExponentialAttenuationPolicy(),
        change_epsilon=1e-9,
    )

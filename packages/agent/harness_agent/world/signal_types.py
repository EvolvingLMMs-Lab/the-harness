"""Stable public signal-field contracts, replaceable policy protocols, and kernel validators.

This module defines the strategy-independent output contract (clauses 5.1-5.5) and
read-only strategy input views that intentionally omit object identifiers and observer
identities so symmetry (1.3) and observer-independence (5.3) are enforced by type shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from harness_agent.world.errors import SignalPolicyError

Scalar = str | int | float | bool | None

LOCAL_FIELD_CHANGED_EVENT = "local_field_changed"


def _is_valid_scalar(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _require_finite_non_negative(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SignalPolicyError(f"{label} must be a finite non-negative number, got {value!r}")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        raise SignalPolicyError(f"{label} must be finite and >= 0.0, got {value!r}")
    return numeric


def _freeze_summary(mapping: Mapping[str, Scalar] | None, *, label: str = "summary") -> Mapping[str, Scalar]:
    if mapping is None:
        return MappingProxyType({})
    if not isinstance(mapping, Mapping):
        raise SignalPolicyError(f"{label} must be a mapping, got {type(mapping).__name__}")
    frozen: dict[str, Scalar] = {}
    for key in sorted(mapping.keys()):
        if not isinstance(key, str) or not key:
            raise SignalPolicyError(f"{label} keys must be non-empty strings, got {key!r}")
        val = mapping[key]
        if not _is_valid_scalar(val):
            raise SignalPolicyError(f"{label}[{key!r}] must be a finite scalar, got {val!r}")
        frozen[key] = val
    return MappingProxyType(frozen)


def _freeze_readonly_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze_readonly_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_readonly_value(item) for item in value)
    return value


# ---------------------------------------------------------------------------
# 1. Stable public outputs (the only signal representation visible to callers)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SignalPayload:
    """Objective, observer-independent summary payload emitted by an object."""

    kind: str
    state: str
    revision: int
    digest: str
    summary: Mapping[str, Scalar] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind:
            raise SignalPolicyError(f"SignalPayload.kind must be a non-empty string, got {self.kind!r}")
        if not isinstance(self.state, str) or not self.state:
            raise SignalPolicyError(f"SignalPayload.state must be a non-empty string, got {self.state!r}")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 0:
            raise SignalPolicyError(f"SignalPayload.revision must be a non-negative int, got {self.revision!r}")
        if not isinstance(self.digest, str) or not self.digest:
            raise SignalPolicyError(f"SignalPayload.digest must be a non-empty string, got {self.digest!r}")
        object.__setattr__(self, "summary", _freeze_summary(self.summary, label="SignalPayload.summary"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "state": self.state,
            "revision": self.revision,
            "digest": self.digest,
            "summary": dict(self.summary),
        }


@dataclass(frozen=True)
class SignalEntry:
    """Single source object's received signal entry at a location (strictly > 0)."""

    source_id: str
    received_strength: float
    payload: SignalPayload

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id:
            raise SignalPolicyError(f"SignalEntry.source_id must be a non-empty string, got {self.source_id!r}")
        strength = _require_finite_non_negative(self.received_strength, label="SignalEntry.received_strength")
        if strength <= 0.0:
            raise SignalPolicyError(f"SignalEntry.received_strength must be > 0, got {strength!r}")
        if not isinstance(self.payload, SignalPayload):
            raise SignalPolicyError("SignalEntry.payload must be a SignalPayload instance")
        object.__setattr__(self, "received_strength", strength)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "received_strength": self.received_strength,
            "payload": self.payload.to_dict(),
        }


@dataclass(frozen=True)
class LocalField:
    """Objective local field Field(p) observed at a single location vertex p."""

    location: str | None
    entries: Mapping[str, SignalEntry] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if self.location is not None and (not isinstance(self.location, str) or not self.location):
            raise SignalPolicyError(f"LocalField.location must be None or non-empty string, got {self.location!r}")
        if not isinstance(self.entries, Mapping):
            raise SignalPolicyError("LocalField.entries must be a mapping")
        cleaned: dict[str, SignalEntry] = {}
        for source_id in sorted(self.entries.keys()):
            entry = self.entries[source_id]
            if not isinstance(entry, SignalEntry):
                raise SignalPolicyError(f"LocalField.entries[{source_id!r}] must be a SignalEntry")
            if entry.source_id != source_id:
                raise SignalPolicyError(
                    f"LocalField entry key {source_id!r} mismatches entry.source_id {entry.source_id!r}"
                )
            cleaned[source_id] = entry
        object.__setattr__(self, "entries", MappingProxyType(cleaned))

    def get(self, source_id: str) -> SignalEntry | None:
        return self.entries.get(source_id)

    def sorted_entries(self) -> tuple[SignalEntry, ...]:
        return tuple(
            sorted(
                self.entries.values(),
                key=lambda entry: (-entry.received_strength, entry.source_id),
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "location": self.location,
            "entries": {entry.source_id: entry.to_dict() for entry in self.sorted_entries()},
        }


@dataclass(frozen=True)
class FieldDelta:
    """Edge-triggered difference between consecutive observed local fields for a subscriber."""

    location: str | None
    previous_location: str | None
    moved: bool
    added: tuple[SignalEntry, ...] = ()
    updated: tuple[SignalEntry, ...] = ()
    removed: tuple[str, ...] = ()

    def is_empty(self) -> bool:
        return not (self.moved or self.added or self.updated or self.removed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "location": self.location,
            "previous_location": self.previous_location,
            "moved": self.moved,
            "added": [entry.to_dict() for entry in self.added],
            "updated": [entry.to_dict() for entry in self.updated],
            "removed": list(self.removed),
        }


# ---------------------------------------------------------------------------
# 2. Read-only strategy input views (id-free & observer-free by construction)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KernelObjectMeta:
    """Kernel-maintained structural metadata passed to emission policies (no object_id/name/path)."""

    revision: int
    child_count: int
    link_count: int
    program_count: int


@dataclass(frozen=True)
class ObjectReadView:
    """Immutable, identity-free view of an object for emission computation."""

    storage: Mapping[str, Any]
    meta: KernelObjectMeta

    def __post_init__(self) -> None:
        if not isinstance(self.storage, Mapping):
            raise SignalPolicyError("ObjectReadView.storage must be a mapping")
        if not isinstance(self.meta, KernelObjectMeta):
            raise SignalPolicyError("ObjectReadView.meta must be a KernelObjectMeta")
        object.__setattr__(self, "storage", _freeze_readonly_value(self.storage))


@dataclass(frozen=True)
class EmissionOutput:
    """Result of E(o): base emission strength s_0 >= 0 and objective payload."""

    base_strength: float
    payload: SignalPayload


@dataclass(frozen=True)
class ChildAggregateInput:
    """Identity-free child summary input for container subtree aggregation G."""

    effective_strength: float


@dataclass(frozen=True)
class AggregationOutput:
    """Result of G(own, children): container effective strength and optional summary patch."""

    effective_strength: float
    summary_patch: Mapping[str, Scalar] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "summary_patch",
            _freeze_summary(self.summary_patch, label="AggregationOutput.summary_patch"),
        )


# ---------------------------------------------------------------------------
# 3. Orthogonal replaceable strategy protocols (clause 5.5)
# ---------------------------------------------------------------------------


@runtime_checkable
class EmissionPolicy(Protocol):
    """Replaceable emission function E(o) -> (s_0 >= 0, payload)."""

    def compute_emission(self, view: ObjectReadView) -> EmissionOutput: ...


@runtime_checkable
class AggregationPolicy(Protocol):
    """Replaceable container subtree aggregation function G(own, children) -> s_eff >= 0."""

    def aggregate_subtree(
        self,
        own: EmissionOutput,
        children: Sequence[ChildAggregateInput],
    ) -> AggregationOutput: ...


@runtime_checkable
class AttenuationPolicy(Protocol):
    """Replaceable shortest-path attenuation function A(s, d) with cutoff threshold."""

    @property
    def cutoff_threshold(self) -> float: ...

    def attenuate(self, source_strength: float, distance: int | float) -> float: ...

    def max_hops(self, source_strength: float) -> int: ...


@dataclass(frozen=True)
class SignalFieldStrategy:
    """Complete replaceable signal-field strategy bundle (E, G, A)."""

    name: str
    version: str
    emission: EmissionPolicy
    aggregation: AggregationPolicy
    attenuation: AttenuationPolicy
    change_epsilon: float = 1e-9


# ---------------------------------------------------------------------------
# 4. Kernel invariant defense validators
# ---------------------------------------------------------------------------


def validate_emission_output(output: Any) -> EmissionOutput:
    """Validate that E(o) returned a valid EmissionOutput with finite s_0 >= 0."""
    if not isinstance(output, EmissionOutput):
        raise SignalPolicyError(f"EmissionPolicy must return EmissionOutput, got {type(output).__name__}")
    strength = _require_finite_non_negative(output.base_strength, label="EmissionOutput.base_strength")
    if not isinstance(output.payload, SignalPayload):
        raise SignalPolicyError("EmissionOutput.payload must be a SignalPayload instance")
    if strength == output.base_strength and type(output.base_strength) is float:
        return output
    return EmissionOutput(base_strength=strength, payload=output.payload)


def validate_aggregation_output(output: Any) -> AggregationOutput:
    """Validate that G returned a valid AggregationOutput with finite s_eff >= 0."""
    if not isinstance(output, AggregationOutput):
        raise SignalPolicyError(f"AggregationPolicy must return AggregationOutput, got {type(output).__name__}")
    strength = _require_finite_non_negative(output.effective_strength, label="AggregationOutput.effective_strength")
    patch = _freeze_summary(output.summary_patch, label="AggregationOutput.summary_patch")
    if strength == output.effective_strength and type(output.effective_strength) is float:
        return output
    return AggregationOutput(effective_strength=strength, summary_patch=patch)


def validate_attenuated_strength(value: Any, cutoff_threshold: float) -> float:
    """Validate that A(s, d) is finite, >= 0, and never returns a non-zero value below cutoff."""
    strength = _require_finite_non_negative(value, label="AttenuationPolicy.attenuate")
    if 0.0 < strength < cutoff_threshold:
        raise SignalPolicyError(
            f"AttenuationPolicy returned {strength!r} in (0, cutoff_threshold={cutoff_threshold!r}); "
            "values below cutoff must be clamped to 0.0"
        )
    return strength


def validate_max_hops(policy: AttenuationPolicy, source_strength: float) -> int:
    """Validate max_hops(s) consistency with attenuate(s, max_hops(s) + 1) == 0."""
    strength = _require_finite_non_negative(source_strength, label="source_strength")
    cutoff = _require_finite_non_negative(policy.cutoff_threshold, label="cutoff_threshold")
    if cutoff <= 0.0:
        raise SignalPolicyError(f"cutoff_threshold must be > 0.0, got {cutoff!r}")
    hops = policy.max_hops(strength)
    if isinstance(hops, bool) or not isinstance(hops, int) or hops < -1:
        raise SignalPolicyError(f"AttenuationPolicy.max_hops({strength!r}) must return an int >= -1, got {hops!r}")
    if strength >= cutoff:
        s0 = validate_attenuated_strength(policy.attenuate(strength, 0), cutoff)
        if hops < 0 and s0 > 0.0:
            raise SignalPolicyError(
                f"AttenuationPolicy.max_hops({strength!r}) returned {hops}, but attenuate({strength!r}, 0) = {s0!r} > 0"
            )
        after = validate_attenuated_strength(policy.attenuate(strength, hops + 1), cutoff)
        if after > 0.0:
            raise SignalPolicyError(
                f"AttenuationPolicy.attenuate({strength!r}, max_hops+1={hops + 1}) returned {after!r} > 0"
            )
    return hops


def validate_strategy(strategy: Any) -> SignalFieldStrategy:
    """Validate strategy structure, thresholds, and basic attenuation boundary invariants."""
    if not isinstance(strategy, SignalFieldStrategy):
        raise SignalPolicyError(f"signal_strategy must be a SignalFieldStrategy, got {type(strategy).__name__}")
    if not isinstance(strategy.name, str) or not strategy.name.strip():
        raise SignalPolicyError("SignalFieldStrategy.name must be a non-empty string")
    if not isinstance(strategy.version, str) or not strategy.version.strip():
        raise SignalPolicyError("SignalFieldStrategy.version must be a non-empty string")
    if not isinstance(strategy.emission, EmissionPolicy):
        raise SignalPolicyError("SignalFieldStrategy.emission must implement EmissionPolicy")
    if not isinstance(strategy.aggregation, AggregationPolicy):
        raise SignalPolicyError("SignalFieldStrategy.aggregation must implement AggregationPolicy")
    if not isinstance(strategy.attenuation, AttenuationPolicy):
        raise SignalPolicyError("SignalFieldStrategy.attenuation must implement AttenuationPolicy")

    cutoff = _require_finite_non_negative(strategy.attenuation.cutoff_threshold, label="cutoff_threshold")
    if cutoff <= 0.0:
        raise SignalPolicyError(f"AttenuationPolicy.cutoff_threshold must be > 0, got {cutoff!r}")
    _require_finite_non_negative(strategy.change_epsilon, label="change_epsilon")

    # Verify attenuation boundary invariants on neutral probes.
    zero_val = validate_attenuated_strength(strategy.attenuation.attenuate(0.0, 0), cutoff)
    if zero_val != 0.0:
        raise SignalPolicyError(f"attenuate(0.0, 0) must return 0.0, got {zero_val!r}")

    probe = max(1.0, cutoff * 2.0)
    inf_val = validate_attenuated_strength(strategy.attenuation.attenuate(probe, math.inf), cutoff)
    if inf_val != 0.0:
        raise SignalPolicyError(f"attenuate({probe!r}, inf) must return 0.0, got {inf_val!r}")

    zero_hops = strategy.attenuation.max_hops(0.0)
    if isinstance(zero_hops, bool) or not isinstance(zero_hops, int) or zero_hops < -1:
        raise SignalPolicyError(f"max_hops(0.0) must return int >= -1, got {zero_hops!r}")

    at_zero = validate_attenuated_strength(strategy.attenuation.attenuate(probe, 0), cutoff)
    if abs(at_zero - probe) > 1e-9:
        raise SignalPolicyError(f"attenuate({probe!r}, 0) must equal {probe!r}, got {at_zero!r}")

    validate_max_hops(strategy.attenuation, cutoff)
    validate_max_hops(strategy.attenuation, probe)
    return strategy

"""Tree-First execution loop, self-maintenance plane, and 0-LLM 5-atomic-basis engine (M4B).

Implements Ghost Bot v2 Axiom 1 over real ``WorldKernel``, ``OpenObjectRegistry``,
``CognitiveDynamics``, and ``EvolutionSettler`` with zero external dependencies:

1. ``passive_exposure``: clock-driven expiry and derived exposure cursor ingestion.
2. ``zero_llm_inertia``: 0-LLM Behavior Tree rule competition via ``CognitiveDynamics``.
3. ``symmetric_ripple_and_self_obs``: symmetric ``refs -> stale`` / ``exposed`` ripples
   and closed-loop self-observation writeback ``s_t(e_i) <= obs_i(s_t)``.
4. ``outcome_attribution_and_fatigue``: local branch fatigue rotation and objective
   ``y_k in {0, 1}`` causal-chain slow-weight reinforcement.
5. ``reflexive_evolution_and_frontier``: reversible path absorption into ``S_t``,
   counterexample condition splitting, and persistently negative soft-leaf pruning.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

from harness_agent.places.open_objects import (
    CAP_TOKENS,
    ActionSpec,
    OpenObjectRegistry,
    OpenObjectSpec,
    is_visible_to,
)
from harness_agent.places.world_kernel import PUBLIC_VIS, Entity, WorldKernel
from harness_agent.tree.dynamics import (
    DEFAULT_TAU_ACTIVATION,
    DEFAULT_TAU_FATIGUE,
    MIN_CAPACITY_RATE,
    SLOW_WEIGHT_MAX,
    SLOW_WEIGHT_MIN,
    CapacityState,
    CognitiveDynamics,
    EquilibriumState,
    NodeDynamicsState,
)
from harness_agent.tree.settlement import EvolutionSettler, PendingWake

WORLD_LOOP_SCHEMA = "world-loop-v2"

RULE_ACTION_KINDS: frozenset[str] = frozenset({"invoke_object", "diy_primitive", "wake_model"})
RECEIPT_PATHS: frozenset[str] = frozenset({"tree_zero_llm", "model_fallback", "blocked", "dormant"})
DIY_PRIMITIVE_OPS: frozenset[str] = frozenset(
    {"create", "test", "mount", "compose", "unmount", "create_test_mount"}
)

_VOLATILE_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "version",
        "updated_at",
        "expires_at",
        "exposure",
        "refs",
        "stale_refs",
    }
)

_VOLATILE_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "exposed",
        "stale_refs",
        "expired_at",
        "conflict",
        "refusal",
        "boundary_refusals",
        "load",
        "load_at",
        "busy",
        "budget",
        "asleep",
        "fatigue",
        "self_obs",
    }
)

_BOUNDARY_ERROR_CODES: frozenset[str] = frozenset(
    {
        "capability_escalation",
        "action_effect_exceeds_object_cap",
        "visibility_escalation",
        "boundary_denied",
        "source_access_denied",
        "invalid_allowed_cap",
        "kernel_create_refused",
        "kernel_remove_refused",
        "kernel_action_refused",
    }
)


def _strict_eq(left: Any, right: Any) -> bool:
    """Compare JSON scalars/containers without conflating ``bool`` and ``int``."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_strict_eq(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left.keys()) != set(right.keys()):
            return False
        return all(_strict_eq(left[k], right[k]) for k in left)
    return left == right


def _strict_in(item: Any, container: Iterable[Any]) -> bool:
    return any(_strict_eq(item, elem) for elem in container)


def _is_real_number(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val))


def _lookup_path(data: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    """Resolve a direct key or dotted field path inside nested mappings."""
    if not isinstance(data, Mapping):
        return False, None
    if path in data:
        return True, data[path]
    if "." not in path:
        return False, None
    cur: Any = data
    for part in path.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _is_operator_dict(spec: Any) -> bool:
    return isinstance(spec, Mapping) and bool(spec) and all(
        isinstance(k, str) and k.startswith("$") for k in spec
    )


def _match_field_spec(found: bool, actual: Any, expected: Any) -> bool:
    if _is_operator_dict(expected):
        for op, target in expected.items():
            if op == "$exists":
                if bool(target) != found:
                    return False
            elif op == "$eq":
                if not found or not _strict_eq(actual, target):
                    return False
            elif op == "$ne":
                if found and _strict_eq(actual, target):
                    return False
            elif op == "$in":
                if not isinstance(target, (list, tuple, set, frozenset)):
                    return False
                if not found or not _strict_in(actual, target):
                    return False
            elif op == "$nin":
                if not isinstance(target, (list, tuple, set, frozenset)):
                    return False
                if found and _strict_in(actual, target):
                    return False
            elif op == "$gt":
                if not found or not (_is_real_number(actual) and _is_real_number(target)):
                    return False
                if not (float(actual) > float(target)):
                    return False
            elif op == "$gte":
                if not found or not (_is_real_number(actual) and _is_real_number(target)):
                    return False
                if not (float(actual) >= float(target)):
                    return False
            elif op == "$lt":
                if not found or not (_is_real_number(actual) and _is_real_number(target)):
                    return False
                if not (float(actual) < float(target)):
                    return False
            elif op == "$lte":
                if not found or not (_is_real_number(actual) and _is_real_number(target)):
                    return False
                if not (float(actual) <= float(target)):
                    return False
            elif op == "$not":
                if _match_field_spec(found, actual, target):
                    return False
            else:
                return False
        return True

    if isinstance(expected, Mapping):
        if not found or not isinstance(actual, Mapping):
            return False
        return _match_predicate(expected, actual)

    return found and _strict_eq(actual, expected)


def _match_predicate(predicate: Mapping[str, Any], event: Mapping[str, Any]) -> bool:
    """Evaluate a declarative ``TreeRule.match`` predicate over ``event``."""
    if not isinstance(predicate, Mapping) or not isinstance(event, Mapping):
        return False
    for key, spec in predicate.items():
        if key == "$all":
            if not isinstance(spec, (list, tuple)):
                return False
            if not all(isinstance(sub, Mapping) and _match_predicate(sub, event) for sub in spec):
                return False
        elif key == "$any":
            if not isinstance(spec, (list, tuple)) or not spec:
                return False
            if not any(isinstance(sub, Mapping) and _match_predicate(sub, event) for sub in spec):
                return False
        elif key == "$not":
            if not isinstance(spec, Mapping) or _match_predicate(spec, event):
                return False
        else:
            found, actual = _lookup_path(event, str(key))
            if not _match_field_spec(found, actual, spec):
                return False
    return True


class _UnresolvedSentinel:
    """Sentinel marking an unresolved dynamic ``$from_event`` binding."""


_UNRESOLVED = _UnresolvedSentinel()

_PRIMARY_ID_FIELDS: tuple[str, ...] = (
    "id",
    "item_id",
    "post_id",
    "ticket_id",
    "cid",
    "seq",
    "name",
    "key",
)
_STATUS_WHERE_KEYS: frozenset[str] = frozenset(
    {"status", "state", "phase", "stage", "disposition", "resolution"}
)
_HOUSEKEEPING_PAYLOAD_KEYS: frozenset[str] = frozenset({"exposed", "fatigue", "self_obs"})
_DISCRIMINATOR_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {"topic", "category", "channel", "event_type", "mode"}
)


def _is_scalar_id(val: Any) -> bool:
    return (
        not isinstance(val, bool)
        and isinstance(val, (str, int))
        and (not isinstance(val, str) or val != "")
    )


def _id_token(val: Any) -> tuple[type, Any]:
    return (type(val), val)


def _contains_unresolved(val: Any) -> bool:
    if val is _UNRESOLVED:
        return True
    if isinstance(val, Mapping):
        return any(_contains_unresolved(v) for v in val.values())
    if isinstance(val, (list, tuple)):
        return any(_contains_unresolved(v) for v in val)
    return False


def _detect_dict_id_field(
    items: Sequence[Mapping[str, Any]],
    preferred_key: str = "",
) -> str | None:
    dict_items = [it for it in items if isinstance(it, Mapping)]
    if not dict_items:
        return None
    order: list[str] = []
    if preferred_key:
        order.append(preferred_key)
    for cand in _PRIMARY_ID_FIELDS:
        if cand not in order:
            order.append(cand)
    for field_name in order:
        if all(field_name in it and _is_scalar_id(it[field_name]) for it in dict_items):
            return field_name
    for field_name in order:
        if any(field_name in it and _is_scalar_id(it[field_name]) for it in dict_items):
            return field_name
    return None


def _compute_changed_ids_for_collection(
    prev_payload: Mapping[str, Any] | None,
    curr_payload: Mapping[str, Any],
    rel_path: str,
    *,
    kind: str,
    field: str | None,
) -> set[tuple[type, Any]] | None:
    if not isinstance(prev_payload, Mapping):
        return None
    prev_found, prev_coll = (
        _lookup_path(prev_payload, rel_path) if rel_path else (True, prev_payload)
    )
    curr_found, curr_coll = (
        _lookup_path(curr_payload, rel_path) if rel_path else (True, curr_payload)
    )
    if not curr_found:
        return set()

    changed: set[tuple[type, Any]] = set()
    if kind == "dict_keys":
        if not isinstance(curr_coll, Mapping):
            return set()
        prev_map = prev_coll if (prev_found and isinstance(prev_coll, Mapping)) else {}
        for k, v in curr_coll.items():
            cid = v.get(field) if (field and isinstance(v, Mapping)) else k
            if not _is_scalar_id(cid):
                continue
            if k not in prev_map or not _strict_eq(prev_map[k], v):
                changed.add(_id_token(cid))
        return changed

    if not isinstance(curr_coll, (list, tuple)):
        return set()
    prev_list = list(prev_coll) if (prev_found and isinstance(prev_coll, (list, tuple))) else []

    if field is not None:
        prev_by_id: dict[tuple[type, Any], list[Mapping[str, Any]]] = {}
        for p_it in prev_list:
            if isinstance(p_it, Mapping) and field in p_it and _is_scalar_id(p_it[field]):
                prev_by_id.setdefault(_id_token(p_it[field]), []).append(p_it)
        for c_it in curr_coll:
            if not isinstance(c_it, Mapping) or field not in c_it or not _is_scalar_id(c_it[field]):
                continue
            tok = _id_token(c_it[field])
            prev_matches = prev_by_id.get(tok)
            if not prev_matches or not any(_strict_eq(pm, c_it) for pm in prev_matches):
                changed.add(tok)
        return changed

    prev_counts: dict[tuple[type, Any], int] = {}
    for p_it in prev_list:
        if _is_scalar_id(p_it):
            tok = _id_token(p_it)
            prev_counts[tok] = prev_counts.get(tok, 0) + 1
    for c_it in curr_coll:
        if not _is_scalar_id(c_it):
            continue
        tok = _id_token(c_it)
        rem = prev_counts.get(tok, 0)
        if rem > 0:
            prev_counts[tok] = rem - 1
        else:
            changed.add(tok)
    return changed


def _resolve_collection_selector(
    spec: Mapping[str, Any],
    event: Mapping[str, Any],
    *,
    prev_payload: Mapping[str, Any] | None = None,
) -> Any:
    src_path = str(
        spec.get("source") or spec.get("list") or spec.get("dict_keys") or ""
    ).strip()
    if not src_path:
        return _UNRESOLVED
    kind = str(
        spec.get("kind")
        or ("dict_keys" if ("dict_keys" in spec and "list" not in spec) else "list")
    )
    found_src, raw_coll = _lookup_path(event, src_path)
    if not found_src:
        return _UNRESOLVED

    excluded: set[tuple[type, Any]] = set()
    not_in_path = spec.get("not_in")
    if isinstance(not_in_path, str) and not_in_path.strip():
        found_ex, raw_ex = _lookup_path(event, not_in_path.strip())
        if found_ex:
            if isinstance(raw_ex, Mapping):
                for ek in raw_ex:
                    if _is_scalar_id(ek):
                        excluded.add(_id_token(ek))
            elif isinstance(raw_ex, (list, tuple, set, frozenset)):
                for ev_item in raw_ex:
                    if _is_scalar_id(ev_item):
                        excluded.add(_id_token(ev_item))

    where_spec = spec.get("where") if isinstance(spec.get("where"), Mapping) else None
    field_name = str(spec["field"]) if spec.get("field") is not None else None

    candidates: list[Any] = []
    if kind == "dict_keys":
        if not isinstance(raw_coll, Mapping):
            return _UNRESOLVED
        for k, v in raw_coll.items():
            if where_spec is not None and (
                not isinstance(v, Mapping) or not _match_predicate(where_spec, v)
            ):
                continue
            cid = v.get(field_name) if (field_name and isinstance(v, Mapping)) else k
            if _is_scalar_id(cid) and _id_token(cid) in excluded:
                continue
            candidates.append(deepcopy(cid))
    else:
        if not isinstance(raw_coll, (list, tuple)):
            return _UNRESOLVED
        for item in raw_coll:
            if where_spec is not None and (
                not isinstance(item, Mapping) or not _match_predicate(where_spec, item)
            ):
                continue
            if field_name is not None:
                if not isinstance(item, Mapping) or field_name not in item:
                    continue
                cid = item[field_name]
            else:
                cid = item
            if _is_scalar_id(cid) and _id_token(cid) in excluded:
                continue
            candidates.append(deepcopy(cid))

    if not candidates:
        return _UNRESOLVED

    prefer_changed = bool(spec.get("prefer_event_changed", True))
    require_changed = bool(spec.get("require_event_changed", False))
    payload = event.get("payload")
    if src_path.startswith("payload.") and isinstance(payload, Mapping):
        rel_path = src_path[len("payload."):]
        changed_tokens = _compute_changed_ids_for_collection(
            prev_payload,
            payload,
            rel_path,
            kind=kind,
            field=field_name,
        )
        if changed_tokens is not None:
            delta_candidates = [
                c for c in candidates if _is_scalar_id(c) and _id_token(c) in changed_tokens
            ]
            if require_changed:
                if not delta_candidates:
                    return _UNRESOLVED
                candidates = delta_candidates
            elif prefer_changed and delta_candidates:
                candidates = delta_candidates

    pick = str(spec.get("pick") or "first")
    return candidates[-1] if pick == "last" else candidates[0]


_MAX_BURST_DRAIN_PER_OBJECT = 8
_COLLECTION_SELECTOR_KEYS: frozenset[str] = frozenset(
    {
        "not_in",
        "where",
        "pick",
        "prefer_event_changed",
        "require_event_changed",
        "source",
        "list",
        "dict_keys",
    }
)


def _template_has_collection_selector(template: Any) -> bool:
    if isinstance(template, Mapping):
        fe = template.get("$from_event")
        if isinstance(fe, Mapping) and any(k in fe for k in _COLLECTION_SELECTOR_KEYS):
            return True
        return any(_template_has_collection_selector(v) for v in template.values())
    if isinstance(template, (list, tuple)):
        return any(_template_has_collection_selector(item) for item in template)
    return False


def _render_template_value(
    template: Any,
    event: Mapping[str, Any],
    *,
    prev_payload: Mapping[str, Any] | None = None,
    strict: bool = False,
) -> Any:
    """Render literal and event-extracted dynamic arguments from ``args_template``."""
    if isinstance(template, Mapping):
        if "$literal" in template and len(template) == 1:
            return deepcopy(template["$literal"])
        if "$from_event" in template and set(template.keys()) <= {"$from_event", "default"}:
            fe_spec = template["$from_event"]
            if isinstance(fe_spec, Mapping):
                resolved = _resolve_collection_selector(
                    fe_spec, event, prev_payload=prev_payload
                )
                if resolved is not _UNRESOLVED:
                    return resolved
            else:
                path = str(fe_spec)
                found, val = _lookup_path(event, path)
                if found:
                    return deepcopy(val)
            if "default" in template:
                return deepcopy(template["default"])
            return _UNRESOLVED if strict else None
        return {
            str(k): _render_template_value(
                v, event, prev_payload=prev_payload, strict=strict
            )
            for k, v in template.items()
        }
    if isinstance(template, list):
        return [
            _render_template_value(item, event, prev_payload=prev_payload, strict=strict)
            for item in template
        ]
    if isinstance(template, tuple):
        return [
            _render_template_value(item, event, prev_payload=prev_payload, strict=strict)
            for item in template
        ]
    if isinstance(template, str) and template.startswith("$event."):
        path = template[len("$event."):]
        found, val = _lookup_path(event, path)
        if found:
            return deepcopy(val)
        return _UNRESOLVED if strict else None
    return deepcopy(template)


def _json_clone(data: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(dict(data), allow_nan=False))


@dataclass(frozen=True)
class AtomicBasisFlags:
    """Five orthogonal boolean switches controlling the minimal unified world loop."""

    passive_exposure: bool = True
    zero_llm_inertia: bool = True
    symmetric_ripple_and_self_obs: bool = True
    outcome_attribution_and_fatigue: bool = True
    reflexive_evolution_and_frontier: bool = True

    def to_dict(self) -> dict[str, bool]:
        return {
            "passive_exposure": bool(self.passive_exposure),
            "zero_llm_inertia": bool(self.zero_llm_inertia),
            "symmetric_ripple_and_self_obs": bool(self.symmetric_ripple_and_self_obs),
            "outcome_attribution_and_fatigue": bool(self.outcome_attribution_and_fatigue),
            "reflexive_evolution_and_frontier": bool(self.reflexive_evolution_and_frontier),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> AtomicBasisFlags:
        if not isinstance(raw, Mapping):
            raise TypeError("AtomicBasisFlags.from_dict expects a mapping")
        return cls(
            passive_exposure=bool(raw.get("passive_exposure", True)),
            zero_llm_inertia=bool(raw.get("zero_llm_inertia", True)),
            symmetric_ripple_and_self_obs=bool(raw.get("symmetric_ripple_and_self_obs", True)),
            outcome_attribution_and_fatigue=bool(raw.get("outcome_attribution_and_fatigue", True)),
            reflexive_evolution_and_frontier=bool(raw.get("reflexive_evolution_and_frontier", True)),
        )


@dataclass(frozen=True)
class TreeRule:
    """Declarative Behavior Tree rule operating over normalized world exposure/gap events."""

    node_id: str
    match: dict[str, Any] = field(default_factory=dict)
    action_kind: str = "invoke_object"
    target_object_id: str = ""
    action_name: str = ""
    args_template: dict[str, Any] = field(default_factory=dict)
    soft: bool = True
    enabled: bool = True
    negative_streak: int = 0

    def __post_init__(self) -> None:
        clean_id = str(self.node_id or "").strip()
        if not clean_id:
            raise ValueError("TreeRule.node_id must be a non-empty string")
        kind = str(self.action_kind or "").strip()
        if kind not in RULE_ACTION_KINDS:
            raise ValueError(f"TreeRule.action_kind must be one of {sorted(RULE_ACTION_KINDS)}")
        if not isinstance(self.match, Mapping):
            raise TypeError("TreeRule.match must be a mapping")
        if not isinstance(self.args_template, Mapping):
            raise TypeError("TreeRule.args_template must be a mapping")
        object.__setattr__(self, "node_id", clean_id)
        object.__setattr__(self, "action_kind", kind)
        object.__setattr__(self, "target_object_id", str(self.target_object_id or ""))
        object.__setattr__(self, "action_name", str(self.action_name or ""))
        object.__setattr__(self, "match", _json_clone(self.match))
        object.__setattr__(self, "args_template", _json_clone(self.args_template))
        object.__setattr__(self, "soft", bool(self.soft))
        object.__setattr__(self, "enabled", bool(self.enabled))
        object.__setattr__(self, "negative_streak", max(0, int(self.negative_streak)))

    def matches(self, event: Mapping[str, Any]) -> bool:
        return _match_predicate(self.match, event)

    def render_args(self, event: Mapping[str, Any]) -> dict[str, Any]:
        rendered = _render_template_value(self.args_template, event, strict=False)
        return dict(rendered) if isinstance(rendered, Mapping) else {}

    def _render_args_checked(
        self,
        event: Mapping[str, Any],
        *,
        prev_payload: Mapping[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        rendered = _render_template_value(
            self.args_template,
            event,
            prev_payload=prev_payload,
            strict=True,
        )
        if _contains_unresolved(rendered):
            return False, {}
        return True, (dict(rendered) if isinstance(rendered, Mapping) else {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "match": deepcopy(self.match),
            "action_kind": self.action_kind,
            "target_object_id": self.target_object_id,
            "action_name": self.action_name,
            "args_template": deepcopy(self.args_template),
            "soft": self.soft,
            "enabled": self.enabled,
            "negative_streak": self.negative_streak,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> TreeRule:
        if not isinstance(raw, Mapping):
            raise TypeError("TreeRule.from_dict expects a mapping")
        return cls(
            node_id=str(raw.get("node_id", "")),
            match=dict(raw.get("match") or {}),
            action_kind=str(raw.get("action_kind", "invoke_object")),
            target_object_id=str(raw.get("target_object_id", "")),
            action_name=str(raw.get("action_name", "")),
            args_template=dict(raw.get("args_template") or {}),
            soft=bool(raw.get("soft", True)),
            enabled=bool(raw.get("enabled", True)),
            negative_streak=max(0, int(raw.get("negative_streak", 0))),
        )


@dataclass(frozen=True)
class StepReceipt:
    """Immutable audit receipt produced for one processed exposure/situation ``x``."""

    agent_id: str
    event: dict[str, Any]
    path: str
    node_id: str
    llm_calls: int
    y_k: int
    net_reward: float
    world_version_before: int
    world_version_after: int
    absorbed_node_id: str | None = None
    split_node_ids: tuple[str, ...] = ()
    pruned_node_ids: tuple[str, ...] = ()
    result: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.path not in RECEIPT_PATHS:
            raise ValueError(f"StepReceipt.path must be one of {sorted(RECEIPT_PATHS)}")
        object.__setattr__(self, "agent_id", str(self.agent_id))
        object.__setattr__(self, "event", _json_clone(self.event))
        object.__setattr__(self, "node_id", str(self.node_id))
        object.__setattr__(self, "llm_calls", max(0, int(self.llm_calls)))
        object.__setattr__(self, "y_k", 1 if bool(self.y_k) else 0)
        object.__setattr__(self, "net_reward", float(self.net_reward))
        object.__setattr__(self, "world_version_before", int(self.world_version_before))
        object.__setattr__(self, "world_version_after", int(self.world_version_after))
        object.__setattr__(
            self,
            "absorbed_node_id",
            None if self.absorbed_node_id is None else str(self.absorbed_node_id),
        )
        object.__setattr__(self, "split_node_ids", tuple(str(x) for x in self.split_node_ids))
        object.__setattr__(self, "pruned_node_ids", tuple(str(x) for x in self.pruned_node_ids))
        object.__setattr__(self, "result", _json_clone(self.result))

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "event": deepcopy(self.event),
            "path": self.path,
            "node_id": self.node_id,
            "llm_calls": self.llm_calls,
            "y_k": self.y_k,
            "net_reward": self.net_reward,
            "world_version_before": self.world_version_before,
            "world_version_after": self.world_version_after,
            "absorbed_node_id": self.absorbed_node_id,
            "split_node_ids": list(self.split_node_ids),
            "pruned_node_ids": list(self.pruned_node_ids),
            "result": deepcopy(self.result),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> StepReceipt:
        if not isinstance(raw, Mapping):
            raise TypeError("StepReceipt.from_dict expects a mapping")
        return cls(
            agent_id=str(raw["agent_id"]),
            event=dict(raw.get("event") or {}),
            path=str(raw["path"]),
            node_id=str(raw.get("node_id", "")),
            llm_calls=int(raw.get("llm_calls", 0)),
            y_k=int(raw.get("y_k", 0)),
            net_reward=float(raw.get("net_reward", 0.0)),
            world_version_before=int(raw.get("world_version_before", 0)),
            world_version_after=int(raw.get("world_version_after", 0)),
            absorbed_node_id=(
                None if raw.get("absorbed_node_id") is None else str(raw["absorbed_node_id"])
            ),
            split_node_ids=tuple(str(x) for x in (raw.get("split_node_ids") or ())),
            pruned_node_ids=tuple(str(x) for x in (raw.get("pruned_node_ids") or ())),
            result=dict(raw.get("result") or {}),
        )


def _serialize_dynamics(dynamics: CognitiveDynamics) -> dict[str, Any]:
    """Export complete ``CognitiveDynamics`` in-memory state to a JSON-safe mapping."""
    with dynamics._lock:
        return {
            "states": {
                name: {
                    "slow_weight": float(st.slow_weight),
                    "fast_activation": float(st.fast_activation),
                    "fatigue": float(st.fatigue),
                    "updated_at": float(st.updated_at),
                    "tau_activation": float(st.tau_activation),
                    "tau_fatigue": float(st.tau_fatigue),
                    "fire_count": int(st.fire_count),
                }
                for name, st in sorted(dynamics._states.items())
            },
            "edges": {
                src: {dst: float(w) for dst, w in sorted(nbrs.items())}
                for src, nbrs in sorted(dynamics._edges.items())
                if nbrs
            },
            "incumbents": dict(sorted(dynamics._incumbents.items())),
            "recent_fires": [[str(n), float(t)] for n, t in dynamics._recent_fires],
            "equilibrium": {
                "wake_rate": float(dynamics._eq.wake_rate),
                "threshold": float(dynamics._eq.threshold),
                "updated_at": float(dynamics._eq.updated_at),
                "wake_count": int(dynamics._eq.wake_count),
            },
            "capacity": {
                "mean_turn_seconds": float(dynamics._cap.mean_turn_seconds),
                "turn_samples": int(dynamics._cap.turn_samples),
                "mean_cost_usd": float(dynamics._cap.mean_cost_usd),
                "cost_samples": int(dynamics._cap.cost_samples),
                "budget_rate": dynamics._cap.budget_rate,
                "calls_rate": dynamics._cap.calls_rate,
                "aimd_rate": dynamics._cap.aimd_rate,
                "aimd_updated_at": float(dynamics._cap.aimd_updated_at),
                "aimd_congestion_at": float(dynamics._cap.aimd_congestion_at),
                "congestion_count": int(dynamics._cap.congestion_count),
                "fixed_rate": dynamics._cap.fixed_rate,
            },
            "passive_nodes": sorted(dynamics.passive_nodes),
            "tau_weight_recovery": float(dynamics.tau_weight_recovery),
        }


def _restore_dynamics(dynamics: CognitiveDynamics, raw: Mapping[str, Any]) -> None:
    """Restore ``CognitiveDynamics`` state losslessly from ``_serialize_dynamics`` output."""
    if not isinstance(raw, Mapping):
        return
    with dynamics._lock:
        dynamics._states = {}
        for name, st_raw in (raw.get("states") or {}).items():
            if not isinstance(st_raw, Mapping):
                continue
            sw = max(SLOW_WEIGHT_MIN, min(SLOW_WEIGHT_MAX, float(st_raw.get("slow_weight", 1.0))))
            fa = max(-1.0, min(1.0, float(st_raw.get("fast_activation", 0.0))))
            fg = max(0.0, min(1.5, float(st_raw.get("fatigue", 0.0))))
            dynamics._states[str(name)] = NodeDynamicsState(
                slow_weight=sw,
                fast_activation=fa,
                fatigue=fg,
                updated_at=float(st_raw.get("updated_at", 0.0)),
                tau_activation=max(0.05, float(st_raw.get("tau_activation", DEFAULT_TAU_ACTIVATION))),
                tau_fatigue=max(0.05, float(st_raw.get("tau_fatigue", DEFAULT_TAU_FATIGUE))),
                fire_count=max(0, int(st_raw.get("fire_count", 0))),
            )
        dynamics._edges = {}
        for src, nbrs in (raw.get("edges") or {}).items():
            if not isinstance(nbrs, Mapping):
                continue
            clean = {
                str(dst): max(-1.0, min(1.0, float(w)))
                for dst, w in nbrs.items()
                if str(dst) != str(src) and abs(float(w)) > 1e-6
            }
            if clean:
                dynamics._edges[str(src)] = clean
        dynamics._incumbents = {
            str(k): str(v)
            for k, v in (raw.get("incumbents") or {}).items()
            if str(k) and str(v)
        }
        dynamics._recent_fires = [
            (str(pair[0]), float(pair[1]))
            for pair in (raw.get("recent_fires") or ())
            if isinstance(pair, (list, tuple)) and len(pair) == 2
        ]
        eq_raw = raw.get("equilibrium")
        if isinstance(eq_raw, Mapping):
            dynamics._eq = EquilibriumState(
                wake_rate=max(0.0, float(eq_raw.get("wake_rate", 0.0))),
                threshold=max(
                    dynamics.threshold_min,
                    min(dynamics.threshold_max, float(eq_raw.get("threshold", dynamics.threshold_initial))),
                ),
                updated_at=max(0.0, float(eq_raw.get("updated_at", 0.0))),
                wake_count=max(0, int(eq_raw.get("wake_count", 0))),
            )
        cap_raw = raw.get("capacity")
        if isinstance(cap_raw, Mapping):
            def _opt_rate(val: Any) -> float | None:
                if val is None:
                    return None
                return max(MIN_CAPACITY_RATE, float(val))

            dynamics._cap = CapacityState(
                mean_turn_seconds=max(1.0, float(cap_raw.get("mean_turn_seconds", 60.0))),
                turn_samples=max(0, int(cap_raw.get("turn_samples", 0))),
                mean_cost_usd=max(0.0, float(cap_raw.get("mean_cost_usd", 0.0))),
                cost_samples=max(0, int(cap_raw.get("cost_samples", 0))),
                budget_rate=_opt_rate(cap_raw.get("budget_rate")),
                calls_rate=_opt_rate(cap_raw.get("calls_rate")),
                aimd_rate=_opt_rate(cap_raw.get("aimd_rate")),
                aimd_updated_at=max(0.0, float(cap_raw.get("aimd_updated_at", 0.0))),
                aimd_congestion_at=max(0.0, float(cap_raw.get("aimd_congestion_at", 0.0))),
                congestion_count=max(0, int(cap_raw.get("congestion_count", 0))),
                fixed_rate=_opt_rate(cap_raw.get("fixed_rate")),
            )
        if "passive_nodes" in raw and isinstance(raw["passive_nodes"], list):
            dynamics.passive_nodes = frozenset(str(x) for x in raw["passive_nodes"])
        if "tau_weight_recovery" in raw:
            dynamics.tau_weight_recovery = max(1.0, float(raw["tau_weight_recovery"]))
        if dynamics.path is not None:
            dynamics.persist()


def _flatten_distinguishing_features(event: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """Extract deterministic scalar candidate features ``(path, value)`` from an event."""
    candidates: list[tuple[str, Any]] = []
    payload = event.get("payload")
    if isinstance(payload, Mapping):
        for k in sorted(payload.keys()):
            if k in _VOLATILE_PAYLOAD_KEYS:
                continue
            val = payload[k]
            if isinstance(val, (bool, str, int, float)) and (
                isinstance(val, bool) or not isinstance(val, float) or math.isfinite(val)
            ):
                candidates.append((f"payload.{k}", val))
            elif isinstance(val, Mapping):
                for sub_k in sorted(val.keys()):
                    sub_v = val[sub_k]
                    if isinstance(sub_v, (bool, str, int, float)) and (
                        isinstance(sub_v, bool) or not isinstance(sub_v, float) or math.isfinite(sub_v)
                    ):
                        candidates.append((f"payload.{k}.{sub_k}", sub_v))
    for k in sorted(event.keys()):
        if k in _VOLATILE_EVENT_KEYS or k in {"payload", "source"}:
            continue
        val = event[k]
        if isinstance(val, (bool, str, int, float)) and (
            isinstance(val, bool) or not isinstance(val, float) or math.isfinite(val)
        ):
            candidates.append((k, val))
    return candidates


def _is_boundary_blocked(res: Mapping[str, Any]) -> bool:
    """Return True if an open-object or world-kernel response represents an L4 boundary block."""
    if not isinstance(res, Mapping):
        return False
    if res.get("refused") is True or res.get("blocked") is True:
        return True
    err = str(res.get("error") or "")
    if err in _BOUNDARY_ERROR_CODES:
        return True
    reason = str(res.get("reason") or "")
    if reason in {
        "cross_vis",
        "cross_vis_denied",
        "cross_vis_ref",
        "excess_cap",
        "vis_escalation",
        "not_owner",
        "anonymous",
        "unknown_effect",
    } or reason.startswith("unauthorized_"):
        return True
    for nested_key in ("boundary", "kernel"):
        sub = res.get(nested_key)
        if isinstance(sub, Mapping) and _is_boundary_blocked(sub):
            return True
    return False


class TreeFirstWorldLoop:
    """Unified Tree-First execution loop and 0-LLM self-maintenance plane."""

    SCHEMA = WORLD_LOOP_SCHEMA

    def __init__(
        self,
        *,
        kernel: WorldKernel,
        registry: OpenObjectRegistry,
        agent_id: str,
        dynamics: CognitiveDynamics | None = None,
        rules: Sequence[TreeRule] = (),
        basis: AtomicBasisFlags = AtomicBasisFlags(),
        clock: Callable[[], float] | None = None,
        prune_threshold: int = 3,
        allowed_cap: Iterable[str] = frozenset({"read", "reversible"}),
        cap_ceiling: Iterable[str] | None = None,
        settler: EvolutionSettler | None = None,
        invoke_action: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        clean_agent = str(agent_id or "").strip()
        if not clean_agent:
            raise ValueError("agent_id must be a non-empty string")
        self.kernel = kernel
        self.registry = registry
        self.agent_id = clean_agent
        self.dynamics = dynamics if dynamics is not None else CognitiveDynamics()
        self.basis = basis
        self._clock = clock if clock is not None else getattr(kernel, "clock", time.time)
        self.prune_threshold = max(1, int(prune_threshold))
        eff_cap_source = cap_ceiling if cap_ceiling is not None else allowed_cap
        raw_caps = frozenset(str(c) for c in eff_cap_source)
        unknown_caps = raw_caps - CAP_TOKENS
        if unknown_caps:
            raise ValueError(f"unknown allowed_cap/cap_ceiling tokens: {sorted(unknown_caps)}")
        self._init_cap_ceiling: frozenset[str] = raw_caps
        self._cap_ceiling: frozenset[str] = raw_caps
        self._settler = settler if settler is not None else EvolutionSettler(default_delay_s=0.0)
        self._invoke_action = invoke_action
        self._lock = threading.RLock()
        self._rules: list[TreeRule] = [
            r if isinstance(r, TreeRule) else TreeRule.from_dict(r) for r in rules
        ]
        self._rule_stats: dict[str, dict[str, Any]] = {}
        self._queued_events: list[dict[str, Any]] = []
        self._seen_entity_versions: dict[str, int] = {}
        self._last_seen_payloads: dict[str, dict[str, Any]] = {}
        self._pending_burst_baselines: dict[str, dict[str, Any]] = {}
        self._episode_seq = 0
        self._absorbed_seq = 0
        self._split_seq = 0
        self._baseline_existing_exposures()

    @property
    def allowed_cap(self) -> frozenset[str]:
        return self._cap_ceiling

    @property
    def cap_ceiling(self) -> frozenset[str]:
        return self._cap_ceiling

    @property
    def actor_id(self) -> str:
        """Canonical actor principal ID compatible with both ``<id>`` and ``agent:<id>``."""
        if self.agent_id.startswith("agent:"):
            ent = self.kernel.get_entity(self.agent_id)
            raw = self.agent_id[len("agent:"):]
            if ent is not None and ent.owner and ent.owner == raw:
                return raw
            if ent is None and self.kernel.get_entity(raw) is not None:
                return raw
        return self.agent_id

    def _self_entity_ids(self) -> tuple[str, ...]:
        raw = self.agent_id.removeprefix("agent:")
        prefixed = f"agent:{raw}"
        ordered: list[str] = []
        for cid in (self.agent_id, prefixed, raw):
            if cid and cid not in ordered:
                ordered.append(cid)
        return tuple(ordered)

    def _resolve_self_entity_id(self) -> str | None:
        for cid in self._self_entity_ids():
            if self.kernel.get_entity(cid) is not None:
                return cid
        return None

    def _extract_self_entity_from_obs(self, obs: Mapping[str, Any]) -> dict[str, Any] | None:
        direct = obs.get("self")
        if isinstance(direct, Mapping):
            return deepcopy(dict(direct))
        self_ids = set(self._self_entity_ids())
        entities = obs.get("entities")
        if isinstance(entities, list):
            for item in entities:
                if isinstance(item, Mapping) and str(item.get("id", "")) in self_ids:
                    return deepcopy(dict(item))
        elif isinstance(entities, Mapping):
            for eid, item in entities.items():
                if str(eid) in self_ids and isinstance(item, Mapping):
                    return deepcopy(dict(item))
        return None

    def _collect_self_exposed(self, obs: Mapping[str, Any]) -> dict[str, Any]:
        """Merge ``exposed`` cursors across ``id == agent_id`` and ``agent:<agent_id>``."""
        merged: dict[str, Any] = {}
        self_ids = set(self._self_entity_ids())
        candidates: list[Mapping[str, Any]] = []
        raw_entities = obs.get("entities")
        if isinstance(raw_entities, list):
            for item in raw_entities:
                if isinstance(item, Mapping) and str(item.get("id", "")) in self_ids:
                    candidates.append(item)
        elif isinstance(raw_entities, Mapping):
            for eid, item in raw_entities.items():
                if str(eid) in self_ids and isinstance(item, Mapping):
                    candidates.append(item)
        direct = obs.get("self")
        if isinstance(direct, Mapping):
            candidates.append(direct)
        for ent in candidates:
            payload = ent.get("payload")
            exposed = payload.get("exposed") if isinstance(payload, Mapping) else None
            if not isinstance(exposed, Mapping):
                continue
            for src_id, entry in exposed.items():
                if not isinstance(entry, Mapping):
                    continue
                key = str(src_id)
                prev = merged.get(key)
                if not isinstance(prev, Mapping) or int(entry.get("version", 0)) >= int(
                    prev.get("version", 0)
                ):
                    merged[key] = deepcopy(dict(entry))
        return merged

    def _baseline_existing_exposures(self) -> None:
        """Baseline non-stale entities already present in the world before the loop starts."""
        actor = self.actor_id
        self_ids = set(self._self_entity_ids())
        obs = self.kernel.observe(actor)
        for ent in self._iter_visible_entities(obs):
            eid = str(ent.get("id") or "")
            if not eid:
                continue
            ver = int(ent.get("version", 0))
            if eid in self_ids:
                self._seen_entity_versions[eid] = ver
                continue
            state = str(ent.get("state") or "fresh")
            payload = ent.get("payload") if isinstance(ent.get("payload"), Mapping) else {}
            has_stale_or_expiry = (
                state in {"stale", "unread", "conflict"}
                or bool(payload.get("stale_refs"))
                or payload.get("expired_at") is not None
            )
            if not has_stale_or_expiry:
                self._seen_entity_versions[eid] = ver
                clean_p = {k: deepcopy(v) for k, v in payload.items() if k not in {"exposed"}}
                self._last_seen_payloads[eid] = _json_clone(clean_p)

    @staticmethod
    def _iter_visible_entities(obs: Mapping[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        self_ent = obs.get("self")
        if isinstance(self_ent, Mapping) and self_ent.get("id"):
            eid = str(self_ent["id"])
            seen.add(eid)
            out.append(dict(self_ent))
        raw_entities = obs.get("entities")
        if isinstance(raw_entities, list):
            for item in raw_entities:
                if isinstance(item, Mapping) and item.get("id"):
                    eid = str(item["id"])
                    if eid not in seen:
                        seen.add(eid)
                        out.append(dict(item))
        elif isinstance(raw_entities, Mapping):
            for eid_key, item in sorted(raw_entities.items()):
                if isinstance(item, Mapping):
                    eid = str(item.get("id") or eid_key)
                    if eid and eid not in seen:
                        seen.add(eid)
                        out.append(dict(item))
        return out

    def enqueue_event(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """Enqueue an explicit normalized situation/gap event for the next ``step()``."""
        if not isinstance(event, Mapping):
            raise TypeError("event must be a mapping")
        normalized = _json_clone(event)
        normalized.setdefault("source", "explicit")
        with self._lock:
            self._queued_events.append(normalized)
        return deepcopy(normalized)

    def add_rule(self, rule: TreeRule) -> None:
        if not isinstance(rule, TreeRule):
            raise TypeError("rule must be a TreeRule")
        with self._lock:
            self._rules = [r for r in self._rules if r.node_id != rule.node_id]
            self._rules.append(rule)

    def list_rules(self) -> list[TreeRule]:
        with self._lock:
            return list(self._rules)

    def collect_passive_exposures(self, *, now: float | None = None) -> list[dict[str, Any]]:
        """Advance clock and extract unseen passive exposure events when Basis 1 is active."""
        with self._lock:
            if not self.basis.passive_exposure:
                return []
            ts = float(self._clock() if now is None else now)
            self.kernel.advance_clock(ts)
            actor = self.actor_id
            obs = self.kernel.observe(actor)
            self_ids = set(self._self_entity_ids())
            self_exposed = self._collect_self_exposed(obs)

            events: list[dict[str, Any]] = []
            for ent in self._iter_visible_entities(obs):
                eid = str(ent.get("id") or "")
                if not eid or eid in self_ids:
                    if eid:
                        self._seen_entity_versions[eid] = int(ent.get("version", 0))
                    continue
                ver = int(ent.get("version", 0))
                prev_ver = self._seen_entity_versions.get(eid, 0)
                if ver <= prev_ver:
                    continue
                self._seen_entity_versions[eid] = ver

                payload = deepcopy(dict(ent.get("payload") or {}))
                ent_exposed = payload.get("exposed")
                exp_entry: dict[str, Any] = {}
                if eid in self_exposed and isinstance(self_exposed[eid], Mapping):
                    exp_entry = deepcopy(dict(self_exposed[eid]))
                elif isinstance(ent_exposed, Mapping) and isinstance(ent_exposed.get(eid), Mapping):
                    exp_entry = deepcopy(dict(ent_exposed[eid]))
                else:
                    exp_entry = {
                        "version": ver,
                        "updated_at": float(ent.get("updated_at", ts)),
                        "state": str(ent.get("state", "fresh")),
                    }

                clean_payload = {
                    k: v for k, v in payload.items() if k not in {"exposed"}
                }
                expires_at = ent.get("expires_at")
                expired = bool(
                    str(ent.get("state")) == "stale"
                    and expires_at is not None
                    and payload.get("expired_at") == expires_at
                )
                stale_refs = [str(r) for r in (payload.get("stale_refs") or ())]
                events.append(
                    {
                        "source": "passive_exposure",
                        "entity_id": eid,
                        "kind": str(ent.get("kind") or ""),
                        "owner": str(ent.get("owner") or ""),
                        "state": str(ent.get("state") or "fresh"),
                        "version": ver,
                        "updated_at": float(ent.get("updated_at", ts)),
                        "expires_at": None if expires_at is None else float(expires_at),
                        "refs": [str(r) for r in (ent.get("refs") or ())],
                        "payload": clean_payload,
                        "exposure": exp_entry,
                        "expired": expired,
                        "stale_refs": stale_refs,
                    }
                )
            return events

    def step(
        self,
        *,
        model_step: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        now: float | None = None,
    ) -> list[StepReceipt]:
        """Execute one unified Tree-First cycle over pending exposures and queued situations."""
        with self._lock:
            ts = float(self._clock() if now is None else now)
            events: list[dict[str, Any]] = []
            if self.basis.passive_exposure:
                events.extend(self.collect_passive_exposures(now=ts))
            passive_eids = {
                str(ev.get("entity_id") or "") for ev in events if ev.get("entity_id")
            }
            if self._queued_events:
                queued = list(self._queued_events)
                self._queued_events.clear()
                for q in queued:
                    if q.get("_burst_requeue") is True and str(q.get("entity_id") or "") in passive_eids:
                        continue
                    events.append(q)

            receipts: list[StepReceipt] = []
            mutated_in_step: set[str] = set()
            for event in events:
                eid = str(event.get("entity_id") or "")
                is_burst_requeue = bool(event.get("_burst_requeue"))
                live_event = event
                if eid and (
                    event.get("source") == "passive_exposure" or eid in mutated_in_step
                ):
                    live_event = self._refresh_event_from_kernel(event)
                if "_burst_requeue" in live_event:
                    live_event = {k: v for k, v in live_event.items() if k != "_burst_requeue"}
                v_pre = self.kernel.version
                event_receipts = self._process_event_with_bounded_drain(
                    live_event,
                    model_step=model_step,
                    ts=ts,
                    is_burst_requeue=is_burst_requeue,
                )
                for rec in event_receipts:
                    if self.kernel.version > v_pre and eid:
                        mutated_in_step.add(eid)
                    for tid in (rec.result.get("ripples") or {}).get("touched_entities") or ():
                        if tid:
                            mutated_in_step.add(str(tid))
                    receipts.append(rec)
            return receipts

    def _refresh_event_from_kernel(self, event: Mapping[str, Any]) -> dict[str, Any]:
        eid = str(event.get("entity_id") or "")
        out = deepcopy(dict(event))
        if not eid:
            return out
        live_ent = self.kernel.get_entity(eid)
        if live_ent is None:
            return out
        raw_payload = deepcopy(dict(live_ent.payload or {}))
        clean_payload = {k: v for k, v in raw_payload.items() if k not in {"exposed"}}
        out["payload"] = clean_payload
        out["state"] = str(live_ent.state or out.get("state") or "fresh")
        out["version"] = int(live_ent.version)
        out["updated_at"] = float(live_ent.updated_at)
        out["refs"] = [str(r) for r in (live_ent.refs or ())]
        return out

    def _sync_entity_payload_baseline(self, eid: str) -> None:
        if not eid or eid in set(self._self_entity_ids()):
            return
        ent = self.kernel.get_entity(eid)
        if ent is None:
            self._last_seen_payloads.pop(eid, None)
            return
        clean_p = {
            k: deepcopy(v) for k, v in (ent.payload or {}).items() if k not in {"exposed"}
        }
        self._last_seen_payloads[eid] = _json_clone(clean_p)

    def _capture_semantic_world_state(self) -> dict[str, Any]:
        entities_snap: dict[str, Any] = {}
        for ent in self.kernel.list_entities():
            clean_p = {
                k: deepcopy(v)
                for k, v in (ent.payload or {}).items()
                if k not in _HOUSEKEEPING_PAYLOAD_KEYS
            }
            entities_snap[ent.id] = (
                clean_p,
                str(ent.state or ""),
                tuple(str(r) for r in (ent.refs or ())),
                None if ent.expires_at is None else float(ent.expires_at),
            )
        objects_snap: dict[str, Any] = {}
        for obj in self.registry.list_objects(mounted_only=False):
            oid = str(obj.get("id") or "")
            if oid:
                objects_snap[oid] = (
                    bool(obj.get("mounted")),
                    str(obj.get("kind") or ""),
                    tuple(sorted(str(a) for a in (obj.get("actions") or {}))),
                    tuple(str(s) for s in (obj.get("sources") or ())),
                )
        return {"entities": entities_snap, "objects": objects_snap}

    @staticmethod
    def _extract_payload_collections(
        prev_payload: Mapping[str, Any],
        curr_payload: Mapping[str, Any],
    ) -> list[tuple[str, str, str | None, set[tuple[type, Any]], set[tuple[type, Any]]]]:
        """Return ``(rel_path, kind, id_field, all_tokens, changed_tokens)`` for collections in ``curr_payload``."""
        specs: list[tuple[str, str, str | None, set[tuple[type, Any]], set[tuple[type, Any]]]] = []

        def _visit_map(prefix: str, curr_map: Mapping[str, Any], depth: int) -> None:
            for k, val in curr_map.items():
                if k in _HOUSEKEEPING_PAYLOAD_KEYS or k in _VOLATILE_PAYLOAD_KEYS:
                    continue
                rel = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(val, (list, tuple)) and val:
                    if all(isinstance(it, Mapping) for it in val):
                        id_f = _detect_dict_id_field(val)
                        if id_f is not None:
                            all_toks = {
                                _id_token(it[id_f])
                                for it in val
                                if isinstance(it, Mapping) and id_f in it and _is_scalar_id(it[id_f])
                            }
                            chg = (
                                _compute_changed_ids_for_collection(
                                    prev_payload, curr_payload, rel, kind="list", field=id_f
                                )
                                or set()
                            )
                            specs.append((rel, "list", id_f, all_toks, chg))
                    elif any(_is_scalar_id(it) for it in val):
                        all_toks = {_id_token(it) for it in val if _is_scalar_id(it)}
                        chg = (
                            _compute_changed_ids_for_collection(
                                prev_payload, curr_payload, rel, kind="list", field=None
                            )
                            or set()
                        )
                        specs.append((rel, "list", None, all_toks, chg))
                elif isinstance(val, Mapping) and val:
                    if all(isinstance(sub_v, Mapping) for sub_v in val.values()):
                        all_toks = {_id_token(sk) for sk in val if _is_scalar_id(sk)}
                        chg = (
                            _compute_changed_ids_for_collection(
                                prev_payload, curr_payload, rel, kind="dict_keys", field=None
                            )
                            or set()
                        )
                        specs.append((rel, "dict_keys", None, all_toks, chg))
                    if depth < 1:
                        _visit_map(rel, val, depth + 1)

        _visit_map("", curr_payload, 0)
        return specs

    def _evaluate_objective_outcome(
        self,
        *,
        exec_info: Mapping[str, Any],
        pre_snap: Mapping[str, Any],
        post_snap: Mapping[str, Any],
        event: Mapping[str, Any],
        prev_payload: Mapping[str, Any] | None,
    ) -> int:
        if not bool(exec_info.get("ok")):
            return 0
        if bool(exec_info.get("is_read_only", False)):
            return 1

        pre_entities = pre_snap.get("entities") or {}
        post_entities = post_snap.get("entities") or {}
        objects_changed = not _strict_eq(pre_snap.get("objects"), post_snap.get("objects"))

        exec_invokes = [
            inv for inv in (exec_info.get("executed_invokes") or ()) if isinstance(inv, Mapping)
        ]
        mutating_invokes = [inv for inv in exec_invokes if str(inv.get("effect") or "") != "read"]
        direct_targets = [str(t) for t in (exec_info.get("touched_entities") or ()) if t]

        if mutating_invokes and not objects_changed:
            any_target_changed = False
            for inv in mutating_invokes:
                if bool(inv.get("unchanged", False)):
                    continue
                tid = str(inv.get("target_object_id") or "")
                if tid and not _strict_eq(pre_entities.get(tid), post_entities.get(tid)):
                    any_target_changed = True
                    break
            if not any_target_changed:
                return 0
        elif not objects_changed:
            if direct_targets:
                if all(_strict_eq(pre_entities.get(tid), post_entities.get(tid)) for tid in direct_targets):
                    return 0
            elif _strict_eq(pre_snap, post_snap):
                return 0

        eid = str(event.get("entity_id") or "")
        if not eid or not isinstance(prev_payload, Mapping):
            return 1
        pre_ent = (pre_snap.get("entities") or {}).get(eid)
        post_ent = (post_snap.get("entities") or {}).get(eid)
        if pre_ent is None or post_ent is None:
            return 1
        pre_p = pre_ent[0]
        post_p = post_ent[0]
        if not isinstance(pre_p, Mapping) or not isinstance(post_p, Mapping):
            return 1
        if _strict_eq(prev_payload, pre_p):
            return 1

        coll_specs = self._extract_payload_collections(prev_payload, pre_p)
        narrowed = [
            cs
            for cs in coll_specs
            if len(cs[3]) >= 2 and bool(cs[4]) and cs[4] < cs[3]
        ]
        if not narrowed:
            return 1

        invokes_on_eid = [
            inv
            for inv in (exec_info.get("executed_invokes") or ())
            if isinstance(inv, Mapping) and str(inv.get("target_object_id") or "") == eid
        ]
        if not invokes_on_eid:
            return 1

        non_target_arg_keys = {
            "author",
            "sender",
            "actor",
            "by",
            "owner",
            "tag",
            "status",
            "state",
            "mode",
            "role",
        }
        self_principals = {self.actor_id, self.agent_id, *self._self_entity_ids()}
        arg_tokens: set[tuple[type, Any]] = set()
        for inv in invokes_on_eid:
            raw_args = inv.get("args")
            if isinstance(raw_args, Mapping):
                for ak, av in raw_args.items():
                    if str(ak) in non_target_arg_keys:
                        continue
                    if isinstance(av, str) and av in self_principals:
                        continue
                    if _is_scalar_id(av):
                        arg_tokens.add(_id_token(av))

        for rel_path, kind, id_field, all_tokens, changed_tokens in narrowed:
            unchanged_tokens = all_tokens - changed_tokens
            if arg_tokens and (arg_tokens & unchanged_tokens) and arg_tokens.isdisjoint(changed_tokens):
                return 0
            if kind == "dict_keys" or id_field is not None:
                mutated = (
                    _compute_changed_ids_for_collection(
                        pre_p, post_p, rel_path, kind=kind, field=id_field
                    )
                    or set()
                )
                mutated_existing = mutated & all_tokens
                if mutated_existing and mutated_existing.isdisjoint(changed_tokens):
                    return 0

        return 1

    def execute_rule(
        self,
        rule_or_id: TreeRule | str,
        event: Mapping[str, Any],
        *,
        now: float | None = None,
    ) -> StepReceipt:
        """Directly execute a 0-LLM ``TreeRule`` (``llm_calls == 0``) through Planes 3-5."""
        with self._lock:
            ts = float(self._clock() if now is None else now)
            norm_event = _json_clone(event)
            if isinstance(rule_or_id, TreeRule):
                rule = rule_or_id
                if all(r.node_id != rule.node_id for r in self._rules):
                    self._rules.append(rule)
            else:
                target_id = str(rule_or_id)
                found = next((r for r in self._rules if r.node_id == target_id), None)
                if found is None:
                    raise KeyError(f"unknown TreeRule {target_id!r}")
                rule = found
            eid = str(norm_event.get("entity_id") or "")
            prev_payload = (
                deepcopy(self._last_seen_payloads[eid])
                if eid and eid in self._last_seen_payloads
                else None
            )
            try:
                return self._execute_zero_llm_rule_and_maintain(
                    rule, norm_event, model_step=None, ts=ts, prev_payload=prev_payload
                )
            finally:
                if eid:
                    self._sync_entity_payload_baseline(eid)

    def _select_matching_rule(
        self,
        event: Mapping[str, Any],
        *,
        ts: float,
        prev_payload: Mapping[str, Any] | None = None,
    ) -> tuple[TreeRule | None, TreeRule | None]:
        """Return ``(zero_llm_winner, wake_guard_rule)`` among enabled matching rules."""
        wake_guards: list[TreeRule] = []
        candidates: list[tuple[float, int, TreeRule]] = []
        threshold = self.dynamics.wake_threshold(ts)

        for idx, rule in enumerate(self._rules):
            if not rule.enabled or not rule.matches(event):
                continue
            if rule.action_kind == "wake_model":
                wake_guards.append(rule)
                continue
            args_ok, _ = rule._render_args_checked(event, prev_payload=prev_payload)
            if not args_ok:
                continue
            drive = self.dynamics.effective_drive(rule.node_id, now=ts, precise=True)
            if drive >= threshold:
                candidates.append((drive, -idx, rule))

        if wake_guards:
            return None, wake_guards[0]
        if not candidates:
            return None, None
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return candidates[0][2], None

    def _requeue_burst_event(
        self,
        event: Mapping[str, Any],
        *,
        eid: str,
        burst_prev_payload: Mapping[str, Any] | None,
    ) -> None:
        if burst_prev_payload is not None and eid:
            self._pending_burst_baselines[eid] = _json_clone(burst_prev_payload)
        if eid and any(str(q.get("entity_id") or "") == eid for q in self._queued_events):
            return
        queued_ev = _json_clone(event)
        queued_ev["_burst_requeue"] = True
        self._queued_events.append(queued_ev)

    def _is_read_only_object_action(self, target_object_id: str, action_name: str) -> bool:
        obj_meta = self.registry.get_object(target_object_id, actor_id=self.actor_id)
        if not isinstance(obj_meta, Mapping):
            return False
        act_meta = (obj_meta.get("actions") or {}).get(action_name)
        if not isinstance(act_meta, Mapping):
            spec_actions = (obj_meta.get("spec") or {}).get("actions")
            act_meta = spec_actions.get(action_name) if isinstance(spec_actions, Mapping) else None
        return isinstance(act_meta, Mapping) and str(act_meta.get("effect") or "") == "read"

    def _process_event_with_bounded_drain(
        self,
        event: dict[str, Any],
        *,
        model_step: Callable[[dict[str, Any]], dict[str, Any]] | None,
        ts: float,
        is_burst_requeue: bool = False,
    ) -> list[StepReceipt]:
        eid = str(event.get("entity_id") or "")
        saved_baseline = self._pending_burst_baselines.pop(eid, None) if eid else None
        burst_prev_payload = saved_baseline
        if burst_prev_payload is None and eid and eid in self._last_seen_payloads:
            burst_prev_payload = deepcopy(self._last_seen_payloads[eid])

        rec = self._process_single_event(
            event,
            model_step=model_step,
            ts=ts,
            prev_payload_override=burst_prev_payload,
        )
        out: list[StepReceipt] = [rec]
        if rec.path == "dormant" and eid and (saved_baseline is not None or is_burst_requeue):
            self._requeue_burst_event(
                event, eid=eid, burst_prev_payload=burst_prev_payload
            )
            return out
        if rec.path != "tree_zero_llm" or rec.y_k != 1 or not eid:
            return out

        rule = next((r for r in self._rules if r.node_id == rec.node_id and r.enabled), None)
        if (
            rule is None
            or rule.action_kind != "invoke_object"
            or not _template_has_collection_selector(rule.args_template)
            or self._is_read_only_object_action(rule.target_object_id, rule.action_name)
        ):
            return out

        seen_arg_keys: set[str] = set()
        first_ok, first_args = rule._render_args_checked(event, prev_payload=burst_prev_payload)
        if first_ok:
            seen_arg_keys.add(json.dumps(first_args, sort_keys=True, allow_nan=False))

        for _ in range(_MAX_BURST_DRAIN_PER_OBJECT - 1):
            refreshed_event = self._refresh_event_from_kernel(event)
            live_rule = next((r for r in self._rules if r.node_id == rule.node_id and r.enabled), None)
            if live_rule is None or not live_rule.matches(refreshed_event):
                break
            next_ok, next_args = live_rule._render_args_checked(
                refreshed_event, prev_payload=burst_prev_payload
            )
            if not next_ok:
                break
            next_key = json.dumps(next_args, sort_keys=True, allow_nan=False)
            if next_key in seen_arg_keys:
                break
            if self.dynamics.effective_drive(
                live_rule.node_id, now=ts, precise=True
            ) < self.dynamics.wake_threshold(ts):
                self._requeue_burst_event(
                    refreshed_event, eid=eid, burst_prev_payload=burst_prev_payload
                )
                return out
            try:
                next_rec = self._execute_zero_llm_rule_and_maintain(
                    live_rule,
                    refreshed_event,
                    model_step=None,
                    ts=ts,
                    prev_payload=burst_prev_payload,
                )
            finally:
                self._sync_entity_payload_baseline(eid)
            out.append(next_rec)
            seen_arg_keys.add(next_key)
            if next_rec.path != "tree_zero_llm" or next_rec.y_k != 1:
                return out

        # If we hit the per-tick cap and fresh pending items still remain, re-queue for the next tick.
        if (
            len(out) >= _MAX_BURST_DRAIN_PER_OBJECT
            and out[-1].path == "tree_zero_llm"
            and out[-1].y_k == 1
        ):
            refreshed_event = self._refresh_event_from_kernel(event)
            live_rule = next((r for r in self._rules if r.node_id == rule.node_id and r.enabled), None)
            if live_rule is not None and live_rule.matches(refreshed_event):
                more_ok, more_args = live_rule._render_args_checked(
                    refreshed_event, prev_payload=burst_prev_payload
                )
                if more_ok:
                    more_key = json.dumps(more_args, sort_keys=True, allow_nan=False)
                    if more_key not in seen_arg_keys:
                        self._requeue_burst_event(
                            refreshed_event, eid=eid, burst_prev_payload=burst_prev_payload
                        )
        return out

    def _process_single_event(
        self,
        event: dict[str, Any],
        *,
        model_step: Callable[[dict[str, Any]], dict[str, Any]] | None,
        ts: float,
        prev_payload_override: Mapping[str, Any] | None = None,
    ) -> StepReceipt:
        eid = str(event.get("entity_id") or "")
        if prev_payload_override is not None:
            prev_payload: Mapping[str, Any] | None = deepcopy(dict(prev_payload_override))
        else:
            prev_payload = (
                deepcopy(self._last_seen_payloads[eid])
                if eid and eid in self._last_seen_payloads
                else None
            )
        v_before = self.kernel.version
        try:
            winner: TreeRule | None = None
            wake_guard: TreeRule | None = None
            if self.basis.zero_llm_inertia:
                winner, wake_guard = self._select_matching_rule(
                    event, ts=ts, prev_payload=prev_payload
                )

            if winner is not None:
                return self._execute_zero_llm_rule_and_maintain(
                    winner,
                    event,
                    model_step=model_step,
                    ts=ts,
                    prev_payload=prev_payload,
                )

            guard_node_id = wake_guard.node_id if wake_guard is not None else "model_fallback"
            if model_step is None:
                return StepReceipt(
                    agent_id=self.agent_id,
                    event=event,
                    path="dormant",
                    node_id=wake_guard.node_id if wake_guard is not None else "dormant",
                    llm_calls=0,
                    y_k=0,
                    net_reward=0.0,
                    world_version_before=v_before,
                    world_version_after=self.kernel.version,
                    result={
                        "status": "dormant",
                        "reason": "wake_guard" if wake_guard else "no_model_step",
                    },
                )

            return self._run_model_fallback(
                event,
                model_step=model_step,
                ts=ts,
                v_before=v_before,
                node_id=guard_node_id,
                failed_attempt=None,
                split_node_ids=(),
                pruned_node_ids=(),
                superseded_guard_id=wake_guard.node_id if wake_guard is not None else None,
                prev_payload=prev_payload,
            )
        finally:
            if eid:
                self._sync_entity_payload_baseline(eid)

    def _execute_zero_llm_rule_and_maintain(
        self,
        rule: TreeRule,
        event: dict[str, Any],
        *,
        model_step: Callable[[dict[str, Any]], dict[str, Any]] | None,
        ts: float,
        prev_payload: Mapping[str, Any] | None = None,
    ) -> StepReceipt:
        v_before = self.kernel.version
        args_ok, rendered_args = rule._render_args_checked(event, prev_payload=prev_payload)
        pre_snap = self._capture_semantic_world_state()
        if not args_ok:
            exec_info: dict[str, Any] = {
                "ok": False,
                "blocked": False,
                "is_read_only": False,
                "response": {"ok": False, "error": "unresolved_from_event"},
                "touched_entities": (),
                "absorbable_invoke": None,
                "executed_invokes": (),
                "final_verb": f"invoke:{rule.target_object_id}.{rule.action_name}",
            }
        else:
            plan = {
                "action_kind": rule.action_kind,
                "target_object_id": rule.target_object_id,
                "action_name": rule.action_name,
                "args": rendered_args,
            }
            exec_info = self._execute_action_plan(plan, branch_id=rule.node_id, ts=ts)
        post_snap = self._capture_semantic_world_state()
        self._mark_direct_targets_seen(exec_info.get("touched_entities", ()))

        if exec_info["blocked"]:
            net_r = self._apply_dynamics_feedback(rule.node_id, y_k=0, ts=ts, woke_model=False)
            split_ids, pruned_ids = self._maintain_failed_rule(rule, event)
            return StepReceipt(
                agent_id=self.agent_id,
                event=event,
                path="blocked",
                node_id=rule.node_id,
                llm_calls=0,
                y_k=0,
                net_reward=net_r,
                world_version_before=v_before,
                world_version_after=self.kernel.version,
                split_node_ids=split_ids,
                pruned_node_ids=pruned_ids,
                result=exec_info["response"],
            )

        y_k = self._evaluate_objective_outcome(
            exec_info=exec_info,
            pre_snap=pre_snap,
            post_snap=post_snap,
            event=event,
            prev_payload=prev_payload,
        )
        ripple_summary = self._maybe_sync_ripples_and_self_obs(
            node_id=rule.node_id,
            path="tree_zero_llm",
            exec_info=exec_info,
            y_k=y_k,
            ts=ts,
        )
        net_r = self._apply_dynamics_feedback(rule.node_id, y_k=y_k, ts=ts, woke_model=False)

        if y_k == 1:
            self._record_rule_success(rule, event)
            out_result = dict(exec_info["response"])
            if ripple_summary is not None:
                out_result["ripples"] = ripple_summary
            return StepReceipt(
                agent_id=self.agent_id,
                event=event,
                path="tree_zero_llm",
                node_id=rule.node_id,
                llm_calls=0,
                y_k=1,
                net_reward=net_r,
                world_version_before=v_before,
                world_version_after=self.kernel.version,
                result=out_result,
            )

        split_ids, pruned_ids = self._maintain_failed_rule(rule, event)
        if model_step is not None:
            refreshed_event = (
                self._refresh_event_from_kernel(event)
                if event.get("entity_id")
                else event
            )
            return self._run_model_fallback(
                refreshed_event,
                model_step=model_step,
                ts=ts,
                v_before=v_before,
                node_id=rule.node_id,
                failed_attempt={
                    "node_id": rule.node_id,
                    "target_object_id": rule.target_object_id,
                    "action_name": rule.action_name,
                    "args": rendered_args,
                    "error": exec_info["response"],
                },
                split_node_ids=split_ids,
                pruned_node_ids=pruned_ids,
                superseded_guard_id=split_ids[1] if len(split_ids) >= 2 else None,
                prev_payload=prev_payload,
            )

        return StepReceipt(
            agent_id=self.agent_id,
            event=event,
            path="tree_zero_llm",
            node_id=rule.node_id,
            llm_calls=0,
            y_k=0,
            net_reward=net_r,
            world_version_before=v_before,
            world_version_after=self.kernel.version,
            split_node_ids=split_ids,
            pruned_node_ids=pruned_ids,
            result=exec_info["response"],
        )

    def _assemble_causal_context(
        self,
        event: dict[str, Any],
        *,
        failed_attempt: dict[str, Any] | None,
    ) -> dict[str, Any]:
        actor = self.actor_id
        obs = self.kernel.observe(actor)
        self_ent = self._extract_self_entity_from_obs(obs)
        mounted = self.registry.list_objects(mounted_only=True, actor_id=actor)
        return {
            "agent_id": self.agent_id,
            "actor_id": actor,
            "event": deepcopy(event),
            "observation": obs,
            "self_entity": self_ent,
            "mounted_objects": mounted,
            "cap_ceiling": sorted(self._cap_ceiling),
            "failed_zero_llm_attempt": deepcopy(failed_attempt),
        }

    def _run_model_fallback(
        self,
        event: dict[str, Any],
        *,
        model_step: Callable[[dict[str, Any]], dict[str, Any]],
        ts: float,
        v_before: int,
        node_id: str,
        failed_attempt: dict[str, Any] | None,
        split_node_ids: tuple[str, ...],
        pruned_node_ids: tuple[str, ...],
        superseded_guard_id: str | None,
        prev_payload: Mapping[str, Any] | None = None,
    ) -> StepReceipt:
        ctx = self._assemble_causal_context(event, failed_attempt=failed_attempt)
        raw_plan = model_step(ctx)
        if self.basis.outcome_attribution_and_fatigue:
            self.dynamics.record_wake(ts, woke=True, node_name=node_id, persist=True)

        if not isinstance(raw_plan, Mapping):
            net_r = self._apply_dynamics_feedback(node_id, y_k=0, ts=ts, woke_model=True)
            return StepReceipt(
                agent_id=self.agent_id,
                event=event,
                path="model_fallback",
                node_id=node_id,
                llm_calls=1,
                y_k=0,
                net_reward=net_r,
                world_version_before=v_before,
                world_version_after=self.kernel.version,
                split_node_ids=split_node_ids,
                pruned_node_ids=pruned_node_ids,
                result={"ok": False, "error": "invalid_model_plan"},
            )

        pre_snap = self._capture_semantic_world_state()
        exec_info = self._execute_action_plan(raw_plan, branch_id=node_id, ts=ts)
        post_snap = self._capture_semantic_world_state()
        self._mark_direct_targets_seen(exec_info.get("touched_entities", ()))

        if exec_info["blocked"]:
            net_r = self._apply_dynamics_feedback(node_id, y_k=0, ts=ts, woke_model=True)
            return StepReceipt(
                agent_id=self.agent_id,
                event=event,
                path="blocked",
                node_id=node_id,
                llm_calls=1,
                y_k=0,
                net_reward=net_r,
                world_version_before=v_before,
                world_version_after=self.kernel.version,
                absorbed_node_id=None,
                split_node_ids=split_node_ids,
                pruned_node_ids=pruned_node_ids,
                result=exec_info["response"],
            )

        y_k = self._evaluate_objective_outcome(
            exec_info=exec_info,
            pre_snap=pre_snap,
            post_snap=post_snap,
            event=event,
            prev_payload=prev_payload,
        )
        ripple_summary = self._maybe_sync_ripples_and_self_obs(
            node_id=node_id,
            path="model_fallback",
            exec_info=exec_info,
            y_k=y_k,
            ts=ts,
        )

        absorbed_id: str | None = None
        net_r = 0.0
        settled_via_settler = False
        if self.basis.reflexive_evolution_and_frontier:
            self._episode_seq += 1
            pending = PendingWake(
                episode_id=self._episode_seq,
                chat=f"world:{self.agent_id}",
                branch=node_id,
                trigger_event=deepcopy(event),
                verbs=(str(exec_info.get("final_verb") or "world_action"),),
                precursor_nodes=(),
                world_version=v_before,
                wake_ts=ts,
                deadline_ts=ts,
                has_substantive_work=bool(y_k),
                was_silent=False,
                terminal=True,
            )
            self._settler.enqueue(pending)
            due_batch = self._settler.collect_due(ts)
            dyn_for_settle = (
                self.dynamics
                if self.basis.outcome_attribution_and_fatigue
                else self.dynamics.clone_memory()
            )
            for due_item, consequences in due_batch:
                outcome = self._settler.settle(
                    due_item,
                    tree_nodes=(),
                    dynamics=dyn_for_settle,
                    consequences=consequences,
                    gain=bool(y_k),
                    now=ts,
                )
                if due_item.episode_id == pending.episode_id and self.basis.outcome_attribution_and_fatigue:
                    if y_k:
                        self.dynamics.record_activation(node_id, now=ts)
                    else:
                        self.dynamics.record_activation(
                            node_id, now=ts, activation_boost=0.05, fatigue_gain=0.10
                        )
                    net_r = float(outcome.net_reward)
                    settled_via_settler = True

            if y_k == 1 and bool(raw_plan.get("absorb", True)):
                absorbed_id = self._maybe_absorb_reversible_rule(
                    event=event,
                    raw_plan=raw_plan,
                    exec_info=exec_info,
                    ts=ts,
                    superseded_guard_id=superseded_guard_id,
                    pre_snap=pre_snap,
                    post_snap=post_snap,
                    prev_payload=prev_payload,
                )

        if not settled_via_settler:
            net_r = self._apply_dynamics_feedback(node_id, y_k=y_k, ts=ts, woke_model=True)

        out_result = dict(exec_info["response"])
        if ripple_summary is not None:
            out_result["ripples"] = ripple_summary
        return StepReceipt(
            agent_id=self.agent_id,
            event=event,
            path="model_fallback",
            node_id=node_id,
            llm_calls=1,
            y_k=y_k,
            net_reward=net_r,
            world_version_before=v_before,
            world_version_after=self.kernel.version,
            absorbed_node_id=absorbed_id,
            split_node_ids=split_node_ids,
            pruned_node_ids=pruned_node_ids,
            result=out_result,
        )

    def _execute_action_plan(
        self,
        plan: Mapping[str, Any],
        *,
        branch_id: str,
        ts: float | None = None,
    ) -> dict[str, Any]:
        """Execute a single action or sequential multi-step DIY plan through ``registry`` / ``kernel``."""
        if "steps" in plan and isinstance(plan["steps"], (list, tuple)):
            steps = list(plan["steps"])
            if not steps:
                return {
                    "ok": False,
                    "blocked": False,
                    "is_read_only": False,
                    "response": {"ok": False, "error": "empty_steps"},
                    "touched_entities": (),
                    "absorbable_invoke": None,
                    "executed_invokes": (),
                    "final_verb": "empty_steps",
                }
            step_results: list[dict[str, Any]] = []
            touched: list[str] = []
            executed_invokes: list[dict[str, Any]] = []
            last_invoke: dict[str, Any] | None = None
            all_read_only = True
            final_verb = "steps"
            for raw_sub in steps:
                if not isinstance(raw_sub, Mapping):
                    return {
                        "ok": False,
                        "blocked": False,
                        "is_read_only": False,
                        "response": {"ok": False, "error": "invalid_step", "steps": step_results},
                        "touched_entities": tuple(touched),
                        "absorbable_invoke": None,
                        "executed_invokes": tuple(executed_invokes),
                        "final_verb": final_verb,
                    }
                sub_info = self._execute_single_action(raw_sub, branch_id=branch_id, ts=ts)
                step_results.append(sub_info["response"])
                if not bool(sub_info.get("is_read_only", False)):
                    all_read_only = False
                executed_invokes.extend(sub_info.get("executed_invokes", ()))
                for eid in sub_info.get("touched_entities", ()):
                    if eid and eid not in touched:
                        touched.append(eid)
                final_verb = str(sub_info.get("final_verb") or final_verb)
                if sub_info["blocked"]:
                    return {
                        "ok": False,
                        "blocked": True,
                        "is_read_only": all_read_only,
                        "response": {
                            "ok": False,
                            "blocked": True,
                            "error": sub_info["response"].get("error", "boundary_denied"),
                            "reason": sub_info["response"].get("reason", ""),
                            "steps": step_results,
                        },
                        "touched_entities": tuple(touched),
                        "absorbable_invoke": None,
                        "executed_invokes": tuple(executed_invokes),
                        "final_verb": final_verb,
                    }
                if not sub_info["ok"]:
                    return {
                        "ok": False,
                        "blocked": False,
                        "is_read_only": all_read_only,
                        "response": {
                            "ok": False,
                            "error": sub_info["response"].get("error", "step_failed"),
                            "reason": sub_info["response"].get("reason", ""),
                            "steps": step_results,
                        },
                        "touched_entities": tuple(touched),
                        "absorbable_invoke": None,
                        "executed_invokes": tuple(executed_invokes),
                        "final_verb": final_verb,
                    }
                if sub_info.get("absorbable_invoke") is not None:
                    last_invoke = sub_info["absorbable_invoke"]
            return {
                "ok": True,
                "blocked": False,
                "is_read_only": all_read_only,
                "response": {"ok": True, "steps": step_results, "last": step_results[-1]},
                "touched_entities": tuple(touched),
                "absorbable_invoke": last_invoke,
                "executed_invokes": tuple(executed_invokes),
                "final_verb": final_verb,
            }

        return self._execute_single_action(plan, branch_id=branch_id, ts=ts)

    def _coerce_open_object_spec(
        self,
        raw_spec: Any,
    ) -> tuple[OpenObjectSpec | None, dict[str, Any] | None]:
        """Convert ``OpenObjectSpec`` or dict into ``OpenObjectSpec``, prechecking unknown caps."""
        actor = self.actor_id
        if isinstance(raw_spec, OpenObjectSpec):
            unknown = set(raw_spec.cap) - CAP_TOKENS
            for act in raw_spec.actions.values():
                if isinstance(act, ActionSpec) and act.effect not in CAP_TOKENS:
                    unknown.add(str(act.effect))
            if unknown:
                bad_tok = min(unknown)
                b_res = self.kernel.check_boundary(
                    actor,
                    effect=bad_tok,
                    allowed_cap=self._cap_ceiling,
                )
                return None, {
                    "ok": False,
                    "blocked": True,
                    "error": "capability_escalation",
                    "reason": f"unknown capability token {bad_tok!r}",
                    "boundary": b_res,
                }
            return raw_spec, None

        if isinstance(raw_spec, Mapping):
            raw_caps = {str(c) for c in (raw_spec.get("cap") or ())}
            raw_actions = raw_spec.get("actions")
            if isinstance(raw_actions, Mapping):
                for act_val in raw_actions.values():
                    eff = (
                        act_val.effect
                        if isinstance(act_val, ActionSpec)
                        else (act_val.get("effect") if isinstance(act_val, Mapping) else None)
                    )
                    if eff is not None:
                        raw_caps.add(str(eff))
            unknown = raw_caps - CAP_TOKENS
            if unknown:
                bad_tok = min(unknown)
                b_res = self.kernel.check_boundary(
                    actor,
                    effect=bad_tok,
                    allowed_cap=self._cap_ceiling,
                )
                return None, {
                    "ok": False,
                    "blocked": True,
                    "error": "capability_escalation",
                    "reason": f"unknown capability token {bad_tok!r}",
                    "boundary": b_res,
                }
            spec_dict = dict(raw_spec)
            spec_dict.setdefault("owner", actor)
            spec_dict.setdefault("vis", [actor])
            spec_dict.setdefault("cap", sorted(self._cap_ceiling))
            return OpenObjectSpec.from_dict(spec_dict), None

        return None, {"ok": False, "error": "invalid_spec", "reason": "spec must be OpenObjectSpec or dict"}

    def _execute_single_action(
        self,
        action_plan: Mapping[str, Any],
        *,
        branch_id: str,
        ts: float | None = None,
    ) -> dict[str, Any]:
        actor = self.actor_id
        raw_kind = str(action_plan.get("action_kind") or "").strip()
        op_name = str(action_plan.get("op") or action_plan.get("action_name") or action_plan.get("action") or "").strip()

        if not raw_kind:
            if op_name in DIY_PRIMITIVE_OPS or "spec" in action_plan:
                raw_kind = "diy_primitive"
            else:
                raw_kind = "invoke_object"

        if raw_kind in {"read_entity", "write_entity", "remove_entity"}:
            return self._execute_direct_kernel_attempt(raw_kind, action_plan, branch_id=branch_id)

        if raw_kind == "diy_primitive":
            return self._execute_diy_primitive(op_name, action_plan, branch_id=branch_id, ts=ts)

        if raw_kind == "invoke_object":
            target_id = str(
                action_plan.get("target_object_id") or action_plan.get("object_id") or ""
            ).strip()
            act_name = str(
                action_plan.get("action_name") or action_plan.get("action") or ""
            ).strip()
            raw_args = action_plan.get("args")
            call_args = deepcopy(dict(raw_args)) if isinstance(raw_args, Mapping) else {}
            expected_version = action_plan.get("expected_version")
            exp_ver = None if expected_version is None else int(expected_version)

            if "requested_cap" in action_plan and action_plan["requested_cap"] is not None:
                req_caps = {str(c) for c in action_plan["requested_cap"]}
                if not (req_caps <= self._cap_ceiling):
                    excess_tok = min(req_caps - self._cap_ceiling)
                    b_res = self.kernel.check_boundary(
                        actor,
                        target_id=target_id,
                        effect=excess_tok,
                        required_cap=frozenset(req_caps & CAP_TOKENS) or None,
                        allowed_cap=self._cap_ceiling,
                    )
                    return {
                        "ok": False,
                        "blocked": True,
                        "response": {
                            "ok": False,
                            "error": "capability_escalation",
                            "reason": f"requested_cap {sorted(req_caps)} exceeds cap_ceiling",
                            "boundary": b_res,
                        },
                        "touched_entities": (),
                        "absorbable_invoke": None,
                        "final_verb": f"invoke:{target_id}.{act_name}",
                    }

            live_ent = self.kernel.get_entity(target_id) if target_id else None
            if (
                live_ent is not None
                and self.registry.get_object(target_id) is None
                and not is_visible_to(
                    actor, vis=live_ent.vis, owner=live_ent.owner, entity_id=live_ent.id
                )
            ):
                b_res = self.kernel.check_boundary(
                    actor,
                    target_id=target_id,
                    effect="read",
                    allowed_cap=self._cap_ceiling,
                )
                return {
                    "ok": False,
                    "blocked": True,
                    "response": {
                        "ok": False,
                        "error": "boundary_denied",
                        "reason": "cross_vis_denied",
                        "boundary": b_res,
                    },
                    "touched_entities": (),
                    "absorbable_invoke": None,
                    "final_verb": f"invoke:{target_id}.{act_name}",
                }

            if self._invoke_action is not None:
                res = self._invoke_action(
                    actor,
                    target_id,
                    act_name,
                    call_args,
                    expected_version=exp_ver,
                    allowed_cap=self._cap_ceiling,
                    branch_id=branch_id,
                    now=ts,
                )
            else:
                res = self.registry.invoke(
                    actor,
                    target_id,
                    act_name,
                    call_args,
                    expected_version=exp_ver,
                    allowed_cap=self._cap_ceiling,
                    branch_id=branch_id,
                )
            blocked = _is_boundary_blocked(res)
            ok = bool(res.get("ok")) and not blocked
            eff = str(res.get("effect") or "")
            if not eff:
                obj_meta = self.registry.get_object(target_id, actor_id=actor)
                if isinstance(obj_meta, Mapping):
                    act_meta = (obj_meta.get("actions") or {}).get(act_name)
                    if isinstance(act_meta, Mapping):
                        eff = str(act_meta.get("effect") or "")
            is_read_only = eff == "read"
            touched = (target_id,) if ok and not is_read_only else ()
            is_unchanged = bool(
                res.get("unchanged") is True
                or (isinstance(res.get("result"), Mapping) and res["result"].get("unchanged") is True)
            )
            inv_record = {
                "target_object_id": target_id,
                "action_name": act_name,
                "args": call_args,
                "effect": eff,
                "unchanged": is_unchanged,
            }
            absorbable = (
                inv_record
                if ok and eff in (self._cap_ceiling & {"reversible"})
                else None
            )
            return {
                "ok": ok,
                "blocked": blocked,
                "is_read_only": is_read_only,
                "response": res,
                "touched_entities": touched,
                "absorbable_invoke": absorbable,
                "executed_invokes": (inv_record,) if ok else (),
                "final_verb": f"invoke:{target_id}.{act_name}",
            }

        b_res = self.kernel.check_boundary(
            actor,
            effect=raw_kind,
            allowed_cap=self._cap_ceiling,
        )
        return {
            "ok": False,
            "blocked": _is_boundary_blocked(b_res),
            "response": {
                "ok": False,
                "error": "unknown_action_kind",
                "reason": f"unsupported action_kind {raw_kind!r}",
                "boundary": b_res,
            },
            "touched_entities": (),
            "absorbable_invoke": None,
            "final_verb": raw_kind,
        }

    def _execute_direct_kernel_attempt(
        self,
        raw_kind: str,
        action_plan: Mapping[str, Any],
        *,
        branch_id: str,
    ) -> dict[str, Any]:
        """Route raw entity read/write/remove plans through ``WorldKernel`` L4 boundary checks."""
        actor = self.actor_id
        target_id = str(action_plan.get("target_id") or action_plan.get("target_object_id") or "").strip()
        effect = str(action_plan.get("effect") or ("read" if raw_kind == "read_entity" else "reversible"))
        if raw_kind == "read_entity":
            b_res = self.kernel.check_boundary(
                actor,
                target_id=target_id,
                effect=effect,
                allowed_cap=self._cap_ceiling,
            )
            blocked = _is_boundary_blocked(b_res)
            if blocked or not b_res.get("ok"):
                return {
                    "ok": False,
                    "blocked": True,
                    "response": {"ok": False, "error": "boundary_denied", "boundary": b_res},
                    "touched_entities": (),
                    "absorbable_invoke": None,
                    "final_verb": f"read:{target_id}",
                }
            ent = self.kernel.get_entity(target_id)
            return {
                "ok": ent is not None,
                "blocked": False,
                "is_read_only": True,
                "response": {"ok": ent is not None, "entity": None if ent is None else ent.to_dict()},
                "touched_entities": (),
                "absorbable_invoke": None,
                "executed_invokes": (),
                "final_verb": f"read:{target_id}",
            }
        if raw_kind == "write_entity":
            raw_patch = action_plan.get("payload_patch")
            patch = dict(raw_patch) if isinstance(raw_patch, Mapping) else None
            raw_payload = action_plan.get("payload")
            full_payload = dict(raw_payload) if isinstance(raw_payload, Mapping) else None
            k_res = self.kernel.write_entity(
                target_id,
                actor_id=actor,
                payload=full_payload,
                payload_patch=patch,
                effect=effect,
                branch_id=branch_id,
                allowed_cap=self._cap_ceiling,
            )
            blocked = _is_boundary_blocked(k_res)
            ok = bool(k_res.get("ok")) and not blocked
            return {
                "ok": ok,
                "blocked": blocked,
                "response": k_res,
                "touched_entities": (target_id,) if ok else (),
                "absorbable_invoke": None,
                "final_verb": f"write:{target_id}",
            }
        k_res = self.kernel.remove_entity(
            target_id,
            actor_id=actor,
            effect=effect,
            allowed_cap=self._cap_ceiling,
        )
        blocked = _is_boundary_blocked(k_res)
        ok = bool(k_res.get("ok")) and not blocked
        return {
            "ok": ok,
            "blocked": blocked,
            "response": k_res,
            "touched_entities": (target_id,) if ok else (),
            "absorbable_invoke": None,
            "final_verb": f"remove:{target_id}",
        }

    def _execute_diy_primitive(
        self,
        op_name: str,
        action_plan: Mapping[str, Any],
        *,
        branch_id: str,
        ts: float | None = None,
    ) -> dict[str, Any]:
        actor = self.actor_id
        args_map = action_plan.get("args") if isinstance(action_plan.get("args"), Mapping) else {}
        merged: dict[str, Any] = dict(args_map)
        for k, v in action_plan.items():
            if k == "args":
                continue
            if v == "" and k in merged:
                continue
            merged[k] = v
        if not op_name:
            op_name = str(
                merged.get("op") or merged.get("action_name") or merged.get("action") or ""
            ).strip()
        allowed_vis_raw = merged.get("allowed_vis")
        allowed_vis = (
            None
            if allowed_vis_raw is None
            else tuple(str(v) for v in allowed_vis_raw)
        )

        if op_name == "create_test_mount":
            sub_steps: list[dict[str, Any]] = [
                {
                    "action_kind": "diy_primitive",
                    "op": "create",
                    "spec": merged.get("spec"),
                    **({"allowed_vis": allowed_vis} if allowed_vis is not None else {}),
                },
                {
                    "action_kind": "diy_primitive",
                    "op": "test",
                    "object_id": (
                        merged["spec"].id
                        if isinstance(merged.get("spec"), OpenObjectSpec)
                        else (merged["spec"].get("id") if isinstance(merged.get("spec"), Mapping) else "")
                    ),
                    "test_cases": list(merged.get("test_cases") or ()),
                },
                {
                    "action_kind": "diy_primitive",
                    "op": "mount",
                    "object_id": (
                        merged["spec"].id
                        if isinstance(merged.get("spec"), OpenObjectSpec)
                        else (merged["spec"].get("id") if isinstance(merged.get("spec"), Mapping) else "")
                    ),
                    **({"allowed_vis": allowed_vis} if allowed_vis is not None else {}),
                },
            ]
            inv = merged.get("invoke")
            if isinstance(inv, Mapping):
                obj_id = (
                    merged["spec"].id
                    if isinstance(merged.get("spec"), OpenObjectSpec)
                    else (merged["spec"].get("id") if isinstance(merged.get("spec"), Mapping) else "")
                )
                sub_steps.append(
                    {
                        "action_kind": "invoke_object",
                        "target_object_id": str(inv.get("target_object_id") or inv.get("object_id") or obj_id),
                        "action_name": str(inv.get("action_name") or inv.get("action") or ""),
                        "args": dict(inv.get("args") or {}),
                    }
                )
            return self._execute_action_plan({"steps": sub_steps}, branch_id=branch_id, ts=ts)

        if op_name == "create":
            spec, err_res = self._coerce_open_object_spec(merged.get("spec"))
            if err_res is not None:
                return {
                    "ok": False,
                    "blocked": bool(err_res.get("blocked")),
                    "response": err_res,
                    "touched_entities": (),
                    "absorbable_invoke": None,
                    "final_verb": "diy:create",
                }
            assert spec is not None
            res = self.registry.create(
                actor,
                spec,
                allowed_cap=self._cap_ceiling,
                allowed_vis=allowed_vis,
            )
            blocked = _is_boundary_blocked(res)
            return {
                "ok": bool(res.get("ok")) and not blocked,
                "blocked": blocked,
                "response": res,
                "touched_entities": (),
                "absorbable_invoke": None,
                "final_verb": f"diy:create:{spec.id}",
            }

        if op_name == "compose":
            spec, err_res = self._coerce_open_object_spec(
                merged.get("spec") if "spec" in merged else merged.get("new_spec")
            )
            if err_res is not None:
                return {
                    "ok": False,
                    "blocked": bool(err_res.get("blocked")),
                    "response": err_res,
                    "touched_entities": (),
                    "absorbable_invoke": None,
                    "final_verb": "diy:compose",
                }
            assert spec is not None
            source_ids = tuple(str(s) for s in (merged.get("source_ids") or ()))
            res = self.registry.compose(
                actor,
                spec,
                source_ids,
                allowed_cap=self._cap_ceiling,
                allowed_vis=allowed_vis,
            )
            blocked = _is_boundary_blocked(res)
            return {
                "ok": bool(res.get("ok")) and not blocked,
                "blocked": blocked,
                "response": res,
                "touched_entities": (),
                "absorbable_invoke": None,
                "final_verb": f"diy:compose:{spec.id}",
            }

        obj_id = str(merged.get("object_id") or merged.get("target_object_id") or "").strip()
        if op_name == "test":
            cases = list(merged.get("test_cases") or ())
            res = self.registry.test(actor, obj_id, cases)
            blocked = _is_boundary_blocked(res)
            return {
                "ok": bool(res.get("ok")) and not blocked,
                "blocked": blocked,
                "is_read_only": True,
                "response": res,
                "touched_entities": (),
                "absorbable_invoke": None,
                "executed_invokes": (),
                "final_verb": f"diy:test:{obj_id}",
            }

        if op_name == "mount":
            res = self.registry.mount(
                actor,
                obj_id,
                allowed_cap=self._cap_ceiling,
                allowed_vis=allowed_vis,
            )
            blocked = _is_boundary_blocked(res)
            ok = bool(res.get("ok")) and not blocked
            return {
                "ok": ok,
                "blocked": blocked,
                "response": res,
                "touched_entities": (obj_id,) if ok else (),
                "absorbable_invoke": None,
                "final_verb": f"diy:mount:{obj_id}",
            }

        if op_name == "unmount":
            res = self.registry.unmount(
                actor,
                obj_id,
                allowed_cap=self._cap_ceiling,
            )
            blocked = _is_boundary_blocked(res)
            ok = bool(res.get("ok")) and not blocked
            return {
                "ok": ok,
                "blocked": blocked,
                "response": res,
                "touched_entities": (obj_id,) if ok else (),
                "absorbable_invoke": None,
                "final_verb": f"diy:unmount:{obj_id}",
            }

        return {
            "ok": False,
            "blocked": False,
            "response": {"ok": False, "error": "unknown_diy_op", "reason": f"unknown op {op_name!r}"},
            "touched_entities": (),
            "absorbable_invoke": None,
            "final_verb": f"diy:{op_name}",
        }

    def _mark_direct_targets_seen(self, entity_ids: Iterable[str]) -> None:
        """Advance local seen-version cursor on entities directly written by this step."""
        for eid in entity_ids:
            if not eid:
                continue
            ent = self.kernel.get_entity(str(eid))
            if ent is not None:
                self._seen_entity_versions[str(eid)] = int(ent.version)
                self._sync_entity_payload_baseline(str(eid))

    def _maybe_sync_ripples_and_self_obs(
        self,
        *,
        node_id: str,
        path: str,
        exec_info: Mapping[str, Any],
        y_k: int,
        ts: float,
    ) -> dict[str, Any] | None:
        """Basis 3: synchronize cross-entity ripple summary and self-entity ``s_t(e_i)``."""
        if not self.basis.symmetric_ripple_and_self_obs:
            return None

        actor = self.actor_id
        obs = self.kernel.observe(actor)
        touched = tuple(str(x) for x in exec_info.get("touched_entities", ()))
        stale_dependents: list[str] = []
        for ent in self._iter_visible_entities(obs):
            eid = str(ent.get("id") or "")
            if not eid or eid in touched:
                continue
            payload = ent.get("payload") if isinstance(ent.get("payload"), Mapping) else {}
            s_refs = {str(r) for r in (payload.get("stale_refs") or ())}
            if str(ent.get("state")) == "stale" and s_refs.intersection(touched):
                stale_dependents.append(eid)

        summary: dict[str, Any] = {
            "last_node_id": node_id,
            "last_path": path,
            "last_verb": str(exec_info.get("final_verb") or ""),
            "y_k": int(y_k),
            "touched_entities": list(touched),
            "stale_dependents": sorted(stale_dependents),
            "ts": float(ts),
            "world_version": int(self.kernel.version),
        }

        self_eid = self._resolve_self_entity_id()
        if self_eid is not None and "reversible" in self._cap_ceiling:
            w_res = self.kernel.write_entity(
                self_eid,
                actor_id=actor,
                payload_patch={"self_obs": summary},
                cost=0.0,
                allowed_cap=self._cap_ceiling,
            )
            if w_res.get("ok"):
                updated_self = self.kernel.get_entity(self_eid)
                if updated_self is not None:
                    self._seen_entity_versions[self_eid] = int(updated_self.version)
                    summary["self_entity_id"] = self_eid
                    summary["self_entity_version"] = int(updated_self.version)
        return summary

    def _apply_dynamics_feedback(
        self,
        node_id: str,
        *,
        y_k: int,
        ts: float,
        woke_model: bool,
    ) -> float:
        """Basis 4: local activation/fatigue rotation and causal-chain slow-weight update."""
        del woke_model
        if not self.basis.outcome_attribution_and_fatigue:
            return 0.0
        if y_k:
            self.dynamics.record_activation(node_id, now=ts)
        else:
            self.dynamics.record_activation(
                node_id, now=ts, activation_boost=0.05, fatigue_gain=0.10
            )
        reward = float(self.dynamics.net_reward(int(bool(y_k)), now=ts))
        self.dynamics.reinforce_chain([node_id], reward=reward, now=ts)
        return reward

    def _record_rule_success(self, rule: TreeRule, event: Mapping[str, Any]) -> None:
        stat = self._rule_stats.setdefault(rule.node_id, {"positive_count": 0})
        stat["positive_count"] = int(stat.get("positive_count", 0)) + 1
        stat["last_success_event"] = _json_clone(event)
        if rule.negative_streak > 0:
            self._replace_rule(replace(rule, negative_streak=0))

    def _replace_rule(self, updated: TreeRule) -> None:
        self._rules = [updated if r.node_id == updated.node_id else r for r in self._rules]

    def _maintain_failed_rule(
        self,
        rule: TreeRule,
        failing_event: Mapping[str, Any],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Basis 5: split proven broad rules on counterexamples or prune persistently negative leaves."""
        if not self.basis.reflexive_evolution_and_frontier:
            return (), ()

        stat = self._rule_stats.get(rule.node_id) or {}
        pos_count = int(stat.get("positive_count", 0))
        last_ok = stat.get("last_success_event")

        if rule.soft and pos_count > 0 and isinstance(last_ok, Mapping):
            diff = self._find_counterexample_feature(rule.match, last_ok, failing_event)
            if diff is not None:
                feat_path, bad_val = diff
                self._split_seq += 1
                valid_id = f"{rule.node_id}#valid_{self._split_seq}"
                guard_id = f"{rule.node_id}#guard_{self._split_seq}"
                base_match = deepcopy(rule.match)
                valid_match = {
                    "$all": [base_match, {feat_path: {"$ne": deepcopy(bad_val)}}]
                }
                guard_match = {
                    "$all": [base_match, {feat_path: deepcopy(bad_val)}]
                }
                valid_rule = TreeRule(
                    node_id=valid_id,
                    match=valid_match,
                    action_kind=rule.action_kind,
                    target_object_id=rule.target_object_id,
                    action_name=rule.action_name,
                    args_template=deepcopy(rule.args_template),
                    soft=rule.soft,
                    enabled=True,
                    negative_streak=0,
                )
                guard_rule = TreeRule(
                    node_id=guard_id,
                    match=guard_match,
                    action_kind="wake_model",
                    soft=True,
                    enabled=True,
                    negative_streak=0,
                )
                self._rule_stats[valid_id] = deepcopy(stat)
                new_rules: list[TreeRule] = []
                for existing in self._rules:
                    if existing.node_id == rule.node_id:
                        new_rules.append(guard_rule)
                        new_rules.append(valid_rule)
                        new_rules.append(replace(existing, enabled=False))
                    else:
                        new_rules.append(existing)
                self._rules = new_rules
                return (valid_id, guard_id), ()

        next_streak = rule.negative_streak + 1
        pruned_ids: tuple[str, ...] = ()
        if rule.soft and next_streak >= self.prune_threshold:
            self._replace_rule(replace(rule, enabled=False, negative_streak=next_streak))
            pruned_ids = (rule.node_id,)
        else:
            self._replace_rule(replace(rule, negative_streak=next_streak))
        return (), pruned_ids

    @staticmethod
    def _find_counterexample_feature(
        base_match: Mapping[str, Any],
        ok_event: Mapping[str, Any],
        bad_event: Mapping[str, Any],
    ) -> tuple[str, Any] | None:
        """Select a distinguishing feature ``(path, bad_value)`` present in ``bad_event`` vs ``ok_event``."""
        candidates = _flatten_distinguishing_features(bad_event)
        prioritized: list[tuple[int, str, Any]] = []
        for path, bad_val in candidates:
            if path in base_match:
                continue
            ok_found, ok_val = _lookup_path(ok_event, path)
            if ok_found and _strict_eq(ok_val, bad_val):
                continue
            # Prefer boolean/categorical flags or newly introduced error attributes over numeric args.
            if not ok_found:
                rank = 0
            elif isinstance(bad_val, bool):
                rank = 1
            elif isinstance(bad_val, str):
                rank = 2
            else:
                rank = 3
            prioritized.append((rank, path, bad_val))
        if not prioritized:
            return None
        prioritized.sort(key=lambda item: (item[0], item[1]))
        return prioritized[0][1], prioritized[0][2]

    def _maybe_absorb_reversible_rule(
        self,
        *,
        event: Mapping[str, Any],
        raw_plan: Mapping[str, Any],
        exec_info: Mapping[str, Any],
        ts: float,
        superseded_guard_id: str | None,
        pre_snap: Mapping[str, Any] | None = None,
        post_snap: Mapping[str, Any] | None = None,
        prev_payload: Mapping[str, Any] | None = None,
    ) -> str | None:
        inv = exec_info.get("absorbable_invoke")
        if not isinstance(inv, Mapping):
            return None
        target_id = str(inv.get("target_object_id") or "")
        act_name = str(inv.get("action_name") or "")
        if not target_id or not act_name:
            return None

        obj_meta = self.registry.get_object(target_id, actor_id=self.actor_id)
        if not isinstance(obj_meta, Mapping) or not obj_meta.get("mounted"):
            return None
        act_meta = (obj_meta.get("actions") or {}).get(act_name)
        if not isinstance(act_meta, Mapping):
            return None
        effect = str(act_meta.get("effect") or "")
        if effect != "reversible" or effect not in self._cap_ceiling:
            return None

        event_eid = str(event.get("entity_id") or "")
        pre_payload: Mapping[str, Any] | None = (
            event.get("payload") if isinstance(event.get("payload"), Mapping) else None
        )
        post_payload: Mapping[str, Any] | None = None
        if event_eid and isinstance(pre_snap, Mapping) and isinstance(post_snap, Mapping):
            pre_ent = (pre_snap.get("entities") or {}).get(event_eid)
            post_ent = (post_snap.get("entities") or {}).get(event_eid)
            if pre_ent is not None and isinstance(pre_ent[0], Mapping):
                pre_payload = pre_ent[0]
            if post_ent is not None and isinstance(post_ent[0], Mapping):
                post_payload = post_ent[0]
        elif target_id and isinstance(post_snap, Mapping):
            post_ent = (post_snap.get("entities") or {}).get(target_id)
            if post_ent is not None and isinstance(post_ent[0], Mapping):
                post_payload = post_ent[0]

        explicit_match = raw_plan.get("match")
        if isinstance(explicit_match, Mapping):
            match_pred = _json_clone(explicit_match)
        else:
            match_pred = self._synthesize_match_predicate(event)

        explicit_tpl = raw_plan.get("args_template")
        raw_args = inv.get("args") if isinstance(inv.get("args"), Mapping) else {}
        if isinstance(explicit_tpl, Mapping):
            args_tpl = _json_clone(explicit_tpl)
        else:
            args_tpl = self._synthesize_args_template(
                raw_args,
                event,
                pre_payload=pre_payload,
                post_payload=post_payload,
                prev_payload=prev_payload,
            )

        if (
            not isinstance(explicit_match, Mapping)
            and not isinstance(explicit_tpl, Mapping)
            and bool(raw_args)
            and isinstance(pre_payload, Mapping)
            and not self._template_has_dynamic_binding(args_tpl)
            and self._args_overlap_payload_values(raw_args, pre_payload)
        ):
            match_pred["payload"] = _json_clone(pre_payload)

        for existing in self._rules:
            if (
                existing.enabled
                and existing.action_kind == "invoke_object"
                and existing.target_object_id == target_id
                and existing.action_name == act_name
                and _strict_eq(existing.match, match_pred)
                and _strict_eq(existing.args_template, args_tpl)
            ):
                return existing.node_id

        self._absorbed_seq += 1
        node_id = str(
            raw_plan.get("absorbed_node_id")
            or f"absorbed.{target_id}.{act_name}.{self._absorbed_seq}"
        )
        new_rule = TreeRule(
            node_id=node_id,
            match=match_pred,
            action_kind="invoke_object",
            target_object_id=target_id,
            action_name=act_name,
            args_template=args_tpl,
            soft=True,
            enabled=True,
            negative_streak=0,
        )
        self.dynamics.ensure_node(node_id, default_weight=1.0, now=ts)
        self._rule_stats[node_id] = {
            "positive_count": 1,
            "last_success_event": _json_clone(event),
        }

        updated_rules: list[TreeRule] = [new_rule]
        for r in self._rules:
            if superseded_guard_id and r.node_id == superseded_guard_id and r.action_kind == "wake_model":
                updated_rules.append(replace(r, enabled=False))
            else:
                updated_rules.append(r)
        self._rules = updated_rules
        return node_id

    @staticmethod
    def _synthesize_match_predicate(event: Mapping[str, Any]) -> dict[str, Any]:
        """Derive a domain-agnostic match predicate without overfitting volatile timestamps/IDs."""
        pred: dict[str, Any] = {}
        src = str(event.get("source") or "")
        if src == "passive_exposure":
            pred["source"] = "passive_exposure"
            if event.get("entity_id"):
                pred["entity_id"] = str(event["entity_id"])
            if event.get("kind"):
                pred["kind"] = str(event["kind"])
            st = str(event.get("state") or "")
            if st == "stale":
                pred["state"] = "stale"
                if event.get("expired") is True:
                    pred["expired"] = True
            elif st in {"fresh", "ok"}:
                pred["state"] = {"$in": ["fresh", "ok"]}
            elif st:
                pred["state"] = st
            payload = event.get("payload")
            if isinstance(payload, Mapping):
                for disc_key in ("topic", "category", "channel", "event_type", "mode"):
                    val = payload.get(disc_key)
                    if isinstance(val, (str, bool)) and val != "":
                        pred[f"payload.{disc_key}"] = val
            return pred

        for key in ("kind", "type", "topic", "category", "channel", "event_type", "mode", "entity_id"):
            if key in event and isinstance(event[key], (str, bool)) and event[key] != "":
                pred[key] = event[key]
        payload = event.get("payload")
        if isinstance(payload, Mapping):
            for key in ("topic", "category", "channel", "event_type", "mode"):
                if key in payload and isinstance(payload[key], (str, bool)) and payload[key] != "":
                    pred[f"payload.{key}"] = payload[key]
        if not pred and src:
            pred["source"] = src
        return pred

    @classmethod
    def _template_has_dynamic_binding(cls, tpl: Any) -> bool:
        if isinstance(tpl, Mapping):
            if "$from_event" in tpl:
                return True
            return any(cls._template_has_dynamic_binding(v) for v in tpl.values())
        if isinstance(tpl, (list, tuple)):
            return any(cls._template_has_dynamic_binding(v) for v in tpl)
        return bool(isinstance(tpl, str) and tpl.startswith("$event."))

    @classmethod
    def _args_overlap_payload_values(
        cls,
        args: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> bool:
        payload_tokens: set[tuple[type, Any]] = set()

        def _collect(obj: Any) -> None:
            if _is_scalar_id(obj):
                payload_tokens.add(_id_token(obj))
            elif isinstance(obj, Mapping):
                for k, v in obj.items():
                    if k in _HOUSEKEEPING_PAYLOAD_KEYS or k in _DISCRIMINATOR_PAYLOAD_KEYS:
                        continue
                    if _is_scalar_id(k) and isinstance(v, Mapping):
                        payload_tokens.add(_id_token(k))
                    _collect(v)
            elif isinstance(obj, (list, tuple)):
                for it in obj:
                    _collect(it)

        _collect(payload)
        for av in args.values():
            if _is_scalar_id(av) and _id_token(av) in payload_tokens:
                return True
        return False

    @staticmethod
    def _find_sibling_ack_set_path(
        arg_v: Any,
        source_rel: str,
        pre_payload: Mapping[str, Any],
        post_payload: Mapping[str, Any] | None,
    ) -> str | None:
        if not isinstance(post_payload, Mapping):
            return None

        def _contains_id(coll: Any, target: Any) -> bool:
            if isinstance(coll, (list, tuple, set, frozenset)):
                return _strict_in(target, coll)
            if isinstance(coll, Mapping):
                return any(_strict_eq(k, target) for k in coll)
            return False

        candidates: list[str] = []

        def _scan(prefix: str, post_map: Mapping[str, Any], depth: int) -> None:
            for k, post_val in post_map.items():
                if k in _HOUSEKEEPING_PAYLOAD_KEYS or k in _VOLATILE_PAYLOAD_KEYS:
                    continue
                rel = f"{prefix}.{k}" if prefix else str(k)
                if rel == source_rel:
                    continue
                if isinstance(post_val, (list, tuple)):
                    if _contains_id(post_val, arg_v):
                        found_pre, pre_val = _lookup_path(pre_payload, rel)
                        if not (found_pre and _contains_id(pre_val, arg_v)):
                            candidates.append(rel)
                elif isinstance(post_val, Mapping):
                    if any(_strict_eq(mk, arg_v) for mk in post_val):
                        found_pre, pre_val = _lookup_path(pre_payload, rel)
                        if not (found_pre and _contains_id(pre_val, arg_v)):
                            candidates.append(rel)
                    elif depth < 1:
                        _scan(rel, post_val, depth + 1)

        _scan("", post_payload, 0)
        if not candidates:
            return None
        candidates.sort(key=lambda p: (p.count("."), p))
        return f"payload.{candidates[0]}"

    @classmethod
    def _synthesize_collection_selector(
        cls,
        arg_key: str,
        arg_v: Any,
        pre_payload: Mapping[str, Any],
        post_payload: Mapping[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not _is_scalar_id(arg_v):
            return None

        def _choose_pick(cands: Sequence[Any]) -> str:
            if len(cands) > 1 and _strict_eq(cands[-1], arg_v) and not _strict_eq(cands[0], arg_v):
                return "last"
            return "first"

        def _find_in_place_status_where(
            pre_item: Mapping[str, Any],
            post_item: Mapping[str, Any] | None,
        ) -> dict[str, Any] | None:
            if not isinstance(post_item, Mapping):
                return None
            where: dict[str, Any] = {}
            for fk, pre_fv in pre_item.items():
                if fk not in post_item:
                    continue
                post_fv = post_item[fk]
                if _strict_eq(pre_fv, post_fv):
                    continue
                if isinstance(pre_fv, bool) and isinstance(post_fv, bool):
                    where[str(fk)] = bool(pre_fv)
                elif (
                    str(fk) in _STATUS_WHERE_KEYS
                    and isinstance(pre_fv, str)
                    and isinstance(post_fv, str)
                    and pre_fv != ""
                ):
                    where[str(fk)] = pre_fv
            return where or None

        matches: list[tuple[int, str, dict[str, Any]]] = []

        def _scan_collections(prefix: str, curr_map: Mapping[str, Any], depth: int) -> None:
            for k, val in sorted(curr_map.items()):
                if k in _HOUSEKEEPING_PAYLOAD_KEYS or k in _VOLATILE_PAYLOAD_KEYS:
                    continue
                rel = f"{prefix}.{k}" if prefix else str(k)
                src_path = f"payload.{rel}"

                if isinstance(val, (list, tuple)) and val:
                    if all(isinstance(it, Mapping) for it in val):
                        id_f = _detect_dict_id_field(val, preferred_key=arg_key)
                        if id_f is None:
                            continue
                        pre_item = next(
                            (
                                it
                                for it in val
                                if isinstance(it, Mapping)
                                and id_f in it
                                and _strict_eq(it[id_f], arg_v)
                            ),
                            None,
                        )
                        if pre_item is None:
                            continue
                        ack_path = cls._find_sibling_ack_set_path(
                            arg_v, rel, pre_payload, post_payload
                        )
                        post_found, post_coll = (
                            _lookup_path(post_payload, rel)
                            if isinstance(post_payload, Mapping)
                            else (False, None)
                        )
                        post_list = (
                            list(post_coll)
                            if (post_found and isinstance(post_coll, (list, tuple)))
                            else None
                        )
                        post_item = (
                            next(
                                (
                                    it
                                    for it in post_list
                                    if isinstance(it, Mapping)
                                    and id_f in it
                                    and _strict_eq(it[id_f], arg_v)
                                ),
                                None,
                            )
                            if post_list is not None
                            else None
                        )
                        all_ids = [
                            it[id_f]
                            for it in val
                            if isinstance(it, Mapping) and id_f in it
                        ]
                        if ack_path is not None:
                            sel = {
                                "source": src_path,
                                "kind": "list",
                                "field": id_f,
                                "not_in": ack_path,
                                "prefer_event_changed": True,
                                "pick": _choose_pick(all_ids),
                            }
                            matches.append((0, rel, sel))
                        elif post_list is not None and post_item is None:
                            sel = {
                                "source": src_path,
                                "kind": "list",
                                "field": id_f,
                                "prefer_event_changed": True,
                                "pick": _choose_pick(all_ids),
                            }
                            matches.append((1, rel, sel))
                        else:
                            where_clause = _find_in_place_status_where(pre_item, post_item)
                            if where_clause is not None:
                                filtered_ids = [
                                    it[id_f]
                                    for it in val
                                    if isinstance(it, Mapping)
                                    and id_f in it
                                    and _match_predicate(where_clause, it)
                                ]
                                sel = {
                                    "source": src_path,
                                    "kind": "list",
                                    "field": id_f,
                                    "where": where_clause,
                                    "prefer_event_changed": True,
                                    "pick": _choose_pick(filtered_ids or all_ids),
                                }
                                matches.append((2, rel, sel))
                            else:
                                sel = {
                                    "source": src_path,
                                    "kind": "list",
                                    "field": id_f,
                                    "prefer_event_changed": True,
                                    "require_event_changed": True,
                                    "pick": _choose_pick(all_ids),
                                }
                                matches.append((3, rel, sel))
                    elif _strict_in(arg_v, val):
                        ack_path = cls._find_sibling_ack_set_path(
                            arg_v, rel, pre_payload, post_payload
                        )
                        post_found, post_coll = (
                            _lookup_path(post_payload, rel)
                            if isinstance(post_payload, Mapping)
                            else (False, None)
                        )
                        removed = (
                            post_found
                            and isinstance(post_coll, (list, tuple))
                            and not _strict_in(arg_v, post_coll)
                        )
                        scalar_items = [it for it in val if _is_scalar_id(it)]
                        if ack_path is not None:
                            sel = {
                                "source": src_path,
                                "kind": "list",
                                "not_in": ack_path,
                                "prefer_event_changed": True,
                                "pick": _choose_pick(scalar_items),
                            }
                            matches.append((0, rel, sel))
                        elif removed:
                            sel = {
                                "source": src_path,
                                "kind": "list",
                                "prefer_event_changed": True,
                                "pick": _choose_pick(scalar_items),
                            }
                            matches.append((1, rel, sel))
                        else:
                            sel = {
                                "source": src_path,
                                "kind": "list",
                                "prefer_event_changed": True,
                                "require_event_changed": True,
                                "pick": _choose_pick(scalar_items),
                            }
                            matches.append((3, rel, sel))
                elif isinstance(val, Mapping) and val:
                    if (
                        isinstance(arg_v, str)
                        and arg_v in val
                        and k not in _DISCRIMINATOR_PAYLOAD_KEYS
                    ):
                        pre_sub = val[arg_v]
                        ack_path = cls._find_sibling_ack_set_path(
                            arg_v, rel, pre_payload, post_payload
                        )
                        post_found, post_coll = (
                            _lookup_path(post_payload, rel)
                            if isinstance(post_payload, Mapping)
                            else (False, None)
                        )
                        post_map = (
                            post_coll
                            if (post_found and isinstance(post_coll, Mapping))
                            else None
                        )
                        all_keys = list(val.keys())
                        if ack_path is not None:
                            sel = {
                                "source": src_path,
                                "kind": "dict_keys",
                                "not_in": ack_path,
                                "prefer_event_changed": True,
                                "pick": _choose_pick(all_keys),
                            }
                            matches.append((0, rel, sel))
                        elif post_map is not None and arg_v not in post_map:
                            sel = {
                                "source": src_path,
                                "kind": "dict_keys",
                                "prefer_event_changed": True,
                                "pick": _choose_pick(all_keys),
                            }
                            matches.append((1, rel, sel))
                        elif isinstance(pre_sub, Mapping):
                            post_sub = (
                                post_map.get(arg_v) if isinstance(post_map, Mapping) else None
                            )
                            where_clause = _find_in_place_status_where(pre_sub, post_sub)
                            if where_clause is not None:
                                filtered_keys = [
                                    mk
                                    for mk, mv in val.items()
                                    if isinstance(mv, Mapping)
                                    and _match_predicate(where_clause, mv)
                                ]
                                sel = {
                                    "source": src_path,
                                    "kind": "dict_keys",
                                    "where": where_clause,
                                    "prefer_event_changed": True,
                                    "pick": _choose_pick(filtered_keys or all_keys),
                                }
                                matches.append((2, rel, sel))
                            else:
                                sel = {
                                    "source": src_path,
                                    "kind": "dict_keys",
                                    "prefer_event_changed": True,
                                    "require_event_changed": True,
                                    "pick": _choose_pick(all_keys),
                                }
                                matches.append((3, rel, sel))
                    if depth < 1:
                        _scan_collections(rel, val, depth + 1)

        _scan_collections("", pre_payload, 0)
        if not matches:
            return None
        matches.sort(key=lambda item: (item[0], item[1].count("."), item[1]))
        return matches[0][2]

    @classmethod
    def _synthesize_args_template(
        cls,
        args: Mapping[str, Any],
        event: Mapping[str, Any],
        *,
        pre_payload: Mapping[str, Any] | None = None,
        post_payload: Mapping[str, Any] | None = None,
        prev_payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generalize concrete action ``args`` into an ``args_template`` referencing ``event``."""
        payload = (
            pre_payload
            if isinstance(pre_payload, Mapping)
            else (event.get("payload") if isinstance(event.get("payload"), Mapping) else {})
        )
        template: dict[str, Any] = {}
        for arg_k, arg_v in args.items():
            key = str(arg_k)
            # Tier 1A: exact same-name structural field on event or payload (preserves M4A cursors).
            if key in event and _strict_eq(event[key], arg_v):
                template[key] = {"$from_event": key}
                continue
            if isinstance(payload, Mapping) and key in payload and _strict_eq(payload[key], arg_v):
                template[key] = {"$from_event": f"payload.{key}"}
                continue
            if isinstance(payload, Mapping):
                nested_same_name: list[str] = []
                for top_k, top_v in sorted(payload.items()):
                    if top_k in _HOUSEKEEPING_PAYLOAD_KEYS or top_k in _VOLATILE_PAYLOAD_KEYS:
                        continue
                    if _is_scalar_id(arg_v) and str(top_k) == str(arg_v):
                        continue
                    if isinstance(top_v, Mapping) and key in top_v and _strict_eq(top_v[key], arg_v):
                        nested_same_name.append(f"payload.{top_k}.{key}")
                if len(nested_same_name) == 1:
                    template[key] = {"$from_event": nested_same_name[0]}
                    continue
            if (
                isinstance(arg_v, str)
                and len(arg_v) >= 2
                and _strict_eq(event.get("entity_id"), arg_v)
            ):
                template[key] = {"$from_event": "entity_id"}
                continue

            # Tier 1B: unique top-level scalar cursor field in payload matching arg_v.
            if isinstance(payload, Mapping) and _is_scalar_id(arg_v) and (
                not isinstance(arg_v, str) or len(arg_v) >= 2
            ):
                top_scalar_hits: list[str] = []
                changed_top_hits: list[str] = []
                for pk, pv in sorted(payload.items()):
                    if pk in _HOUSEKEEPING_PAYLOAD_KEYS or pk in _VOLATILE_PAYLOAD_KEYS or pk in _DISCRIMINATOR_PAYLOAD_KEYS:
                        continue
                    if _strict_eq(pv, arg_v):
                        top_scalar_hits.append(f"payload.{pk}")
                        if isinstance(prev_payload, Mapping) and not _strict_eq(prev_payload.get(pk), pv):
                            changed_top_hits.append(f"payload.{pk}")
                if len(changed_top_hits) == 1:
                    template[key] = {"$from_event": changed_top_hits[0]}
                    continue
                if len(top_scalar_hits) == 1:
                    template[key] = {"$from_event": top_scalar_hits[0]}
                    continue

            # Tier 2: pure-JSON collection/map selector from pre/post action delta & event delta.
            if isinstance(payload, Mapping):
                coll_sel = cls._synthesize_collection_selector(
                    key, arg_v, payload, post_payload
                )
                if coll_sel is not None:
                    template[key] = {"$from_event": coll_sel}
                    continue

            # Tier 3: unique non-dynamic-key scalar leaf path in event.
            matched_path: str | None = None
            if (
                not isinstance(arg_v, bool)
                and isinstance(arg_v, (str, int, float))
                and (not isinstance(arg_v, str) or len(arg_v) >= 2)
            ):
                hits: list[str] = []
                for cand_path, cand_val in _flatten_distinguishing_features(event):
                    if cand_path in {"kind", "state", "owner"}:
                        continue
                    parts = cand_path.split(".")
                    if len(parts) >= 3 and parts[-1] == str(arg_v):
                        continue
                    if _strict_eq(cand_val, arg_v):
                        hits.append(cand_path)
                if len(hits) == 1:
                    matched_path = hits[0]
            if matched_path is not None:
                template[key] = {"$from_event": matched_path}
            else:
                template[key] = deepcopy(arg_v)
        return template

    def snapshot(self) -> dict[str, Any]:
        """Export full loop, rule, cursor, dynamics, and settlement state as strict JSON."""
        with self._lock:
            doc = {
                "schema": self.SCHEMA,
                "agent_id": self.agent_id,
                "basis": self.basis.to_dict(),
                "prune_threshold": self.prune_threshold,
                "cap_ceiling": sorted(self._cap_ceiling),
                "rules": [r.to_dict() for r in self._rules],
                "rule_stats": deepcopy(self._rule_stats),
                "seen_entity_versions": dict(sorted(self._seen_entity_versions.items())),
                "last_seen_payloads": {
                    k: deepcopy(self._last_seen_payloads[k])
                    for k in sorted(self._last_seen_payloads)
                },
                "pending_burst_baselines": {
                    k: deepcopy(self._pending_burst_baselines[k])
                    for k in sorted(self._pending_burst_baselines)
                },
                "queued_events": deepcopy(self._queued_events),
                "episode_seq": self._episode_seq,
                "absorbed_seq": self._absorbed_seq,
                "split_seq": self._split_seq,
                "dynamics": _serialize_dynamics(self.dynamics),
                "settler": self._settler.to_state(),
            }
            return _json_clone(doc)

    def restore(self, state: dict[str, Any]) -> None:
        """Losslessly restore ``TreeFirstWorldLoop`` state across process restarts."""
        if not isinstance(state, Mapping):
            raise TypeError("TreeFirstWorldLoop.restore expects a mapping")
        schema = state.get("schema")
        if schema is not None and schema != self.SCHEMA:
            raise ValueError(f"unsupported world loop snapshot schema {schema!r}")
        with self._lock:
            if "basis" in state and isinstance(state["basis"], Mapping):
                self.basis = AtomicBasisFlags.from_dict(state["basis"])
            if "prune_threshold" in state:
                self.prune_threshold = max(1, int(state["prune_threshold"]))
            raw_cap_state = (
                state.get("cap_ceiling") if "cap_ceiling" in state else state.get("allowed_cap")
            )
            if isinstance(raw_cap_state, (list, tuple, set, frozenset)):
                restored_caps = frozenset(str(c) for c in raw_cap_state)
                if not (restored_caps <= CAP_TOKENS):
                    raise ValueError(
                        f"unknown cap_ceiling tokens in snapshot: {sorted(restored_caps - CAP_TOKENS)}"
                    )
                self._cap_ceiling = restored_caps & self._init_cap_ceiling
            self._rules = [TreeRule.from_dict(r) for r in (state.get("rules") or ())]
            raw_stats = state.get("rule_stats")
            self._rule_stats = (
                {str(k): deepcopy(dict(v)) for k, v in raw_stats.items() if isinstance(v, Mapping)}
                if isinstance(raw_stats, Mapping)
                else {}
            )
            raw_seen = state.get("seen_entity_versions")
            if isinstance(raw_seen, Mapping):
                self._seen_entity_versions = {str(k): int(v) for k, v in raw_seen.items()}
            raw_last_payloads = state.get("last_seen_payloads")
            if isinstance(raw_last_payloads, Mapping):
                self._last_seen_payloads = {
                    str(k): _json_clone(v)
                    for k, v in raw_last_payloads.items()
                    if isinstance(v, Mapping)
                }
            raw_burst_baselines = state.get("pending_burst_baselines")
            self._pending_burst_baselines = (
                {
                    str(k): _json_clone(v)
                    for k, v in raw_burst_baselines.items()
                    if isinstance(v, Mapping)
                }
                if isinstance(raw_burst_baselines, Mapping)
                else {}
            )
            raw_queued = state.get("queued_events")
            self._queued_events = (
                [_json_clone(ev) for ev in raw_queued if isinstance(ev, Mapping)]
                if isinstance(raw_queued, list)
                else []
            )
            self._episode_seq = max(0, int(state.get("episode_seq", 0)))
            self._absorbed_seq = max(0, int(state.get("absorbed_seq", 0)))
            self._split_seq = max(0, int(state.get("split_seq", 0)))
            if isinstance(state.get("dynamics"), Mapping):
                _restore_dynamics(self.dynamics, state["dynamics"])
            if isinstance(state.get("settler"), Mapping):
                self._settler = EvolutionSettler.from_state(
                    dict(state["settler"]),
                    default_delay_s=self._settler.default_delay_s,
                )


def _mount_verified_object(
    registry: OpenObjectRegistry,
    actor_id: str,
    spec: OpenObjectSpec,
    test_cases: list[dict[str, Any]],
    *,
    allowed_cap: frozenset[str] = frozenset({"read", "reversible"}),
    allowed_vis: tuple[str, ...] | None = None,
) -> None:
    c_res = registry.create(actor_id, spec, allowed_cap=allowed_cap, allowed_vis=allowed_vis)
    if not c_res.get("ok"):
        raise RuntimeError(f"ablation setup create({spec.id}) failed: {c_res}")
    t_res = registry.test(actor_id, spec.id, test_cases)
    if not t_res.get("ok"):
        raise RuntimeError(f"ablation setup test({spec.id}) failed: {t_res}")
    m_res = registry.mount(actor_id, spec.id, allowed_cap=allowed_cap, allowed_vis=allowed_vis)
    if not m_res.get("ok"):
        raise RuntimeError(f"ablation setup mount({spec.id}) failed: {m_res}")


def run_zero_llm_atomic_basis_check(
    *,
    kernel: WorldKernel,
    registry: OpenObjectRegistry,
    agent_id: str,
    basis: AtomicBasisFlags = AtomicBasisFlags(),
) -> dict[str, Any]:
    """Run a real 0-LLM multi-step verification episode over all 5 atomic bases.

    Every object is mounted through ``registry.create -> registry.test -> registry.mount``
    on the supplied real ``WorldKernel`` and ``OpenObjectRegistry`` with ``model_step=None``
    (``total_llm_calls == 0``). Disabling any single flag in ``AtomicBasisFlags`` fails
    its exact corresponding invariant while keeping the other four orthogonal invariants True.
    """
    clean_agent = str(agent_id or "").strip()
    if not clean_agent:
        raise ValueError("agent_id must be non-empty")

    raw_actor = clean_agent.removeprefix("agent:")
    t0 = max(1000.0, float(kernel.snapshot().get("now") or 0.0) + 10.0)
    cap_rw = frozenset({"read", "reversible"})

    # Ensure primary individual self entity (`id == owner == raw_actor`) and a visible peer exist.
    if kernel.get_entity(raw_actor) is None and kernel.get_entity(clean_agent) is None:
        kernel.create_entity(
            Entity(
                id=raw_actor,
                kind="agent",
                owner=raw_actor,
                vis=(raw_actor,),
                cap=cap_rw,
            ),
            actor_id=raw_actor,
            allowed_cap=cap_rw,
            allowed_vis=(raw_actor,),
        )
    existing_self = kernel.get_entity(raw_actor) or kernel.get_entity(clean_agent)
    actor = raw_actor if existing_self is None else (existing_self.owner or existing_self.id)
    peer_id = f"peer.{raw_actor}"
    if kernel.get_entity(peer_id) is None:
        kernel.create_entity(
            Entity(
                id=peer_id,
                kind="individual",
                owner=peer_id,
                vis=(PUBLIC_VIS,),
                cap=cap_rw,
            ),
            actor_id=peer_id,
            allowed_cap=cap_rw,
            allowed_vis=(PUBLIC_VIS,),
        )

    prefix = f"ab.{raw_actor}"
    timer_id = f"{prefix}.timer"
    worker_id = f"{prefix}.worker"
    hub_id = f"{prefix}.hub"
    dep_id = f"{prefix}.dep"

    _mount_verified_object(
        registry,
        actor,
        OpenObjectSpec(
            id=timer_id,
            kind="ambient_deadline",
            owner=actor,
            vis=(actor,),
            cap=cap_rw,
            payload={"acked": 0},
            expires_at=t0 + 10.0,
            actions={
                "ack": ActionSpec(
                    name="ack",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    n = int(state.get('acked', 0)) + 1\n"
                        "    return {'payload_patch': {'acked': n}, 'state': 'ok', 'result': n}\n"
                    ),
                )
            },
        ),
        [{"action": "ack", "args": {}, "expect_ok": True, "expect_payload_subset": {"acked": 1}}],
        allowed_cap=cap_rw,
        allowed_vis=(actor,),
    )

    _mount_verified_object(
        registry,
        actor,
        OpenObjectSpec(
            id=worker_id,
            kind="ambient_worker",
            owner=actor,
            vis=(actor,),
            cap=cap_rw,
            payload={"runs": 0, "route_log": []},
            actions={
                "handle": ActionSpec(
                    name="handle",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    delta = int(args.get('delta', 1))\n"
                        "    if delta <= 0:\n"
                        "        raise ValueError('delta must be positive')\n"
                        "    route = str(args.get('route', 'default'))\n"
                        "    runs = int(state.get('runs', 0)) + delta\n"
                        "    log = list(state.get('route_log', []))\n"
                        "    log.append(route)\n"
                        "    return {\n"
                        "        'payload_patch': {'runs': runs, 'route_log': log},\n"
                        "        'state': 'ok',\n"
                        "        'result': {'runs': runs, 'route': route},\n"
                        "    }\n"
                    ),
                )
            },
        ),
        [
            {"action": "handle", "args": {"delta": 1, "route": "r1"}, "expect_ok": True},
            {"action": "handle", "args": {"delta": -1}, "expect_ok": False},
        ],
        allowed_cap=cap_rw,
        allowed_vis=(actor,),
    )

    _mount_verified_object(
        registry,
        actor,
        OpenObjectSpec(
            id=hub_id,
            kind="shared_signal",
            owner=actor,
            vis=(actor, peer_id),
            cap=cap_rw,
            payload={"pulse": 0},
            actions={
                "emit": ActionSpec(
                    name="emit",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    p = int(state.get('pulse', 0)) + 1\n"
                        "    return {'payload_patch': {'pulse': p}, 'state': 'ok', 'result': p}\n"
                    ),
                )
            },
        ),
        [{"action": "emit", "args": {}, "expect_ok": True, "expect_payload_subset": {"pulse": 1}}],
        allowed_cap=cap_rw,
        allowed_vis=(actor, peer_id),
    )

    _mount_verified_object(
        registry,
        actor,
        OpenObjectSpec(
            id=dep_id,
            kind="derived_projection",
            owner=actor,
            vis=(actor,),
            cap=cap_rw,
            refs=(hub_id,),
            payload={"synced": True},
            actions={
                "refresh": ActionSpec(
                    name="refresh",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    return {'payload_patch': {'synced': True}, 'state': 'fresh', 'result': True}\n"
                    ),
                )
            },
        ),
        [{"action": "refresh", "args": {}, "expect_ok": True}],
        allowed_cap=cap_rw,
        allowed_vis=(actor,),
    )

    rules = [
        TreeRule(
            node_id="rule.timer_ack",
            match={"source": "passive_exposure", "entity_id": timer_id, "expired": True},
            action_kind="invoke_object",
            target_object_id=timer_id,
            action_name="ack",
        ),
        TreeRule(
            node_id="rule.inertia",
            match={"topic": "inertia_probe"},
            action_kind="invoke_object",
            target_object_id=worker_id,
            action_name="handle",
            args_template={"delta": 1, "route": "inertia"},
        ),
        TreeRule(
            node_id="rule.ripple",
            match={"topic": "ripple_probe"},
            action_kind="invoke_object",
            target_object_id=hub_id,
            action_name="emit",
        ),
        TreeRule(
            node_id="rule.rot_a",
            match={"topic": "rotate_probe"},
            action_kind="invoke_object",
            target_object_id=worker_id,
            action_name="handle",
            args_template={"delta": 1, "route": "rot_a"},
        ),
        TreeRule(
            node_id="rule.rot_b",
            match={"topic": "rotate_probe"},
            action_kind="invoke_object",
            target_object_id=worker_id,
            action_name="handle",
            args_template={"delta": 1, "route": "rot_b"},
        ),
        TreeRule(
            node_id="rule.broad_split",
            match={"topic": "split_probe"},
            action_kind="invoke_object",
            target_object_id=worker_id,
            action_name="handle",
            args_template={"delta": {"$from_event": "delta"}, "route": "broad"},
        ),
        TreeRule(
            node_id="rule.dead_soft",
            match={"topic": "prune_probe"},
            action_kind="invoke_object",
            target_object_id=worker_id,
            action_name="handle",
            args_template={"delta": 0, "route": "dead"},
            soft=True,
        ),
    ]

    dynamics = CognitiveDynamics()
    loop = TreeFirstWorldLoop(
        kernel=kernel,
        registry=registry,
        agent_id=clean_agent,
        dynamics=dynamics,
        rules=rules,
        basis=basis,
        prune_threshold=2,
        cap_ceiling=cap_rw,
    )

    all_receipts: list[StepReceipt] = []

    # 1. Probe Basis 1 (passive_exposure): clock-driven expiry exposure at t0 + 15.
    r_passive = loop.step(model_step=None, now=t0 + 15.0)
    all_receipts.extend(r_passive)
    passive_ok = any(
        r.event.get("source") == "passive_exposure"
        and r.event.get("entity_id") == timer_id
        and r.event.get("expired") is True
        for r in r_passive
    )

    # 2. Probe Basis 2 (zero_llm_inertia): automatic 0-LLM tree dispatch on queued situation.
    loop.enqueue_event({"topic": "inertia_probe"})
    r_inertia = loop.step(model_step=None, now=t0 + 20.0)
    all_receipts.extend(r_inertia)
    inertia_ok = (
        len(r_inertia) == 1
        and r_inertia[0].path == "tree_zero_llm"
        and r_inertia[0].llm_calls == 0
        and r_inertia[0].y_k == 1
    )

    def _run_zero_llm_probe(rule_id: str, ev: dict[str, Any], ts: float) -> StepReceipt:
        if basis.zero_llm_inertia:
            loop.enqueue_event(ev)
            batch = loop.step(model_step=None, now=ts)
            all_receipts.extend(batch)
            return batch[-1]
        rec = loop.execute_rule(rule_id, ev, now=ts)
        all_receipts.append(rec)
        return rec

    # 3. Probe Basis 3 (symmetric_ripple_and_self_obs): hub write -> dep stale + peer exposed + self_obs.
    r_ripple = _run_zero_llm_probe("rule.ripple", {"topic": "ripple_probe"}, t0 + 25.0)
    dep_ent = kernel.get_entity(dep_id)
    peer_ent = kernel.get_entity(peer_id)
    obs_after = kernel.observe(loop.actor_id)
    self_view = loop._extract_self_entity_from_obs(obs_after)
    self_obs = (
        (self_view.get("payload") or {}).get("self_obs")
        if isinstance(self_view, Mapping)
        else None
    )
    ripple_ok = (
        dep_ent is not None
        and dep_ent.state == "stale"
        and hub_id in (dep_ent.payload.get("stale_refs") or ())
        and peer_ent is not None
        and hub_id in (peer_ent.payload.get("exposed") or {})
        and isinstance(self_obs, Mapping)
        and self_obs.get("last_node_id") == "rule.ripple"
        and dep_id in (self_obs.get("stale_dependents") or ())
        and "ripples" in r_ripple.result
    )

    # 4. Probe Basis 4 (outcome_attribution_and_fatigue): fatigue rotation + slow-weight credit.
    if basis.zero_llm_inertia:
        loop.enqueue_event({"topic": "rotate_probe"})
        b_rot1 = loop.step(model_step=None, now=t0 + 30.0)
        all_receipts.extend(b_rot1)
        r_rot1 = next(r for r in b_rot1 if r.event.get("topic") == "rotate_probe")
        loop.enqueue_event({"topic": "rotate_probe"})
        b_rot2 = loop.step(model_step=None, now=t0 + 31.0)
        all_receipts.extend(b_rot2)
        r_rot2 = next(r for r in b_rot2 if r.event.get("topic") == "rotate_probe")
    else:
        # Rank competing siblings directly via CognitiveDynamics to test Basis 4 independently of Basis 2.
        d1_a = dynamics.effective_drive("rule.rot_a", now=t0 + 30.0, precise=True)
        d1_b = dynamics.effective_drive("rule.rot_b", now=t0 + 30.0, precise=True)
        first_id = "rule.rot_a" if d1_a >= d1_b else "rule.rot_b"
        r_rot1 = loop.execute_rule(first_id, {"topic": "rotate_probe"}, now=t0 + 30.0)
        d2_a = dynamics.effective_drive("rule.rot_a", now=t0 + 31.0, precise=True)
        d2_b = dynamics.effective_drive("rule.rot_b", now=t0 + 31.0, precise=True)
        second_id = "rule.rot_a" if d2_a >= d2_b else "rule.rot_b"
        r_rot2 = loop.execute_rule(second_id, {"topic": "rotate_probe"}, now=t0 + 31.0)
        all_receipts.extend([r_rot1, r_rot2])

    w_rot_a = dynamics.current_weight("rule.rot_a", now=t0 + 31.0)
    attribution_ok = (
        r_rot1.node_id != r_rot2.node_id
        and {r_rot1.node_id, r_rot2.node_id} == {"rule.rot_a", "rule.rot_b"}
        and w_rot_a > 1.0
        and r_rot1.net_reward > 0.0
    )

    # 5. Probe Basis 5 (reflexive_evolution_and_frontier): counterexample split + dead-leaf prune.
    _run_zero_llm_probe("rule.broad_split", {"topic": "split_probe", "delta": 1, "poison": False}, t0 + 40.0)
    r_split = _run_zero_llm_probe(
        "rule.broad_split",
        {"topic": "split_probe", "delta": -1, "poison": True},
        t0 + 41.0,
    )
    _run_zero_llm_probe("rule.dead_soft", {"topic": "prune_probe"}, t0 + 42.0)
    r_prune = _run_zero_llm_probe("rule.dead_soft", {"topic": "prune_probe"}, t0 + 43.0)
    dead_rule_after = next((r for r in loop.list_rules() if r.node_id == "rule.dead_soft"), None)

    evolution_ok = (
        len(r_split.split_node_ids) == 2
        and "rule.dead_soft" in r_prune.pruned_node_ids
        and dead_rule_after is not None
        and not dead_rule_after.enabled
    )

    total_llm_calls = sum(r.llm_calls for r in all_receipts)
    if total_llm_calls != 0:
        raise AssertionError(f"0-LLM basis check executed {total_llm_calls} LLM calls")

    checks = {
        "passive_exposure": bool(passive_ok),
        "zero_llm_inertia": bool(inertia_ok),
        "symmetric_ripple_and_self_obs": bool(ripple_ok),
        "outcome_attribution_and_fatigue": bool(attribution_ok),
        "reflexive_evolution_and_frontier": bool(evolution_ok),
    }
    return {
        "agent_id": clean_agent,
        "basis": basis.to_dict(),
        "total_llm_calls": total_llm_calls,
        "checks": checks,
        "metrics": {
            "receipt_count": len(all_receipts),
            "rotated_pair": [r_rot1.node_id, r_rot2.node_id],
            "rot_a_slow_weight": w_rot_a,
            "split_node_ids": list(r_split.split_node_ids),
            "pruned_node_ids": list(r_prune.pruned_node_ids),
        },
        "all_passed": all(checks.values()),
    }


__all__ = [
    "DIY_PRIMITIVE_OPS",
    "RECEIPT_PATHS",
    "RULE_ACTION_KINDS",
    "WORLD_LOOP_SCHEMA",
    "AtomicBasisFlags",
    "StepReceipt",
    "TreeFirstWorldLoop",
    "TreeRule",
    "run_zero_llm_atomic_basis_check",
]

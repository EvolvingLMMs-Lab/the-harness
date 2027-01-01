"""Transparent Blackboard object (/Agent/黑板) and verified snapshot (clauses 8.4, 5.4, 7.1).

The blackboard stores strictly verifiable observations and explicit state from
exactly four legal sources:
  1. ``local_field``  -- current-location B3 spatial local field observation
  2. ``app_event``    -- genuine events entering the world via /App
  3. ``host_metric``  -- host clock, quota snapshot, and Oracle configuration state
  4. ``agent_state``  -- explicit state written by Agent's own programs

Unattributed magic values, unknown sources, and signals outside the caller's
current location are rejected with BlackboardError.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable, Literal, Mapping, Sequence

from harness_agent.world.errors import BlackboardError, ObjectNotFoundError, PathError, ProgramError
from harness_agent.world.execution import ExecutionContext, ProgramHandler
from harness_agent.world.object import ObjectSpec, ProgramSpec, validate_json_value
from harness_agent.world.permissions import PermissionPolicy, PermissionRule

BLACKBOARD_OBJECT_NAME = "黑板"

BlackboardSource = Literal["local_field", "app_event", "host_metric", "agent_state"]
VALID_BLACKBOARD_SOURCES: frozenset[str] = frozenset(
    {"local_field", "app_event", "host_metric", "agent_state"}
)

_RESERVED_SYSTEM_KEYS: frozenset[str] = frozenset(
    {"location", "local_field", "trigger", "app_event", "clock", "quota", "oracle", "dynamics"}
)


def _default_blackboard_permissions() -> PermissionPolicy:
    return PermissionPolicy(
        default_read="deny",
        default_execute="deny",
        rules=(
            PermissionRule(operation="read", program="*", caller="/Agent", decision="allow"),
            PermissionRule(operation="execute", program="*", caller="/Agent", decision="allow"),
        ),
    )


def _handler_spec(name: str, handler_key: str) -> ProgramSpec:
    return ProgramSpec(name=name, mode="handler", handler=handler_key)


def _validate_source(source: Any) -> BlackboardSource:
    if not isinstance(source, str) or source not in VALID_BLACKBOARD_SOURCES:
        raise BlackboardError(
            f"Illegal blackboard source {source!r}; allowed sources are {sorted(VALID_BLACKBOARD_SOURCES)}",
            code="invalid_blackboard_source",
        )
    return source  # type: ignore[return-value]


def _validate_provenance(source: BlackboardSource, provenance: Any) -> dict[str, Any]:
    if not isinstance(provenance, Mapping) or not provenance:
        raise BlackboardError(
            f"Blackboard entry for source {source!r} requires non-empty provenance metadata",
            code="missing_provenance",
        )
    cleaned = validate_json_value(dict(provenance), field_path="blackboard.provenance")
    if not isinstance(cleaned, dict) or not cleaned:
        raise BlackboardError("Blackboard provenance must be a non-empty mapping", code="missing_provenance")
    if source == "agent_state":
        for req in ("writer_object_id", "writer_program", "action_id"):
            val = cleaned.get(req)
            if not isinstance(val, str) or not val.strip():
                raise BlackboardError(
                    f"agent_state provenance requires non-empty {req!r}",
                    code="missing_provenance",
                )
    elif source == "local_field":
        if "location" not in cleaned:
            raise BlackboardError(
                "local_field provenance requires 'location'",
                code="missing_provenance",
            )
    elif source == "host_metric":
        prim = cleaned.get("primitive")
        if not isinstance(prim, str) or not prim.strip():
            raise BlackboardError(
                "host_metric provenance requires non-empty 'primitive'",
                code="missing_provenance",
            )
    elif source == "app_event":
        has_marker = any(
            isinstance(cleaned.get(k), str) and str(cleaned.get(k)).strip()
            for k in ("event_id", "type", "capability")
        )
        if not has_marker:
            raise BlackboardError(
                "app_event provenance requires at least one of 'event_id', 'type', or 'capability'",
                code="missing_provenance",
            )
    return cleaned


@dataclass(frozen=True)
class BlackboardEntry:
    """One verifiable blackboard entry with strict source and provenance."""

    key: str
    value: Any
    source: BlackboardSource
    provenance: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not self.key.strip():
            raise BlackboardError("BlackboardEntry.key must be a non-empty string", code="invalid_key")
        valid_source = _validate_source(self.source)
        clean_prov = _validate_provenance(valid_source, self.provenance)
        clean_val = validate_json_value(self.value, field_path=f"blackboard.{self.key}")
        object.__setattr__(self, "key", self.key.strip())
        object.__setattr__(self, "source", valid_source)
        object.__setattr__(self, "value", copy.deepcopy(clean_val))
        object.__setattr__(self, "provenance", MappingProxyType(copy.deepcopy(clean_prov)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": copy.deepcopy(self.value),
            "source": self.source,
            "provenance": copy.deepcopy(dict(self.provenance)),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> BlackboardEntry:
        if not isinstance(raw, Mapping):
            raise BlackboardError("BlackboardEntry record must be a mapping", code="invalid_entry")
        return cls(
            key=raw.get("key", ""),  # type: ignore[arg-type]
            value=raw.get("value"),
            source=raw.get("source", ""),  # type: ignore[arg-type]
            provenance=raw.get("provenance", {}),
        )


@dataclass(frozen=True)
class BlackboardSnapshot:
    """Immutable point-in-time view of /Agent/黑板 convertible to a pure BT view."""

    location: str | None
    location_path: str
    entries: Mapping[str, BlackboardEntry]

    def __post_init__(self) -> None:
        cleaned: dict[str, BlackboardEntry] = {}
        for k in sorted(self.entries.keys()):
            entry = self.entries[k]
            if not isinstance(entry, BlackboardEntry):
                raise BlackboardError(f"BlackboardSnapshot.entries[{k!r}] must be a BlackboardEntry")
            cleaned[k] = entry
        object.__setattr__(self, "entries", MappingProxyType(cleaned))

    def to_dict(self) -> dict[str, Any]:
        return {
            "location": self.location,
            "location_path": self.location_path,
            "entries": {k: entry.to_dict() for k, entry in self.entries.items()},
        }

    def to_tree_view(self) -> dict[str, Any]:
        """Build a pure, zero-magic view dict for harness_agent.tree.reactions.Tree.tick()."""
        facts: dict[str, Any] = {
            "location": {"id": self.location, "path": self.location_path},
        }
        agent_state_facts: dict[str, Any] = {}
        clock_now: float = 0.0
        event_obj: dict[str, Any] | None = None

        for key, entry in self.entries.items():
            val = copy.deepcopy(entry.value)
            if entry.source == "agent_state" and key.startswith("agent_state."):
                short_key = key[len("agent_state."):]
                agent_state_facts[short_key] = val
                continue
            facts[key] = val
            if key == "clock" and isinstance(val, Mapping):
                raw_now = val.get("now")
                if isinstance(raw_now, (int, float)) and not isinstance(raw_now, bool):
                    clock_now = float(raw_now)
            elif key == "app_event" and isinstance(val, Mapping):
                event_obj = {
                    "kind": str(val.get("type") or val.get("kind") or "app_event"),
                    "capability": val.get("capability"),
                    "data": copy.deepcopy(dict(val.get("payload"))) if isinstance(val.get("payload"), Mapping) else copy.deepcopy(dict(val)),
                }

        facts["agent_state"] = agent_state_facts
        if event_obj is None:
            trig = facts.get("trigger")
            if isinstance(trig, Mapping) and trig.get("kind"):
                event_obj = {
                    "kind": str(trig["kind"]),
                    "data": copy.deepcopy(dict(trig)),
                }

        return {
            "now": clock_now,
            "facts": facts,
            "event": event_obj,
        }


def _resolve_canonical_path_safe(ctx: ExecutionContext, object_id: str | None) -> str | None:
    if object_id is None:
        return "/"
    if not isinstance(object_id, str) or not object_id.strip():
        return None
    try:
        resolved = ctx.canonical_path(object_id)
    except (ObjectNotFoundError, PathError):
        return None
    return resolved if isinstance(resolved, str) and resolved else None


def _extract_local_field_raw(
    raw_field: Mapping[str, Any],
) -> tuple[str | None, list[str], dict[str, dict[str, Any]], float]:
    location = raw_field.get("location")
    if location is not None and (not isinstance(location, str) or not location.strip()):
        raise BlackboardError(f"Invalid local_field.location: {location!r}", code="invalid_local_field")
    raw_entries = raw_field.get("entries")
    if raw_entries is None:
        raw_entries = {}
    if not isinstance(raw_entries, Mapping):
        raise BlackboardError("local_field.entries must be a mapping", code="invalid_local_field")

    source_ids: list[str] = []
    normalized_entries: dict[str, dict[str, Any]] = {}
    max_strength = 0.0
    for sid, item in raw_entries.items():
        if not isinstance(sid, str) or not sid.strip():
            raise BlackboardError(f"Invalid signal source_id {sid!r}", code="invalid_local_field")
        if not isinstance(item, Mapping):
            raise BlackboardError(f"local_field.entries[{sid!r}] must be a mapping", code="invalid_local_field")
        strength = item.get("received_strength", 0.0)
        if isinstance(strength, bool) or not isinstance(strength, (int, float)):
            raise BlackboardError(f"Invalid received_strength for {sid!r}", code="invalid_local_field")
        f_strength = float(strength)
        if f_strength > max_strength:
            max_strength = f_strength
        source_ids.append(sid)
        item_copy = copy.deepcopy(dict(item))
        item_copy["source_id"] = sid
        item_copy["received_strength"] = f_strength
        # Strip any caller-supplied source_path; authoritative path is injected post-verification.
        item_copy.pop("source_path", None)
        normalized_entries[sid] = item_copy

    source_ids.sort()
    return location, source_ids, normalized_entries, max_strength


def _summarize_local_field(
    raw_field: Mapping[str, Any],
    location_path: str,
    *,
    resolved_paths: Mapping[str, str | None] | None = None,
    changed_paths: Sequence[str] = (),
    removed_paths: Sequence[str] = (),
) -> tuple[str | None, list[str], dict[str, Any]]:
    location, source_ids, normalized_entries, max_strength = _extract_local_field_raw(raw_field)
    path_lookup = resolved_paths if resolved_paths is not None else {}

    paths_set: set[str] = set()
    by_path: dict[str, dict[str, Any]] = {}
    unread_paths_set: set[str] = set()
    active_paths_set: set[str] = set()
    alert_paths_set: set[str] = set()

    for sid in source_ids:
        item = normalized_entries[sid]
        spath = path_lookup.get(sid)
        item["source_path"] = spath
        if not isinstance(spath, str) or not spath:
            continue
        paths_set.add(spath)
        payload = item.get("payload") if isinstance(item.get("payload"), Mapping) else {}
        raw_summary = payload.get("summary")
        summary_dict = copy.deepcopy(dict(raw_summary)) if isinstance(raw_summary, Mapping) else {}
        state_val = payload.get("state")
        by_path[spath] = {
            "source_id": sid,
            "source_path": spath,
            "received_strength": item["received_strength"],
            "kind": payload.get("kind"),
            "state": state_val,
            "revision": payload.get("revision"),
            "digest": payload.get("digest"),
            "summary": summary_dict,
        }
        if state_val == "unread" or summary_dict.get("unread") is True:
            unread_paths_set.add(spath)
        if state_val == "active":
            active_paths_set.add(spath)
        if state_val == "alert" or summary_dict.get("alert") is True:
            alert_paths_set.add(spath)

    summary = {
        "location": location,
        "location_path": location_path,
        "count": len(source_ids),
        "max_strength": max_strength,
        "source_ids": source_ids,
        "entries": normalized_entries,
        "paths": sorted(paths_set),
        "by_path": {k: by_path[k] for k in sorted(by_path.keys())},
        "unread_paths": sorted(unread_paths_set),
        "active_paths": sorted(active_paths_set),
        "alert_paths": sorted(alert_paths_set),
        "changed_paths": sorted({str(p) for p in changed_paths if isinstance(p, str) and p}),
        "removed_paths": sorted({str(p) for p in removed_paths if isinstance(p, str) and p}),
    }
    return location, source_ids, summary


def build_blackboard_spec(
    *,
    parent: str = "/Agent",
    permissions: PermissionPolicy | dict[str, Any] | None = None,
) -> ObjectSpec:
    """Build ObjectSpec for the transparent /Agent/黑板 object."""
    policy = (
        PermissionPolicy.from_dict(permissions)
        if permissions is not None
        else _default_blackboard_permissions()
    )
    return ObjectSpec(
        name=BLACKBOARD_OBJECT_NAME,
        parent=parent,
        data={
            "kind": "blackboard",
            "location": None,
            "location_path": "/",
            "entries": {},
            "agent_state": {},
        },
        programs={
            "读": _handler_spec("读", "blackboard.read"),
            "同步观测": _handler_spec("同步观测", "blackboard.sync_observation"),
            "写入状态": _handler_spec("写入状态", "blackboard.write_state"),
            "删除状态": _handler_spec("删除状态", "blackboard.delete_state"),
            "审计": _handler_spec("审计", "blackboard.audit"),
            "修改自身权限": _handler_spec("修改自身权限", "blackboard.set_permissions"),
        },
        permissions=policy,
    )


def build_blackboard_handlers(
    *,
    verify_local_field: Callable[[str | None, str | None, Sequence[str]], None] | None = None,
    get_host_metrics: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, ProgramHandler]:
    """Build isolated handlers for /Agent/黑板 enforcing 4-source transparency and locality."""

    def _load_entries_map(ctx: ExecutionContext) -> dict[str, BlackboardEntry]:
        raw_map = ctx.read_data("entries", {})
        out: dict[str, BlackboardEntry] = {}
        if isinstance(raw_map, Mapping):
            for key, raw_entry in raw_map.items():
                if isinstance(raw_entry, Mapping):
                    out[str(key)] = BlackboardEntry.from_dict(raw_entry)
        return out

    def _load_agent_state_entries(ctx: ExecutionContext) -> dict[str, BlackboardEntry]:
        raw_map = ctx.read_data("agent_state", {})
        out: dict[str, BlackboardEntry] = {}
        if isinstance(raw_map, Mapping):
            for key, raw_entry in raw_map.items():
                if isinstance(raw_entry, Mapping):
                    out[str(key)] = BlackboardEntry.from_dict(raw_entry)
        return out

    def _snapshot_from_ctx(ctx: ExecutionContext) -> BlackboardSnapshot:
        loc = ctx.read_data("location", None)
        loc_path = str(ctx.read_data("location_path", "/") or "/")
        entries = _load_entries_map(ctx)
        return BlackboardSnapshot(location=loc, location_path=loc_path, entries=entries)

    def bb_sync_observation(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        raw_field = args.get("local_field")
        if not isinstance(raw_field, Mapping):
            raise BlackboardError("同步观测 requires 'local_field' mapping", code="invalid_local_field")

        loc, source_ids, _, _ = _extract_local_field_raw(raw_field)

        raw_trigger = args.get("trigger")
        if raw_trigger is not None and not isinstance(raw_trigger, Mapping):
            raise BlackboardError("trigger must be a mapping", code="invalid_trigger")

        # Verify every reported local-field source exists at the caller's actual current location (5.4 & 8.4)
        # strictly BEFORE resolving any canonical path.
        check_ids: list[str] = list(source_ids)
        if isinstance(raw_trigger, Mapping):
            delta = raw_trigger.get("delta")
            if isinstance(delta, Mapping):
                for bucket in ("added", "updated"):
                    items = delta.get(bucket)
                    if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
                        for entry in items:
                            if isinstance(entry, Mapping) and isinstance(entry.get("source_id"), str):
                                check_ids.append(entry["source_id"])

        if verify_local_field is not None:
            verify_local_field(ctx.caller_id, loc, check_ids)

        # Capture previous tick's already-verified source_id -> source_path map before overwriting entries.
        # Removed source_ids are resolved strictly from this map so unverified non-local IDs can never leak paths (5.4).
        prev_entries_map = _load_entries_map(ctx)
        prev_path_by_sid: dict[str, str] = {}
        prev_lf_entry = prev_entries_map.get("local_field")
        if prev_lf_entry is not None and isinstance(prev_lf_entry.value, Mapping):
            prev_lf_entries = prev_lf_entry.value.get("entries")
            if isinstance(prev_lf_entries, Mapping):
                for prev_sid, prev_item in prev_lf_entries.items():
                    if isinstance(prev_item, Mapping):
                        p_path = prev_item.get("source_path")
                        if isinstance(p_path, str) and p_path:
                            prev_path_by_sid[str(prev_sid)] = p_path

        # Authoritatively resolve canonical paths strictly for verified local-field source IDs (5.4 & 8.4).
        loc_path = str(args.get("location_path") or ctx.canonical_path(loc))
        resolved_paths: dict[str, str | None] = {
            sid: _resolve_canonical_path_safe(ctx, sid) for sid in source_ids
        }

        changed_paths_set: set[str] = set()
        removed_paths_set: set[str] = set()
        trig_dict: dict[str, Any] | None = None
        if raw_trigger is not None:
            trig_dict = copy.deepcopy(dict(raw_trigger))
            delta_dict = trig_dict.get("delta")
            if isinstance(delta_dict, dict):
                for bucket in ("added", "updated"):
                    items = delta_dict.get(bucket)
                    if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
                        normalized_bucket: list[Any] = []
                        for item in items:
                            if isinstance(item, Mapping):
                                item_copy = copy.deepcopy(dict(item))
                                esid = item_copy.get("source_id")
                                if isinstance(esid, str) and esid.strip():
                                    espath = (
                                        resolved_paths[esid]
                                        if esid in resolved_paths
                                        else _resolve_canonical_path_safe(ctx, esid)
                                    )
                                    item_copy["source_path"] = espath
                                    if espath:
                                        changed_paths_set.add(espath)
                                else:
                                    item_copy.pop("source_path", None)
                                normalized_bucket.append(item_copy)
                            else:
                                normalized_bucket.append(copy.deepcopy(item))
                        delta_dict[bucket] = normalized_bucket
                removed_items = delta_dict.get("removed")
                if isinstance(removed_items, Sequence) and not isinstance(removed_items, (str, bytes)):
                    for rsid in removed_items:
                        if isinstance(rsid, str):
                            rpath = prev_path_by_sid.get(rsid)
                            if rpath:
                                removed_paths_set.add(rpath)

        changed_paths = sorted(changed_paths_set)
        removed_paths = sorted(removed_paths_set)
        if trig_dict is not None:
            if isinstance(trig_dict.get("delta"), Mapping) or "changed_paths" in trig_dict:
                trig_dict["changed_paths"] = list(changed_paths)
            if "removed_paths" in trig_dict:
                trig_dict["removed_paths"] = list(removed_paths)

        loc, source_ids, field_summary = _summarize_local_field(
            raw_field,
            loc_path,
            resolved_paths=resolved_paths,
            changed_paths=changed_paths,
            removed_paths=removed_paths,
        )

        entries: dict[str, BlackboardEntry] = {}
        observer_id = ctx.caller_id or ctx.object_id
        entries["location"] = BlackboardEntry(
            key="location",
            value={"id": loc, "path": loc_path},
            source="local_field",
            provenance={"location": loc, "location_path": loc_path, "observed_by": observer_id},
        )
        entries["local_field"] = BlackboardEntry(
            key="local_field",
            value=field_summary,
            source="local_field",
            provenance={"location": loc, "location_path": loc_path, "observed_by": observer_id},
        )

        # Authoritative host metrics (clock, quota, oracle configuration).
        raw_metrics: Mapping[str, Any]
        if get_host_metrics is not None:
            raw_metrics = get_host_metrics()
        elif isinstance(args.get("host_metrics"), Mapping):
            raw_metrics = args["host_metrics"]
        else:
            raw_metrics = {}

        clock_val = raw_metrics.get("clock") if isinstance(raw_metrics.get("clock"), Mapping) else {"now": 0.0}
        quota_val = raw_metrics.get("quota") if isinstance(raw_metrics.get("quota"), Mapping) else {"available": False}
        oracle_val = raw_metrics.get("oracle") if isinstance(raw_metrics.get("oracle"), Mapping) else {"configured": False}

        entries["clock"] = BlackboardEntry(
            key="clock",
            value=copy.deepcopy(dict(clock_val)),
            source="host_metric",
            provenance={"primitive": "clock"},
        )
        entries["quota"] = BlackboardEntry(
            key="quota",
            value=copy.deepcopy(dict(quota_val)),
            source="host_metric",
            provenance={"primitive": "quota"},
        )
        entries["oracle"] = BlackboardEntry(
            key="oracle",
            value=copy.deepcopy(dict(oracle_val)),
            source="host_metric",
            provenance={"primitive": "oracle"},
        )

        if trig_dict is not None:
            trig_kind = str(trig_dict.get("kind") or "").strip()
            explicit_source = trig_dict.get("source")
            if explicit_source is not None:
                trig_source = _validate_source(explicit_source)
            elif trig_kind == "local_field_changed":
                trig_source = "local_field"
            elif trig_kind == "app_event":
                trig_source = "app_event"
            elif trig_kind == "clock":
                trig_source = "host_metric"
            else:
                trig_source = "agent_state"

            if trig_source == "local_field":
                trig_prov: dict[str, Any] = {
                    "location": loc,
                    "location_path": loc_path,
                    "observed_by": observer_id,
                    **({"event_id": str(trig_dict["event_id"])} if trig_dict.get("event_id") else {}),
                }
            elif trig_source == "app_event":
                trig_prov = {
                    "event_id": str(trig_dict.get("event_id") or ""),
                    "type": str(trig_dict.get("event_type") or trig_kind),
                    "capability": str(trig_dict.get("capability") or ""),
                }
            elif trig_source == "host_metric":
                trig_prov = {"primitive": "clock"}
            else:
                trig_prov = {
                    "writer_object_id": observer_id,
                    "writer_program": "同步观测",
                    "action_id": ctx.action_id,
                }
            entries["trigger"] = BlackboardEntry(
                key="trigger",
                value=trig_dict,
                source=trig_source,
                provenance=trig_prov,
            )

        raw_app_event = args.get("app_event")
        if raw_app_event is not None:
            if not isinstance(raw_app_event, Mapping):
                raise BlackboardError("app_event must be a mapping", code="invalid_app_event")
            ev_dict = copy.deepcopy(dict(raw_app_event))
            ev_prov = {
                **({"event_id": str(ev_dict["event_id"])} if ev_dict.get("event_id") else {}),
                **({"type": str(ev_dict["type"])} if ev_dict.get("type") else {}),
                **({"capability": str(ev_dict["capability"])} if ev_dict.get("capability") else {}),
            }
            entries["app_event"] = BlackboardEntry(
                key="app_event",
                value=ev_dict,
                source="app_event",
                provenance=ev_prov,
            )

        raw_dynamics = args.get("dynamics")
        if raw_dynamics is not None:
            if not isinstance(raw_dynamics, Mapping):
                raise BlackboardError("dynamics must be a mapping", code="invalid_entry")
            dyn_dict = copy.deepcopy(dict(raw_dynamics))
            policy_label = str(args.get("dynamics_policy") or dyn_dict.get("policy") or "dynamics_policy").strip()
            entries["dynamics"] = BlackboardEntry(
                key="dynamics",
                value=dyn_dict,
                source="agent_state",
                provenance={
                    "writer_object_id": observer_id,
                    "writer_program": "同步观测",
                    "action_id": ctx.action_id,
                    "policy": policy_label or "dynamics_policy",
                },
            )

        # Validate any caller-supplied extra_entries strictly against the 4 legal sources & provenance.
        raw_extras = args.get("extra_entries")
        if raw_extras is not None:
            if not isinstance(raw_extras, Sequence) or isinstance(raw_extras, (str, bytes)):
                raise BlackboardError("extra_entries must be a sequence of entry dicts", code="invalid_entry")
            for item in raw_extras:
                entry = BlackboardEntry.from_dict(item)
                if entry.source == "local_field" and verify_local_field is not None:
                    verify_local_field(ctx.caller_id, entry.provenance.get("location"), ())
                entries[entry.key] = entry

        # Clear requested transient agent_state keys and persist the cleanup so stale keys never resurrect.
        state_map = _load_agent_state_entries(ctx)
        raw_clear_keys = args.get("clear_transient_state_keys")
        state_mutated = False
        if raw_clear_keys is not None:
            if not isinstance(raw_clear_keys, Sequence) or isinstance(raw_clear_keys, (str, bytes)):
                raise BlackboardError(
                    "clear_transient_state_keys must be a sequence of string keys",
                    code="invalid_key",
                )
            for raw_k in raw_clear_keys:
                if not isinstance(raw_k, str) or not raw_k.strip():
                    continue
                clean_k = raw_k.strip()
                full_k = clean_k if clean_k.startswith("agent_state.") else f"agent_state.{clean_k}"
                if full_k in state_map:
                    state_map.pop(full_k, None)
                    state_mutated = True
        if state_mutated:
            ctx.write_data("agent_state", {k: e.to_dict() for k, e in state_map.items()})

        # Preserve remaining explicit persisted agent_state entries.
        for state_key, state_entry in state_map.items():
            entries[state_key] = state_entry

        snapshot = BlackboardSnapshot(location=loc, location_path=loc_path, entries=entries)
        ctx.write_data("location", loc)
        ctx.write_data("location_path", loc_path)
        ctx.write_data("entries", {k: e.to_dict() for k, e in entries.items()})
        return {
            **snapshot.to_dict(),
            "view": snapshot.to_tree_view(),
        }

    def bb_write_state(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        key = args.get("key")
        if not isinstance(key, str) or not key.strip():
            raise BlackboardError("写入状态 requires non-empty string 'key'", code="invalid_key")
        clean_key = key.strip()
        if clean_key in _RESERVED_SYSTEM_KEYS:
            raise BlackboardError(
                f"Cannot overwrite reserved system blackboard key {clean_key!r} via 写入状态",
                code="reserved_key",
            )
        if "source" in args:
            src = _validate_source(args["source"])
            if src != "agent_state":
                raise BlackboardError(
                    f"写入状态 only permits source='agent_state', got {src!r}",
                    code="invalid_blackboard_source",
                )
        if "provenance" in args:
            prov_raw = args["provenance"]
            if not isinstance(prov_raw, Mapping) or not prov_raw:
                raise BlackboardError("provenance must be a non-empty mapping when supplied", code="missing_provenance")
            prov = copy.deepcopy(dict(prov_raw))
        else:
            prov = {
                "writer_object_id": ctx.caller_id or ctx.object_id,
                "writer_program": str(args.get("writer_program") or "写入状态"),
                "action_id": ctx.action_id,
            }

        full_key = clean_key if clean_key.startswith("agent_state.") else f"agent_state.{clean_key}"
        entry = BlackboardEntry(
            key=full_key,
            value=args.get("value"),
            source="agent_state",
            provenance=prov,
        )

        state_map = _load_agent_state_entries(ctx)
        state_map[full_key] = entry
        entries_map = _load_entries_map(ctx)
        entries_map[full_key] = entry

        ctx.write_data("agent_state", {k: e.to_dict() for k, e in state_map.items()})
        ctx.write_data("entries", {k: e.to_dict() for k, e in entries_map.items()})
        return entry.to_dict()

    def bb_delete_state(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        key = args.get("key")
        if not isinstance(key, str) or not key.strip():
            raise BlackboardError("删除状态 requires non-empty string 'key'", code="invalid_key")
        clean_key = key.strip()
        full_key = clean_key if clean_key.startswith("agent_state.") else f"agent_state.{clean_key}"
        state_map = _load_agent_state_entries(ctx)
        existed = full_key in state_map
        state_map.pop(full_key, None)
        entries_map = _load_entries_map(ctx)
        entries_map.pop(full_key, None)
        ctx.write_data("agent_state", {k: e.to_dict() for k, e in state_map.items()})
        ctx.write_data("entries", {k: e.to_dict() for k, e in entries_map.items()})
        return {"key": full_key, "deleted": existed}

    def bb_read(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        snap = _snapshot_from_ctx(ctx)
        wanted = args.get("key")
        if isinstance(wanted, str) and wanted.strip():
            k = wanted.strip()
            entry = snap.entries.get(k) or snap.entries.get(f"agent_state.{k}")
            return {
                "key": k,
                "found": entry is not None,
                "entry": entry.to_dict() if entry is not None else None,
            }
        return {
            **snap.to_dict(),
            "view": snap.to_tree_view(),
        }

    def bb_audit(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        snap = _snapshot_from_ctx(ctx)
        items = [
            {
                "key": entry.key,
                "source": entry.source,
                "provenance": copy.deepcopy(dict(entry.provenance)),
            }
            for entry in snap.entries.values()
        ]
        all_valid = all(
            item["source"] in VALID_BLACKBOARD_SOURCES and bool(item["provenance"])
            for item in items
        )
        return {
            "location": snap.location,
            "location_path": snap.location_path,
            "valid_sources": sorted(VALID_BLACKBOARD_SOURCES),
            "entry_count": len(items),
            "entries": items,
            "all_valid": all_valid,
        }

    def bb_set_permissions(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        if "permissions" not in args:
            raise ProgramError("修改自身权限 requires 'permissions'", code="invalid_args")
        policy = PermissionPolicy.from_dict(args["permissions"])
        ctx.set_permissions(policy)
        return {"permissions": policy.to_dict()}

    return {
        "blackboard.read": bb_read,
        "blackboard.sync_observation": bb_sync_observation,
        "blackboard.write_state": bb_write_state,
        "blackboard.delete_state": bb_delete_state,
        "blackboard.audit": bb_audit,
        "blackboard.set_permissions": bb_set_permissions,
    }

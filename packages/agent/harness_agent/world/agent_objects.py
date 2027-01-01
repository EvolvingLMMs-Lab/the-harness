"""Top-level /Agent initial object and basic programs (rules 1.6, 3.5, 6.3, 7.1-7.3, supplement #5).

/Agent is an ordinary unified WorldObjectRecord placed at the top level alongside
/App with no special object classification or kernel privilege. Initial components
(/Agent/行为树, /Agent/黑板, /Agent/记忆) and optional appearance components are
ordinary contained child objects under /Agent governed by object permissions.
"""

from __future__ import annotations

import copy
import math
import threading
from typing import Any, Callable, Mapping, Sequence

from harness_agent.tree.reactions import Tree
from harness_agent.tree.tree_git import V2_DEFAULT_INJECT_NODE_NAMES
from harness_agent.world.adaptation_types import (
    AdaptationStrategy,
    ExecutionTraceRecord,
    validate_dynamics_snapshot,
)
from harness_agent.world.blackboard import (
    BLACKBOARD_OBJECT_NAME,
    build_blackboard_spec,
)
from harness_agent.world.errors import (
    ContextSlotError,
    PathError,
    ProgramError,
    QuotaExhaustedError,
    WorldError,
)
from harness_agent.world.execution import ExecutionContext, ProgramHandler
from harness_agent.world.memory_objects import (
    MEMORY_OBJECT_NAME,
    build_memory_spec,
)
from harness_agent.world.model import ModelOutput
from harness_agent.world.object import ObjectSpec, ProgramSpec
from harness_agent.world.oracle_context import OracleSlotManager
from harness_agent.world.permissions import PermissionPolicy, PermissionRule
from harness_agent.world.tree_maintenance import (
    MaintenanceReport,
    TreeMaintenancePolicy,
    is_safe_readonly_world_program,
)
from harness_agent.world.tree_object import (
    BEHAVIOR_TREE_OBJECT_NAME,
    build_tree_object_spec,
    build_v2_leaf_executor,
)

AGENT_OBJECT_NAME = "Agent"
DEFAULT_APPEARANCE_PARTS: tuple[str, ...] = ("服装", "发型", "脸", "眼睛", "配饰")


def _handler_spec(name: str, handler_key: str) -> ProgramSpec:
    return ProgramSpec(name=name, mode="handler", handler=handler_key)


def _child_exists(ctx: ExecutionContext, path: str) -> bool:
    try:
        return ctx.resolve_path(path) is not None
    except PathError:
        return False


def default_agent_component_permission_policy() -> PermissionPolicy:
    """Default permissions for /Agent sub-objects (/Agent/行为树, /Agent/黑板, /Agent/记忆).

    External callers are denied by default; /Agent is granted explicit read and execute
    rules and remains strictly bound by the object's PermissionPolicy (never bypassed).
    """
    return PermissionPolicy(
        default_read="deny",
        default_execute="deny",
        rules=(
            PermissionRule(operation="read", program="*", caller="/Agent", decision="allow"),
            PermissionRule(operation="execute", program="*", caller="/Agent", decision="allow"),
        ),
    )


def default_agent_permission_policy() -> PermissionPolicy:
    """Default /Agent permissions: self always allowed; external privileged edits denied until granted."""
    return PermissionPolicy(
        default_read="allow",
        default_execute="allow",
        rules=(
            PermissionRule(operation="execute", program="修改自身权限", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="戴上配饰", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="摘下配饰", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="写入上下文", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="唤醒模型", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="维护行为树", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="创建子对象", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="移除子对象", caller="*", decision="deny"),
        ),
    )


def _accessory_container_programs() -> dict[str, ProgramSpec]:
    return {
        "添加": _handler_spec("添加", "agent.accessories.add"),
        "移除": _handler_spec("移除", "agent.accessories.remove"),
    }


def build_agent_specs(
    participant_id: str,
    *,
    appearance: Mapping[str, dict[str, Any]] | Sequence[str] | None = None,
    permissions: PermissionPolicy | dict[str, Any] | None = None,
    extra_programs: Mapping[str, ProgramSpec | dict[str, Any]] | None = None,
    clock_action: dict[str, Any] | list[dict[str, Any]] | None = None,
    include_components: bool = True,
    tree_initial_meta: Mapping[str, Any] | None = None,
    tree_permissions: PermissionPolicy | dict[str, Any] | None = None,
    blackboard_permissions: PermissionPolicy | dict[str, Any] | None = None,
    memory_permissions: PermissionPolicy | dict[str, Any] | None = None,
    profile: Mapping[str, Any] | None = None,
) -> list[ObjectSpec]:
    """Build ObjectSpec declarations for /Agent, its Layer 4 sub-objects, and optional appearance."""
    policy = (
        PermissionPolicy.from_dict(permissions)
        if permissions is not None
        else default_agent_permission_policy()
    )
    programs: dict[str, ProgramSpec | dict[str, Any]] = {
        "boot": _handler_spec("boot", "agent.boot"),
        "on_clock": _handler_spec("on_clock", "agent.on_clock"),
        "on_local_field": _handler_spec("on_local_field", "agent.on_local_field"),
        "决策": _handler_spec("决策", "agent.decide"),
        "维护行为树": _handler_spec("维护行为树", "agent.maintain_tree"),
        "写入上下文": _handler_spec("写入上下文", "agent.write_context"),
        "唤醒模型": _handler_spec("唤醒模型", "agent.wake_oracle"),
        "移动": _handler_spec("移动", "agent.move"),
        "创建顶层对象": _handler_spec("创建顶层对象", "agent.create_top_level"),
        "创建子对象": _handler_spec("创建子对象", "agent.create_child"),
        "移除子对象": _handler_spec("移除子对象", "agent.remove_child"),
        "戴上配饰": _handler_spec("戴上配饰", "agent.wear_accessory"),
        "摘下配饰": _handler_spec("摘下配饰", "agent.remove_accessory"),
        "修改自身权限": _handler_spec("修改自身权限", "agent.set_permissions"),
        "调用": _handler_spec("调用", "agent.call_object"),
    }
    if extra_programs:
        for name, spec in extra_programs.items():
            programs[name] = spec

    agent_data: dict[str, Any] = {
        "participant_id": participant_id,
        "clock_ticks": 0,
        "last_clock": None,
        "worn_accessories": [],
    }
    if profile is not None:
        agent_data["profile"] = copy.deepcopy(dict(profile))
    if clock_action is not None:
        agent_data["clock_action"] = copy.deepcopy(clock_action)

    specs: list[ObjectSpec] = [
        ObjectSpec(
            name=AGENT_OBJECT_NAME,
            parent=None,
            data=agent_data,
            programs=programs,
            permissions=policy,
        )
    ]

    if include_components:
        specs.append(
            build_tree_object_spec(
                parent="/Agent",
                permissions=tree_permissions or default_agent_component_permission_policy(),
                initial_meta=tree_initial_meta,
            )
        )
        specs.append(
            build_blackboard_spec(
                parent="/Agent",
                permissions=blackboard_permissions or default_agent_component_permission_policy(),
            )
        )
        specs.append(
            build_memory_spec(
                parent="/Agent",
                permissions=memory_permissions or default_agent_component_permission_policy(),
            )
        )

    if appearance is not None:
        if isinstance(appearance, Mapping):
            items = [(str(k), copy.deepcopy(dict(v)) if isinstance(v, Mapping) else {}) for k, v in appearance.items()]
        else:
            items = [(str(name), {"part": str(name)}) for name in appearance]
        for part_name, part_data in items:
            part_programs = _accessory_container_programs() if part_name == "配饰" else {}
            specs.append(
                ObjectSpec(
                    name=part_name,
                    parent="/Agent",
                    data=part_data,
                    programs=part_programs,
                )
            )

    return specs


def _internal_agent_component_ids(ctx: ExecutionContext) -> set[str]:
    ids: set[str] = set()
    for comp_name in (BLACKBOARD_OBJECT_NAME, BEHAVIOR_TREE_OBJECT_NAME, MEMORY_OBJECT_NAME):
        comp_path = f"/Agent/{comp_name}"
        if _child_exists(ctx, comp_path):
            cid = ctx.resolve_path(comp_path)
            if cid is not None:
                ids.add(cid)
    return ids


def _external_local_field_dict(ctx: ExecutionContext, raw_field: Mapping[str, Any]) -> dict[str, Any]:
    """Exclude /Agent itself and its internal components so self-storage never self-excites dynamics."""
    excluded = _internal_agent_component_ids(ctx)
    excluded.add(ctx.object_id)
    entries = raw_field.get("entries")
    if not isinstance(entries, Mapping):
        return {"location": raw_field.get("location"), "entries": {}}
    filtered = {
        str(sid): copy.deepcopy(item)
        for sid, item in entries.items()
        if str(sid) not in excluded
    }
    return {
        "location": raw_field.get("location"),
        "entries": filtered,
    }


def _taken_node_names(taken: Sequence[Any]) -> list[str]:
    names: list[str] = []
    for item in taken:
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
        elif isinstance(item, Mapping):
            raw = item.get("node") or item.get("name")
            if isinstance(raw, str) and raw.strip():
                names.append(raw.strip())
    return names


def _max_field_strength(local_field: Mapping[str, Any]) -> float:
    entries = local_field.get("entries")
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


def _extract_positive_float(mapping: Mapping[str, Any] | None, *keys: str) -> float | None:
    if not isinstance(mapping, Mapping):
        return None
    for key in keys:
        raw = mapping.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            val = float(raw)
            if math.isfinite(val) and val > 0.0:
                return val
    return None


def _truncate_receipt_value(value: Any, *, max_str: int = 8000, max_items: int = 50, depth: int = 0) -> Any:
    """Keep multi-step tool return receipts bounded and JSON-safe."""
    if depth >= 6:
        return "..."
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) <= max_str:
            return value
        return value[:max_str] + f"...[truncated {len(value) - max_str} chars]"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= max_items:
                out["_truncated_keys"] = len(value) - max_items
                break
            out[str(k)] = _truncate_receipt_value(v, max_str=max_str, max_items=max_items, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        items = [
            _truncate_receipt_value(item, max_str=max_str, max_items=max_items, depth=depth + 1)
            for item in value[:max_items]
        ]
        if len(value) > max_items:
            items.append(f"...(+{len(value) - max_items} more)")
        return items
    return str(value)[:max_str]


def build_agent_handlers(
    *,
    get_oracle_slots: Callable[[], OracleSlotManager | None] | None = None,
    get_host_metrics: Callable[[], dict[str, Any]] | None = None,
    get_tree_handle: Callable[[], Tree | None] | None = None,
    get_adaptation: Callable[[], AdaptationStrategy | None] | None = None,
    get_maintenance_policy: Callable[[], TreeMaintenancePolicy | None] | None = None,
    run_blank_model: Callable[[Mapping[str, Any]], ModelOutput] | None = None,
    schedule_flip_timer: Callable[[float, Mapping[str, Any] | None], str] | None = None,
    cancel_flip_timer: Callable[[], bool] | None = None,
    get_world_state_version: Callable[[], int] | None = None,
    max_oracle_steps: int = 1,
) -> dict[str, ProgramHandler]:
    """Build isolated handler functions for /Agent and its appearance components."""
    trace_lock = threading.RLock()
    self_echo_lock = threading.RLock()
    self_echo_state: dict[str, Any] = {
        "last_decide_version": None,
        "active_decisions": 0,
        "in_flight_prefixes": [],
    }

    def agent_boot(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        wid = ctx.register_wait("clock", "on_clock")
        ctx.write_data("clock_waiter_id", wid)
        swid = ctx.watch_local_field("on_local_field")
        ctx.write_data("signal_waiter_id", swid)
        return {"waiter_id": wid, "signal_waiter_id": swid}

    def agent_on_clock(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        payload = args.get("payload") if isinstance(args.get("payload"), Mapping) else args
        payload_dict = copy.deepcopy(dict(payload)) if isinstance(payload, Mapping) else {}
        ticks = int(ctx.read_data("clock_ticks", 0)) + 1
        ctx.write_data("clock_ticks", ticks)
        ctx.write_data("last_clock", payload_dict)

        results: list[Any] = []
        clock_action = ctx.read_data("clock_action")
        if isinstance(clock_action, Mapping):
            actions = [clock_action]
        elif isinstance(clock_action, list):
            actions = [a for a in clock_action if isinstance(a, Mapping)]
        else:
            actions = []

        for action in actions:
            path = str(action.get("path") or "").strip()
            prog = str(action.get("program") or "").strip()
            raw_args = action.get("args")
            call_args = copy.deepcopy(dict(raw_args)) if isinstance(raw_args, Mapping) else {}
            if path and prog:
                res = ctx.call(path, prog, call_args)
                results.append(res)

        if "on_clock_step" in ctx.list_programs():
            step_res = ctx.call(ctx.self_path, "on_clock_step", {"clock": payload_dict, "ticks": ticks})
            results.append(step_res)

        ran_flip_decision = False
        timers = payload_dict.get("timers")
        if isinstance(timers, Sequence) and not isinstance(timers, (str, bytes)):
            for item in timers:
                if not isinstance(item, Mapping):
                    continue
                tpayload = item.get("payload") if isinstance(item.get("payload"), Mapping) else {}
                if tpayload.get("kind") == "dynamics_flip":
                    flip_trigger = {
                        "kind": "dynamics_flip",
                        "source": "host_metric",
                        "timer_id": item.get("timer_id"),
                        "fire_at": item.get("fire_at"),
                        "target_at": tpayload.get("target_at"),
                        "now": payload_dict.get("now"),
                    }
                    flip_res = ctx.call(ctx.self_path, "决策", {"trigger": flip_trigger})
                    results.append(flip_res)
                    ran_flip_decision = True

        if results:
            ctx.write_data("last_clock_results", results)
        if ran_flip_decision and get_world_state_version is not None:
            # agent_on_clock always wrote clock_ticks/last_clock in its staging frame,
            # so committing this handler advances world_state_version by +1 right before
            # deferred local_field callbacks execute.
            with self_echo_lock:
                self_echo_state["last_decide_version"] = get_world_state_version() + 1
        return {"clock_ticks": ticks, "clock": payload_dict, "results": results}

    def agent_on_local_field(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        payload = args.get("payload") if isinstance(args.get("payload"), Mapping) else args
        payload_dict = copy.deepcopy(dict(payload)) if isinstance(payload, Mapping) else {}
        delta = payload_dict.get("delta") if isinstance(payload_dict.get("delta"), Mapping) else {}

        # Avoid self-echo when only /Agent's own internal components or its just-completed
        # decision mutations produced a cascade delta without movement.
        if not bool(delta.get("moved", False)):
            if get_world_state_version is not None:
                cur_ver = get_world_state_version()
                with self_echo_lock:
                    if self_echo_state["last_decide_version"] == cur_ver:
                        self_echo_state["last_decide_version"] = None
                        return {"ignored": True, "reason": "self_decision_echo"}
            changed_ids: set[str] = set()
            for bucket in ("added", "updated"):
                items = delta.get(bucket)
                if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
                    for item in items:
                        if isinstance(item, Mapping) and isinstance(item.get("source_id"), str):
                            changed_ids.add(item["source_id"])
            removed = delta.get("removed")
            if isinstance(removed, Sequence) and not isinstance(removed, (str, bytes)):
                for sid in removed:
                    if isinstance(sid, str):
                        changed_ids.add(sid)
            if changed_ids:
                internal_ids = _internal_agent_component_ids(ctx)
                if internal_ids and changed_ids.issubset(internal_ids):
                    return {"ignored": True, "reason": "internal_component_delta"}
                with self_echo_lock:
                    active_now = int(self_echo_state.get("active_decisions") or 0)
                    prefixes = tuple(self_echo_state.get("in_flight_prefixes") or ())
                if active_now > 0 and prefixes:
                    all_self_called = True
                    for sid in changed_ids:
                        if sid in internal_ids:
                            continue
                        try:
                            spath = ctx.canonical_path(sid)
                        except Exception:
                            all_self_called = False
                            break
                        if not any(
                            spath == pref
                            or spath.startswith(pref + "/")
                            or pref.startswith(spath + "/")
                            for pref in prefixes
                        ):
                            all_self_called = False
                            break
                    if all_self_called:
                        return {"ignored": True, "reason": "in_flight_self_call_echo"}

        trigger = {
            "kind": "local_field_changed",
            "source": "local_field",
            "event_id": args.get("event_id"),
            "location": payload_dict.get("location"),
            "location_path": payload_dict.get("location_path"),
            "delta": copy.deepcopy(dict(delta)),
        }
        return ctx.call(ctx.self_path, "决策", {"trigger": trigger})

    def agent_decide(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        with self_echo_lock:
            self_echo_state["active_decisions"] = int(self_echo_state.get("active_decisions") or 0) + 1
        try:
            return _agent_decide_inner(ctx, args)
        finally:
            with self_echo_lock:
                self_echo_state["active_decisions"] = max(
                    0, int(self_echo_state.get("active_decisions") or 0) - 1
                )
                if get_world_state_version is not None:
                    self_echo_state["last_decide_version"] = get_world_state_version()

    def _agent_decide_inner(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        # 1. Strictly local spatial-field observation (clause 5.4).
        local_field = ctx.observe_local_field()
        local_field_dict = local_field.to_dict()
        metrics = get_host_metrics() if get_host_metrics is not None else {}
        now = float((metrics.get("clock") or {}).get("now", 0.0))
        quota_snapshot = dict(metrics.get("quota") or {})
        oracle_configured = bool((metrics.get("oracle") or {}).get("configured", False))

        # 2. Verify read permission on /Agent/行为树 strictly through object permissions (clauses 7.1, 8.2).
        ctx.call(f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}", "读树", {})
        tree = get_tree_handle() if get_tree_handle is not None else None
        tree_nodes = list(tree.data.get("nodes", ())) if tree is not None else []

        # 3. Evaluate pluggable generic dynamics policy transparently (clauses 9.1, 9.2, 9.5).
        adaptation = get_adaptation() if get_adaptation is not None else None
        raw_tensions = args.get("tensions")
        tensions: Sequence[Mapping[str, Any]] = (
            raw_tensions
            if isinstance(raw_tensions, Sequence) and not isinstance(raw_tensions, (str, bytes))
            else ()
        )
        external_field = _external_local_field_dict(ctx, local_field_dict)
        dynamics_snapshot = None
        if adaptation is not None:
            dynamics_snapshot = adaptation.dynamics.evaluate(
                now=now,
                nodes=tree_nodes,
                local_field=external_field,
                quota_snapshot=quota_snapshot,
                oracle_configured=oracle_configured,
                tensions=tensions,
            )
            validate_dynamics_snapshot(
                dynamics_snapshot,
                max_local_field_strength=_max_field_strength(external_field),
            )

        # 4. Sync transparent blackboard via object call & permissions (clauses 8.4, 9.2).
        sync_args: dict[str, Any] = {
            "local_field": local_field_dict,
            "location_path": ctx.current_location_path,
            "host_metrics": metrics,
            "clear_transient_state_keys": ["skill_results"],
        }
        if dynamics_snapshot is not None:
            sync_args["dynamics"] = dynamics_snapshot.to_dict()
            sync_args["dynamics_policy"] = adaptation.dynamics.name
        if args.get("trigger") is not None:
            sync_args["trigger"] = copy.deepcopy(args["trigger"])
        if args.get("app_event") is not None:
            sync_args["app_event"] = copy.deepcopy(args["app_event"])
        bb_res = ctx.call(f"/Agent/{BLACKBOARD_OBJECT_NAME}", "同步观测", sync_args)

        if tree is None:
            return {
                "status": "FAILURE",
                "taken": [],
                "contexts": [],
                "halted": [],
                "lit_paths": [],
                "allocated_slots": [],
                "invocations": [],
                "skill_results": [],
                "reminders": [],
                "last_error": None,
                "dynamics": dynamics_snapshot.to_dict() if dynamics_snapshot is not None else None,
                "wake_effective": None,
                "substantive_world_change": False,
                "tree_evolved_by_oracle": False,
                "wake_feedback": [],
                "maintenance": None,
                "next_flip_at": dynamics_snapshot.next_flip_at if dynamics_snapshot is not None else None,
            }

        slots = get_oracle_slots() if get_oracle_slots is not None else None

        def _allocate_slot() -> str:
            if slots is None:
                raise ContextSlotError("OracleSlotManager is not configured on this world runtime", code="slots_missing")
            return slots.allocate_slot(ctx.object_id)

        slot_state: dict[str, Any] = {
            "slot_id": None,
            "allocated_slots": [],
            "invocations": [],
            "skill_results": [],
            "effective_skill_nodes": [],
            "effective_inject_nodes": [],
            "reminders": [],
            "stopped_nodes": [],
            "last_error": None,
        }
        extra_halted: list[str] = []

        def _on_halt(node_name: str) -> None:
            if node_name not in extra_halted:
                extra_halted.append(node_name)

        executor = build_v2_leaf_executor(
            ctx=ctx,
            tree=tree,
            blackboard_snapshot=bb_res,
            slot_state=slot_state,
            allocate_slot=_allocate_slot,
            on_halt=_on_halt,
            live_view=bb_res["view"],
        )

        try:
            tick_res = tree.tick(
                bb_res["view"],
                executor=executor,
                on_halt=_on_halt,
                record_use=True,
            )
        finally:
            if slots is not None:
                for sid in list(slot_state.get("allocated_slots", ())):
                    slots.clear_slot(sid, holder_object_id=ctx.object_id)

        # 5. Feedback fired leaves and effective/redundant wake outcomes to dynamics (clauses 9.1-9.3).
        taken_nodes = _taken_node_names(tick_res.taken)
        invocations = list(slot_state.get("invocations", ()))
        wake_taken_nodes: list[str] = []
        for tname in taken_nodes:
            tnode = tree.node(tname)
            if isinstance(tnode, Mapping) and isinstance(tnode.get("do"), Mapping) and "wake" in tnode["do"]:
                wake_taken_nodes.append(tname)

        effective_skill_nodes = [
            str(n).strip()
            for n in slot_state.get("effective_skill_nodes", ())
            if isinstance(n, str) and n.strip()
        ]
        effective_custom_inject_nodes = [
            str(n).strip()
            for n in slot_state.get("effective_inject_nodes", ())
            if isinstance(n, str) and n.strip() and n.strip() not in V2_DEFAULT_INJECT_NODE_NAMES
        ]

        if adaptation is not None:
            fired_nodes: set[str] = set()
            for tname in taken_nodes:
                tnode = tree.node(tname)
                if not isinstance(tnode, Mapping):
                    continue
                tdo = tnode.get("do")
                if not isinstance(tdo, Mapping) or "nothing" in tdo or "inject" in tdo:
                    continue
                dec = tnode.get("decorator") if isinstance(tnode.get("decorator"), Mapping) else {}
                ref_raw = dec.get("refractory")
                ref_s = (
                    float(ref_raw)
                    if isinstance(ref_raw, (int, float)) and not isinstance(ref_raw, bool) and float(ref_raw) > 0.0
                    else None
                )
                adaptation.dynamics.record_fire(tname, now=now, refractory_seconds=ref_s)
                fired_nodes.add(tname)

            # Record fire for effective non-default custom inject nodes so drive/activation stays transparent.
            for iname in effective_custom_inject_nodes:
                if iname in fired_nodes:
                    continue
                inode = tree.node(iname)
                if not isinstance(inode, Mapping):
                    continue
                dec = inode.get("decorator") if isinstance(inode.get("decorator"), Mapping) else {}
                ref_raw = dec.get("refractory")
                ref_s = (
                    float(ref_raw)
                    if isinstance(ref_raw, (int, float)) and not isinstance(ref_raw, bool) and float(ref_raw) > 0.0
                    else None
                )
                adaptation.dynamics.record_fire(iname, now=now, refractory_seconds=ref_s)
                fired_nodes.add(iname)

        wake_node: str | None = None
        wake_effective: bool | None = None
        substantive_world_change = False
        tree_evolved_by_oracle = False
        wake_feedback: list[dict[str, Any]] = []
        if invocations:
            substantive_world_change = any(bool(inv.get("substantive_world_change", False)) for inv in invocations)
            tree_evolved_by_oracle = any(bool(inv.get("tree_evolved_by_oracle", False)) for inv in invocations)
            wake_effective = bool(substantive_world_change or tree_evolved_by_oracle)
            wake_node = wake_taken_nodes[-1] if wake_taken_nodes else None
            if adaptation is not None:
                usage_hook = getattr(adaptation.dynamics, "record_wake_usage", None)
                for idx, inv in enumerate(invocations):
                    wnode = wake_taken_nodes[idx] if idx < len(wake_taken_nodes) else (wake_node or "wake")
                    inv_eff = bool(inv.get("wake_effective", False))
                    precursors: list[str] = []
                    if inv_eff:
                        seen_precursors: set[str] = {wnode}
                        for pname in effective_skill_nodes:
                            if pname not in seen_precursors:
                                seen_precursors.add(pname)
                                precursors.append(pname)
                        for pname in effective_custom_inject_nodes:
                            if pname not in seen_precursors:
                                seen_precursors.add(pname)
                                precursors.append(pname)
                        for n in taken_nodes:
                            if n in seen_precursors:
                                continue
                            nobj = tree.node(n)
                            if (
                                isinstance(nobj, Mapping)
                                and isinstance(nobj.get("do"), Mapping)
                                and "nothing" not in nobj["do"]
                                and "inject" not in nobj["do"]
                            ):
                                seen_precursors.add(n)
                                precursors.append(n)
                    fb = adaptation.dynamics.record_wake_outcome(
                        wnode,
                        now=now,
                        effective=inv_eff,
                        precursors=precursors if inv_eff else (),
                    )
                    if callable(usage_hook):
                        steps_used = max(1, int(inv.get("steps_executed", 1)))
                        dur_s = inv.get("duration_seconds")
                        cost_u = inv.get("cost_usd")
                        if steps_used > 1 or dur_s is not None or cost_u is not None:
                            usage_fb = usage_hook(
                                wnode,
                                now=now,
                                steps=steps_used,
                                duration_seconds=dur_s,
                                cost_usd=cost_u,
                            )
                            if isinstance(fb, dict):
                                fb = dict(fb)
                                fb["usage_feedback"] = usage_fb
                    wake_feedback.append(fb)

        # 6. Append objective execution trace to /Agent/记忆 strictly AFTER 9.3 judgment (clauses 9.3, 9.4).
        trigger_dict = args.get("trigger") if isinstance(args.get("trigger"), Mapping) else {}
        trigger_kind = str(trigger_dict.get("kind") or "manual")
        view_facts = bb_res.get("view", {}).get("facts", {}) if isinstance(bb_res.get("view"), Mapping) else {}
        view_lf = view_facts.get("local_field") if isinstance(view_facts, Mapping) else {}
        raw_trigger_paths = (
            view_lf.get("changed_paths")
            if isinstance(view_lf, Mapping) and isinstance(view_lf.get("changed_paths"), Sequence)
            else trigger_dict.get("changed_paths")
        )
        trigger_paths: tuple[str, ...] = (
            tuple(str(p).strip() for p in raw_trigger_paths if isinstance(p, str) and p.strip())
            if isinstance(raw_trigger_paths, Sequence) and not isinstance(raw_trigger_paths, (str, bytes))
            else ()
        )
        trace_record = ExecutionTraceRecord(
            record_id=f"trace_{ctx.action_id}",
            timestamp=now,
            trigger_kind=trigger_kind,
            location_path=ctx.current_location_path,
            taken_nodes=tuple(taken_nodes),
            status=str(tick_res.status),
            woke_oracle=bool(invocations),
            wake_node=wake_node,
            wake_effective=wake_effective,
            substantive_world_change=substantive_world_change,
            tree_evolved_by_oracle=tree_evolved_by_oracle,
            error=copy.deepcopy(slot_state.get("last_error"))
            if isinstance(slot_state.get("last_error"), Mapping)
            else None,
            trigger_paths=trigger_paths,
        )
        if _child_exists(ctx, f"/Agent/{MEMORY_OBJECT_NAME}"):
            with trace_lock:
                try:
                    prev_res = ctx.call(f"/Agent/{MEMORY_OBJECT_NAME}", "读记录", {"key": "execution_traces"})
                    existing = prev_res.get("value") if isinstance(prev_res, Mapping) and prev_res.get("found") else []
                    records_list = list(existing) if isinstance(existing, list) else []
                    records_list.append(trace_record.to_dict())
                    if adaptation is not None:
                        records_list = adaptation.retention.prune(records_list)
                    ctx.call(
                        f"/Agent/{MEMORY_OBJECT_NAME}",
                        "写记录",
                        {"key": "execution_traces", "value": records_list},
                    )
                except WorldError:
                    pass

        # 6.5 Run pluggable mechanical tree maintenance strictly AFTER 9.3 judgment & trace logging.
        # Mechanical mutations never alter this tick's locked wake_effective or tree_evolved_by_oracle.
        maintenance_report: MaintenanceReport | None = None
        maintenance_policy = get_maintenance_policy() if get_maintenance_policy is not None else None
        if maintenance_policy is not None:
            executed_calls: list[dict[str, Any]] = []
            for inv in invocations:
                if isinstance(inv, Mapping) and isinstance(inv.get("calls"), Sequence):
                    for citem in inv["calls"]:
                        if isinstance(citem, Mapping):
                            executed_calls.append(copy.deepcopy(dict(citem)))
            maintenance_report = maintenance_policy.on_decision_settled(
                ctx=ctx,
                tree=tree,
                view=copy.deepcopy(bb_res["view"]),
                taken_nodes=tuple(taken_nodes),
                woke_oracle=bool(invocations),
                wake_node=wake_node,
                wake_effective=wake_effective,
                executed_calls=tuple(executed_calls),
                now=now,
                adaptation=adaptation,
                world_version=get_world_state_version() if get_world_state_version is not None else 0,
                action_id=ctx.action_id,
                blank_model_fn=run_blank_model,
            )

        # 7. Re-evaluate post-decision dynamics and schedule/cancel exact one-shot flip timer (clauses 9.2, 9.3).
        post_dynamics = None
        if adaptation is not None:
            post_metrics = get_host_metrics() if get_host_metrics is not None else metrics
            post_now = float((post_metrics.get("clock") or {}).get("now", now))
            post_quota = dict(post_metrics.get("quota") or {})
            post_oracle = bool((post_metrics.get("oracle") or {}).get("configured", False))
            post_nodes = list(tree.data.get("nodes", ()))
            post_field = _external_local_field_dict(ctx, ctx.observe_local_field().to_dict())
            post_dynamics = adaptation.dynamics.evaluate(
                now=post_now,
                nodes=post_nodes,
                local_field=post_field,
                quota_snapshot=post_quota,
                oracle_configured=post_oracle,
                tensions=tensions,
            )
            validate_dynamics_snapshot(
                post_dynamics,
                max_local_field_strength=_max_field_strength(post_field),
            )
            if post_dynamics.next_flip_at is not None and post_dynamics.next_flip_at > post_now:
                if schedule_flip_timer is not None:
                    schedule_flip_timer(
                        post_dynamics.next_flip_at,
                        {"kind": "dynamics_flip", "target_at": post_dynamics.next_flip_at},
                    )
            else:
                if cancel_flip_timer is not None:
                    cancel_flip_timer()

        if get_world_state_version is not None:
            with self_echo_lock:
                self_echo_state["last_decide_version"] = get_world_state_version()

        halted = list(dict.fromkeys([*tick_res.halted, *extra_halted, *slot_state.get("stopped_nodes", ())]))
        final_dyn = post_dynamics if post_dynamics is not None else dynamics_snapshot
        return {
            "status": tick_res.status,
            "taken": copy.deepcopy(tick_res.taken),
            "contexts": copy.deepcopy(tick_res.contexts),
            "halted": halted,
            "lit_paths": copy.deepcopy(tick_res.lit_paths),
            "next_cooldown_at": tick_res.next_cooldown_at,
            "allocated_slots": list(slot_state.get("allocated_slots", ())),
            "invocations": copy.deepcopy(invocations),
            "skill_results": copy.deepcopy(slot_state.get("skill_results", ())),
            "reminders": copy.deepcopy(slot_state.get("reminders", ())),
            "last_error": copy.deepcopy(slot_state.get("last_error")),
            "dynamics": final_dyn.to_dict() if final_dyn is not None else None,
            "wake_effective": wake_effective,
            "substantive_world_change": substantive_world_change,
            "tree_evolved_by_oracle": tree_evolved_by_oracle,
            "wake_feedback": copy.deepcopy(wake_feedback),
            "trace": trace_record.to_dict(),
            "maintenance": maintenance_report.to_dict() if maintenance_report is not None else None,
            "next_flip_at": final_dyn.next_flip_at if final_dyn is not None else None,
        }

    def agent_maintain_tree(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = get_tree_handle() if get_tree_handle is not None else None
        policy = get_maintenance_policy() if get_maintenance_policy is not None else None
        if tree is None or policy is None:
            return {"policy": None, "mutated": False, "actions": [], "skipped": ["maintenance_unavailable"]}

        metrics = get_host_metrics() if get_host_metrics is not None else {}
        raw_now = args.get("now")
        if isinstance(raw_now, (int, float)) and not isinstance(raw_now, bool) and math.isfinite(float(raw_now)):
            now_val = float(raw_now)
        else:
            now_val = float((metrics.get("clock") or {}).get("now", 0.0))

        mode = str(args.get("mode") or "prune").strip().lower()
        if mode == "counterexample_split":
            leaf_name = str(args.get("leaf_name") or "").strip()
            ce_view = args.get("counterexample_view")
            pos_view = args.get("positive_view")
            if not leaf_name or not isinstance(ce_view, Mapping):
                raise ProgramError(
                    "维护行为树 counterexample_split requires 'leaf_name' and 'counterexample_view'",
                    code="invalid_args",
                )
            use_blank = bool(args.get("use_blank_model_fallback", True))
            report = policy.handle_counterexample_split(
                ctx=ctx,
                tree=tree,
                leaf_name=leaf_name,
                counterexample_view=ce_view,
                positive_view=pos_view if isinstance(pos_view, Mapping) else None,
                now=now_val,
                blank_model_fn=run_blank_model if use_blank else None,
            )
            return report.to_dict()

        adaptation = get_adaptation() if get_adaptation is not None else None
        report = policy.run_maintenance(
            ctx=ctx,
            tree=tree,
            adaptation=adaptation,
            now=now_val,
        )
        return report.to_dict()

    def agent_write_context(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        slots = get_oracle_slots() if get_oracle_slots is not None else None
        if slots is None:
            raise ContextSlotError("OracleSlotManager is not configured on this world runtime", code="slots_missing")
        slot_id = str(args.get("slot_id") or "").strip()
        key = str(args.get("key") or "").strip()
        if not slot_id or not key:
            raise ContextSlotError("写入上下文 requires non-empty 'slot_id' and 'key'", code="invalid_args")
        entry = slots.append_entry(
            slot_id,
            holder_object_id=ctx.object_id,
            key=key,
            content=args.get("content"),
            writer_program="写入上下文",
            action_id=ctx.action_id,
        )
        return entry.to_dict()

    def agent_wake_oracle(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        slots = get_oracle_slots() if get_oracle_slots is not None else None
        if slots is None:
            raise ContextSlotError("OracleSlotManager is not configured on this world runtime", code="slots_missing")
        slot_id = str(args.get("slot_id") or "").strip()
        if not slot_id:
            raise ContextSlotError("唤醒模型 requires non-empty 'slot_id'", code="invalid_args")
        estimated_cost = float(args.get("estimated_cost", 0.0))
        steps_limit = max(1, int(args.get("max_steps", max_oracle_steps)))

        tree = get_tree_handle() if get_tree_handle is not None else None

        # Single-step mode (default=1) keeps exact existing semantics and error propagation.
        if steps_limit == 1:
            output, inv_rec = slots.invoke_slot(
                slot_id,
                holder_object_id=ctx.object_id,
                wake_action_id=ctx.action_id,
                estimated_cost=estimated_cost,
                clear_after=True,
            )

            # Strictly bracket only ModelOutput.calls to evaluate clause 9.3 effective/redundant wake
            # (never counting automatic trace logging written afterwards by agent_decide, nor read-only
            # observation programs whose internal cache/unread sync bumps world.state_version).
            head_before = str(tree.git_status().get("head") or "") if tree is not None else ""
            substantive_world_change = False

            # Every ModelOutput.call takes effect strictly via world path calls & object permissions (clause 7.3).
            call_results: list[dict[str, Any]] = []
            for mcall in output.calls:
                ver_call_before = get_world_state_version() if get_world_state_version is not None else None
                res = ctx.call(mcall.path, mcall.program_name, copy.deepcopy(mcall.args))
                ver_call_after = get_world_state_version() if get_world_state_version is not None else None
                readonly_ok, _ = is_safe_readonly_world_program(mcall.path, mcall.program_name, mcall.args)
                if (
                    not readonly_ok
                    and ver_call_before is not None
                    and ver_call_after is not None
                    and ver_call_after > ver_call_before
                ):
                    substantive_world_change = True
                call_results.append(
                    {
                        "path": mcall.path,
                        "program_name": mcall.program_name,
                        "args": copy.deepcopy(mcall.args),
                        "result": res,
                    }
                )

            if not output.calls:
                substantive_world_change = False
                tree_evolved_by_oracle = False
            else:
                head_after = str(tree.git_status().get("head") or "") if tree is not None else ""
                tree_evolved_by_oracle = bool(tree is not None and head_after != head_before)

            wake_effective = bool(substantive_world_change or tree_evolved_by_oracle)
            duration_seconds = (
                _extract_positive_float(output.usage, "duration_seconds", "latency_seconds")
                or _extract_positive_float(output.metadata, "duration_seconds", "latency_seconds")
            )
            cost_usd = (
                _extract_positive_float(output.usage, "cost_usd", "cost")
                or _extract_positive_float(output.metadata, "cost_usd", "cost")
                or (estimated_cost if estimated_cost > 0.0 else None)
            )

            return {
                "invocation_id": inv_rec.invocation_id,
                "steps_executed": 1,
                "duration_seconds": duration_seconds,
                "cost_usd": cost_usd,
                "slot_id": slot_id,
                "text": output.text,
                "usage": dict(output.usage),
                "metadata": copy.deepcopy(output.metadata),
                "calls": call_results,
                "cleared_after": inv_rec.cleared_after,
                "substantive_world_change": substantive_world_change,
                "tree_evolved_by_oracle": tree_evolved_by_oracle,
                "wake_effective": wake_effective,
            }

        # Controlled multi-step receipt loop within the same independent wake slot.
        # Outer try...finally guarantees the slot is unconditionally cleared on exit.
        head_before = str(tree.git_status().get("head") or "") if tree is not None else ""
        substantive_world_change = False

        invocation_ids: list[str] = []
        all_call_results: list[dict[str, Any]] = []
        step_texts: list[str] = []
        total_usage: dict[str, float] = {}
        last_metadata: dict[str, Any] = {}
        total_meta_duration = 0.0
        total_meta_cost = 0.0
        total_calls_executed = 0
        quota_stopped = False

        added_prefixes: list[str] = []
        try:
            for step_idx in range(1, steps_limit + 1):
                clear_now = step_idx >= steps_limit
                try:
                    output, inv_rec = slots.invoke_slot(
                        slot_id,
                        holder_object_id=ctx.object_id,
                        wake_action_id=ctx.action_id,
                        estimated_cost=estimated_cost,
                        clear_after=clear_now,
                    )
                except QuotaExhaustedError:
                    if step_idx == 1:
                        raise
                    quota_stopped = True
                    break

                invocation_ids.append(inv_rec.invocation_id)
                if output.text:
                    step_texts.append(output.text)
                for ukey, uval in output.usage.items():
                    total_usage[ukey] = total_usage.get(ukey, 0.0) + float(uval)
                step_dur = _extract_positive_float(output.metadata, "duration_seconds", "latency_seconds")
                if step_dur is not None:
                    total_meta_duration += step_dur
                step_cost = _extract_positive_float(output.metadata, "cost_usd", "cost")
                if step_cost is not None:
                    total_meta_cost += step_cost
                last_metadata = copy.deepcopy(output.metadata)

                step_results: list[dict[str, Any]] = []
                for mcall in output.calls:
                    total_calls_executed += 1
                    norm_prefix = str(mcall.path or "").strip().rstrip("/")
                    if norm_prefix.startswith("/"):
                        with self_echo_lock:
                            self_echo_state["in_flight_prefixes"].append(norm_prefix)
                            added_prefixes.append(norm_prefix)
                    ver_call_before = get_world_state_version() if get_world_state_version is not None else None
                    try:
                        res = ctx.call(mcall.path, mcall.program_name, copy.deepcopy(mcall.args))
                        ver_call_after = get_world_state_version() if get_world_state_version is not None else None
                        readonly_ok, _ = is_safe_readonly_world_program(mcall.path, mcall.program_name, mcall.args)
                        if (
                            not readonly_ok
                            and ver_call_before is not None
                            and ver_call_after is not None
                            and ver_call_after > ver_call_before
                        ):
                            substantive_world_change = True
                        item_rec: dict[str, Any] = {
                            "step": step_idx,
                            "path": mcall.path,
                            "program_name": mcall.program_name,
                            "args": copy.deepcopy(mcall.args),
                            "ok": True,
                            "result": res,
                        }
                    except WorldError as exc:
                        item_rec = {
                            "step": step_idx,
                            "path": mcall.path,
                            "program_name": mcall.program_name,
                            "args": copy.deepcopy(mcall.args),
                            "ok": False,
                            "error": exc.to_dict(),
                        }
                    step_results.append(item_rec)
                    all_call_results.append(item_rec)

                wants_continue = bool(output.metadata.get("continue", False))
                if not wants_continue or not output.calls or step_idx >= steps_limit:
                    break

                # Write bounded step receipt through /Agent:写入上下文 for verifiable action_id provenance.
                ctx.call(
                    "/Agent",
                    "写入上下文",
                    {
                        "slot_id": slot_id,
                        "key": f"step_{step_idx}_results",
                        "content": {
                            "step": step_idx,
                            "thought": output.text,
                            "results": _truncate_receipt_value(step_results),
                        },
                    },
                )
        finally:
            if added_prefixes:
                with self_echo_lock:
                    cur = list(self_echo_state.get("in_flight_prefixes") or ())
                    for pref in added_prefixes:
                        if pref in cur:
                            cur.remove(pref)
                    self_echo_state["in_flight_prefixes"] = cur
            slots.clear_slot(slot_id, holder_object_id=ctx.object_id)

        if total_calls_executed == 0:
            substantive_world_change = False
            tree_evolved_by_oracle = False
        else:
            head_after = str(tree.git_status().get("head") or "") if tree is not None else ""
            tree_evolved_by_oracle = bool(tree is not None and head_after != head_before)

        wake_effective = bool(substantive_world_change or tree_evolved_by_oracle)
        if quota_stopped:
            last_metadata["quota_stopped"] = True
        duration_seconds = (
            _extract_positive_float(total_usage, "duration_seconds", "latency_seconds")
            or (total_meta_duration if total_meta_duration > 0.0 else None)
        )
        cost_usd = (
            _extract_positive_float(total_usage, "cost_usd", "cost")
            or (total_meta_cost if total_meta_cost > 0.0 else None)
            or (estimated_cost * len(invocation_ids) if estimated_cost > 0.0 and invocation_ids else None)
        )

        return {
            "invocation_id": invocation_ids[-1] if invocation_ids else "",
            "invocation_ids": invocation_ids,
            "steps_executed": len(invocation_ids),
            "duration_seconds": duration_seconds,
            "cost_usd": cost_usd,
            "slot_id": slot_id,
            "text": "\n".join(step_texts),
            "usage": total_usage,
            "metadata": last_metadata,
            "calls": all_call_results,
            "cleared_after": True,
            "substantive_world_change": substantive_world_change,
            "tree_evolved_by_oracle": tree_evolved_by_oracle,
            "wake_effective": wake_effective,
        }

    def agent_move(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        target = args.get("target")
        if not isinstance(target, str) or not target:
            raise ProgramError("移动 requires non-empty 'target'", code="invalid_args")
        new_loc = ctx.move_step(target)
        return {
            "current_location": new_loc,
            "current_location_path": ctx.canonical_path(new_loc),
        }

    def agent_create_top_level(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        name = args.get("name")
        if not isinstance(name, str) or not name:
            raise ProgramError("创建顶层对象 requires non-empty 'name'", code="invalid_args")
        link_target = args.get("link_target")
        if link_target is None and isinstance(args.get("link_target_path"), str):
            link_target = ctx.resolve_path(args["link_target_path"])
        obj_id = ctx.create_top_level(
            name,
            data=args.get("data"),
            programs=args.get("programs"),
            permissions=args.get("permissions"),
            link_target=link_target,
        )
        return {"object_id": obj_id, "path": ctx.canonical_path(obj_id)}

    def agent_create_child(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        name = args.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ProgramError("创建子对象 requires non-empty 'name'", code="invalid_args")
        link_target = args.get("link_target")
        if link_target is None and isinstance(args.get("link_target_path"), str):
            link_target = ctx.resolve_path(args["link_target_path"])
        obj_id = ctx.create_child(
            name.strip(),
            data=args.get("data"),
            programs=args.get("programs"),
            permissions=args.get("permissions"),
            link_target=link_target,
        )
        return {"object_id": obj_id, "path": ctx.canonical_path(obj_id)}

    def agent_remove_child(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        target = args.get("target")
        if not isinstance(target, str) or not target.strip():
            raise ProgramError("移除子对象 requires non-empty 'target'", code="invalid_args")
        removed = ctx.remove_child(target.strip())
        return {"removed": list(removed)}

    def agent_wear_accessory(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ProgramError("戴上配饰 requires non-empty 'name'", code="invalid_args")
        acc_data = copy.deepcopy(dict(args["data"])) if isinstance(args.get("data"), Mapping) else {}
        worn = list(ctx.read_data("worn_accessories", []))
        if name not in worn:
            worn.append(name)
            ctx.write_data("worn_accessories", worn)
        child_result: Any = None
        if _child_exists(ctx, "/Agent/配饰"):
            child_result = ctx.call("/Agent/配饰", "添加", {"name": name, "data": acc_data})
        return {"worn": name, "worn_accessories": worn, "child": child_result}

    def agent_remove_accessory(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ProgramError("摘下配饰 requires non-empty 'name'", code="invalid_args")
        worn = [item for item in ctx.read_data("worn_accessories", []) if item != name]
        ctx.write_data("worn_accessories", worn)
        child_result: Any = None
        if _child_exists(ctx, "/Agent/配饰"):
            child_result = ctx.call("/Agent/配饰", "移除", {"name": name})
        return {"removed": name, "worn_accessories": worn, "child": child_result}

    def agent_set_permissions(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        if "permissions" not in args:
            raise ProgramError("修改自身权限 requires 'permissions'", code="invalid_args")
        policy = PermissionPolicy.from_dict(args["permissions"])
        ctx.set_permissions(policy)
        return {"permissions": policy.to_dict()}

    def agent_call_object(ctx: ExecutionContext, args: dict[str, Any]) -> Any:
        path = str(args.get("path") or "").strip()
        program = str(args.get("program") or "").strip()
        if not path or not program:
            raise ProgramError("调用 requires 'path' and 'program'", code="invalid_args")
        raw_args = args.get("args")
        call_args = copy.deepcopy(dict(raw_args)) if isinstance(raw_args, Mapping) else {}
        return ctx.call(path, program, call_args)

    def accessories_add(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ProgramError("配饰添加 requires 'name'", code="invalid_args")
        data = copy.deepcopy(dict(args["data"])) if isinstance(args.get("data"), Mapping) else {}
        child_path = f"{ctx.self_path}/{name}"
        if not _child_exists(ctx, child_path):
            ctx.create_child(name, data=data)
        return {"path": child_path}

    def accessories_remove(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ProgramError("配饰移除 requires 'name'", code="invalid_args")
        child_path = f"{ctx.self_path}/{name}"
        if _child_exists(ctx, child_path):
            ctx.remove_child(name)
            return {"removed": child_path}
        return {"removed": None}

    return {
        "agent.boot": agent_boot,
        "agent.on_clock": agent_on_clock,
        "agent.on_local_field": agent_on_local_field,
        "agent.decide": agent_decide,
        "agent.maintain_tree": agent_maintain_tree,
        "agent.write_context": agent_write_context,
        "agent.wake_oracle": agent_wake_oracle,
        "agent.move": agent_move,
        "agent.create_top_level": agent_create_top_level,
        "agent.create_child": agent_create_child,
        "agent.remove_child": agent_remove_child,
        "agent.wear_accessory": agent_wear_accessory,
        "agent.remove_accessory": agent_remove_accessory,
        "agent.set_permissions": agent_set_permissions,
        "agent.call_object": agent_call_object,
        "agent.accessories.add": accessories_add,
        "agent.accessories.remove": accessories_remove,
    }

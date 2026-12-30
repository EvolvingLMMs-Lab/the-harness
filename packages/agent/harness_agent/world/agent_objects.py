"""Top-level /Agent initial object and basic programs (rules 1.6, 3.5, supplement #5).

/Agent is an ordinary unified WorldObjectRecord placed at the top level alongside
/App with no special object classification or kernel privilege. Optional initial
appearance components (clothing, hair, face, eyes, accessories) are ordinary
contained child objects under /Agent.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from harness_agent.world.errors import PathError, ProgramError
from harness_agent.world.execution import ExecutionContext, ProgramHandler
from harness_agent.world.object import ObjectSpec, ProgramSpec
from harness_agent.world.permissions import PermissionPolicy, PermissionRule

AGENT_OBJECT_NAME = "Agent"
DEFAULT_APPEARANCE_PARTS: tuple[str, ...] = ("服装", "发型", "脸", "眼睛", "配饰")


def _handler_spec(name: str, handler_key: str) -> ProgramSpec:
    return ProgramSpec(name=name, mode="handler", handler=handler_key)


def _child_exists(ctx: ExecutionContext, path: str) -> bool:
    try:
        return ctx.resolve_path(path) is not None
    except PathError:
        return False


def default_agent_permission_policy() -> PermissionPolicy:
    """Default /Agent permissions: self always allowed; external accessory & permission edits denied until granted."""
    return PermissionPolicy(
        default_read="allow",
        default_execute="allow",
        rules=(
            PermissionRule(operation="execute", program="修改自身权限", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="戴上配饰", caller="*", decision="deny"),
            PermissionRule(operation="execute", program="摘下配饰", caller="*", decision="deny"),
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
) -> list[ObjectSpec]:
    """Build ObjectSpec declarations for /Agent and any optional initial appearance components."""
    policy = (
        PermissionPolicy.from_dict(permissions)
        if permissions is not None
        else default_agent_permission_policy()
    )
    programs: dict[str, ProgramSpec | dict[str, Any]] = {
        "boot": _handler_spec("boot", "agent.boot"),
        "on_clock": _handler_spec("on_clock", "agent.on_clock"),
        "移动": _handler_spec("移动", "agent.move"),
        "创建顶层对象": _handler_spec("创建顶层对象", "agent.create_top_level"),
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


def build_agent_handlers() -> dict[str, ProgramHandler]:
    """Build isolated handler functions for /Agent and its appearance components."""

    def agent_boot(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        wid = ctx.register_wait("clock", "on_clock")
        ctx.write_data("clock_waiter_id", wid)
        return {"waiter_id": wid}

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

        if results:
            ctx.write_data("last_clock_results", results)
        return {"clock_ticks": ticks, "clock": payload_dict, "results": results}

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
        "agent.move": agent_move,
        "agent.create_top_level": agent_create_top_level,
        "agent.wear_accessory": agent_wear_accessory,
        "agent.remove_accessory": agent_remove_accessory,
        "agent.set_permissions": agent_set_permissions,
        "agent.call_object": agent_call_object,
        "agent.accessories.add": accessories_add,
        "agent.accessories.remove": accessories_remove,
    }

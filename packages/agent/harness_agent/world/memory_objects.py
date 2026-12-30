"""Free-form Agent memory storage container object (/Agent/记忆, clause 7.2).

The specification imposes zero artificial restrictions on internal data shapes,
index structures, nested records, or child objects stored inside /Agent/记忆.
All access remains governed by standard world object permissions (clause 1.7).
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from harness_agent.world.errors import ProgramError
from harness_agent.world.execution import ExecutionContext, ProgramHandler
from harness_agent.world.object import ObjectSpec, ProgramSpec
from harness_agent.world.permissions import PermissionPolicy, PermissionRule

MEMORY_OBJECT_NAME = "记忆"


def _default_memory_permissions() -> PermissionPolicy:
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


def build_memory_spec(
    *,
    parent: str = "/Agent",
    permissions: PermissionPolicy | dict[str, Any] | None = None,
) -> ObjectSpec:
    """Build ObjectSpec for the free-form /Agent/记忆 container object."""
    policy = (
        PermissionPolicy.from_dict(permissions)
        if permissions is not None
        else _default_memory_permissions()
    )
    return ObjectSpec(
        name=MEMORY_OBJECT_NAME,
        parent=parent,
        data={"kind": "memory", "records": {}},
        programs={
            "写记录": _handler_spec("写记录", "memory.write_record"),
            "读记录": _handler_spec("读记录", "memory.read_record"),
            "列记录": _handler_spec("列记录", "memory.list_records"),
            "删记录": _handler_spec("删记录", "memory.delete_record"),
            "创建子对象": _handler_spec("创建子对象", "memory.create_child"),
            "移除子对象": _handler_spec("移除子对象", "memory.remove_child"),
            "修改自身权限": _handler_spec("修改自身权限", "memory.set_permissions"),
        },
        permissions=policy,
    )


def build_memory_handlers() -> dict[str, ProgramHandler]:
    """Build isolated handlers for /Agent/记忆 without constraining stored schemas."""

    def memory_write_record(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        key = args.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ProgramError("写记录 requires non-empty string 'key'", code="invalid_args")
        clean_key = key.strip()
        records = ctx.read_data("records", {})
        if not isinstance(records, dict):
            records = {}
        entry: dict[str, Any] = {"value": copy.deepcopy(args.get("value"))}
        if "metadata" in args and isinstance(args["metadata"], Mapping):
            entry["metadata"] = copy.deepcopy(dict(args["metadata"]))
        if "tags" in args and isinstance(args["tags"], list):
            entry["tags"] = copy.deepcopy(args["tags"])
        records[clean_key] = entry
        ctx.write_data("records", records)
        return {"key": clean_key, "stored": True, "entry": copy.deepcopy(entry)}

    def memory_read_record(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        key = args.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ProgramError("读记录 requires non-empty string 'key'", code="invalid_args")
        clean_key = key.strip()
        records = ctx.read_data("records", {})
        if isinstance(records, Mapping) and clean_key in records:
            entry = copy.deepcopy(records[clean_key])
            value = entry.get("value") if isinstance(entry, Mapping) and "value" in entry else entry
            return {"key": clean_key, "found": True, "value": value, "entry": entry}
        return {"key": clean_key, "found": False, "value": None, "entry": None}

    def memory_list_records(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        records = ctx.read_data("records", {})
        keys = sorted(records.keys()) if isinstance(records, Mapping) else []
        prefix = args.get("prefix")
        if isinstance(prefix, str) and prefix:
            keys = [k for k in keys if k.startswith(prefix)]
        return {"keys": keys, "count": len(keys)}

    def memory_delete_record(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        key = args.get("key")
        if not isinstance(key, str) or not key.strip():
            raise ProgramError("删记录 requires non-empty string 'key'", code="invalid_args")
        clean_key = key.strip()
        records = ctx.read_data("records", {})
        if not isinstance(records, dict):
            records = {}
        existed = clean_key in records
        records.pop(clean_key, None)
        ctx.write_data("records", records)
        return {"key": clean_key, "deleted": existed}

    def memory_create_child(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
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

    def memory_remove_child(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        target = args.get("target")
        if not isinstance(target, str) or not target.strip():
            raise ProgramError("移除子对象 requires non-empty 'target'", code="invalid_args")
        removed = ctx.remove_child(target.strip())
        return {"removed": list(removed)}

    def memory_set_permissions(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        if "permissions" not in args:
            raise ProgramError("修改自身权限 requires 'permissions'", code="invalid_args")
        policy = PermissionPolicy.from_dict(args["permissions"])
        ctx.set_permissions(policy)
        return {"permissions": policy.to_dict()}

    return {
        "memory.write_record": memory_write_record,
        "memory.read_record": memory_read_record,
        "memory.list_records": memory_list_records,
        "memory.delete_record": memory_delete_record,
        "memory.create_child": memory_create_child,
        "memory.remove_child": memory_remove_child,
        "memory.set_permissions": memory_set_permissions,
    }

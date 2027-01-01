"""World object adapter for /Agent/行为树 wrapping harness_agent.tree (clauses 6.3, 8.1-8.3).

This module NEVER implements a second Behavior Tree engine: all tree execution,
invariant validation, in-place `wrap` growth, and one-file-per-node native Git
versioning are delegated directly to `harness_agent.tree.reactions.Tree(profile="v2")`.
The six minimal orthogonal leaf actions (`wake`, `inject`, `skill`, `stop`, `remind`,
`nothing`) route every external effect through world path calls and object permissions.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Callable, Mapping

from harness_agent.tree.reactions import (
    FAILURE,
    RUNNING,
    STATUSES,
    SUCCESS,
    V2_ANSWERS,
    Tree,
)
from harness_agent.world.blackboard import BLACKBOARD_OBJECT_NAME
from harness_agent.world.errors import BehaviorTreeError, ProgramError, WorldError
from harness_agent.world.execution import ExecutionContext, ProgramHandler
from harness_agent.world.object import ObjectSpec, ProgramSpec
from harness_agent.world.permissions import PermissionPolicy, PermissionRule

BEHAVIOR_TREE_OBJECT_NAME = "行为树"


def _default_tree_permissions() -> PermissionPolicy:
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


def _lookup_dotted(data: Mapping[str, Any], path: str) -> Any:
    if path in data:
        return copy.deepcopy(data[path])
    cur: Any = data
    for part in path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return None
    return copy.deepcopy(cur)


def _resolve_bb_refs(value: Any, facts: Mapping[str, Any]) -> Any:
    if isinstance(value, Mapping):
        if len(value) == 1 and "$bb" in value and isinstance(value["$bb"], str):
            return _lookup_dotted(facts, value["$bb"])
        return {str(k): _resolve_bb_refs(v, facts) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_bb_refs(item, facts) for item in value]
    return copy.deepcopy(value)


def _sync_tree_storage_meta(ctx: ExecutionContext, tree: Tree) -> dict[str, Any]:
    status = tree.git_status()
    node_names = sorted(str(n["name"]) for n in tree.data.get("nodes", ()))
    meta = {
        "profile": tree.profile,
        "head_sha": str(status.get("head") or ""),
        "branch": str(status.get("branch") or ""),
        "clean": bool(status.get("clean", True)),
        "node_count": len(node_names),
        "node_names": node_names,
    }
    for k, v in meta.items():
        ctx.write_data(k, v)
    return status


def extract_tree_initial_meta(tree: Tree) -> dict[str, Any]:
    """Snapshot initial metadata stored on /Agent/行为树 at world boot."""
    status = tree.git_status()
    node_names = sorted(str(n["name"]) for n in tree.data.get("nodes", ()))
    return {
        "kind": "behavior_tree",
        "profile": tree.profile,
        "head_sha": str(status.get("head") or ""),
        "branch": str(status.get("branch") or ""),
        "clean": bool(status.get("clean", True)),
        "node_count": len(node_names),
        "node_names": node_names,
    }


def build_tree_object_spec(
    *,
    parent: str = "/Agent",
    permissions: PermissionPolicy | dict[str, Any] | None = None,
    initial_meta: Mapping[str, Any] | None = None,
) -> ObjectSpec:
    """Build ObjectSpec for /Agent/行为树."""
    policy = (
        PermissionPolicy.from_dict(permissions)
        if permissions is not None
        else _default_tree_permissions()
    )
    data = (
        copy.deepcopy(dict(initial_meta))
        if initial_meta is not None
        else {
            "kind": "behavior_tree",
            "profile": "v2",
            "head_sha": "",
            "branch": "",
            "clean": True,
            "node_count": 0,
            "node_names": [],
        }
    )
    return ObjectSpec(
        name=BEHAVIOR_TREE_OBJECT_NAME,
        parent=parent,
        data=data,
        programs={
            "读树": _handler_spec("读树", "tree.read"),
            "查节点": _handler_spec("查节点", "tree.get_node"),
            "添加节点": _handler_spec("添加节点", "tree.add_node"),
            "修改节点": _handler_spec("修改节点", "tree.edit_node"),
            "包裹节点": _handler_spec("包裹节点", "tree.wrap_node"),
            "移动节点": _handler_spec("移动节点", "tree.move_node"),
            "启停节点": _handler_spec("启停节点", "tree.enable_node"),
            "移除节点": _handler_spec("移除节点", "tree.remove_node"),
            "版本日志": _handler_spec("版本日志", "tree.git_log"),
            "版本状态": _handler_spec("版本状态", "tree.git_status"),
            "回滚提交": _handler_spec("回滚提交", "tree.git_revert"),
            "重置版本": _handler_spec("重置版本", "tree.git_reset"),
            "修改自身权限": _handler_spec("修改自身权限", "tree.set_permissions"),
        },
        permissions=policy,
    )


def build_tree_object_handlers(
    get_tree: Callable[[], Tree | None],
) -> dict[str, ProgramHandler]:
    """Build isolated world object handlers delegating directly to harness_agent.tree.reactions.Tree."""

    def _require_tree() -> Tree:
        tree = get_tree()
        if tree is None:
            raise BehaviorTreeError("Behavior tree engine is not attached to this world runtime", code="tree_missing")
        return tree

    def tree_read(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        return {
            "profile": tree.profile,
            "tree": tree.full(),
            "git": tree.git_status(),
        }

    def tree_get_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        name = str(args.get("name") or "").strip()
        if not name:
            raise BehaviorTreeError("查节点 requires non-empty 'name'", code="invalid_args")
        tree.reload_if_changed()
        node = tree.node(name)
        return {
            "name": name,
            "found": node is not None,
            "node": copy.deepcopy(node) if node is not None else None,
        }

    def tree_add_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        name = args.get("name")
        if not isinstance(name, str) or not name.strip():
            raise BehaviorTreeError("添加节点 requires non-empty 'name'", code="invalid_args")
        try:
            added = tree.add(
                name.strip(),
                args.get("when"),
                args.get("do"),
                parent=args.get("parent"),
                under=args.get("under"),
                before=args.get("before"),
                after=args.get("after"),
                order=args.get("order"),
                anchor_leaf=args.get("anchor_leaf"),
                about=str(args.get("about") or ""),
                kind=args.get("kind"),
                policy=args.get("policy"),
                selection=args.get("selection"),
                tags=args.get("tags"),
                decorator=args.get("decorator"),
                invariant=str(args.get("invariant") or "soft"),
                authority="agent",
                origin=args.get("origin"),
            )
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {"node": copy.deepcopy(added), "git": status}

    def tree_edit_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        name = args.get("name")
        if not isinstance(name, str) or not name.strip():
            raise BehaviorTreeError("修改节点 requires non-empty 'name'", code="invalid_args")
        try:
            edited = tree.edit(
                name.strip(),
                about=args.get("about"),
                when=args.get("when"),
                do=args.get("do"),
                kind=args.get("kind"),
                policy=args.get("policy"),
                selection=args.get("selection"),
                tags=args.get("tags"),
                decorator=args.get("decorator"),
                authority="agent",
            )
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {"node": copy.deepcopy(edited), "git": status}

    def tree_wrap_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        target = args.get("target")
        wrapper_name = args.get("wrapper_name")
        if not isinstance(target, str) or not target.strip():
            raise BehaviorTreeError("包裹节点 requires non-empty 'target'", code="invalid_args")
        if not isinstance(wrapper_name, str) or not wrapper_name.strip():
            raise BehaviorTreeError("包裹节点 requires non-empty 'wrapper_name'", code="invalid_args")
        try:
            wrapped = tree.wrap(
                target.strip(),
                wrapper_name.strip(),
                kind=str(args.get("kind") or "selector"),
                when=args.get("when"),
                policy=args.get("policy"),
                selection=args.get("selection"),
                about=str(args.get("about") or ""),
                authority="agent",
                origin=args.get("origin"),
            )
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {"wrapper": copy.deepcopy(wrapped), "git": status}

    def tree_move_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        name = args.get("name")
        if not isinstance(name, str) or not name.strip():
            raise BehaviorTreeError("移动节点 requires non-empty 'name'", code="invalid_args")
        try:
            moved = tree.move(
                name.strip(),
                parent=args.get("parent"),
                under=args.get("under"),
                before=args.get("before"),
                after=args.get("after"),
                order=args.get("order"),
                authority="agent",
            )
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {"node": copy.deepcopy(moved), "git": status}

    def tree_enable_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        name = args.get("name")
        if not isinstance(name, str) or not name.strip():
            raise BehaviorTreeError("启停节点 requires non-empty 'name'", code="invalid_args")
        on = bool(args.get("enabled", True))
        try:
            updated = tree.enable(name.strip(), on=on, authority="agent")
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {"node": copy.deepcopy(updated), "git": status}

    def tree_remove_node(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        name = args.get("name")
        if not isinstance(name, str) or not name.strip():
            raise BehaviorTreeError("移除节点 requires non-empty 'name'", code="invalid_args")
        try:
            tree.remove(name.strip(), authority="agent")
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {"removed": name.strip(), "git": status}

    def tree_git_log(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        limit = int(args.get("limit", 20))
        include_nodes = bool(args.get("include_nodes", True))
        return {"log": tree.git_log(limit=limit, include_nodes=include_nodes)}

    def tree_git_status(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        return {"git": tree.git_status()}

    def tree_git_revert(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        ref = str(args.get("commit_ref") or args.get("ref") or args.get("commit") or "").strip()
        if not ref:
            raise BehaviorTreeError("回滚提交 requires non-empty 'commit_ref'", code="invalid_args")
        try:
            res = tree.git_revert(ref)
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="git_revert_failed") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {**res, "git": status}

    def tree_git_reset(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        tree = _require_tree()
        ref = str(args.get("ref") or "").strip()
        if not ref:
            raise BehaviorTreeError("重置版本 requires non-empty 'ref'", code="invalid_args")
        try:
            res = tree.git_reset(ref)
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="git_reset_failed") from exc
        status = _sync_tree_storage_meta(ctx, tree)
        return {**res, "git": status}

    def tree_set_permissions(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        if "permissions" not in args:
            raise ProgramError("修改自身权限 requires 'permissions'", code="invalid_args")
        policy = PermissionPolicy.from_dict(args["permissions"])
        ctx.set_permissions(policy)
        return {"permissions": policy.to_dict()}

    return {
        "tree.read": tree_read,
        "tree.get_node": tree_get_node,
        "tree.add_node": tree_add_node,
        "tree.edit_node": tree_edit_node,
        "tree.wrap_node": tree_wrap_node,
        "tree.move_node": tree_move_node,
        "tree.enable_node": tree_enable_node,
        "tree.remove_node": tree_remove_node,
        "tree.git_log": tree_git_log,
        "tree.git_status": tree_git_status,
        "tree.git_revert": tree_git_revert,
        "tree.git_reset": tree_git_reset,
        "tree.set_permissions": tree_set_permissions,
    }


def _normalize_json_value(value: Any) -> Any:
    """Recursively normalize a value into strict JSON primitives for blackboard storage."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Mapping):
        return {str(k): _normalize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_normalize_json_value(item) for item in sorted(value, key=lambda x: str(x))]
    return str(value)


def _compact_json_preview(value: Any, *, max_str: int = 400, max_items: int = 12, depth: int = 0) -> Any:
    """Bounded JSON-safe preview for read-only object introspection."""
    if depth >= 4:
        return "..."
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= max_str else value[:max_str] + "..."
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= max_items:
                out["_truncated"] = len(value) - max_items
                break
            out[str(k)] = _compact_json_preview(v, max_str=max_str, max_items=max_items, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        items = [_compact_json_preview(v, max_str=max_str, max_items=max_items, depth=depth + 1) for v in value[:max_items]]
        if len(value) > max_items:
            items.append(f"...(+{len(value) - max_items} more)")
        return items
    return str(value)[:max_str]


def _collect_local_world_overview(ctx: ExecutionContext) -> dict[str, Any]:
    """Collect a read-only, permission-respecting, locality-bounded overview of visible objects.

    Strictly obeys clause 5.4 (spatial field comes solely from ctx.observe_local_field())
    and clause 1.7 (all reads go through ctx.read_object / ctx.list_adjacent / ctx.list_programs).
    """
    self_view = ctx.read_self().to_dict()
    self_data = self_view.get("data") if isinstance(self_view.get("data"), dict) else {}
    self_summary: dict[str, Any] = {
        "path": self_view.get("path"),
        "participant_id": self_data.get("participant_id"),
        "current_location_path": ctx.current_location_path,
        "programs": sorted(ctx.list_programs(ctx.self_path)),
    }
    if isinstance(self_data.get("profile"), dict):
        self_summary["profile"] = copy.deepcopy(self_data["profile"])

    adjacent_objects: list[dict[str, Any]] = []
    for adj in ctx.list_adjacent():
        adj_path = adj.path
        try:
            progs = sorted(ctx.list_programs(adj_path))
        except WorldError:
            progs = []
        adjacent_objects.append({"path": adj_path, "programs": progs})

    app_capabilities: list[dict[str, Any]] = []
    try:
        app_view = ctx.read_object("/App").to_dict()
        cap_names = app_view.get("data", {}).get("capabilities", [])
        if isinstance(cap_names, list):
            for cap in cap_names:
                cap_path = f"/App/{cap}"
                try:
                    c_view = ctx.read_object(cap_path).to_dict()
                except WorldError:
                    continue
                app_capabilities.append(
                    {
                        "path": cap_path,
                        "programs": sorted(c_view.get("programs", {}).keys()),
                    }
                )
    except WorldError:
        pass

    memory_summary: dict[str, Any] | None = None
    try:
        mem_view = ctx.read_object("/Agent/记忆").to_dict()
        raw_records = mem_view.get("data", {}).get("records", {})
        if isinstance(raw_records, dict):
            user_keys = [k for k in sorted(raw_records.keys()) if k != "execution_traces"]
            record_index: list[dict[str, Any]] = []
            for k in user_keys[-40:]:
                entry = raw_records.get(k)
                idx_item: dict[str, Any] = {"key": k}
                if isinstance(entry, Mapping) and isinstance(entry.get("tags"), list):
                    idx_item["tags"] = [str(t) for t in entry["tags"]]
                record_index.append(idx_item)
            traces = raw_records.get("execution_traces")
            trace_count = len(traces.get("value", [])) if isinstance(traces, dict) and isinstance(traces.get("value"), list) else 0
            memory_summary = {
                "path": "/Agent/记忆",
                "programs": sorted(mem_view.get("programs", {}).keys()),
                "record_keys": user_keys,
                "record_index": record_index,
                "execution_trace_count": trace_count,
            }
    except WorldError:
        pass

    tree_summary: dict[str, Any] | None = None
    try:
        tree_view = ctx.read_object(f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}").to_dict()
        t_data = tree_view.get("data", {})
        tree_summary = {
            "path": f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            "programs": sorted(tree_view.get("programs", {}).keys()),
            "branch": t_data.get("branch"),
            "head_sha": t_data.get("head_sha"),
            "node_names": list(t_data.get("node_names", [])),
        }
    except WorldError:
        pass

    local_signals_preview: list[dict[str, Any]] = []
    local_field = ctx.observe_local_field().to_dict()
    entries = local_field.get("entries")
    if isinstance(entries, Mapping):
        for sid, item in entries.items():
            if len(local_signals_preview) >= 12:
                break
            if not isinstance(item, Mapping):
                continue
            try:
                spath = ctx.canonical_path(str(sid))
            except WorldError:
                continue
            if not spath or spath == "/Agent" or spath.startswith("/Agent/"):
                continue
            preview: dict[str, Any] = {
                "source_id": str(sid),
                "source_path": spath,
                "received_strength": item.get("received_strength"),
                "payload": _compact_json_preview(item.get("payload", {}), max_str=200, max_items=8),
            }
            try:
                sview = ctx.read_object(spath).to_dict()
                preview["data"] = _compact_json_preview(sview.get("data", {}), max_str=300, max_items=8)
            except WorldError:
                pass
            local_signals_preview.append(preview)

    overview: dict[str, Any] = {
        "self": self_summary,
        "adjacent": adjacent_objects,
        "app_capabilities": app_capabilities,
        "local_signal_objects": local_signals_preview,
    }
    if memory_summary is not None:
        overview["memory"] = memory_summary
    if tree_summary is not None:
        overview["behavior_tree"] = tree_summary
    return overview


def _collect_tree_and_ledger_summary(
    *,
    ctx: ExecutionContext,
    tree: Tree,
    blackboard_snapshot: Mapping[str, Any],
    slot_state: Mapping[str, Any],
    facts: Mapping[str, Any],
) -> dict[str, Any]:
    """Collect a compact, permission-respecting behavior tree, execution ledger, and conservation summary.

    Strictly obeys clause 1.7 (all reads go through ctx.read_object / ctx.call permissions)
    and clause 7.3 (assembled solely when an explicit inject leaf requests key='tree_ledger').
    """
    bb_entries = blackboard_snapshot.get("entries")
    bb_entries_map = bb_entries if isinstance(bb_entries, Mapping) else {}

    dyn_entry = bb_entries_map.get("dynamics")
    dyn_val = (
        dyn_entry.get("value")
        if isinstance(dyn_entry, Mapping) and isinstance(dyn_entry.get("value"), Mapping)
        else (facts.get("dynamics") if isinstance(facts.get("dynamics"), Mapping) else {})
    )
    dyn_nodes = dyn_val.get("nodes") if isinstance(dyn_val.get("nodes"), Mapping) else {}

    quota_entry = bb_entries_map.get("quota")
    quota_val = (
        quota_entry.get("value")
        if isinstance(quota_entry, Mapping) and isinstance(quota_entry.get("value"), Mapping)
        else (facts.get("quota") if isinstance(facts.get("quota"), Mapping) else {})
    )

    # 1. Compact behavior tree summary (gated by /Agent/行为树 read permission).
    behavior_tree_summary: dict[str, Any] | None = None
    try:
        tree_view = ctx.read_object(f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}").to_dict()
        t_data = tree_view.get("data") if isinstance(tree_view.get("data"), Mapping) else {}
        full_tree = tree.full()
        flat_nodes: list[dict[str, Any]] = []

        def _flatten(items: Any) -> None:
            if not isinstance(items, list):
                return
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                name = str(item.get("name") or "")
                kind = str(item.get("kind") or "leaf")
                raw_node = tree.node(name)
                dnode = dyn_nodes.get(name) if isinstance(dyn_nodes.get(name), Mapping) else {}
                compact: dict[str, Any] = {
                    "name": name,
                    "parent": item.get("parent"),
                    "kind": kind,
                    "order": item.get("order"),
                    "enabled": bool(item.get("enabled", True)),
                    "when": copy.deepcopy(item.get("when")),
                    "do": copy.deepcopy(item.get("do")),
                    "uses": int(item.get("uses") or 0),
                    "slow_weight": dnode.get("slow_weight"),
                    "gate_drive": dnode.get("gate_drive"),
                    "gate_open": dnode.get("gate_open"),
                }
                if kind == "selector" and isinstance(raw_node, Mapping) and raw_node.get("selection"):
                    compact["selection"] = str(raw_node["selection"])
                flat_nodes.append(compact)
                _flatten(item.get("children"))

        _flatten(full_tree.get("nodes"))
        git_info = full_tree.get("git") if isinstance(full_tree.get("git"), Mapping) else {}
        fired_in_tick = [
            str(n)
            for n in slot_state.get("fired_in_tick", ())
            if isinstance(n, str) and n.strip()
        ]
        behavior_tree_summary = {
            "branch": str(t_data.get("branch") or git_info.get("branch") or ""),
            "head_sha": str(t_data.get("head_sha") or git_info.get("head") or ""),
            "node_count": len(flat_nodes),
            "fired_in_tick": fired_in_tick,
            "nodes": flat_nodes,
        }
    except WorldError:
        behavior_tree_summary = None

    # 2. Recent execution ledger (gated strictly by /Agent/记忆:读记录 execute permission).
    execution_ledger: dict[str, Any] | None = None
    try:
        mem_res = ctx.call("/Agent/记忆", "读记录", {"key": "execution_traces"})
        raw_traces = (
            mem_res.get("value")
            if isinstance(mem_res, Mapping) and mem_res.get("found") and isinstance(mem_res.get("value"), list)
            else []
        )
        all_traces = [t for t in raw_traces if isinstance(t, Mapping)]
        window = all_traces[-20:]
        woke_count = 0
        effective_wake_count = 0
        redundant_wake_count = 0
        error_count = 0
        tree_evolved_count = 0
        by_trigger_kind: dict[str, int] = {}
        by_wake_node: dict[str, dict[str, int]] = {}
        path_stats: dict[str, dict[str, Any]] = {}

        for trace in window:
            tkind = str(trace.get("trigger_kind") or "manual")
            by_trigger_kind[tkind] = by_trigger_kind.get(tkind, 0) + 1
            woke = bool(trace.get("woke_oracle", False))
            wake_eff = trace.get("wake_effective")
            if woke:
                woke_count += 1
                wnode = str(trace.get("wake_node") or "unknown")
                wstat = by_wake_node.setdefault(wnode, {"wakes": 0, "effective": 0, "redundant": 0})
                wstat["wakes"] += 1
                if wake_eff is True:
                    effective_wake_count += 1
                    wstat["effective"] += 1
                elif wake_eff is False:
                    redundant_wake_count += 1
                    wstat["redundant"] += 1
            if trace.get("error") is not None:
                error_count += 1
            if bool(trace.get("tree_evolved_by_oracle", False)):
                tree_evolved_count += 1

            raw_tpaths = trace.get("trigger_paths")
            if isinstance(raw_tpaths, list):
                seen_paths: set[str] = set()
                for raw_p in raw_tpaths:
                    if not isinstance(raw_p, str) or not raw_p.strip():
                        continue
                    p = raw_p.strip()
                    if p in seen_paths:
                        continue
                    seen_paths.add(p)
                    pstat = path_stats.setdefault(
                        p,
                        {"path": p, "count": 0, "wakes": 0, "redundant_wakes": 0},
                    )
                    pstat["count"] += 1
                    if woke:
                        pstat["wakes"] += 1
                        if wake_eff is False:
                            pstat["redundant_wakes"] += 1

        window_size = len(window)
        zero_model_count = window_size - woke_count
        zero_model_ratio = round(zero_model_count / window_size, 4) if window_size > 0 else 0.0
        effective_rate = round(effective_wake_count / woke_count, 4) if woke_count > 0 else None

        repeated_paths = sorted(
            (stat for stat in path_stats.values() if stat["count"] >= 2),
            key=lambda s: (-int(s["count"]), str(s["path"])),
        )[:8]

        recent_entries: list[dict[str, Any]] = []
        for trace in window[-8:]:
            err = trace.get("error")
            err_code = err.get("code") if isinstance(err, Mapping) else None
            raw_tp = trace.get("trigger_paths")
            raw_tn = trace.get("taken_nodes")
            recent_entries.append(
                {
                    "timestamp": trace.get("timestamp"),
                    "trigger_kind": trace.get("trigger_kind"),
                    "trigger_paths": [str(p) for p in raw_tp] if isinstance(raw_tp, list) else [],
                    "taken_nodes": [str(n) for n in raw_tn] if isinstance(raw_tn, list) else [],
                    "woke_oracle": bool(trace.get("woke_oracle", False)),
                    "wake_node": trace.get("wake_node"),
                    "wake_effective": trace.get("wake_effective"),
                    "tree_evolved_by_oracle": bool(trace.get("tree_evolved_by_oracle", False)),
                    "error_code": err_code,
                }
            )

        execution_ledger = {
            "total_traces": len(all_traces),
            "window_size": window_size,
            "woke_count": woke_count,
            "zero_model_count": zero_model_count,
            "zero_model_ratio": zero_model_ratio,
            "effective_wake_count": effective_wake_count,
            "redundant_wake_count": redundant_wake_count,
            "effective_rate": effective_rate,
            "error_count": error_count,
            "tree_evolved_count": tree_evolved_count,
            "by_trigger_kind": by_trigger_kind,
            "by_wake_node": by_wake_node,
            "repeated_paths": repeated_paths,
            "recent_entries": recent_entries,
        }
    except WorldError:
        execution_ledger = None

    # 3. Compact conservation load summary mapped directly from transparent blackboard.
    conservation = {
        "wake_rate": dyn_val.get("wake_rate"),
        "capacity_rate": dyn_val.get("capacity_rate"),
        "shadow_price": dyn_val.get("shadow_price"),
        "global_threshold": dyn_val.get("global_threshold"),
        "marginal_cost": dyn_val.get("marginal_cost"),
        "regime": dyn_val.get("regime"),
        "quota_remaining": quota_val.get("remaining"),
        "quota_limit": quota_val.get("limit"),
    }

    return {
        "behavior_tree": behavior_tree_summary,
        "execution_ledger": execution_ledger,
        "conservation": conservation,
    }


def build_v2_leaf_executor(
    *,
    ctx: ExecutionContext,
    tree: Tree,
    blackboard_snapshot: Mapping[str, Any],
    slot_state: dict[str, Any],
    allocate_slot: Callable[[], str],
    on_halt: Callable[[str], None] | None = None,
    live_view: dict[str, Any] | None = None,
) -> Callable[[dict[str, Any], dict[str, Any]], str]:
    """Build a BT leaf executor mapping the 6 minimal orthogonal actions onto world calls."""

    def _ensure_slot() -> str:
        sid = slot_state.get("slot_id")
        if not sid:
            sid = allocate_slot()
            slot_state["slot_id"] = sid
            slot_state.setdefault("allocated_slots", []).append(sid)
        return str(sid)

    def _exec_remind(rem: Any, facts: Mapping[str, Any]) -> str:
        if isinstance(rem, str):
            call_args: dict[str, Any] = {"text": rem}
            app_ev = facts.get("app_event")
            if isinstance(app_ev, Mapping):
                inner = app_ev.get("payload") if isinstance(app_ev.get("payload"), Mapping) else app_ev
                if inner.get("participant_id"):
                    call_args["participant_id"] = inner["participant_id"]
                elif inner.get("peer_id"):
                    call_args["peer_id"] = inner["peer_id"]
                if inner.get("thread_id"):
                    call_args["thread_id"] = inner["thread_id"]
            target_path = "/App/聊天"
            program_name = "发一条消息"
        elif isinstance(rem, Mapping):
            target_path = str(rem.get("path") or "").strip()
            program_name = str(rem.get("program") or "").strip()
            if not (target_path == "/App" or target_path.startswith("/App/")):
                slot_state["last_error"] = {"code": "invalid_remind_path", "path": target_path}
                return FAILURE
            raw_args = rem.get("args")
            call_args = _resolve_bb_refs(dict(raw_args), facts) if isinstance(raw_args, Mapping) else {}
            if "text" in rem and "text" not in call_args:
                call_args["text"] = rem["text"]
        else:
            return FAILURE

        try:
            res = ctx.call(target_path, program_name, call_args)
            slot_state.setdefault("reminders", []).append(
                {"path": target_path, "program": program_name, "result": res}
            )
            return SUCCESS
        except WorldError as exc:
            slot_state["last_error"] = exc.to_dict()
            return FAILURE

    def executor(node: dict[str, Any], view: dict[str, Any]) -> str:
        answer = node.get("do")
        if not isinstance(answer, Mapping) or not answer:
            return FAILURE

        action_keys = set(answer.keys()) - {"args"}
        if not action_keys or not action_keys.issubset(set(V2_ANSWERS)):
            raise BehaviorTreeError(
                f"Disallowed v2 leaf action(s): {sorted(action_keys - set(V2_ANSWERS))}",
                code="disallowed_v2_action",
            )

        facts = view.get("facts") if isinstance(view.get("facts"), Mapping) else {}

        # 1. nothing: zero-cost noise absorber
        if "nothing" in answer:
            return SUCCESS

        # 2. inject: assemble verifiable slices and write to this tick's independent context slot
        if "inject" in answer:
            inj = answer["inject"]
            inj_dict = {"text": inj} if isinstance(inj, str) else (dict(inj) if isinstance(inj, Mapping) else {})
            key = str(inj_dict.get("key") or node.get("name") or "slice")
            payload: dict[str, Any] = {}
            if inj_dict.get("text"):
                payload["text"] = str(inj_dict["text"])

            bb_keys = inj_dict.get("bb_keys")
            if isinstance(bb_keys, list) and bb_keys:
                bb_entries = blackboard_snapshot.get("entries")
                bb_entries_map = bb_entries if isinstance(bb_entries, Mapping) else {}
                bb_slice: dict[str, Any] = {}
                for bkey in bb_keys:
                    if bkey in bb_entries_map:
                        bb_slice[bkey] = copy.deepcopy(bb_entries_map[bkey])
                    else:
                        bb_slice[bkey] = _lookup_dotted(facts, bkey)
                payload["blackboard"] = bb_slice

            mem_keys = inj_dict.get("memory_keys")
            if isinstance(mem_keys, list) and mem_keys:
                mem_slice: dict[str, Any] = {}
                for mkey in mem_keys:
                    try:
                        mem_res = ctx.call("/Agent/记忆", "读记录", {"key": str(mkey)})
                    except WorldError as exc:
                        slot_state["last_error"] = exc.to_dict()
                        return FAILURE
                    mem_slice[str(mkey)] = mem_res
                payload["memory"] = mem_slice

            obj_paths = inj_dict.get("object_paths")
            if isinstance(obj_paths, list) and obj_paths:
                obj_slice: dict[str, Any] = {}
                for opath in obj_paths:
                    try:
                        obj_view = ctx.read_object(str(opath))
                    except WorldError as exc:
                        slot_state["last_error"] = exc.to_dict()
                        return FAILURE
                    obj_slice[str(opath)] = {
                        "object_id": obj_view.object_id,
                        "path": obj_view.path,
                        "data": obj_view.to_dict()["data"],
                    }
                payload["objects"] = obj_slice

            if key == "tree_ledger":
                payload["tree_ledger"] = _collect_tree_and_ledger_summary(
                    ctx=ctx,
                    tree=tree,
                    blackboard_snapshot=blackboard_snapshot,
                    slot_state=slot_state,
                    facts=facts,
                )

            if key == "world_overview":
                payload["world_overview"] = _collect_local_world_overview(ctx)

            slot_id = _ensure_slot()
            try:
                ctx.call(
                    "/Agent",
                    "写入上下文",
                    {
                        "slot_id": slot_id,
                        "key": key,
                        "content": payload,
                    },
                )
            except WorldError as exc:
                slot_state["last_error"] = exc.to_dict()
                return FAILURE
            inject_node_name = str(node.get("name") or "").strip()
            if payload and inject_node_name:
                eff_injects = slot_state.setdefault("effective_inject_nodes", [])
                if inject_node_name not in eff_injects:
                    eff_injects.append(inject_node_name)
                fired_list = slot_state.setdefault("fired_in_tick", [])
                if inject_node_name not in fired_list:
                    fired_list.append(inject_node_name)
            return SUCCESS

        # 3. skill: deterministic world object program call (zero model cost, full object permissions)
        if "skill" in answer:
            sk = answer["skill"]
            if isinstance(sk, str):
                target_path, sep, program_name = sk.partition(":")
                if not sep:
                    return FAILURE
                target_path = target_path.strip()
                program_name = program_name.strip()
                base_args: dict[str, Any] = {}
            elif isinstance(sk, Mapping):
                target_path = str(sk.get("path") or "").strip()
                program_name = str(sk.get("program") or "").strip()
                raw_inner = sk.get("args")
                base_args = copy.deepcopy(dict(raw_inner)) if isinstance(raw_inner, Mapping) else {}
            else:
                return FAILURE

            raw_outer = answer.get("args")
            if isinstance(raw_outer, Mapping):
                base_args.update(copy.deepcopy(dict(raw_outer)))
            resolved_args = _resolve_bb_refs(base_args, facts)

            try:
                res = ctx.call(target_path, program_name, resolved_args)
            except WorldError as exc:
                slot_state["last_error"] = exc.to_dict()
                return FAILURE

            node_name = str(node.get("name") or "skill").strip() or "skill"
            bt_status = (
                str(res["bt_status"])
                if isinstance(res, Mapping) and res.get("bt_status") in STATUSES
                else SUCCESS
            )
            safe_res = _normalize_json_value(res)
            record = {
                "node": node_name,
                "path": target_path,
                "program": program_name,
                "status": bt_status,
                "result": safe_res,
            }
            skill_map = slot_state.setdefault("skill_results_map", {})
            skill_map[node_name] = record
            try:
                written = ctx.call(
                    f"/Agent/{BLACKBOARD_OBJECT_NAME}",
                    "写入状态",
                    {
                        "key": "skill_results",
                        "value": copy.deepcopy(skill_map),
                        "writer_program": f"skill:{node_name}",
                    },
                )
            except WorldError as exc:
                slot_state["last_error"] = exc.to_dict()
                return FAILURE

            if isinstance(blackboard_snapshot, dict):
                bb_entries = blackboard_snapshot.get("entries")
                if isinstance(bb_entries, dict):
                    bb_entries["agent_state.skill_results"] = copy.deepcopy(written)

            for target_view in (live_view, view):
                if isinstance(target_view, dict):
                    target_facts = target_view.get("facts")
                    if isinstance(target_facts, dict):
                        agent_state_facts = target_facts.setdefault("agent_state", {})
                        if isinstance(agent_state_facts, dict):
                            agent_state_facts["skill_results"] = copy.deepcopy(skill_map)

            slot_state.setdefault("skill_results", []).append(
                {"node": node_name, "path": target_path, "program": program_name, "result": res}
            )
            if bt_status != FAILURE:
                eff_skills = slot_state.setdefault("effective_skill_nodes", [])
                if node_name not in eff_skills:
                    eff_skills.append(node_name)
                fired_list = slot_state.setdefault("fired_in_tick", [])
                if node_name not in fired_list:
                    fired_list.append(node_name)
            return bt_status

        # 4. wake: invoke Oracle strictly on this tick's independent context slot
        if "wake" in answer:
            wake_spec = answer["wake"]
            estimated_cost = 0.0
            if isinstance(wake_spec, Mapping) and "estimated_cost" in wake_spec:
                estimated_cost = float(wake_spec["estimated_cost"])
            slot_id = _ensure_slot()
            # Consume this slot handle so a subsequent wake in the same tick opens a fresh empty slot.
            slot_state["slot_id"] = None
            try:
                wake_res = ctx.call(
                    "/Agent",
                    "唤醒模型",
                    {
                        "slot_id": slot_id,
                        "estimated_cost": estimated_cost,
                    },
                )
            except WorldError as exc:
                slot_state["last_error"] = exc.to_dict()
                return FAILURE
            slot_state.setdefault("invocations", []).append(wake_res)
            return SUCCESS

        # 5. stop (+ optional remind): halt running nodes and optionally invoke a world stop program
        if "stop" in answer:
            stop_spec = answer["stop"]
            target_node: str | None = None
            if isinstance(stop_spec, Mapping) and "target" in stop_spec:
                target_node = str(stop_spec["target"]).strip() or None
            halted = tree.halt_running(target_node)
            if halted:
                slot_state.setdefault("stopped_nodes", []).extend(halted)
                if on_halt is not None:
                    for hname in halted:
                        on_halt(hname)
            if isinstance(stop_spec, Mapping) and "path" in stop_spec and "program" in stop_spec:
                s_path = str(stop_spec["path"]).strip()
                s_prog = str(stop_spec["program"]).strip()
                s_raw_args = stop_spec.get("args")
                s_args = _resolve_bb_refs(dict(s_raw_args), facts) if isinstance(s_raw_args, Mapping) else {}
                try:
                    ctx.call(s_path, s_prog, s_args)
                except WorldError as exc:
                    slot_state["last_error"] = exc.to_dict()
                    return FAILURE
            if "remind" in answer:
                return _exec_remind(answer["remind"], facts)
            return SUCCESS

        # 6. remind: deterministic notification via /App/... (zero model cost)
        if "remind" in answer:
            return _exec_remind(answer["remind"], facts)

        return FAILURE

    return executor

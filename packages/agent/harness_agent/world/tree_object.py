"""World object adapter for /Agent/行为树 wrapping harness_agent.tree (clauses 6.3, 8.1-8.3).

This module NEVER implements a second Behavior Tree engine: all tree execution,
invariant validation, in-place `wrap` growth, and one-file-per-node native Git
versioning are delegated directly to `harness_agent.tree.reactions.Tree(profile="v2")`.
The six minimal orthogonal leaf actions (`wake`, `inject`, `skill`, `stop`, `remind`,
`nothing`) route every external effect through world path calls and object permissions.
"""

from __future__ import annotations

import copy
from typing import Any, Callable, Mapping

from harness_agent.tree.reactions import (
    FAILURE,
    RUNNING,
    STATUSES,
    SUCCESS,
    V2_ANSWERS,
    Tree,
)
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
        ref = str(args.get("commit_ref") or args.get("ref") or "").strip()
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


def build_v2_leaf_executor(
    *,
    ctx: ExecutionContext,
    tree: Tree,
    blackboard_snapshot: Mapping[str, Any],
    slot_state: dict[str, Any],
    allocate_slot: Callable[[], str],
    on_halt: Callable[[str], None] | None = None,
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
                        "data": copy.deepcopy(obj_view.data),
                    }
                payload["objects"] = obj_slice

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

            slot_state.setdefault("skill_results", []).append(
                {"node": node.get("name"), "path": target_path, "program": program_name, "result": res}
            )
            if isinstance(res, Mapping) and res.get("bt_status") in STATUSES:
                return str(res["bt_status"])
            return SUCCESS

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

"""Top-level /App object and its eight component capability objects (rules 1.6, 2.1-2.3, Section 10).

All objects built here are ordinary unified WorldObjectRecord instances with no
special object classification or privilege. Every state change happens strictly
through the owning object's own program execution (rule 3.3).
"""

from __future__ import annotations

import copy
import threading
from typing import Any, Callable, Mapping, Sequence

from harness_agent.world.app_client import AppClient
from harness_agent.world.errors import AppDisconnectedError, ContainmentError, PathError, ProgramError
from harness_agent.world.execution import ExecutionContext, ProgramHandler
from harness_agent.world.object import ObjectSpec, ProgramSpec
from harness_agent.world.permissions import PermissionPolicy

APP_OBJECT_NAME = "App"
APP_CAPABILITY_NAMES: tuple[str, ...] = (
    "聊天",
    "群聊",
    "朋友圈",
    "日历",
    "浏览器",
    "Terminal",
    "展示",
    "任务",
)
SHOWCASE_CATALOG_NAME = "可安装清单"
TASK_LINK_CHILD_NAME = "目标链接"

CAPABILITY_TO_PATH: dict[str, str] = {
    "talk": "/App/聊天",
    "group": "/App/群聊",
    "moments": "/App/朋友圈",
    "calendar": "/App/日历",
    "browser": "/App/浏览器",
    "terminal": "/App/Terminal",
    "showcase": "/App/展示",
    "tasks": "/App/任务",
}

_APPROVAL_OBJECT_KIND_TO_PATH: dict[str, str] = {
    "terminal": "/App/Terminal",
    "showcase": "/App/展示",
    "group": "/App/群聊",
    "talk": "/App/聊天",
    "calendar": "/App/日历",
    "moments": "/App/朋友圈",
    "browser": "/App/浏览器",
    "tasks": "/App/任务",
}


def _safe_child_name(raw: Any, fallback_prefix: str = "item") -> str:
    text = str(raw or "").strip()
    cleaned = "".join("_" if (ch in ("/", "\\") or ord(ch) < 32 or ord(ch) == 127) else ch for ch in text)
    if not cleaned or cleaned in (".", ".."):
        return f"{fallback_prefix}_0"
    return cleaned


def _handler_spec(name: str, handler_key: str) -> ProgramSpec:
    return ProgramSpec(name=name, mode="handler", handler=handler_key)


def _child_exists(ctx: ExecutionContext, path: str) -> bool:
    try:
        return ctx.resolve_path(path) is not None
    except PathError:
        return False


def _resolve_target_ref(ctx: ExecutionContext, target_ref: Any) -> tuple[str | None, str]:
    """Two-level safe resolution for protocol-neutral target_ref descriptors.

    Returns ``(resolved_path, binding_mode)`` where ``binding_mode`` is one of
    ``"exact"``, ``"fallback"``, or ``"unresolved"``. Never raises on malformed input.
    """
    if not isinstance(target_ref, Mapping):
        return None, "unresolved"
    if "scheme" in target_ref and target_ref.get("scheme") is not None:
        scheme = str(target_ref.get("scheme") or "").strip()
        if scheme and scheme != "app":
            return None, "unresolved"

    direct_path = target_ref.get("path")
    if isinstance(direct_path, str) and direct_path.startswith("/"):
        if _child_exists(ctx, direct_path):
            return direct_path, "exact"

    capability = str(target_ref.get("capability") or "").strip()
    base = CAPABILITY_TO_PATH.get(capability)
    resource_id = target_ref.get("resource_id") or target_ref.get("target_id")
    if base is not None and resource_id:
        candidate = f"{base}/{_safe_child_name(resource_id, 'target')}"
        if _child_exists(ctx, candidate):
            return candidate, "exact"

    fallback_cap = str(target_ref.get("fallback_capability") or capability).strip()
    fallback_base = CAPABILITY_TO_PATH.get(fallback_cap)
    if fallback_base is not None and _child_exists(ctx, fallback_base):
        if resource_id:
            return fallback_base, "fallback"
        return fallback_base, "exact"
    return None, "unresolved"


def _resolve_target_ref_path(ctx: ExecutionContext, target_ref: Any) -> str | None:
    path, _ = _resolve_target_ref(ctx, target_ref)
    return path


def _iter_extra_target_refs(task_data: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    meta = task_data.get("metadata")
    if not isinstance(meta, Mapping):
        return []
    extra = meta.get("target_refs")
    pairs: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(extra, Mapping):
        for role, ref in extra.items():
            if isinstance(ref, Mapping):
                pairs.append((str(role), ref))
    elif isinstance(extra, list):
        for idx, item in enumerate(extra):
            if isinstance(item, Mapping):
                role = str(item.get("role") or f"ref_{idx}")
                pairs.append((role, item))
    return pairs


def _conversation_programs() -> dict[str, ProgramSpec]:
    return {
        "追加消息": _handler_spec("追加消息", "app.conversation.append_message"),
        "更新元数据": _handler_spec("更新元数据", "app.conversation.update_meta"),
    }


def _moment_entry_programs() -> dict[str, ProgramSpec]:
    return {
        "添加评论": _handler_spec("添加评论", "app.moment_entry.add_comment"),
        "切换点赞": _handler_spec("切换点赞", "app.moment_entry.toggle_like"),
        "更新条目": _handler_spec("更新条目", "app.moment_entry.update"),
    }


def _calendar_entry_programs() -> dict[str, ProgramSpec]:
    return {
        "更新日程": _handler_spec("更新日程", "app.calendar_entry.update"),
    }


def _browser_page_programs() -> dict[str, ProgramSpec]:
    return {
        "更新页面": _handler_spec("更新页面", "app.browser_page.update"),
    }


def _browser_sub_programs() -> dict[str, ProgramSpec]:
    return {
        "更新订阅": _handler_spec("更新订阅", "app.browser_sub.update"),
    }


def _showcase_catalog_programs() -> dict[str, ProgramSpec]:
    return {
        "更新清单": _handler_spec("更新清单", "app.showcase_catalog.update"),
    }


def _showcase_item_programs() -> dict[str, ProgramSpec]:
    return {
        "添加评论": _handler_spec("添加评论", "app.showcase_item.add_comment"),
        "更新作品": _handler_spec("更新作品", "app.showcase_item.update"),
    }


def _task_entry_programs() -> dict[str, ProgramSpec]:
    return {
        "更新任务": _handler_spec("更新任务", "app.task_entry.update"),
        "设置目标链接": _handler_spec("设置目标链接", "app.task_entry.set_target_link"),
    }


def build_app_specs(
    *,
    terminal_permissions: PermissionPolicy | dict[str, Any] | None = None,
    initial_catalog_entries: Sequence[dict[str, Any]] | None = None,
) -> list[ObjectSpec]:
    """Construct the initial ObjectSpec list for /App and its eight component objects."""
    catalog_entries = [copy.deepcopy(entry) for entry in (initial_catalog_entries or ())]
    return [
        ObjectSpec(
            name=APP_OBJECT_NAME,
            parent=None,
            data={"capabilities": list(APP_CAPABILITY_NAMES)},
            programs={
                "boot": _handler_spec("boot", "app.boot"),
                "on_external_event": _handler_spec("on_external_event", "app.on_external_event"),
            },
        ),
        ObjectSpec(
            name="聊天",
            parent="/App",
            data={"capability": "talk"},
            programs={
                "发一条消息": _handler_spec("发一条消息", "app.talk.send_message"),
                "读消息": _handler_spec("读消息", "app.talk.read_messages"),
                "sync_event": _handler_spec("sync_event", "app.talk.sync_event"),
            },
        ),
        ObjectSpec(
            name="群聊",
            parent="/App",
            data={"capability": "group"},
            programs={
                "发一条消息": _handler_spec("发一条消息", "app.group.send_message"),
                "读消息": _handler_spec("读消息", "app.group.read_messages"),
                "加入": _handler_spec("加入", "app.group.join"),
                "退出": _handler_spec("退出", "app.group.leave"),
                "sync_event": _handler_spec("sync_event", "app.group.sync_event"),
            },
        ),
        ObjectSpec(
            name="朋友圈",
            parent="/App",
            data={"capability": "moments"},
            programs={
                "发一条": _handler_spec("发一条", "app.moments.publish"),
                "评论": _handler_spec("评论", "app.moments.comment"),
                "点赞": _handler_spec("点赞", "app.moments.like"),
                "读": _handler_spec("读", "app.moments.read"),
                "sync_event": _handler_spec("sync_event", "app.moments.sync_event"),
            },
        ),
        ObjectSpec(
            name="日历",
            parent="/App",
            data={"capability": "calendar"},
            programs={
                "创建日程": _handler_spec("创建日程", "app.calendar.create"),
                "修改": _handler_spec("修改", "app.calendar.update"),
                "删除": _handler_spec("删除", "app.calendar.delete"),
                "读": _handler_spec("读", "app.calendar.read"),
                "sync_event": _handler_spec("sync_event", "app.calendar.sync_event"),
            },
        ),
        ObjectSpec(
            name="浏览器",
            parent="/App",
            data={"capability": "browser"},
            programs={
                "打开网址": _handler_spec("打开网址", "app.browser.open"),
                "搜索": _handler_spec("搜索", "app.browser.search"),
                "读页面": _handler_spec("读页面", "app.browser.read_page"),
                "添加订阅": _handler_spec("添加订阅", "app.browser.add_subscription"),
                "取消订阅": _handler_spec("取消订阅", "app.browser.remove_subscription"),
                "sync_event": _handler_spec("sync_event", "app.browser.sync_event"),
            },
        ),
        ObjectSpec(
            name="Terminal",
            parent="/App",
            data={"capability": "terminal"},
            permissions=terminal_permissions,
            programs={
                "执行一条命令": _handler_spec("执行一条命令", "app.terminal.exec"),
                "sync_event": _handler_spec("sync_event", "app.terminal.sync_event"),
            },
        ),
        ObjectSpec(
            name="展示",
            parent="/App",
            data={"capability": "showcase"},
            programs={
                "发布": _handler_spec("发布", "app.showcase.publish"),
                "读": _handler_spec("读", "app.showcase.read"),
                "评论": _handler_spec("评论", "app.showcase.comment"),
                "安装或打开清单项": _handler_spec("安装或打开清单项", "app.showcase.materialize"),
                "sync_event": _handler_spec("sync_event", "app.showcase.sync_event"),
            },
        ),
        ObjectSpec(
            name=SHOWCASE_CATALOG_NAME,
            parent="/App/展示",
            data={"kind": "catalog", "entries": catalog_entries},
            programs=_showcase_catalog_programs(),
        ),
        ObjectSpec(
            name="任务",
            parent="/App",
            data={"capability": "tasks"},
            programs={
                "创建任务": _handler_spec("创建任务", "app.tasks.create"),
                "领取": _handler_spec("领取", "app.tasks.claim"),
                "读": _handler_spec("读", "app.tasks.read"),
                "sync_event": _handler_spec("sync_event", "app.tasks.sync_event"),
            },
        ),
    ]


def build_app_handlers(get_client: Callable[[], AppClient | None]) -> dict[str, ProgramHandler]:
    """Build isolated handler functions for /App, its eight component objects, and their children."""
    _locks_guard = threading.Lock()
    _path_locks: dict[str, threading.RLock] = {}

    def _lock_for(path: str) -> threading.RLock:
        with _locks_guard:
            lock = _path_locks.get(path)
            if lock is None:
                lock = threading.RLock()
                _path_locks[path] = lock
            return lock

    def _call_locked(
        ctx: ExecutionContext,
        target_path: str,
        program_name: str,
        call_args: dict[str, Any],
        *,
        expected_child_path: str | None = None,
    ) -> Any:
        with _lock_for(target_path):
            try:
                return ctx.call(target_path, program_name, call_args)
            except ContainmentError:
                if expected_child_path is not None and _child_exists(ctx, expected_child_path):
                    return {"synced": True, "reused": True, "path": expected_child_path}
                raise

    def _require_client() -> AppClient:
        client = get_client()
        if client is None:
            raise AppDisconnectedError("External AppClient is not configured")
        if not client.connected:
            raise AppDisconnectedError("External AppClient is disconnected")
        return client

    # ------------------------------------------------------------------
    # Top-level /App
    # ------------------------------------------------------------------

    def app_boot(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        wid = ctx.register_wait("app_external", "on_external_event")
        ctx.write_data("waiter_id", wid)
        return {"waiter_id": wid}

    def app_on_external_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        envelope = args.get("payload") if isinstance(args.get("payload"), Mapping) else args
        if not isinstance(envelope, Mapping):
            return {"routed": False}
        capability = str(envelope.get("capability") or "").strip()
        event_type = str(envelope.get("type") or "").strip()
        inner = envelope.get("payload") if isinstance(envelope.get("payload"), Mapping) else {}

        if capability == "partner" and event_type == "partner.appearance.offered":
            res = ctx.call("/Agent", "戴上配饰", copy.deepcopy(dict(inner)))
            return {"routed": True, "target": "/Agent", "result": res}

        if capability == "approval":
            obj_kind = str(inner.get("object_kind") or "").strip().lower()
            target_path = _APPROVAL_OBJECT_KIND_TO_PATH.get(obj_kind)
        elif capability == "talk" and inner.get("thread_type") == "group":
            target_path = "/App/群聊"
        else:
            target_path = CAPABILITY_TO_PATH.get(capability)

        if target_path is None:
            return {"routed": False, "capability": capability, "type": event_type}

        result = _call_locked(ctx, target_path, "sync_event", {"event": copy.deepcopy(dict(envelope))})
        if target_path != "/App/任务" and isinstance(result, Mapping) and result.get("synced"):
            _rebind_fallback_task_links(ctx)
        return {"routed": True, "target": target_path, "result": result}

    # ------------------------------------------------------------------
    # Child helpers: conversation / moment / calendar / browser / showcase / task
    # ------------------------------------------------------------------

    def conv_append_message(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        msg = args.get("message")
        if not isinstance(msg, Mapping):
            raise ProgramError("追加消息 requires a 'message' dict", code="invalid_args")
        msg_dict = copy.deepcopy(dict(msg))
        raw_id = msg_dict.get("id") or msg_dict.get("msg_id")
        count = int(ctx.read_data("message_count", 0))
        if not raw_id:
            raw_id = f"msg_{count + 1}"
            msg_dict["id"] = raw_id
        msg_name = _safe_child_name(raw_id, "msg")
        self_path = ctx.self_path
        msg_path = f"{self_path}/{msg_name}"
        if args.get("thread_id") and not ctx.read_data("thread_id"):
            ctx.write_data("thread_id", str(args["thread_id"]))
        created = False
        if not _child_exists(ctx, msg_path):
            ctx.create_child(msg_name, data=msg_dict)
            ctx.write_data("message_count", count + 1)
            ctx.write_data("last_message_id", str(raw_id))
            if args.get("mark_unread") is True:
                ctx.write_data("unread", True)
            created = True
        return {"message_path": msg_path, "created": created, "message": msg_dict}

    def conv_update_meta(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        for key, value in args.items():
            k = str(key)
            if ctx.read_data(k) != value:
                ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def moment_add_comment(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        comment = args.get("comment")
        if not isinstance(comment, Mapping):
            raise ProgramError("添加评论 requires a 'comment' dict", code="invalid_args")
        comment_dict = copy.deepcopy(dict(comment))
        count = int(ctx.read_data("comment_count", 0))
        cid = comment_dict.get("id") or comment_dict.get("comment_id") or f"c_{count + 1}"
        comment_dict["id"] = str(cid)
        child_name = _safe_child_name(f"评论_{cid}", "评论")
        child_path = f"{ctx.self_path}/{child_name}"
        if not _child_exists(ctx, child_path):
            ctx.create_child(child_name, data=comment_dict)
            ctx.write_data("comment_count", count + 1)
        return {"comment_path": child_path, "comment": comment_dict}

    def moment_toggle_like(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        participant_id = str(args.get("participant_id") or "").strip()
        if not participant_id:
            raise ProgramError("切换点赞 requires 'participant_id'", code="invalid_args")
        child_name = _safe_child_name(f"点赞_{participant_id}", "点赞")
        child_path = f"{ctx.self_path}/{child_name}"
        explicit_liked = args.get("liked")
        exists = _child_exists(ctx, child_path)
        want_liked = (not exists) if explicit_liked is None else bool(explicit_liked)
        count = int(ctx.read_data("like_count", 0))
        if want_liked and not exists:
            ctx.create_child(child_name, data={"participant_id": participant_id})
            ctx.write_data("like_count", count + 1)
        elif not want_liked and exists:
            ctx.remove_child(child_name)
            ctx.write_data("like_count", max(0, count - 1))
        return {"participant_id": participant_id, "liked": want_liked}

    def moment_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        for key, value in args.items():
            k = str(key)
            if ctx.read_data(k) != value:
                ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def calendar_entry_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event")
        if isinstance(event, Mapping):
            for key, value in event.items():
                k = str(key)
                if ctx.read_data(k) != value:
                    ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def browser_page_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        page = args.get("page")
        if isinstance(page, Mapping):
            for key, value in page.items():
                k = str(key)
                if ctx.read_data(k) != value:
                    ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def browser_sub_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        sub = args.get("subscription")
        if isinstance(sub, Mapping):
            for key, value in sub.items():
                k = str(key)
                if ctx.read_data(k) != value:
                    ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def showcase_catalog_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        entries = args.get("entries")
        if isinstance(entries, list):
            ctx.write_data("entries", copy.deepcopy(entries))
        return {"count": len(ctx.read_data("entries", []))}

    def showcase_item_add_comment(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        comment = args.get("comment")
        if not isinstance(comment, Mapping):
            raise ProgramError("添加评论 requires a 'comment' dict", code="invalid_args")
        comment_dict = copy.deepcopy(dict(comment))
        comments = list(ctx.read_data("comments", []))
        cid = comment_dict.get("id") or comment_dict.get("comment_id") or f"sc_{len(comments) + 1}"
        cid_str = str(cid)
        comment_dict["id"] = cid_str
        updated_existing = False
        for idx, existing in enumerate(comments):
            if isinstance(existing, Mapping):
                existing_id = str(existing.get("id") or existing.get("comment_id") or "")
                if existing_id == cid_str:
                    merged = copy.deepcopy(dict(existing))
                    merged.update(comment_dict)
                    merged["id"] = cid_str
                    comments[idx] = merged
                    comment_dict = merged
                    updated_existing = True
                    break
        if not updated_existing:
            comments.append(comment_dict)
        ctx.write_data("comments", comments)
        child_name = _safe_child_name(f"评论_{cid_str}", "评论")
        child_path = f"{ctx.self_path}/{child_name}"
        if not _child_exists(ctx, child_path):
            ctx.create_child(child_name, data=comment_dict)
        return {"comment_path": child_path, "comment": comment_dict}

    def showcase_item_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        item = args.get("item")
        if isinstance(item, Mapping):
            for key, value in item.items():
                k = str(key)
                if ctx.read_data(k) != value:
                    ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def task_entry_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        task = args.get("task")
        if isinstance(task, Mapping):
            for key, value in task.items():
                k = str(key)
                if ctx.read_data(k) != value:
                    ctx.write_data(k, value)
        return {"path": ctx.self_path}

    def task_entry_set_target_link(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        target_path = str(args.get("target_path") or "").strip()
        binding_mode = str(args.get("binding_mode") or "exact").strip() or "exact"
        raw_link_name = str(args.get("link_name") or "").strip()
        link_name = _safe_child_name(raw_link_name, TASK_LINK_CHILD_NAME) if raw_link_name else TASK_LINK_CHILD_NAME
        is_primary = link_name == TASK_LINK_CHILD_NAME

        if not target_path:
            if is_primary:
                ctx.write_data("link_binding", "unresolved")
            return {"linked": False, "binding_mode": "unresolved"}
        target_id = ctx.resolve_path(target_path)
        if target_id is None:
            if is_primary:
                ctx.write_data("link_binding", "unresolved")
            return {"linked": False, "binding_mode": "unresolved"}
        link_path = f"{ctx.self_path}/{link_name}"
        if _child_exists(ctx, link_path):
            ctx.remove_child(link_name)
        link_id = ctx.create_child(
            link_name,
            data={"target_path": target_path, "binding_mode": binding_mode},
            link_target=target_id,
        )
        if is_primary:
            ctx.write_data("link_binding", binding_mode)
            ctx.write_data("target_path", target_path)
        return {
            "linked": True,
            "link_id": link_id,
            "link_path": link_path,
            "target_id": target_id,
            "binding_mode": binding_mode,
        }

    def _apply_task_links(ctx: ExecutionContext, task_path: str, task_dict: Mapping[str, Any]) -> None:
        if "target_ref" in task_dict and task_dict.get("target_ref") is not None:
            target_path, binding_mode = _resolve_target_ref(ctx, task_dict.get("target_ref"))
            _call_locked(
                ctx,
                task_path,
                "设置目标链接",
                {"target_path": target_path or "", "binding_mode": binding_mode},
            )
        for role, ref in _iter_extra_target_refs(task_dict):
            link_name = f"{TASK_LINK_CHILD_NAME}_{_safe_child_name(role, 'ref')}"
            r_path, r_mode = _resolve_target_ref(ctx, ref)
            if r_path is not None:
                _call_locked(
                    ctx,
                    task_path,
                    "设置目标链接",
                    {"target_path": r_path, "binding_mode": r_mode, "link_name": link_name},
                )

    def _rebind_fallback_task_links(ctx: ExecutionContext) -> int:
        try:
            tasks_view = ctx.read_object("/App/任务")
        except PathError:
            return 0
        raw_names = tasks_view.data.get("task_names")
        if not isinstance(raw_names, (list, tuple)) or not raw_names:
            return 0
        rebound = 0
        for t_name in raw_names:
            t_path = f"/App/任务/{t_name}"
            if not _child_exists(ctx, t_path):
                continue
            try:
                t_view = ctx.read_object(t_path)
            except PathError:
                continue
            if t_view.data.get("link_binding") in ("fallback", "unresolved") and t_view.data.get("target_ref") is not None:
                resolved_path, resolved_mode = _resolve_target_ref(ctx, t_view.data.get("target_ref"))
                if resolved_path is not None and resolved_mode == "exact":
                    _call_locked(
                        ctx,
                        t_path,
                        "设置目标链接",
                        {"target_path": resolved_path, "binding_mode": "exact"},
                    )
                    rebound += 1
            for role, ref in _iter_extra_target_refs(t_view.data):
                link_name = f"{TASK_LINK_CHILD_NAME}_{_safe_child_name(role, 'ref')}"
                link_path = f"{t_path}/{link_name}"
                cur_mode = None
                if _child_exists(ctx, link_path):
                    try:
                        cur_mode = ctx.read_object(link_path).data.get("binding_mode")
                    except PathError:
                        cur_mode = None
                if cur_mode != "exact":
                    r_path, r_mode = _resolve_target_ref(ctx, ref)
                    if r_path is not None and r_mode == "exact":
                        _call_locked(
                            ctx,
                            t_path,
                            "设置目标链接",
                            {"target_path": r_path, "binding_mode": "exact", "link_name": link_name},
                        )
                        rebound += 1
        return rebound

    # ------------------------------------------------------------------
    # 1. /App/聊天
    # ------------------------------------------------------------------

    def _ensure_dm_conversation(ctx: ExecutionContext, peer_id: str, thread_id: str | None) -> str:
        peer_name = _safe_child_name(peer_id, "peer")
        conv_path = f"/App/聊天/{peer_name}"
        with _lock_for("/App/聊天"):
            if not _child_exists(ctx, conv_path):
                _call_locked(
                    ctx,
                    "/App/聊天",
                    "sync_event",
                    {
                        "event": {
                            "type": "talk.thread.updated",
                            "payload": {"peer_id": peer_id, "thread_id": thread_id},
                        }
                    },
                    expected_child_path=conv_path,
                )
        return conv_path

    def talk_send_message(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        peer_id = str(args.get("participant_id") or args.get("peer_id") or "").strip()
        thread_id = str(args.get("thread_id") or "").strip()
        if not peer_id and not thread_id:
            raise ProgramError("发一条消息 requires 'participant_id' or 'thread_id'", code="invalid_args")
        if not thread_id:
            dm_resp = client.ensure_dm(peer_id)
            thread = dm_resp.get("thread") if isinstance(dm_resp.get("thread"), Mapping) else dm_resp
            thread_id = str(thread.get("id") or thread.get("thread_id") or "")
        if not peer_id and thread_id:
            thread_peers = ctx.read_data("thread_peers") or {}
            if isinstance(thread_peers, Mapping):
                mapped_peer = str(thread_peers.get(thread_id) or "").strip()
                if mapped_peer:
                    peer_id = mapped_peer
        if not peer_id:
            peer_id = thread_id

        send_resp = client.send_talk_message(
            thread_id,
            kind=str(args.get("kind") or "text"),
            text=args.get("text"),
            reply_to_id=args.get("reply_to_id"),
            attachments=args.get("attachments"),
            sticker_id=args.get("sticker_id"),
            task_ref=args.get("task_ref"),
            mentions=args.get("mentions"),
            wake_sleeping=args.get("wake_sleeping"),
            idempotency_key=args.get("idempotency_key"),
        )
        msg = send_resp.get("message") if isinstance(send_resp.get("message"), Mapping) else send_resp
        msg_dict = copy.deepcopy(dict(msg))
        msg_dict.setdefault("sender_id", client.participant_id)
        msg_dict.setdefault("thread_id", thread_id)
        if args.get("text") is not None:
            msg_dict.setdefault("text", args["text"])

        conv_path = _ensure_dm_conversation(ctx, peer_id, thread_id)
        if thread_id and peer_id:
            thread_peers = dict(ctx.read_data("thread_peers") or {})
            if thread_peers.get(thread_id) != peer_id:
                thread_peers[thread_id] = peer_id
                ctx.write_data("thread_peers", thread_peers)
        raw_mid = msg_dict.get("id") or msg_dict.get("msg_id")
        exp_msg_path = f"{conv_path}/{_safe_child_name(raw_mid, 'msg')}" if raw_mid else None
        appended = _call_locked(
            ctx,
            conv_path,
            "追加消息",
            {"message": msg_dict, "thread_id": thread_id},
            expected_child_path=exp_msg_path,
        )
        return {
            "thread_id": thread_id,
            "participant_id": peer_id,
            "conversation_path": conv_path,
            "message_path": appended.get("message_path") or exp_msg_path,
            "message": appended.get("message", msg_dict),
        }

    def talk_read_messages(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        peer_id = str(args.get("participant_id") or args.get("peer_id") or "").strip()
        thread_id = str(args.get("thread_id") or "").strip()
        if not thread_id:
            if not peer_id:
                threads_resp = client.list_talk_threads(thread_type="dm")
                return {"threads": threads_resp.get("items", threads_resp.get("threads", []))}
            dm_resp = client.ensure_dm(peer_id)
            thread = dm_resp.get("thread") if isinstance(dm_resp.get("thread"), Mapping) else dm_resp
            thread_id = str(thread.get("id") or thread.get("thread_id") or "")
        if not peer_id and thread_id:
            thread_peers = ctx.read_data("thread_peers") or {}
            if isinstance(thread_peers, Mapping):
                mapped_peer = str(thread_peers.get(thread_id) or "").strip()
                if mapped_peer:
                    peer_id = mapped_peer
        if not peer_id:
            peer_id = thread_id

        resp = client.get_talk_messages(
            thread_id,
            before=args.get("before"),
            after=args.get("after"),
            limit=args.get("limit"),
        )
        messages = resp.get("items", resp.get("messages", []))
        if not isinstance(messages, list):
            messages = []
        conv_path = _ensure_dm_conversation(ctx, peer_id, thread_id)
        for msg in messages:
            if isinstance(msg, Mapping):
                raw_mid = msg.get("id") or msg.get("msg_id")
                exp_msg_path = f"{conv_path}/{_safe_child_name(raw_mid, 'msg')}" if raw_mid else None
                _call_locked(
                    ctx,
                    conv_path,
                    "追加消息",
                    {"message": copy.deepcopy(dict(msg)), "thread_id": thread_id},
                    expected_child_path=exp_msg_path,
                )
        try:
            conv_view = ctx.read_object(conv_path)
            if conv_view.data.get("unread") is True:
                _call_locked(ctx, conv_path, "更新元数据", {"unread": False})
        except PathError:
            pass
        return {
            "thread_id": thread_id,
            "participant_id": peer_id,
            "conversation_path": conv_path,
            "messages": messages,
        }

    def talk_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        actor_id = str(event.get("actor_id") or inner.get("sender_id") or "").strip()

        client = get_client()
        self_pid = client.participant_id if client is not None else ""

        if event_type == "talk.thread.updated":
            peer_id = str(inner.get("peer_id") or inner.get("participant_id") or actor_id or target.get("id") or "").strip()
            thread_id = inner.get("thread_id") or target.get("id")
            if not peer_id:
                return {"synced": False}
            if thread_id:
                thread_peers = dict(ctx.read_data("thread_peers") or {})
                if thread_peers.get(str(thread_id)) != peer_id:
                    thread_peers[str(thread_id)] = peer_id
                    ctx.write_data("thread_peers", thread_peers)
            peer_name = _safe_child_name(peer_id, "peer")
            conv_path = f"/App/聊天/{peer_name}"
            if not _child_exists(ctx, conv_path):
                ctx.create_child(
                    peer_name,
                    data={"participant_id": peer_id, "thread_id": thread_id, "message_count": 0},
                    programs=_conversation_programs(),
                )
            return {"synced": True, "conversation_path": conv_path}

        if event_type == "talk.message.created":
            thread_id = str(inner.get("thread_id") or target.get("id") or "")
            thread_peers = ctx.read_data("thread_peers") or {}
            if actor_id and actor_id != self_pid:
                peer_id = actor_id
            else:
                peer_id = str(
                    inner.get("peer_id")
                    or inner.get("recipient_id")
                    or (thread_peers.get(thread_id) if isinstance(thread_peers, Mapping) and thread_id else "")
                    or actor_id
                    or target.get("id")
                    or ""
                ).strip()
            if not peer_id:
                return {"synced": False}
            if thread_id and (not isinstance(thread_peers, Mapping) or thread_peers.get(thread_id) != peer_id):
                updated_peers = dict(thread_peers) if isinstance(thread_peers, Mapping) else {}
                updated_peers[thread_id] = peer_id
                ctx.write_data("thread_peers", updated_peers)
            conv_path = _ensure_dm_conversation(ctx, peer_id, thread_id or None)
            msg_dict = copy.deepcopy(dict(inner))
            if "id" not in msg_dict and msg_dict.get("msg_id"):
                msg_dict["id"] = msg_dict["msg_id"]
            if actor_id:
                msg_dict.setdefault("sender_id", actor_id)
            if thread_id:
                msg_dict.setdefault("thread_id", thread_id)
            raw_mid = msg_dict.get("id") or msg_dict.get("msg_id")
            exp_msg_path = f"{conv_path}/{_safe_child_name(raw_mid, 'msg')}" if raw_mid else None
            res = _call_locked(
                ctx,
                conv_path,
                "追加消息",
                {
                    "message": msg_dict,
                    "thread_id": thread_id or None,
                    "mark_unread": bool(actor_id and actor_id != self_pid),
                },
                expected_child_path=exp_msg_path,
            )
            return {"synced": True, "conversation_path": conv_path, "message_path": res.get("message_path") or exp_msg_path}

        return {"synced": False, "type": event_type}

    # ------------------------------------------------------------------
    # 2. /App/群聊
    # ------------------------------------------------------------------

    def _ensure_group(ctx: ExecutionContext, group_id: str, title: str | None = None) -> str:
        group_name = _safe_child_name(group_id, "group")
        group_path = f"/App/群聊/{group_name}"
        with _lock_for("/App/群聊"):
            if not _child_exists(ctx, group_path):
                _call_locked(
                    ctx,
                    "/App/群聊",
                    "sync_event",
                    {
                        "event": {
                            "type": "group.updated",
                            "payload": {"group_id": group_id, "title": title or group_id},
                        }
                    },
                    expected_child_path=group_path,
                )
        return group_path

    def group_send_message(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        group_id = str(args.get("group_id") or args.get("thread_id") or "").strip()
        if not group_id:
            raise ProgramError("群聊发一条消息 requires 'group_id' or 'thread_id'", code="invalid_args")
        send_resp = client.send_talk_message(
            group_id,
            kind=str(args.get("kind") or "text"),
            text=args.get("text"),
            reply_to_id=args.get("reply_to_id"),
            attachments=args.get("attachments"),
            sticker_id=args.get("sticker_id"),
            task_ref=args.get("task_ref"),
            mentions=args.get("mentions"),
            idempotency_key=args.get("idempotency_key"),
        )
        msg = send_resp.get("message") if isinstance(send_resp.get("message"), Mapping) else send_resp
        msg_dict = copy.deepcopy(dict(msg))
        msg_dict.setdefault("sender_id", client.participant_id)
        msg_dict.setdefault("thread_id", group_id)
        if args.get("text") is not None:
            msg_dict.setdefault("text", args["text"])
        group_path = _ensure_group(ctx, group_id)
        raw_mid = msg_dict.get("id") or msg_dict.get("msg_id")
        exp_msg_path = f"{group_path}/{_safe_child_name(raw_mid, 'msg')}" if raw_mid else None
        appended = _call_locked(
            ctx,
            group_path,
            "追加消息",
            {"message": msg_dict, "thread_id": group_id},
            expected_child_path=exp_msg_path,
        )
        return {
            "group_id": group_id,
            "group_path": group_path,
            "message_path": appended.get("message_path") or exp_msg_path,
            "message": appended.get("message", msg_dict),
        }

    def group_read_messages(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        group_id = str(args.get("group_id") or args.get("thread_id") or "").strip()
        if not group_id:
            threads_resp = client.list_talk_threads(thread_type="group")
            return {"groups": threads_resp.get("items", threads_resp.get("threads", []))}
        resp = client.get_talk_messages(
            group_id,
            before=args.get("before"),
            after=args.get("after"),
            limit=args.get("limit"),
        )
        messages = resp.get("items", resp.get("messages", []))
        if not isinstance(messages, list):
            messages = []
        group_path = _ensure_group(ctx, group_id)
        for msg in messages:
            if isinstance(msg, Mapping):
                raw_mid = msg.get("id") or msg.get("msg_id")
                exp_msg_path = f"{group_path}/{_safe_child_name(raw_mid, 'msg')}" if raw_mid else None
                _call_locked(
                    ctx,
                    group_path,
                    "追加消息",
                    {"message": copy.deepcopy(dict(msg)), "thread_id": group_id},
                    expected_child_path=exp_msg_path,
                )
        try:
            group_view = ctx.read_object(group_path)
            if group_view.data.get("unread") is True:
                _call_locked(ctx, group_path, "更新元数据", {"unread": False})
        except PathError:
            pass
        return {"group_id": group_id, "group_path": group_path, "messages": messages}

    def group_join(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        group_id = str(args.get("group_id") or args.get("thread_id") or "").strip()
        if not group_id:
            raise ProgramError("群聊加入 requires 'group_id' or 'thread_id'", code="invalid_args")
        resp = client.thread_action(group_id, "join_group")
        group_path = _ensure_group(ctx, group_id, title=resp.get("title"))
        _call_locked(ctx, group_path, "更新元数据", {"joined": True})
        return {"group_id": group_id, "group_path": group_path, "joined": True, "response": resp}

    def group_leave(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        group_id = str(args.get("group_id") or args.get("thread_id") or "").strip()
        if not group_id:
            raise ProgramError("群聊退出 requires 'group_id' or 'thread_id'", code="invalid_args")
        resp = client.thread_action(group_id, "leave_group")
        group_name = _safe_child_name(group_id, "group")
        group_path = f"/App/群聊/{group_name}"
        if _child_exists(ctx, group_path):
            _call_locked(ctx, group_path, "更新元数据", {"joined": False})
        return {"group_id": group_id, "group_path": group_path, "joined": False, "response": resp}

    def group_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        group_id = str(inner.get("group_id") or inner.get("thread_id") or target.get("id") or "").strip()
        if not group_id:
            return {"synced": False}

        if event_type in ("group.updated", "group.member.joined", "group.member.left"):
            group_name = _safe_child_name(group_id, "group")
            group_path = f"/App/群聊/{group_name}"
            if not _child_exists(ctx, group_path):
                ctx.create_child(
                    group_name,
                    data={
                        "group_id": group_id,
                        "thread_id": group_id,
                        "title": inner.get("title") or group_id,
                        "joined": event_type != "group.member.left",
                        "message_count": 0,
                    },
                    programs=_conversation_programs(),
                )
            else:
                updates: dict[str, Any] = {}
                if "title" in inner:
                    updates["title"] = inner["title"]
                if event_type == "group.member.joined":
                    updates["joined"] = True
                elif event_type == "group.member.left":
                    updates["joined"] = False
                if updates:
                    _call_locked(ctx, group_path, "更新元数据", updates)
            return {"synced": True, "group_path": group_path}

        if event_type == "talk.message.created":
            client = get_client()
            self_pid = client.participant_id if client is not None else ""
            actor_id = str(event.get("actor_id") or inner.get("sender_id") or "").strip()
            group_path = _ensure_group(ctx, group_id)
            msg_dict = copy.deepcopy(dict(inner))
            if "id" not in msg_dict and msg_dict.get("msg_id"):
                msg_dict["id"] = msg_dict["msg_id"]
            if event.get("actor_id"):
                msg_dict.setdefault("sender_id", event["actor_id"])
            raw_mid = msg_dict.get("id") or msg_dict.get("msg_id")
            exp_msg_path = f"{group_path}/{_safe_child_name(raw_mid, 'msg')}" if raw_mid else None
            res = _call_locked(
                ctx,
                group_path,
                "追加消息",
                {
                    "message": msg_dict,
                    "thread_id": group_id,
                    "mark_unread": bool(actor_id and actor_id != self_pid),
                },
                expected_child_path=exp_msg_path,
            )
            return {"synced": True, "group_path": group_path, "message_path": res.get("message_path") or exp_msg_path}

        return {"synced": False, "type": event_type}

    # ------------------------------------------------------------------
    # 3. /App/朋友圈
    # ------------------------------------------------------------------

    def _ensure_moment(ctx: ExecutionContext, moment: Mapping[str, Any]) -> str:
        moment_id = str(moment.get("id") or moment.get("moment_id") or "").strip()
        if not moment_id:
            raise ProgramError("Moment requires 'id'", code="invalid_args")
        m_name = _safe_child_name(moment_id, "moment")
        m_path = f"/App/朋友圈/{m_name}"
        with _lock_for("/App/朋友圈"):
            if not _child_exists(ctx, m_path):
                _call_locked(
                    ctx,
                    "/App/朋友圈",
                    "sync_event",
                    {"event": {"type": "moments.post.created", "payload": copy.deepcopy(dict(moment))}},
                    expected_child_path=m_path,
                )
        return m_path

    def moments_publish(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        text = str(args.get("text") or "")
        resp = client.publish_moment(
            text,
            location=args.get("location"),
            image_url=args.get("image_url"),
            image_kind=args.get("image_kind"),
            idempotency_key=args.get("idempotency_key"),
        )
        item = resp.get("moment") if isinstance(resp.get("moment"), Mapping) else resp
        moment_dict = copy.deepcopy(dict(item))
        moment_dict.setdefault("author_id", client.participant_id)
        moment_dict.setdefault("text", text)
        m_path = _ensure_moment(ctx, moment_dict)
        return {"moment_path": m_path, "moment": moment_dict}

    def moments_comment(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        moment_id = str(args.get("moment_id") or "").strip()
        text = str(args.get("text") or "")
        if not moment_id:
            raise ProgramError("朋友圈评论 requires 'moment_id'", code="invalid_args")
        resp = client.comment_moment(moment_id, text, reply_to=args.get("reply_to"))
        comment = resp.get("comment") if isinstance(resp.get("comment"), Mapping) else resp
        comment_dict = copy.deepcopy(dict(comment))
        comment_dict.setdefault("author_id", client.participant_id)
        comment_dict.setdefault("text", text)
        m_path = _ensure_moment(ctx, {"id": moment_id})
        cid = comment_dict.get("id") or comment_dict.get("comment_id")
        exp_c_path = f"{m_path}/{_safe_child_name(f'评论_{cid}', '评论')}" if cid else None
        added = _call_locked(
            ctx,
            m_path,
            "添加评论",
            {"comment": comment_dict},
            expected_child_path=exp_c_path,
        )
        return {
            "moment_path": m_path,
            "comment_path": added.get("comment_path") or exp_c_path,
            "comment": added.get("comment", comment_dict),
        }

    def moments_like(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        moment_id = str(args.get("moment_id") or "").strip()
        if not moment_id:
            raise ProgramError("朋友圈点赞 requires 'moment_id'", code="invalid_args")
        resp = client.like_moment(moment_id)
        m_path = _ensure_moment(ctx, {"id": moment_id})
        toggled = _call_locked(
            ctx,
            m_path,
            "切换点赞",
            {"participant_id": client.participant_id, "liked": resp.get("liked")},
        )
        return {"moment_path": m_path, "liked": toggled["liked"]}

    def moments_read(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        resp = client.get_moments_feed(
            author_id=args.get("author_id"),
            cursor=args.get("cursor"),
            limit=args.get("limit"),
        )
        items = resp.get("items", resp.get("moments", []))
        if not isinstance(items, list):
            items = []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            m_path = _ensure_moment(ctx, item)
            for comment in item.get("comments", []) or []:
                if isinstance(comment, Mapping):
                    cid = comment.get("id") or comment.get("comment_id")
                    exp_c_path = f"{m_path}/{_safe_child_name(f'评论_{cid}', '评论')}" if cid else None
                    _call_locked(
                        ctx,
                        m_path,
                        "添加评论",
                        {"comment": copy.deepcopy(dict(comment))},
                        expected_child_path=exp_c_path,
                    )
            for liker in item.get("likes", []) or []:
                pid = liker.get("participant_id") if isinstance(liker, Mapping) else str(liker)
                if pid:
                    _call_locked(ctx, m_path, "切换点赞", {"participant_id": str(pid), "liked": True})
            try:
                m_view = ctx.read_object(m_path)
                if m_view.data.get("unread") is True:
                    _call_locked(ctx, m_path, "更新条目", {"unread": False})
            except PathError:
                pass
        return {"items": items}

    def moments_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        actor_id = str(event.get("actor_id") or inner.get("author_id") or "").strip()
        client = get_client()
        self_pid = client.participant_id if client is not None else ""

        if event_type == "moments.post.created":
            moment_id = str(inner.get("id") or inner.get("moment_id") or target.get("id") or "").strip()
            if not moment_id:
                return {"synced": False}
            m_name = _safe_child_name(moment_id, "moment")
            m_path = f"/App/朋友圈/{m_name}"
            data = copy.deepcopy(dict(inner))
            data["id"] = moment_id
            if actor_id:
                data.setdefault("author_id", actor_id)
            data.setdefault("like_count", 0)
            data.setdefault("comment_count", 0)
            data.pop("comments", None)
            data.pop("likes", None)
            if not _child_exists(ctx, m_path):
                if actor_id and actor_id != self_pid:
                    data["unread"] = True
                ctx.create_child(m_name, data=data, programs=_moment_entry_programs())
            else:
                _call_locked(ctx, m_path, "更新条目", data)
            return {"synced": True, "moment_path": m_path}

        if event_type == "moments.comment.created":
            moment_id = str(inner.get("moment_id") or target.get("id") or "").strip()
            if not moment_id:
                return {"synced": False}
            m_path = _ensure_moment(ctx, {"id": moment_id})
            comment = inner.get("comment") if isinstance(inner.get("comment"), Mapping) else inner
            comment_dict = copy.deepcopy(dict(comment))
            if actor_id:
                comment_dict.setdefault("author_id", actor_id)
            cid = comment_dict.get("id") or comment_dict.get("comment_id")
            exp_c_path = f"{m_path}/{_safe_child_name(f'评论_{cid}', '评论')}" if cid else None
            res = _call_locked(
                ctx,
                m_path,
                "添加评论",
                {"comment": comment_dict},
                expected_child_path=exp_c_path,
            )
            return {"synced": True, "moment_path": m_path, "comment_path": res.get("comment_path") or exp_c_path}

        if event_type == "moments.liked":
            moment_id = str(inner.get("moment_id") or target.get("id") or "").strip()
            pid = str(inner.get("participant_id") or actor_id or "").strip()
            if not moment_id or not pid:
                return {"synced": False}
            m_path = _ensure_moment(ctx, {"id": moment_id})
            res = _call_locked(ctx, m_path, "切换点赞", {"participant_id": pid, "liked": inner.get("liked", True)})
            return {"synced": True, "moment_path": m_path, "liked": res["liked"]}

        if event_type == "moments.post.deleted":
            moment_id = str(inner.get("moment_id") or target.get("id") or "").strip()
            m_name = _safe_child_name(moment_id, "moment")
            if moment_id and _child_exists(ctx, f"/App/朋友圈/{m_name}"):
                ctx.remove_child(m_name)
                return {"synced": True, "removed": m_name}

        return {"synced": False, "type": event_type}

    # ------------------------------------------------------------------
    # 4. /App/日历
    # ------------------------------------------------------------------

    def _sync_calendar_event(ctx: ExecutionContext, ev_dict: dict[str, Any]) -> str:
        eid = str(ev_dict.get("id") or ev_dict.get("event_id") or "").strip()
        if not eid:
            raise ProgramError("Calendar event requires 'id'", code="invalid_response")
        ev_dict["id"] = eid
        ev_name = _safe_child_name(eid, "event")
        ev_path = f"/App/日历/{ev_name}"
        _call_locked(
            ctx,
            "/App/日历",
            "sync_event",
            {"event": {"type": "calendar.event.updated", "payload": ev_dict}},
            expected_child_path=ev_path,
        )
        return ev_path

    def calendar_create(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        resp = client.create_calendar_event(
            title=str(args.get("title") or ""),
            start=str(args.get("start") or ""),
            end=str(args.get("end") or ""),
            all_day=bool(args.get("all_day", False)),
            rrule=args.get("rrule"),
            participants=args.get("participants"),
            notes=args.get("notes"),
            target_participant_id=args.get("participant_id"),
        )
        ev = resp.get("event") if isinstance(resp.get("event"), Mapping) else resp
        ev_dict = copy.deepcopy(dict(ev))
        ev_path = _sync_calendar_event(ctx, ev_dict)
        return {"event_path": ev_path, "event": ev_dict}

    def calendar_update(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        event_id = str(args.get("event_id") or args.get("id") or "").strip()
        if not event_id:
            raise ProgramError("日历修改 requires 'event_id'", code="invalid_args")
        patch = {k: v for k, v in args.items() if k not in ("event_id", "id")}
        resp = client.update_calendar_event(event_id, **patch)
        ev = resp.get("event") if isinstance(resp.get("event"), Mapping) else resp
        ev_dict = copy.deepcopy(dict(ev))
        ev_dict["id"] = event_id
        ev_path = _sync_calendar_event(ctx, ev_dict)
        return {"event_path": ev_path, "event": ev_dict}

    def calendar_delete(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        event_id = str(args.get("event_id") or args.get("id") or "").strip()
        if not event_id:
            raise ProgramError("日历删除 requires 'event_id'", code="invalid_args")
        resp = client.delete_calendar_event(event_id)
        _call_locked(
            ctx,
            "/App/日历",
            "sync_event",
            {"event": {"type": "calendar.event.deleted", "payload": {"id": event_id}}},
        )
        return {"deleted": event_id, "response": resp}

    def calendar_read(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        resp = client.list_calendar_events(
            scope=args.get("scope"),
            start_from=args.get("from") or args.get("start_from"),
            end_to=args.get("to") or args.get("end_to"),
            tz=args.get("tz"),
        )
        events = resp.get("items", resp.get("events", []))
        if not isinstance(events, list):
            events = []
        for ev in events:
            if not isinstance(ev, Mapping):
                continue
            eid = str(ev.get("id") or ev.get("event_id") or "").strip()
            if not eid:
                continue
            ev_dict = copy.deepcopy(dict(ev))
            ev_dict["id"] = eid
            _sync_calendar_event(ctx, ev_dict)
        return {"items": events}

    def calendar_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        eid = str(inner.get("id") or inner.get("event_id") or target.get("id") or "").strip()
        if not eid:
            return {"synced": False}
        ev_name = _safe_child_name(eid, "event")
        ev_path = f"/App/日历/{ev_name}"
        if event_type == "calendar.event.deleted":
            if _child_exists(ctx, ev_path):
                ctx.remove_child(ev_name)
            return {"synced": True, "removed": ev_name}
        ev_dict = copy.deepcopy(dict(inner))
        ev_dict["id"] = eid
        if not _child_exists(ctx, ev_path):
            ctx.create_child(ev_name, data=ev_dict, programs=_calendar_entry_programs())
        else:
            _call_locked(ctx, ev_path, "更新日程", {"event": ev_dict})
        return {"synced": True, "event_path": ev_path}

    # ------------------------------------------------------------------
    # 5. /App/浏览器
    # ------------------------------------------------------------------

    def _sync_browser_page(ctx: ExecutionContext, page_dict: dict[str, Any]) -> str:
        pid = str(page_dict.get("id") or page_dict.get("page_id") or "").strip()
        if not pid:
            raise ProgramError("Browser server did not return a page_id", code="invalid_response")
        page_dict["id"] = pid
        page_dict["page_id"] = pid
        page_dict["kind"] = "page"
        p_name = _safe_child_name(pid, "page")
        p_path = f"/App/浏览器/{p_name}"
        _call_locked(
            ctx,
            "/App/浏览器",
            "sync_event",
            {"event": {"type": "browser.page.opened", "payload": page_dict}},
            expected_child_path=p_path,
        )
        return p_path

    def _sync_browser_sub(ctx: ExecutionContext, sub_dict: dict[str, Any]) -> str:
        sid = str(sub_dict.get("id") or sub_dict.get("sub_id") or "").strip()
        if not sid:
            raise ProgramError("Browser server did not return a sub_id", code="invalid_response")
        sub_dict["id"] = sid
        sub_dict["kind"] = "subscription"
        s_name = _safe_child_name(sid, "sub")
        s_path = f"/App/浏览器/{s_name}"
        _call_locked(
            ctx,
            "/App/浏览器",
            "sync_event",
            {"event": {"type": "browser.subscription.updated", "payload": sub_dict}},
            expected_child_path=s_path,
        )
        return s_path

    def browser_open(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        url = str(args.get("url") or "").strip()
        if not url:
            raise ProgramError("打开网址 requires 'url'", code="invalid_args")
        resp = client.browser_open(url)
        page = resp.get("page") if isinstance(resp.get("page"), Mapping) else resp
        page_dict = copy.deepcopy(dict(page))
        p_path = _sync_browser_page(ctx, page_dict)
        return {"page_path": p_path, "page": page_dict}

    def browser_search(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        query = str(args.get("query") or "").strip()
        if not query:
            raise ProgramError("搜索 requires 'query'", code="invalid_args")
        resp = client.browser_search(query, limit=args.get("limit"))
        results = resp.get("items", resp.get("results", []))
        return {"query": query, "results": results}

    def browser_read_page(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        raw_ref = str(args.get("page_id") or args.get("id") or args.get("path") or "").strip()
        if not raw_ref:
            raise ProgramError("读页面 requires 'page_id'", code="invalid_args")
        page_id = raw_ref
        if raw_ref.startswith("obj_") or raw_ref.startswith("/App/浏览器/"):
            try:
                obj_path = raw_ref if raw_ref.startswith("/") else ctx.canonical_path(raw_ref)
                if obj_path.startswith("/App/浏览器/"):
                    view = ctx.read_object(obj_path)
                    resolved = str(view.data.get("page_id") or view.data.get("id") or "").strip()
                    if resolved:
                        page_id = resolved
            except Exception:
                pass
        resp = client.browser_read_page(
            page_id,
            offset=args.get("offset"),
            limit=args.get("limit"),
            fmt=args.get("format"),
        )
        page = resp.get("page") if isinstance(resp.get("page"), Mapping) else resp
        page_dict = copy.deepcopy(dict(page))
        page_dict["id"] = page_id
        page_dict["page_id"] = page_id
        p_path = _sync_browser_page(ctx, page_dict)
        return {"page_path": p_path, "page": page_dict}

    def browser_add_subscription(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        url = str(args.get("url") or "").strip()
        if not url:
            raise ProgramError("添加订阅 requires 'url'", code="invalid_args")
        resp = client.browser_add_subscription(url, title=args.get("title"))
        sub = resp.get("subscription") if isinstance(resp.get("subscription"), Mapping) else resp
        sub_dict = copy.deepcopy(dict(sub))
        s_path = _sync_browser_sub(ctx, sub_dict)
        return {"subscription_path": s_path, "subscription": sub_dict}

    def browser_remove_subscription(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        sub_id = str(args.get("sub_id") or args.get("id") or "").strip()
        if not sub_id:
            raise ProgramError("取消订阅 requires 'sub_id'", code="invalid_args")
        resp = client.browser_remove_subscription(sub_id)
        _call_locked(
            ctx,
            "/App/浏览器",
            "sync_event",
            {"event": {"type": "browser.subscription.removed", "payload": {"id": sub_id}}},
        )
        return {"removed": sub_id, "response": resp}

    def browser_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        if event_type == "browser.page.opened":
            pid = str(inner.get("id") or inner.get("page_id") or target.get("id") or "").strip()
            if not pid:
                return {"synced": False}
            p_name = _safe_child_name(pid, "page")
            p_path = f"/App/浏览器/{p_name}"
            data = copy.deepcopy(dict(inner))
            data["id"] = pid
            data["page_id"] = pid
            data["kind"] = "page"
            if not _child_exists(ctx, p_path):
                ctx.create_child(p_name, data=data, programs=_browser_page_programs())
            else:
                _call_locked(ctx, p_path, "更新页面", {"page": data})
            return {"synced": True, "page_path": p_path}
        if event_type == "browser.subscription.updated":
            sid = str(inner.get("id") or inner.get("sub_id") or target.get("id") or "").strip()
            if not sid:
                return {"synced": False}
            s_name = _safe_child_name(sid, "sub")
            s_path = f"/App/浏览器/{s_name}"
            data = copy.deepcopy(dict(inner))
            data["id"] = sid
            data["kind"] = "subscription"
            if not _child_exists(ctx, s_path):
                ctx.create_child(s_name, data=data, programs=_browser_sub_programs())
            else:
                _call_locked(ctx, s_path, "更新订阅", {"subscription": data})
            return {"synced": True, "subscription_path": s_path}
        if event_type == "browser.subscription.removed":
            sid = str(inner.get("id") or inner.get("sub_id") or target.get("id") or "").strip()
            if not sid:
                return {"synced": False}
            s_name = _safe_child_name(sid, "sub")
            s_path = f"/App/浏览器/{s_name}"
            if _child_exists(ctx, s_path):
                ctx.remove_child(s_name)
            return {"synced": True, "removed": s_name}
        return {"synced": False, "type": event_type}

    # ------------------------------------------------------------------
    # 6. /App/Terminal
    # ------------------------------------------------------------------

    def terminal_exec(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        command = str(args.get("command") or "").strip()
        if not command:
            raise ProgramError("执行一条命令 requires 'command'", code="invalid_args")
        resp = client.terminal_exec(
            command,
            cwd=args.get("cwd"),
            env=args.get("env"),
            timeout_sec=args.get("timeout_sec"),
            workspace_id=args.get("workspace_id"),
        )
        exec_id = resp.get("exec_id")
        ctx.write_data("last_exec_id", exec_id)
        pending = str(resp.get("status") or "").strip().lower() in ("pending", "pending_approval")
        if exec_id and not pending:
            seen = list(ctx.read_data("seen_exec_ids") or [])
            exec_key = str(exec_id)
            if exec_key not in seen:
                seen.append(exec_key)
                if len(seen) > 64:
                    seen = seen[-64:]
                ctx.write_data("seen_exec_ids", seen)
        ctx.write_data("status", "pending" if pending else "idle")
        return resp

    def terminal_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        if event_type == "terminal.permissions.updated" and "permissions" in inner:
            ctx.set_permissions(inner["permissions"])
            return {"synced": True, "permissions_updated": True}
        if event_type == "terminal.exec.finished":
            exec_id = str(inner.get("exec_id") or inner.get("id") or "").strip()
            seen = ctx.read_data("seen_exec_ids") or []
            if (
                exec_id
                and isinstance(seen, list)
                and exec_id in seen
                and ctx.read_data("status") == "idle"
            ):
                return {"synced": True, "deduped": True}
            ctx.write_data("last_finished", copy.deepcopy(dict(inner)))
            ctx.write_data("status", "idle")
            return {"synced": True}
        if event_type == "approval.requested":
            ctx.write_data("last_approval", copy.deepcopy(dict(inner)))
            ctx.write_data("status", "pending")
            return {"synced": True, "approval_event": event_type}
        if event_type == "approval.decided":
            ctx.write_data("last_approval", copy.deepcopy(dict(inner)))
            decision_val = str(inner.get("decision") or inner.get("status") or "").strip().lower()
            ctx.write_data("status", "active" if decision_val in ("approve", "approved") else "alert")
            return {"synced": True, "approval_event": event_type}
        return {"synced": False, "type": event_type}

    # ------------------------------------------------------------------
    # 7. /App/展示
    # ------------------------------------------------------------------

    def _ensure_showcase_item(ctx: ExecutionContext, item: Mapping[str, Any]) -> str:
        item_id = str(item.get("id") or item.get("item_id") or "").strip()
        if not item_id:
            raise ProgramError("Showcase item requires 'id'", code="invalid_args")
        i_name = _safe_child_name(item_id, "item")
        i_path = f"/App/展示/{i_name}"
        with _lock_for("/App/展示"):
            if not _child_exists(ctx, i_path):
                _call_locked(
                    ctx,
                    "/App/展示",
                    "sync_event",
                    {"event": {"type": "showcase.item.published", "payload": copy.deepcopy(dict(item))}},
                    expected_child_path=i_path,
                )
        return i_path

    def showcase_publish(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        title = str(args.get("title") or "").strip()
        if not title:
            raise ProgramError("展示发布 requires 'title'", code="invalid_args")
        resp = client.showcase_publish(
            title,
            content_type=str(args.get("content_type") or "text/plain"),
            summary=args.get("summary"),
            body=args.get("body"),
            attachment_ids=args.get("attachment_ids"),
            tags=args.get("tags"),
            preview_meta=args.get("preview_meta"),
        )
        item = resp.get("item") if isinstance(resp.get("item"), Mapping) else resp
        item_dict = copy.deepcopy(dict(item))
        item_dict.setdefault("author_id", client.participant_id)
        item_dict.setdefault("kind", "artifact")
        i_path = _ensure_showcase_item(ctx, item_dict)
        return {"item_path": i_path, "item": item_dict}

    def showcase_read(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        item_id = args.get("item_id")
        if item_id:
            resp = client.showcase_get(str(item_id))
            item = resp.get("item") if isinstance(resp.get("item"), Mapping) else resp
            if item.get("kind") == "catalog":
                entries = item.get("entries", [])
                if isinstance(entries, list):
                    _call_locked(ctx, f"/App/展示/{SHOWCASE_CATALOG_NAME}", "更新清单", {"entries": entries})
                return {"catalog": item}
            i_path = _ensure_showcase_item(ctx, item)
            return {"item_path": i_path, "item": item}

        resp = client.showcase_list(
            kind=args.get("kind"),
            author_id=args.get("author_id"),
            tag=args.get("tag"),
            cursor=args.get("cursor"),
            limit=args.get("limit"),
        )
        items = resp.get("items", [])
        if not isinstance(items, list):
            items = []
        catalog_entries: list[dict[str, Any]] = []
        for entry in items:
            if not isinstance(entry, Mapping):
                continue
            if entry.get("kind") == "catalog":
                raw_entries = entry.get("entries")
                if isinstance(raw_entries, list):
                    catalog_entries.extend(copy.deepcopy(raw_entries))
                else:
                    catalog_entries.append(copy.deepcopy(dict(entry)))
            else:
                _ensure_showcase_item(ctx, entry)
        if catalog_entries:
            _call_locked(ctx, f"/App/展示/{SHOWCASE_CATALOG_NAME}", "更新清单", {"entries": catalog_entries})
        return {"items": items}

    def showcase_comment(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        item_id = str(args.get("item_id") or "").strip()
        text = str(args.get("text") or "")
        if not item_id:
            raise ProgramError("展示评论 requires 'item_id'", code="invalid_args")
        resp = client.showcase_comment(item_id, text, reply_to=args.get("reply_to"))
        comment = resp.get("comment") if isinstance(resp.get("comment"), Mapping) else resp
        comment_dict = copy.deepcopy(dict(comment))
        comment_dict.setdefault("author_id", client.participant_id)
        comment_dict.setdefault("text", text)
        i_path = _ensure_showcase_item(ctx, {"id": item_id})
        cid = comment_dict.get("id") or comment_dict.get("comment_id")
        if cid:
            comment_dict["id"] = str(cid)
        exp_c_path = f"{i_path}/{_safe_child_name(f'评论_{cid}', '评论')}" if cid else None
        added = _call_locked(
            ctx,
            i_path,
            "添加评论",
            {"comment": comment_dict},
            expected_child_path=exp_c_path,
        )
        return {
            "item_path": i_path,
            "comment_path": added.get("comment_path") or exp_c_path,
            "comment": added.get("comment", comment_dict),
        }

    def showcase_materialize(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        entry_id = str(args.get("entry_id") or "").strip()
        action = str(args.get("action") or "install").strip()
        if not entry_id:
            raise ProgramError("安装或打开清单项 requires 'entry_id'", code="invalid_args")
        resp = client.showcase_materialize(entry_id, action=action)
        item = resp.get("item") if isinstance(resp.get("item"), Mapping) else resp
        item_dict = copy.deepcopy(dict(item))
        item_dict.setdefault("id", entry_id)
        item_dict["kind"] = "artifact"
        item_dict["materialized_action"] = action
        i_path = _ensure_showcase_item(ctx, item_dict)
        return {"item_path": i_path, "item": item_dict}

    def showcase_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}

        if event_type in ("showcase.item.published", "showcase.catalog.materialized"):
            item_id = str(inner.get("id") or inner.get("item_id") or target.get("id") or "").strip()
            if not item_id:
                return {"synced": False}
            i_name = _safe_child_name(item_id, "item")
            i_path = f"/App/展示/{i_name}"
            data = copy.deepcopy(dict(inner))
            data["id"] = item_id
            data.setdefault("kind", "artifact")
            if event.get("actor_id"):
                data.setdefault("author_id", event["actor_id"])
            if not _child_exists(ctx, i_path):
                ctx.create_child(i_name, data=data, programs=_showcase_item_programs())
            else:
                _call_locked(ctx, i_path, "更新作品", {"item": data})
            return {"synced": True, "item_path": i_path}

        if event_type == "showcase.comment.created":
            item_id = str(inner.get("item_id") or target.get("id") or "").strip()
            if not item_id:
                return {"synced": False}
            i_path = _ensure_showcase_item(ctx, {"id": item_id})
            comment = inner.get("comment") if isinstance(inner.get("comment"), Mapping) else inner
            comment_payload = copy.deepcopy(dict(comment)) if isinstance(comment, Mapping) else {}
            cid = comment_payload.get("id") or comment_payload.get("comment_id")
            if cid:
                comment_payload["id"] = str(cid)
            if event.get("actor_id") and not comment_payload.get("author_id"):
                comment_payload["author_id"] = event["actor_id"]
            exp_c_path = f"{i_path}/{_safe_child_name(f'评论_{cid}', '评论')}" if cid else None
            res = _call_locked(
                ctx,
                i_path,
                "添加评论",
                {"comment": comment_payload},
                expected_child_path=exp_c_path,
            )
            return {"synced": True, "item_path": i_path, "comment_path": res.get("comment_path") or exp_c_path}

        if event_type == "approval.requested":
            ctx.write_data("last_approval", copy.deepcopy(dict(inner)))
            ctx.write_data("status", "pending")
            return {"synced": True, "approval_event": event_type}

        if event_type == "approval.decided":
            ctx.write_data("last_approval", copy.deepcopy(dict(inner)))
            decision_val = str(inner.get("decision") or inner.get("status") or "").strip().lower()
            ctx.write_data("status", "active" if decision_val in ("approve", "approved") else "alert")
            return {"synced": True, "approval_event": event_type}

        return {"synced": False, "type": event_type}

    # ------------------------------------------------------------------
    # 8. /App/任务
    # ------------------------------------------------------------------

    def _sync_task_object(ctx: ExecutionContext, task: Mapping[str, Any]) -> str:
        task_id = str(task.get("id") or task.get("task_id") or "").strip()
        if not task_id:
            raise ProgramError("Task requires 'id'", code="invalid_args")
        t_name = _safe_child_name(task_id, "task")
        t_path = f"/App/任务/{t_name}"
        task_dict = copy.deepcopy(dict(task))
        task_dict["id"] = task_id
        with _lock_for("/App/任务"):
            if not _child_exists(ctx, t_path):
                seed_payload = copy.deepcopy(task_dict)
                seed_payload["_skip_link"] = True
                seed_payload["_authoritative"] = True
                _call_locked(
                    ctx,
                    "/App/任务",
                    "sync_event",
                    {"event": {"type": "tasks.task.created", "payload": seed_payload}},
                    expected_child_path=t_path,
                )
            else:
                _call_locked(ctx, t_path, "更新任务", {"task": task_dict})

            _apply_task_links(ctx, t_path, task_dict)
        return t_path

    def tasks_create(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        title = str(args.get("title") or "").strip()
        if not title:
            raise ProgramError("创建任务 requires 'title'", code="invalid_args")
        resp = client.tasks_create(
            title,
            description=args.get("description"),
            target_ref=args.get("target_ref"),
            assignee_id=args.get("assignee_id"),
            condition=args.get("condition"),
            prerequisites=args.get("prerequisites"),
            reward_spec=args.get("reward_spec"),
            metadata=args.get("metadata"),
        )
        task = resp.get("task") if isinstance(resp.get("task"), Mapping) else resp
        task_dict = copy.deepcopy(dict(task))
        task_dict.setdefault("creator_id", client.participant_id)
        if args.get("target_ref") is not None:
            task_dict.setdefault("target_ref", copy.deepcopy(args["target_ref"]))
        t_path = _sync_task_object(ctx, task_dict)
        return {"task_path": t_path, "task": task_dict}

    def tasks_claim(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        task_id = str(args.get("task_id") or args.get("id") or "").strip()
        if not task_id:
            raise ProgramError("领取 requires 'task_id'", code="invalid_args")
        resp = client.tasks_claim(task_id)
        task = resp.get("task") if isinstance(resp.get("task"), Mapping) else resp
        task_dict = copy.deepcopy(dict(task))
        task_dict["id"] = task_id
        task_dict.setdefault("assignee_id", client.participant_id)
        task_dict.setdefault("status", "claimed")
        t_path = _sync_task_object(ctx, task_dict)
        return {"task_path": t_path, "task": task_dict}

    def tasks_read(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        client = _require_client()
        task_id = args.get("task_id")
        if task_id:
            resp = client.tasks_get(str(task_id))
            task = resp.get("task") if isinstance(resp.get("task"), Mapping) else resp
            t_path = _sync_task_object(ctx, task)
            return {"task_path": t_path, "task": task}
        resp = client.tasks_list(
            status=args.get("status"),
            assignee_id=args.get("assignee_id"),
            creator_id=args.get("creator_id"),
            cursor=args.get("cursor"),
            limit=args.get("limit"),
        )
        items = resp.get("items", resp.get("tasks", []))
        if not isinstance(items, list):
            items = []
        live_names: set[str] = set()
        for task in items:
            if isinstance(task, Mapping):
                tid = str(task.get("id") or task.get("task_id") or "").strip()
                if tid:
                    live_names.add(_safe_child_name(tid, "task"))
                _sync_task_object(ctx, task)
        if bool(args.get("prune", False)):
            pruned: list[str] = []
            try:
                tracked = list(ctx.read_object("/App/任务").data.get("task_names", ()))
            except PathError:
                tracked = []
            for name in tracked:
                if name not in live_names:
                    _call_locked(
                        ctx,
                        "/App/任务",
                        "sync_event",
                        {"event": {"type": "tasks.task.deleted", "payload": {"id": name}}},
                    )
                    pruned.append(name)
            return {"items": items, "pruned": pruned}
        return {"items": items}

    def tasks_sync_event(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
        event = args.get("event") if isinstance(args.get("event"), Mapping) else {}
        event_type = str(event.get("type") or "")
        inner = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        task_id = str(inner.get("id") or inner.get("task_id") or target.get("id") or "").strip()
        if not task_id:
            return {"synced": False}
        t_name = _safe_child_name(task_id, "task")
        t_path = f"/App/任务/{t_name}"

        def _record_task_name(name: str) -> None:
            raw = ctx.read_data("task_names", [])
            names = list(raw) if isinstance(raw, list) else []
            if name not in names:
                names.append(name)
                names.sort()
                ctx.write_data("task_names", names)

        def _forget_task_name(name: str) -> None:
            raw = ctx.read_data("task_names", [])
            names = list(raw) if isinstance(raw, list) else []
            if name in names:
                names = [n for n in names if n != name]
                ctx.write_data("task_names", names)

        def _record_deleted_task_name(name: str) -> None:
            raw = ctx.read_data("deleted_task_names", [])
            names = list(raw) if isinstance(raw, list) else []
            if name not in names:
                names.append(name)
                if len(names) > 512:
                    names = names[-512:]
                ctx.write_data("deleted_task_names", names)

        def _clear_deleted_task_name(name: str) -> None:
            raw = ctx.read_data("deleted_task_names", [])
            names = list(raw) if isinstance(raw, list) else []
            if name in names:
                ctx.write_data("deleted_task_names", [n for n in names if n != name])

        def _is_deleted_task_name(name: str) -> bool:
            raw = ctx.read_data("deleted_task_names", [])
            return isinstance(raw, list) and name in raw

        if event_type == "tasks.task.deleted":
            if _child_exists(ctx, t_path):
                ctx.remove_child(t_name)
            _forget_task_name(t_name)
            _record_deleted_task_name(t_name)
            return {"synced": True, "removed": t_name}

        task_dict = copy.deepcopy(dict(inner))
        skip_link = bool(task_dict.pop("_skip_link", False))
        authoritative = bool(task_dict.pop("_authoritative", False))
        if authoritative:
            _clear_deleted_task_name(t_name)
        elif _is_deleted_task_name(t_name):
            return {"synced": False, "stale_deleted": t_name}
        task_dict["id"] = task_id
        has_links = (task_dict.get("target_ref") is not None) or bool(_iter_extra_target_refs(task_dict))
        if not _child_exists(ctx, t_path):
            if skip_link or not has_links:
                ctx.create_child(t_name, data=task_dict, programs=_task_entry_programs())
                _record_task_name(t_name)
                return {"synced": True, "task_path": t_path}
            seed_payload = copy.deepcopy(task_dict)
            seed_payload["_skip_link"] = True
            _call_locked(
                ctx,
                "/App/任务",
                "sync_event",
                {"event": {"type": "tasks.task.created", "payload": seed_payload}},
                expected_child_path=t_path,
            )
            _apply_task_links(ctx, t_path, task_dict)
            return {"synced": True, "task_path": t_path}

        _call_locked(ctx, t_path, "更新任务", {"task": task_dict})
        if has_links:
            _apply_task_links(ctx, t_path, task_dict)
        return {"synced": True, "task_path": t_path}

    return {
        "app.boot": app_boot,
        "app.on_external_event": app_on_external_event,
        "app.conversation.append_message": conv_append_message,
        "app.conversation.update_meta": conv_update_meta,
        "app.moment_entry.add_comment": moment_add_comment,
        "app.moment_entry.toggle_like": moment_toggle_like,
        "app.moment_entry.update": moment_update,
        "app.calendar_entry.update": calendar_entry_update,
        "app.browser_page.update": browser_page_update,
        "app.browser_sub.update": browser_sub_update,
        "app.showcase_catalog.update": showcase_catalog_update,
        "app.showcase_item.add_comment": showcase_item_add_comment,
        "app.showcase_item.update": showcase_item_update,
        "app.task_entry.update": task_entry_update,
        "app.task_entry.set_target_link": task_entry_set_target_link,
        "app.talk.send_message": talk_send_message,
        "app.talk.read_messages": talk_read_messages,
        "app.talk.sync_event": talk_sync_event,
        "app.group.send_message": group_send_message,
        "app.group.read_messages": group_read_messages,
        "app.group.join": group_join,
        "app.group.leave": group_leave,
        "app.group.sync_event": group_sync_event,
        "app.moments.publish": moments_publish,
        "app.moments.comment": moments_comment,
        "app.moments.like": moments_like,
        "app.moments.read": moments_read,
        "app.moments.sync_event": moments_sync_event,
        "app.calendar.create": calendar_create,
        "app.calendar.update": calendar_update,
        "app.calendar.delete": calendar_delete,
        "app.calendar.read": calendar_read,
        "app.calendar.sync_event": calendar_sync_event,
        "app.browser.open": browser_open,
        "app.browser.search": browser_search,
        "app.browser.read_page": browser_read_page,
        "app.browser.add_subscription": browser_add_subscription,
        "app.browser.remove_subscription": browser_remove_subscription,
        "app.browser.sync_event": browser_sync_event,
        "app.terminal.exec": terminal_exec,
        "app.terminal.sync_event": terminal_sync_event,
        "app.showcase.publish": showcase_publish,
        "app.showcase.read": showcase_read,
        "app.showcase.comment": showcase_comment,
        "app.showcase.materialize": showcase_materialize,
        "app.showcase.sync_event": showcase_sync_event,
        "app.tasks.create": tasks_create,
        "app.tasks.claim": tasks_claim,
        "app.tasks.read": tasks_read,
        "app.tasks.sync_event": tasks_sync_event,
    }

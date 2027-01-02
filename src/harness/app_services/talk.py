"""Capabilities 1 & 2: Unified Talk Service (DM & Group Chat · `/api/talk/*`).

Implements v2 Contract §3.2(1-2) and Product Handbook 1.2 §5:
- Zero hardcoded `"owner"` / `"main"` special-casing; DMs use unordered pair keys.
- Server-persisted per-member thread state (`pinned`, `muted`, `hidden`, `marked_unread`,
  `last_read_msg_id`, `last_read_seq`, `mention_me`, `cleared_before_seq`).
- Single-message recall preserves subsequent history and returns `recalled_text`.
- Per-viewer delete and batch_delete work in both DMs and groups without rewinding history.
- `wake_sleeping: true` and `wake_peer` only set `delivery_priority="urgent"` / emit events;
  they never invoke any Agent runtime internals.
- Seamless read/search/continue integration with `LegacyChatsDbAdapter` (`sessions/chats.db`).
"""

from __future__ import annotations

import base64
import json
import mimetypes
from pathlib import Path
import re
import secrets
from typing import Any

from ..host.acl import AclStore
from ..host.auth import NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit, decode_cursor, encode_cursor
from .events import EventBus
from .legacy_chats import LegacyChatsDbAdapter, make_dm_pair_key

SEND_KINDS: frozenset[str] = frozenset({"text", "sticker", "image", "file", "task_ref"})
MSG_ACTIONS: frozenset[str] = frozenset({"react", "recall", "delete", "forward", "batch_forward", "batch_delete"})
THREAD_ACTIONS: frozenset[str] = frozenset({
    "pin",
    "mute",
    "mark_unread",
    "mark_read",
    "hide",
    "unhide",
    "clear",
    "delete",
    "pat",
    "wake_peer",
    "rename_group",
    "update_members",
    "join_group",
    "leave_group",
})
SEARCH_KINDS: frozenset[str] = frozenset({"all", "image", "file", "link", "task_ref"})
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_IMAGE_EXT_RE = re.compile(r"\.(?:png|jpe?g|gif|webp|bmp|svg|avif|heic|heif)$", re.IGNORECASE)
COMMONS_THREAD_PREFIX = "th_commons_"
_COMMONS_FILE_MAX_BYTES = 512 * 1024
_COMMONS_EXT_KINDS: dict[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".html": "html",
    ".htm": "html",
    ".svg": "image",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".json": "json",
    ".toml": "json",
    ".yaml": "json",
    ".yml": "json",
    ".py": "code",
    ".js": "code",
    ".mjs": "code",
    ".ts": "code",
    ".tsx": "code",
    ".css": "code",
    ".sh": "code",
    ".rs": "code",
    ".go": "code",
    ".c": "code",
    ".cpp": "code",
    ".h": "code",
    ".sql": "code",
}


def commons_slug_from_thread_id(thread_id: str) -> str | None:
    tid = str(thread_id or "").strip()
    if tid.startswith(COMMONS_THREAD_PREFIX) and len(tid) > len(COMMONS_THREAD_PREFIX):
        return tid[len(COMMONS_THREAD_PREFIX):]
    return None


def _is_image_attachment(att: Any) -> bool:
    if not isinstance(att, dict):
        return False
    mime = str(att.get("mime") or att.get("type") or "").strip().lower()
    if mime.startswith("image/"):
        return True
    fname = str(att.get("filename") or att.get("file_name") or att.get("name") or "")
    return bool(_IMAGE_EXT_RE.search(fname))


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _safe_json_loads(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


class TalkService:
    """Unified DM & Group messaging service backed by `platform.sqlite3` + legacy chats."""

    def __init__(
        self,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
        auth=None,
        legacy: LegacyChatsDbAdapter,
    ) -> None:
        self.db = db
        self.events = events
        self.acl = acl
        self.auth = auth
        self.legacy = legacy

    def _get_thread_row(self, conn, thread_id: str):
        row = conn.execute(
            "SELECT * FROM talk_threads WHERE thread_id = ?",
            (str(thread_id),),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"thread {thread_id!r} not found", target=f"thread:{thread_id}")
        return row

    def _require_member(self, conn, thread_id: str, participant_id: str):
        row = conn.execute(
            "SELECT * FROM talk_members WHERE thread_id = ? AND participant_id = ? AND left_at IS NULL",
            (str(thread_id), str(participant_id)),
        ).fetchone()
        if row is None:
            raise PermissionDeniedError(
                f"participant {participant_id!r} is not an active member of thread {thread_id!r}",
                permission="talk.use",
                target=f"thread:{thread_id}",
            )
        return row

    def _active_member_ids(self, conn, thread_id: str) -> list[str]:
        rows = conn.execute(
            "SELECT participant_id FROM talk_members WHERE thread_id = ? AND left_at IS NULL ORDER BY participant_id ASC",
            (str(thread_id),),
        ).fetchall()
        return [str(r["participant_id"]) for r in rows]

    def _reactions_for_messages(self, conn, msg_ids: list[str]) -> dict[str, dict[str, list[str]]]:
        if not msg_ids:
            return {}
        placeholders = ",".join("?" for _ in msg_ids)
        rows = conn.execute(
            f"SELECT msg_id, emoji, participant_id FROM talk_reactions "
            f"WHERE msg_id IN ({placeholders}) ORDER BY created_at ASC",
            msg_ids,
        ).fetchall()
        out: dict[str, dict[str, list[str]]] = {}
        for r in rows:
            mid = str(r["msg_id"])
            emoji = str(r["emoji"])
            pid = str(r["participant_id"])
            users = out.setdefault(mid, {}).setdefault(emoji, [])
            if pid not in users:
                users.append(pid)
        return out

    def _deleted_msg_ids(self, conn, participant_id: str, msg_ids: list[str]) -> set[str]:
        if not msg_ids:
            return set()
        placeholders = ",".join("?" for _ in msg_ids)
        rows = conn.execute(
            f"SELECT msg_id FROM talk_message_deletions WHERE participant_id = ? AND msg_id IN ({placeholders})",
            [str(participant_id), *msg_ids],
        ).fetchall()
        return {str(r["msg_id"]) for r in rows}

    def _format_db_message(self, row, reactions: dict[str, list[str]] | None = None) -> dict[str, Any]:
        recalled = bool(row["recalled"])
        return {
            "msg_seq": int(row["msg_seq"]),
            "id": str(row["msg_id"]),
            "msg_id": str(row["msg_id"]),
            "thread_id": str(row["thread_id"]),
            "sender_id": str(row["sender_id"]),
            "kind": "recalled" if recalled else str(row["kind"]),
            "text": "" if recalled else str(row["text"] or ""),
            "reply_to_id": str(row["reply_to_id"]) if row["reply_to_id"] is not None else None,
            "attachments": [] if recalled else _safe_json_loads(row["attachments_json"], []),
            "sticker_id": None if recalled else (str(row["sticker_id"]) if row["sticker_id"] else None),
            "task_ref": None if recalled else _safe_json_loads(row["task_ref_json"], None),
            "mentions": _safe_json_loads(row["mentions_json"], []),
            "reactions": reactions or {},
            "delivery_priority": str(row["delivery_priority"] or "normal"),
            "recalled": recalled,
            "created_at": float(row["created_at"]),
        }

    def _load_thread_messages_all(self, conn, thread_row, viewer_id: str, cleared_before_seq: int) -> list[dict[str, Any]]:
        thread_id = str(thread_row["thread_id"])
        legacy_msgs: list[dict[str, Any]] = []
        if thread_row["legacy_partner_id"] and thread_row["legacy_chat_id"]:
            legacy_msgs = self.legacy.read_legacy_messages(
                thread_id,
                str(thread_row["legacy_partner_id"]),
                str(thread_row["legacy_chat_id"]),
            )
            if cleared_before_seq > 0:
                legacy_msgs = []

        db_rows = conn.execute(
            "SELECT * FROM talk_messages WHERE thread_id = ? AND msg_seq > ? ORDER BY msg_seq ASC",
            (thread_id, int(cleared_before_seq)),
        ).fetchall()

        all_ids = [m["msg_id"] for m in legacy_msgs] + [str(r["msg_id"]) for r in db_rows]
        deleted = self._deleted_msg_ids(conn, viewer_id, all_ids)
        react_map = self._reactions_for_messages(conn, all_ids)

        merged: list[dict[str, Any]] = []
        for m in legacy_msgs:
            if m["msg_id"] in deleted:
                continue
            extra_react = react_map.get(m["msg_id"]) or {}
            if extra_react:
                combined = {k: list(v) for k, v in (m.get("reactions") or {}).items()}
                for emoji, users in extra_react.items():
                    bucket = combined.setdefault(emoji, [])
                    for u in users:
                        if u not in bucket:
                            bucket.append(u)
                m = {**m, "reactions": combined}
            merged.append(m)

        for r in db_rows:
            mid = str(r["msg_id"])
            if mid in deleted:
                continue
            merged.append(self._format_db_message(r, react_map.get(mid)))
        return merged

    def _format_thread(self, conn, thread_row, member_row, principal: Principal) -> dict[str, Any]:
        viewer_id = principal.participant_id
        thread_id = str(thread_row["thread_id"])
        members = self._active_member_ids(conn, thread_id)
        cleared_before = int(member_row["cleared_before_seq"] or 0)
        last_read_seq = int(member_row["last_read_seq"] or 0)

        unread_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM talk_messages "
            "WHERE thread_id = ? AND msg_seq > ? AND msg_seq > ? AND sender_id != ?",
            (thread_id, last_read_seq, cleared_before, viewer_id),
        ).fetchone()
        unread = int(unread_row["cnt"]) if unread_row is not None else 0
        if bool(member_row["marked_unread"]) and unread == 0:
            unread = 1

        last_row = conn.execute(
            "SELECT * FROM talk_messages WHERE thread_id = ? AND msg_seq > ? "
            "ORDER BY msg_seq DESC LIMIT 1",
            (thread_id, cleared_before),
        ).fetchone()
        last_message = self._format_db_message(last_row) if last_row is not None else None
        if last_message is None and thread_row["legacy_partner_id"] and thread_row["legacy_chat_id"] and cleared_before == 0:
            leg = self.legacy.read_legacy_messages(
                thread_id,
                str(thread_row["legacy_partner_id"]),
                str(thread_row["legacy_chat_id"]),
            )
            if leg:
                last_message = leg[-1]

        thread_type = str(thread_row["thread_type"])
        peer_id = None
        peer_presence = None
        if thread_type == "dm":
            others = [m for m in members if m != viewer_id]
            peer_id = others[0] if others else viewer_id
            peer_presence = self.events.effective_presence(peer_id)

        can_manage = self.acl.can_manage_object("group", thread_id, principal) if thread_type == "group" else False

        return {
            "id": thread_id,
            "thread_id": thread_id,
            "thread_type": thread_type,
            "title": str(thread_row["title"] or ""),
            "creator_id": str(thread_row["creator_id"]),
            "members": members,
            "can_manage": can_manage,
            "peer_id": peer_id,
            "peer_presence": peer_presence,
            "pinned": bool(member_row["pinned"]),
            "muted": bool(member_row["muted"]),
            "hidden": bool(member_row["hidden"]),
            "marked_unread": bool(member_row["marked_unread"]),
            "unread": unread,
            "mention_me": bool(member_row["mention_me"]),
            "last_read_msg_id": str(member_row["last_read_msg_id"]) if member_row["last_read_msg_id"] else None,
            "last_read_seq": last_read_seq,
            "legacy_partner_id": thread_row["legacy_partner_id"],
            "legacy_chat_id": thread_row["legacy_chat_id"],
            "last_message": last_message,
            "updated_ts": float(thread_row["updated_ts"]),
            "created_at": float(thread_row["created_at"]),
        }

    # ── Public API methods ──

    def list_threads(
        self,
        principal: Principal,
        *,
        thread_type: str = "all",
        include_hidden: bool = False,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        _require_cap(principal, "talk.use", "talk:threads")
        self.legacy.sync_legacy_threads()
        ttype = str(thread_type or "all").strip().lower()
        if ttype not in ("all", "dm", "group"):
            raise ValueError("type must be all, dm, or group")
        page_limit = clamp_limit(limit, default=50, maximum=200)
        cur_data = decode_cursor(cursor) or {}
        offset = max(0, int(cur_data.get("offset") or 0))

        with self.db.lock() as conn:
            sql = (
                "SELECT t.*, m.role AS m_role, m.pinned AS m_pinned, m.muted AS m_muted, "
                "m.hidden AS m_hidden, m.marked_unread AS m_marked_unread, "
                "m.last_read_msg_id AS m_last_read_msg_id, m.last_read_seq AS m_last_read_seq, "
                "m.mention_me AS m_mention_me, m.cleared_before_seq AS m_cleared_before_seq "
                "FROM talk_threads t "
                "JOIN talk_members m ON m.thread_id = t.thread_id "
                "WHERE m.participant_id = ? AND m.left_at IS NULL "
            )
            params: list[Any] = [principal.participant_id]
            if ttype != "all":
                sql += "AND t.thread_type = ? "
                params.append(ttype)
            if not include_hidden:
                sql += "AND m.hidden = 0 "
            sql += "ORDER BY m.pinned DESC, t.updated_ts DESC, t.thread_id ASC LIMIT ? OFFSET ?"
            params.extend([page_limit + 1, offset])
            rows = conn.execute(sql, params).fetchall()

            has_more = len(rows) > page_limit
            page_rows = rows[:page_limit]
            items = []
            for r in page_rows:
                member_view = {
                    "role": r["m_role"],
                    "pinned": r["m_pinned"],
                    "muted": r["m_muted"],
                    "hidden": r["m_hidden"],
                    "marked_unread": r["m_marked_unread"],
                    "last_read_msg_id": r["m_last_read_msg_id"],
                    "last_read_seq": r["m_last_read_seq"],
                    "mention_me": r["m_mention_me"],
                    "cleared_before_seq": r["m_cleared_before_seq"],
                }
                items.append(self._format_thread(conn, r, member_view, principal))

        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"items": items, "threads": items, "next_cursor": next_cursor, "has_more": has_more}

    def get_or_create_dm(self, principal: Principal, peer_id: str) -> dict[str, Any]:
        _require_cap(principal, "talk.use", "talk:dm")
        peer = str(peer_id or "").strip()
        if not peer:
            raise ValueError("peer_id is required")
        self.legacy.sync_legacy_threads()
        pair_key = make_dm_pair_key(principal.participant_id, peer)
        now = self.db.now()

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM talk_threads WHERE dm_pair_key = ?",
                (pair_key,),
            ).fetchone()
            if row is None:
                thread_id = f"th_{secrets.token_hex(10)}"
                conn.execute(
                    "INSERT INTO talk_threads "
                    "(thread_id, thread_type, dm_pair_key, title, creator_id, updated_ts, created_at) "
                    "VALUES (?, 'dm', ?, '', ?, ?, ?)",
                    (thread_id, pair_key, principal.participant_id, now, now),
                )
                for member_id in sorted({principal.participant_id, peer}):
                    conn.execute(
                        "INSERT OR IGNORE INTO talk_members "
                        "(thread_id, participant_id, role, joined_at) VALUES (?, ?, 'member', ?)",
                        (thread_id, member_id, now),
                    )
                row = self._get_thread_row(conn, thread_id)
            else:
                thread_id = str(row["thread_id"])
                conn.execute(
                    "INSERT INTO talk_members (thread_id, participant_id, role, hidden, joined_at, left_at) "
                    "VALUES (?, ?, 'member', 0, ?, NULL) "
                    "ON CONFLICT(thread_id, participant_id) DO UPDATE SET hidden = 0, left_at = NULL",
                    (thread_id, principal.participant_id, now),
                )
            member_row = self._require_member(conn, thread_id, principal.participant_id)
            thread = self._format_thread(conn, row, member_row, principal)
        return {"ok": True, "thread": thread}

    def create_group(self, principal: Principal, title: str, members: list[str] | None = None) -> dict[str, Any]:
        _require_cap(principal, "talk.group.create", "talk:create_group")
        clean_title = " ".join(str(title or "").split()).strip()[:160]
        if not clean_title:
            raise ValueError("group title is required")
        member_set = {principal.participant_id}
        for m in (members or []):
            s = str(m or "").strip()
            if s:
                member_set.add(s)
        sorted_members = sorted(member_set)
        now = self.db.now()
        thread_id = f"th_grp_{secrets.token_hex(8)}"
        sys_msg_id = f"m_{secrets.token_hex(10)}"

        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO talk_threads "
                "(thread_id, thread_type, dm_pair_key, title, creator_id, updated_ts, created_at) "
                "VALUES (?, 'group', NULL, ?, ?, ?, ?)",
                (thread_id, clean_title, principal.participant_id, now, now),
            )
            for pid in sorted_members:
                role = "admin" if pid == principal.participant_id else "member"
                conn.execute(
                    "INSERT INTO talk_members (thread_id, participant_id, role, joined_at) VALUES (?, ?, ?, ?)",
                    (thread_id, pid, role, now),
                )
            cur = conn.execute(
                "INSERT INTO talk_messages "
                "(msg_id, thread_id, sender_id, kind, text, delivery_priority, created_at) "
                "VALUES (?, ?, ?, 'system', ?, 'normal', ?)",
                (sys_msg_id, thread_id, principal.participant_id, f"Group created: {clean_title}", now),
            )
            msg_seq = int(cur.lastrowid)
            conn.execute(
                "UPDATE talk_members SET last_read_msg_id = ?, last_read_seq = ? "
                "WHERE thread_id = ? AND participant_id = ?",
                (sys_msg_id, msg_seq, thread_id, principal.participant_id),
            )
            trow = self._get_thread_row(conn, thread_id)
            mrow = self._require_member(conn, thread_id, principal.participant_id)
            thread = self._format_thread(conn, trow, mrow, principal)

        self.acl.set_rule(
            "group",
            thread_id,
            principal.participant_id,
            "manage",
            "allow",
            updated_by=principal.participant_id,
        )
        thread["can_manage"] = self.acl.can_manage_object("group", thread_id, principal)
        self.events.emit(
            "group",
            "group.updated",
            principal.participant_id,
            "group",
            thread_id,
            {"action": "created", "title": clean_title, "members": sorted_members, "thread_type": "group"},
            audience=sorted_members,
        )
        return {"ok": True, "thread": thread}

    def get_messages(
        self,
        principal: Principal,
        thread_id: str,
        *,
        before: str | None = None,
        after: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        _require_cap(principal, "talk.use", f"thread:{thread_id}")
        self.legacy.sync_legacy_threads()
        page_limit = clamp_limit(limit, default=50, maximum=200)

        with self.db.lock() as conn:
            trow = self._get_thread_row(conn, thread_id)
            mrow = self._require_member(conn, thread_id, principal.participant_id)
            all_msgs = self._load_thread_messages_all(
                conn,
                trow,
                principal.participant_id,
                int(mrow["cleared_before_seq"] or 0),
            )

        filtered = all_msgs
        if after is not None and str(after).strip():
            after_s = str(after).strip()
            idx = next((i for i, m in enumerate(filtered) if m["msg_id"] == after_s or str(m["msg_seq"]) == after_s), None)
            if idx is not None:
                filtered = filtered[idx + 1:]
            else:
                try:
                    after_int = int(after_s)
                    filtered = [m for m in filtered if int(m["msg_seq"]) > after_int]
                except ValueError:
                    pass

        if before is not None and str(before).strip():
            before_s = str(before).strip()
            idx = next((i for i, m in enumerate(filtered) if m["msg_id"] == before_s or str(m["msg_seq"]) == before_s), None)
            if idx is not None:
                filtered = filtered[:idx]
            else:
                try:
                    before_int = int(before_s)
                    filtered = [m for m in filtered if int(m["msg_seq"]) < before_int]
                except ValueError:
                    pass

        has_more = len(filtered) > page_limit
        if before is not None and str(before).strip():
            items = filtered[-page_limit:]
            next_cursor = items[0]["msg_id"] if has_more and items else None
        elif after is not None and str(after).strip():
            items = filtered[:page_limit]
            next_cursor = items[-1]["msg_id"] if has_more and items else None
        else:
            items = filtered[-page_limit:]
            next_cursor = items[0]["msg_id"] if has_more and items else None

        return {
            "thread_id": str(thread_id),
            "items": items,
            "messages": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def send_message(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "talk.use", "talk:send")
        self.legacy.sync_legacy_threads()
        thread_id = str(body.get("thread_id") or "").strip()
        if not thread_id:
            raise ValueError("thread_id is required")
        kind = str(body.get("kind") or "text").strip().lower()
        if kind not in SEND_KINDS:
            raise ValueError(f"kind must be one of {sorted(SEND_KINDS)}")

        text = str(body.get("text") or "")
        attachments = body.get("attachments") if isinstance(body.get("attachments"), list) else []
        sticker_id = str(body.get("sticker_id") or "").strip() or None
        task_ref = body.get("task_ref") if isinstance(body.get("task_ref"), dict) else None
        reply_to_id = str(body.get("reply_to_id") or "").strip() or None
        mentions = [str(m).strip() for m in (body.get("mentions") or []) if str(m).strip()]
        wake_sleeping = bool(body.get("wake_sleeping"))
        delivery_priority = "urgent" if wake_sleeping else "normal"

        if kind == "text" and not text.strip() and not attachments:
            raise ValueError("text message requires non-empty text or attachments")
        if kind == "sticker" and not sticker_id:
            raise ValueError("sticker message requires sticker_id")
        if kind == "task_ref" and not task_ref and not text.strip():
            raise ValueError("task_ref message requires task_ref or text")

        now = self.db.now()
        msg_id = f"m_{secrets.token_hex(10)}"

        with self.db.transaction() as conn:
            trow = self._get_thread_row(conn, thread_id)
            self._require_member(conn, thread_id, principal.participant_id)
            members = self._active_member_ids(conn, thread_id)
            cur = conn.execute(
                "INSERT INTO talk_messages "
                "(msg_id, thread_id, sender_id, kind, text, reply_to_id, attachments_json, "
                "sticker_id, task_ref_json, mentions_json, delivery_priority, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    msg_id,
                    thread_id,
                    principal.participant_id,
                    kind,
                    text,
                    reply_to_id,
                    json.dumps(attachments, ensure_ascii=False),
                    sticker_id,
                    json.dumps(task_ref, ensure_ascii=False) if task_ref is not None else None,
                    json.dumps(mentions, ensure_ascii=False),
                    delivery_priority,
                    now,
                ),
            )
            msg_seq = int(cur.lastrowid)
            conn.execute(
                "UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?",
                (now, thread_id),
            )
            # Auto-unhide for all active members on new message.
            conn.execute(
                "UPDATE talk_members SET hidden = 0 WHERE thread_id = ? AND left_at IS NULL",
                (thread_id,),
            )
            # Advance sender's own read cursor.
            conn.execute(
                "UPDATE talk_members SET last_read_msg_id = ?, last_read_seq = ?, marked_unread = 0 "
                "WHERE thread_id = ? AND participant_id = ?",
                (msg_id, msg_seq, thread_id, principal.participant_id),
            )
            for mentioned_id in mentions:
                if mentioned_id != principal.participant_id and mentioned_id in members:
                    conn.execute(
                        "UPDATE talk_members SET mention_me = 1 WHERE thread_id = ? AND participant_id = ?",
                        (thread_id, mentioned_id),
                    )
            msg_row = conn.execute("SELECT * FROM talk_messages WHERE msg_id = ?", (msg_id,)).fetchone()
            msg = self._format_db_message(msg_row)
            thread_type = str(trow["thread_type"])

        cap = "group" if thread_type == "group" else "talk"
        self.events.emit(
            cap,
            "talk.message.created",
            principal.participant_id,
            "thread",
            thread_id,
            {
                "msg_id": msg_id,
                "thread_type": thread_type,
                "kind": kind,
                "text": text[:200],
                "delivery_priority": delivery_priority,
                "mentions": mentions,
            },
            audience=members,
        )
        return {"ok": True, "message": msg}

    def message_action(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "talk.use", "talk:msg_act")
        self.legacy.sync_legacy_threads()
        thread_id = str(body.get("thread_id") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if not thread_id:
            raise ValueError("thread_id is required")
        if action not in MSG_ACTIONS:
            raise ValueError(f"action must be one of {sorted(MSG_ACTIONS)}")

        now = self.db.now()
        with self.db.transaction() as conn:
            trow = self._get_thread_row(conn, thread_id)
            mrow = self._require_member(conn, thread_id, principal.participant_id)
            members = self._active_member_ids(conn, thread_id)
            thread_type = str(trow["thread_type"])
            cap = "group" if thread_type == "group" else "talk"

            if action == "react":
                msg_id = str(body.get("msg_id") or "").strip()
                emoji = str(body.get("emoji") or "").strip()
                if not msg_id or not emoji:
                    raise ValueError("msg_id and emoji are required for react")
                exists = conn.execute(
                    "SELECT 1 FROM talk_reactions WHERE msg_id = ? AND emoji = ? AND participant_id = ?",
                    (msg_id, emoji, principal.participant_id),
                ).fetchone()
                if exists:
                    conn.execute(
                        "DELETE FROM talk_reactions WHERE msg_id = ? AND emoji = ? AND participant_id = ?",
                        (msg_id, emoji, principal.participant_id),
                    )
                    active = False
                else:
                    conn.execute(
                        "INSERT INTO talk_reactions (msg_id, emoji, participant_id, created_at) VALUES (?, ?, ?, ?)",
                        (msg_id, emoji, principal.participant_id, now),
                    )
                    active = True
                reactions = self._reactions_for_messages(conn, [msg_id]).get(msg_id, {})
                result = {"ok": True, "action": "react", "msg_id": msg_id, "emoji": emoji, "active": active, "reactions": reactions}
                ev = (cap, "talk.message.reacted", {"msg_id": msg_id, "emoji": emoji, "active": active, "thread_type": thread_type})

            elif action == "recall":
                msg_id = str(body.get("msg_id") or "").strip()
                if not msg_id:
                    raise ValueError("msg_id is required for recall")
                msg_row = conn.execute(
                    "SELECT * FROM talk_messages WHERE thread_id = ? AND msg_id = ?",
                    (thread_id, msg_id),
                ).fetchone()
                if msg_row is None:
                    raise NotFoundError(f"message {msg_id!r} not found", target=f"message:{msg_id}")
                if str(msg_row["sender_id"]) != principal.participant_id:
                    raise PermissionDeniedError(
                        "only the sender can recall their own message",
                        permission="talk.use",
                        target=f"message:{msg_id}",
                    )
                original_text = str(msg_row["recalled_text"] if msg_row["recalled"] else msg_row["text"] or "")
                conn.execute(
                    "UPDATE talk_messages SET recalled = 1, recalled_text = ?, kind = 'recalled', text = '' "
                    "WHERE msg_id = ?",
                    (original_text, msg_id),
                )
                result = {
                    "ok": True,
                    "action": "recall",
                    "msg_id": msg_id,
                    "recalled": True,
                    "recalled_text": original_text,
                }
                ev = (cap, "talk.message.recalled", {"msg_id": msg_id, "thread_type": thread_type})

            elif action in ("delete", "batch_delete"):
                raw_ids = body.get("msg_ids") if action == "batch_delete" else [body.get("msg_id")]
                if not isinstance(raw_ids, list) or not raw_ids:
                    raise ValueError("msg_id or msg_ids is required")
                clean_ids = [str(x).strip() for x in raw_ids if str(x or "").strip()]
                if not clean_ids:
                    raise ValueError("at least one msg_id is required")
                for mid in clean_ids:
                    conn.execute(
                        "INSERT OR IGNORE INTO talk_message_deletions (msg_id, participant_id, deleted_at) "
                        "VALUES (?, ?, ?)",
                        (mid, principal.participant_id, now),
                    )
                result = {"ok": True, "action": action, "deleted_ids": clean_ids}
                ev = (cap, "talk.message.deleted", {"msg_ids": clean_ids, "thread_type": thread_type})

            else:
                # forward / batch_forward
                target_ids = body.get("target_thread_ids")
                if not isinstance(target_ids, list) or not target_ids:
                    raise ValueError("target_thread_ids is required for forward")
                targets = [str(t).strip() for t in target_ids if str(t or "").strip()]
                mode = str(body.get("mode") or "single").strip().lower()
                if mode not in ("single", "merged"):
                    raise ValueError("mode must be single or merged")
                note = str(body.get("note") or "").strip()

                raw_ids = body.get("msg_ids") if action == "batch_forward" else [body.get("msg_id")]
                if not isinstance(raw_ids, list) or not raw_ids:
                    raise ValueError("msg_id or msg_ids is required for forward")
                wanted_ids = [str(x).strip() for x in raw_ids if str(x or "").strip()]
                all_source = self._load_thread_messages_all(
                    conn, trow, principal.participant_id, int(mrow["cleared_before_seq"] or 0)
                )
                by_id = {m["msg_id"]: m for m in all_source}
                source_msgs = [by_id[mid] for mid in wanted_ids if mid in by_id]
                if not source_msgs:
                    raise NotFoundError("no forwardable source messages found", target=f"thread:{thread_id}")

                forwarded_records: list[dict[str, Any]] = []
                notify_list: list[tuple[str, str, list[str], dict[str, Any]]] = []
                for tid in targets:
                    tt = self._get_thread_row(conn, tid)
                    self._require_member(conn, tid, principal.participant_id)
                    tmembers = self._active_member_ids(conn, tid)
                    tcap = "group" if str(tt["thread_type"]) == "group" else "talk"
                    if mode == "merged":
                        lines = [f"{m['sender_id']}: {m['text']}" for m in source_msgs]
                        merged_text = "\n".join(lines)
                        f_id = f"m_{secrets.token_hex(10)}"
                        conn.execute(
                            "INSERT INTO talk_messages (msg_id, thread_id, sender_id, kind, text, delivery_priority, created_at) "
                            "VALUES (?, ?, ?, 'text', ?, 'normal', ?)",
                            (f_id, tid, principal.participant_id, merged_text, now),
                        )
                        conn.execute("UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?", (now, tid))
                        conn.execute("UPDATE talk_members SET hidden = 0 WHERE thread_id = ? AND left_at IS NULL", (tid,))
                        forwarded_records.append({"thread_id": tid, "msg_id": f_id})
                        notify_list.append((tcap, tid, tmembers, {"msg_id": f_id, "thread_type": str(tt["thread_type"]), "kind": "text", "forwarded": True}))
                    else:
                        for sm in source_msgs:
                            f_id = f"m_{secrets.token_hex(10)}"
                            f_kind = sm["kind"] if sm["kind"] in SEND_KINDS else "text"
                            conn.execute(
                                "INSERT INTO talk_messages "
                                "(msg_id, thread_id, sender_id, kind, text, attachments_json, sticker_id, task_ref_json, delivery_priority, created_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'normal', ?)",
                                (
                                    f_id,
                                    tid,
                                    principal.participant_id,
                                    f_kind,
                                    sm["text"],
                                    json.dumps(sm.get("attachments") or [], ensure_ascii=False),
                                    sm.get("sticker_id"),
                                    json.dumps(sm.get("task_ref"), ensure_ascii=False) if sm.get("task_ref") else None,
                                    now,
                                ),
                            )
                            forwarded_records.append({"thread_id": tid, "msg_id": f_id})
                            notify_list.append((tcap, tid, tmembers, {"msg_id": f_id, "thread_type": str(tt["thread_type"]), "kind": f_kind, "forwarded": True}))
                        conn.execute("UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?", (now, tid))
                        conn.execute("UPDATE talk_members SET hidden = 0 WHERE thread_id = ? AND left_at IS NULL", (tid,))
                    if note:
                        n_id = f"m_{secrets.token_hex(10)}"
                        conn.execute(
                            "INSERT INTO talk_messages (msg_id, thread_id, sender_id, kind, text, delivery_priority, created_at) "
                            "VALUES (?, ?, ?, 'text', ?, 'normal', ?)",
                            (n_id, tid, principal.participant_id, note, now),
                        )
                        forwarded_records.append({"thread_id": tid, "msg_id": n_id})
                        notify_list.append((tcap, tid, tmembers, {"msg_id": n_id, "thread_type": str(tt["thread_type"]), "kind": "text"}))
                result = {"ok": True, "action": action, "forwarded": forwarded_records}
                ev = None

        if action in ("forward", "batch_forward"):
            for tcap, tid, tmembers, payload in notify_list:
                self.events.emit(tcap, "talk.message.created", principal.participant_id, "thread", tid, payload, audience=tmembers)
        elif ev is not None:
            ecap, etype, epayload = ev
            aud = [principal.participant_id] if action in ("delete", "batch_delete") else members
            self.events.emit(ecap, etype, principal.participant_id, "thread", thread_id, epayload, audience=aud)
        return result

    def thread_action(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "talk.use", "talk:thread_act")
        self.legacy.sync_legacy_threads()
        thread_id = str(body.get("thread_id") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if not thread_id:
            raise ValueError("thread_id is required")
        if action not in THREAD_ACTIONS:
            raise ValueError(f"action must be one of {sorted(THREAD_ACTIONS)}")

        now = self.db.now()
        event_to_emit: tuple[str, str, str, str, dict[str, Any], list[str]] | None = None

        with self.db.transaction() as conn:
            trow = self._get_thread_row(conn, thread_id)
            thread_type = str(trow["thread_type"])
            cap = "group" if thread_type == "group" else "talk"

            if action == "join_group":
                if thread_type != "group":
                    raise ValueError("join_group is only valid for group threads")
                self.acl.enforce("group", thread_id, principal, "join", default="allow")
                conn.execute(
                    "INSERT INTO talk_members (thread_id, participant_id, role, hidden, joined_at, left_at) "
                    "VALUES (?, ?, 'member', 0, ?, NULL) "
                    "ON CONFLICT(thread_id, participant_id) DO UPDATE SET hidden = 0, left_at = NULL",
                    (thread_id, principal.participant_id, now),
                )
                members = self._active_member_ids(conn, thread_id)
                mrow = self._require_member(conn, thread_id, principal.participant_id)
                thread = self._format_thread(conn, trow, mrow, principal)
                event_to_emit = ("group", "group.member.joined", "group", thread_id, {"participant_id": principal.participant_id, "thread_type": "group"}, members)
            elif action == "leave_group":
                if thread_type != "group":
                    raise ValueError("leave_group is only valid for group threads")
                self._require_member(conn, thread_id, principal.participant_id)
                prev_members = self._active_member_ids(conn, thread_id)
                conn.execute(
                    "UPDATE talk_members SET left_at = ? WHERE thread_id = ? AND participant_id = ?",
                    (now, thread_id, principal.participant_id),
                )
                thread = None
                event_to_emit = ("group", "group.member.left", "group", thread_id, {"participant_id": principal.participant_id, "thread_type": "group"}, prev_members)
            else:
                mrow = self._require_member(conn, thread_id, principal.participant_id)
                members = self._active_member_ids(conn, thread_id)

                if action == "pin":
                    val = int(bool(body["value"])) if "value" in body else (0 if mrow["pinned"] else 1)
                    conn.execute(
                        "UPDATE talk_members SET pinned = ? WHERE thread_id = ? AND participant_id = ?",
                        (val, thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "pin", "pinned": bool(val)}, [principal.participant_id])
                elif action == "mute":
                    val = int(bool(body["value"])) if "value" in body else (0 if mrow["muted"] else 1)
                    conn.execute(
                        "UPDATE talk_members SET muted = ? WHERE thread_id = ? AND participant_id = ?",
                        (val, thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "mute", "muted": bool(val)}, [principal.participant_id])
                elif action == "mark_unread":
                    conn.execute(
                        "UPDATE talk_members SET marked_unread = 1 WHERE thread_id = ? AND participant_id = ?",
                        (thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "mark_unread"}, [principal.participant_id])
                elif action == "mark_read":
                    last = conn.execute(
                        "SELECT msg_id, msg_seq FROM talk_messages WHERE thread_id = ? ORDER BY msg_seq DESC LIMIT 1",
                        (thread_id,),
                    ).fetchone()
                    last_id = str(last["msg_id"]) if last else mrow["last_read_msg_id"]
                    last_seq = int(last["msg_seq"]) if last else int(mrow["last_read_seq"] or 0)
                    conn.execute(
                        "UPDATE talk_members SET marked_unread = 0, mention_me = 0, last_read_msg_id = ?, last_read_seq = ? "
                        "WHERE thread_id = ? AND participant_id = ?",
                        (last_id, last_seq, thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "mark_read"}, [principal.participant_id])
                elif action == "hide":
                    conn.execute(
                        "UPDATE talk_members SET hidden = 1 WHERE thread_id = ? AND participant_id = ?",
                        (thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "hide"}, [principal.participant_id])
                elif action == "unhide":
                    conn.execute(
                        "UPDATE talk_members SET hidden = 0 WHERE thread_id = ? AND participant_id = ?",
                        (thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "unhide"}, [principal.participant_id])
                elif action == "clear":
                    last = conn.execute(
                        "SELECT COALESCE(MAX(msg_seq), 0) AS s FROM talk_messages WHERE thread_id = ?",
                        (thread_id,),
                    ).fetchone()
                    max_seq = max(1, int(last["s"]) if last else 0)
                    conn.execute(
                        "UPDATE talk_members SET cleared_before_seq = ?, marked_unread = 0, mention_me = 0 "
                        "WHERE thread_id = ? AND participant_id = ?",
                        (max_seq, thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "clear"}, [principal.participant_id])
                elif action == "delete":
                    last = conn.execute(
                        "SELECT COALESCE(MAX(msg_seq), 0) AS s FROM talk_messages WHERE thread_id = ?",
                        (thread_id,),
                    ).fetchone()
                    max_seq = max(1, int(last["s"]) if last else 0)
                    conn.execute(
                        "UPDATE talk_members SET hidden = 1, cleared_before_seq = ?, marked_unread = 0, mention_me = 0 "
                        "WHERE thread_id = ? AND participant_id = ?",
                        (max_seq, thread_id, principal.participant_id),
                    )
                    event_to_emit = (cap, "talk.thread.updated", "thread", thread_id, {"action": "delete"}, [principal.participant_id])
                elif action == "pat":
                    target_peer = str(body.get("char_id") or body.get("target_id") or "").strip()
                    if not target_peer:
                        others = [m for m in members if m != principal.participant_id]
                        target_peer = others[0] if others else principal.participant_id
                    pat_id = f"m_{secrets.token_hex(10)}"
                    pat_text = f"{principal.participant_id} patted {target_peer}"
                    conn.execute(
                        "INSERT INTO talk_messages (msg_id, thread_id, sender_id, kind, text, delivery_priority, created_at) "
                        "VALUES (?, ?, ?, 'system', ?, 'normal', ?)",
                        (pat_id, thread_id, principal.participant_id, pat_text, now),
                    )
                    conn.execute("UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?", (now, thread_id))
                    event_to_emit = (cap, "talk.peer.patted", "thread", thread_id, {"msg_id": pat_id, "target_id": target_peer, "thread_type": thread_type}, members)
                elif action == "wake_peer":
                    target_peer = str(body.get("char_id") or body.get("target_id") or "").strip()
                    if not target_peer:
                        others = [m for m in members if m != principal.participant_id]
                        target_peer = others[0] if others else principal.participant_id
                    event_to_emit = (
                        cap,
                        "talk.peer.nudged",
                        "thread",
                        thread_id,
                        {"target_id": target_peer, "delivery_priority": "urgent", "thread_type": thread_type},
                        members,
                    )
                elif action == "rename_group":
                    if thread_type != "group":
                        raise ValueError("rename_group is only valid for group threads")
                    if not self.acl.can_manage_object("group", thread_id, principal):
                        raise PermissionDeniedError(
                            f"not authorized to rename group {thread_id!r}",
                            permission="group.manage",
                            target=f"group:{thread_id}",
                        )
                    new_title = " ".join(str(body.get("title") or "").split()).strip()[:160]
                    if not new_title:
                        raise ValueError("title is required for rename_group")
                    conn.execute(
                        "UPDATE talk_threads SET title = ?, updated_ts = ? WHERE thread_id = ?",
                        (new_title, now, thread_id),
                    )
                    event_to_emit = ("group", "group.updated", "group", thread_id, {"action": "rename_group", "title": new_title, "thread_type": "group"}, members)
                elif action == "update_members":
                    if thread_type != "group":
                        raise ValueError("update_members is only valid for group threads")
                    if not self.acl.can_manage_object("group", thread_id, principal):
                        raise PermissionDeniedError(
                            f"not authorized to update members of group {thread_id!r}",
                            permission="group.manage",
                            target=f"group:{thread_id}",
                        )
                    raw_members = body.get("members")
                    if not isinstance(raw_members, list):
                        raise ValueError("members list is required for update_members")
                    desired = {str(m).strip() for m in raw_members if str(m or "").strip()}
                    desired.add(principal.participant_id)
                    current = set(members)
                    for added in sorted(desired - current):
                        conn.execute(
                            "INSERT INTO talk_members (thread_id, participant_id, role, hidden, joined_at, left_at) "
                            "VALUES (?, ?, 'member', 0, ?, NULL) "
                            "ON CONFLICT(thread_id, participant_id) DO UPDATE SET hidden = 0, left_at = NULL",
                            (thread_id, added, now),
                        )
                    for removed in sorted(current - desired):
                        conn.execute(
                            "UPDATE talk_members SET left_at = ? WHERE thread_id = ? AND participant_id = ?",
                            (now, thread_id, removed),
                        )
                    conn.execute("UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?", (now, thread_id))
                    audience = sorted(current | desired)
                    event_to_emit = ("group", "group.updated", "group", thread_id, {"action": "update_members", "members": sorted(desired), "thread_type": "group"}, audience)

                trow2 = self._get_thread_row(conn, thread_id)
                mrow2 = self._require_member(conn, thread_id, principal.participant_id)
                thread = self._format_thread(conn, trow2, mrow2, principal)

        if event_to_emit is not None:
            ecap, etype, tkind, tid, epayload, aud = event_to_emit
            self.events.emit(ecap, etype, principal.participant_id, tkind, tid, epayload, audience=aud)

        return {"ok": True, "action": action, "thread_id": thread_id, "thread": thread}

    def mark_read(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "talk.use", "talk:read")
        self.legacy.sync_legacy_threads()
        mark_all = bool(body.get("all"))
        thread_id = str(body.get("thread_id") or "").strip()
        if not mark_all and not thread_id:
            raise ValueError("thread_id or all=true is required")

        updated_threads: list[str] = []
        with self.db.transaction() as conn:
            if mark_all:
                rows = conn.execute(
                    "SELECT thread_id FROM talk_members WHERE participant_id = ? AND left_at IS NULL",
                    (principal.participant_id,),
                ).fetchall()
                tids = [str(r["thread_id"]) for r in rows]
            else:
                self._get_thread_row(conn, thread_id)
                self._require_member(conn, thread_id, principal.participant_id)
                tids = [thread_id]

            for tid in tids:
                last = conn.execute(
                    "SELECT msg_id, msg_seq FROM talk_messages WHERE thread_id = ? ORDER BY msg_seq DESC LIMIT 1",
                    (tid,),
                ).fetchone()
                last_id = str(last["msg_id"]) if last else None
                last_seq = int(last["msg_seq"]) if last else 0
                conn.execute(
                    "UPDATE talk_members SET marked_unread = 0, mention_me = 0, "
                    "last_read_msg_id = COALESCE(?, last_read_msg_id), "
                    "last_read_seq = MAX(last_read_seq, ?) "
                    "WHERE thread_id = ? AND participant_id = ?",
                    (last_id, last_seq, tid, principal.participant_id),
                )
                updated_threads.append(tid)
        return {"ok": True, "updated_threads": updated_threads}

    def search_messages(
        self,
        principal: Principal,
        thread_id: str,
        *,
        q: str = "",
        kind: str = "all",
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        _require_cap(principal, "talk.use", f"thread:{thread_id}")
        self.legacy.sync_legacy_threads()
        k = str(kind or "all").strip().lower()
        if k not in SEARCH_KINDS:
            raise ValueError(f"kind must be one of {sorted(SEARCH_KINDS)}")
        needle = str(q or "").strip().casefold()
        page_limit = clamp_limit(limit, default=50, maximum=200)
        cur_data = decode_cursor(cursor) or {}
        offset = max(0, int(cur_data.get("offset") or 0))

        with self.db.lock() as conn:
            trow = self._get_thread_row(conn, thread_id)
            mrow = self._require_member(conn, thread_id, principal.participant_id)
            all_msgs = self._load_thread_messages_all(
                conn, trow, principal.participant_id, int(mrow["cleared_before_seq"] or 0)
            )

        matches: list[dict[str, Any]] = []
        for m in reversed(all_msgs):
            if m.get("recalled"):
                continue
            mkind = str(m.get("kind") or "text")
            text = str(m.get("text") or "")
            atts = m.get("attachments") or []
            if k == "image" and mkind != "image" and not any(_is_image_attachment(a) for a in atts):
                continue
            if k == "file" and mkind != "file" and not any(isinstance(a, dict) and not _is_image_attachment(a) for a in atts):
                continue
            if k == "link" and not _URL_RE.search(text):
                continue
            if k == "task_ref" and mkind != "task_ref" and not m.get("task_ref"):
                continue
            if needle:
                hay = text.casefold()
                att_names = " ".join(
                    str(a.get("filename") or a.get("file_name") or a.get("name") or "")
                    for a in atts
                    if isinstance(a, dict)
                ).casefold()
                tref = m.get("task_ref") if isinstance(m.get("task_ref"), dict) else {}
                task_label = f"{tref.get('label') or ''} {tref.get('title') or ''}".casefold()
                if needle not in hay and needle not in att_names and needle not in task_label:
                    continue
            matches.append({
                "msg_id": m["msg_id"],
                "thread_id": thread_id,
                "sender_id": m["sender_id"],
                "kind": mkind,
                "text": text,
                "snippet": text[:200],
                "attachments": atts,
                "task_ref": m.get("task_ref"),
                "created_at": m["created_at"],
            })

        page = matches[offset:offset + page_limit]
        has_more = offset + page_limit < len(matches)
        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"thread_id": thread_id, "items": page, "next_cursor": next_cursor, "has_more": has_more}

    def can_view_message(self, principal: Principal, msg_id: str) -> dict[str, Any] | None:
        """Return message dict if `principal` is an active member of its thread, else None."""
        self.legacy.sync_legacy_threads()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM talk_messages WHERE msg_id = ?", (str(msg_id),)).fetchone()
            if row is None:
                return None
            tid = str(row["thread_id"])
            mrow = conn.execute(
                "SELECT 1 FROM talk_members WHERE thread_id = ? AND participant_id = ? AND left_at IS NULL",
                (tid, principal.participant_id),
            ).fetchone()
            if mrow is None:
                return None
            return self._format_db_message(row)

    # ── Live Commons <-> Talk sync & Commons shared files ──

    def ingest_commons_room(
        self,
        *,
        room_slug: str,
        title: str = "",
        creator_id: str = "",
        members: list[str] | None = None,
        created_at: float | None = None,
        emit_event: bool = True,
        action: str = "synced",
    ) -> dict[str, Any]:
        """Ensure a Commons room is projected as a `th_commons_<slug>` Talk group thread."""
        slug = str(room_slug or "").strip()
        if not slug:
            raise ValueError("room_slug is required")
        thread_id = f"{COMMONS_THREAD_PREFIX}{slug}"
        clean_title = str(title or slug).strip()[:160] or slug
        now = float(created_at) if created_at is not None else self.db.now()
        creator = str(creator_id or self.legacy.bootstrap_admin_id).strip() or self.legacy.bootstrap_admin_id
        member_list = sorted({str(m).strip() for m in (members or []) if str(m or "").strip()} | {creator})

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT thread_id, title FROM talk_threads WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO talk_threads "
                    "(thread_id, thread_type, dm_pair_key, title, creator_id, updated_ts, created_at) "
                    "VALUES (?, 'group', NULL, ?, ?, ?, ?)",
                    (thread_id, clean_title, creator, now, now),
                )
            elif clean_title and str(existing["title"] or "") != clean_title and action in ("renamed", "created"):
                conn.execute(
                    "UPDATE talk_threads SET title = ?, updated_ts = MAX(updated_ts, ?) WHERE thread_id = ?",
                    (clean_title, now, thread_id),
                )
            for pid in member_list:
                role = "admin" if pid == creator else "member"
                conn.execute(
                    "INSERT OR IGNORE INTO talk_members "
                    "(thread_id, participant_id, role, joined_at) VALUES (?, ?, ?, ?)",
                    (thread_id, pid, role, now),
                )
            active_members = self._active_member_ids(conn, thread_id)

        if emit_event:
            self.events.emit(
                "group",
                "group.updated",
                creator,
                "group",
                thread_id,
                {
                    "action": action,
                    "title": clean_title,
                    "members": active_members,
                    "thread_type": "group",
                    "source": "commons",
                    "commons_room": slug,
                },
                audience=active_members,
            )
        return {"thread_id": thread_id, "title": clean_title, "members": active_members}

    def ingest_commons_message(
        self,
        *,
        room_slug: str,
        room_title: str = "",
        commons_msg_id: str,
        sender_id: str,
        text: str,
        created_at: float | None = None,
        mentions: list[str] | None = None,
        reply_to_id: str | None = None,
        members: list[str] | None = None,
        creator_id: str = "",
    ) -> dict[str, Any] | None:
        """Persist a live Commons room message into `th_commons_<slug>` and emit `talk.message.created`."""
        slug = str(room_slug or "").strip()
        raw_mid = str(commons_msg_id or "").strip()
        sender = str(sender_id or "").strip()
        body = str(text or "")
        if not slug or not raw_mid or not sender or not body.strip():
            return None
        thread_id = f"{COMMONS_THREAD_PREFIX}{slug}"
        msg_id = f"m_commons_{slug}_{raw_mid}"
        now = float(created_at) if created_at is not None else self.db.now()
        clean_title = str(room_title or slug).strip()[:160] or slug
        creator = str(creator_id or self.legacy.bootstrap_admin_id).strip() or self.legacy.bootstrap_admin_id
        norm_mentions = [str(m).strip() for m in (mentions or []) if str(m or "").strip()]
        member_list = sorted({str(m).strip() for m in (members or []) if str(m or "").strip()} | {sender, creator})

        with self.db.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO talk_threads "
                "(thread_id, thread_type, dm_pair_key, title, creator_id, updated_ts, created_at) "
                "VALUES (?, 'group', NULL, ?, ?, ?, ?)",
                (thread_id, clean_title, creator, now, now),
            )
            for pid in member_list:
                role = "admin" if pid == creator else "member"
                conn.execute(
                    "INSERT OR IGNORE INTO talk_members "
                    "(thread_id, participant_id, role, joined_at) VALUES (?, ?, ?, ?)",
                    (thread_id, pid, role, now),
                )
            cur = conn.execute(
                "INSERT OR IGNORE INTO talk_messages "
                "(msg_id, thread_id, sender_id, kind, text, reply_to_id, mentions_json, delivery_priority, created_at) "
                "VALUES (?, ?, ?, 'text', ?, ?, ?, 'normal', ?)",
                (
                    msg_id,
                    thread_id,
                    sender,
                    body,
                    str(reply_to_id).strip() if reply_to_id else None,
                    json.dumps(norm_mentions, ensure_ascii=False),
                    now,
                ),
            )
            if cur.rowcount == 0:
                return None
            msg_seq = int(cur.lastrowid)
            conn.execute(
                "UPDATE talk_threads SET updated_ts = MAX(updated_ts, ?) WHERE thread_id = ?",
                (now, thread_id),
            )
            conn.execute(
                "UPDATE talk_members SET hidden = 0 WHERE thread_id = ? AND left_at IS NULL",
                (thread_id,),
            )
            conn.execute(
                "UPDATE talk_members SET last_read_msg_id = ?, last_read_seq = MAX(last_read_seq, ?), marked_unread = 0 "
                "WHERE thread_id = ? AND participant_id = ?",
                (msg_id, msg_seq, thread_id, sender),
            )
            active_members = self._active_member_ids(conn, thread_id)
            for ment in norm_mentions:
                if ment.lower() == "all":
                    conn.execute(
                        "UPDATE talk_members SET mention_me = 1 "
                        "WHERE thread_id = ? AND participant_id != ? AND left_at IS NULL",
                        (thread_id, sender),
                    )
                elif ment != sender and ment in active_members:
                    conn.execute(
                        "UPDATE talk_members SET mention_me = 1 "
                        "WHERE thread_id = ? AND participant_id = ? AND left_at IS NULL",
                        (thread_id, ment),
                    )
            msg_row = conn.execute("SELECT * FROM talk_messages WHERE msg_id = ?", (msg_id,)).fetchone()
            msg = self._format_db_message(msg_row)

        self.events.emit(
            "group",
            "talk.message.created",
            sender,
            "thread",
            thread_id,
            {
                "msg_id": msg_id,
                "thread_type": "group",
                "kind": "text",
                "text": body[:200],
                "delivery_priority": "normal",
                "mentions": norm_mentions,
                "source": "commons",
                "commons_room": slug,
                "commons_msg_id": raw_mid,
            },
            audience=active_members,
        )
        return msg

    def ingest_commons_reaction(
        self,
        *,
        room_slug: str,
        target_msg_id: str,
        emoji: str,
        sender_id: str,
        active: bool,
        created_at: float | None = None,
    ) -> None:
        """Mirror a live Commons reaction change into `talk_reactions` and emit `talk.message.reacted`."""
        slug = str(room_slug or "").strip()
        mid = str(target_msg_id or "").strip()
        tok = str(emoji or "").strip()
        sender = str(sender_id or "").strip()
        if not slug or not mid or not tok or not sender:
            return
        thread_id = f"{COMMONS_THREAD_PREFIX}{slug}"
        now = float(created_at) if created_at is not None else self.db.now()
        with self.db.transaction() as conn:
            trow = conn.execute("SELECT 1 FROM talk_threads WHERE thread_id = ?", (thread_id,)).fetchone()
            if trow is None:
                return
            if active:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO talk_reactions (msg_id, emoji, participant_id, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (mid, tok, sender, now),
                )
                changed = cur.rowcount > 0
            else:
                cur = conn.execute(
                    "DELETE FROM talk_reactions WHERE msg_id = ? AND emoji = ? AND participant_id = ?",
                    (mid, tok, sender),
                )
                changed = cur.rowcount > 0
            if not changed:
                return
            members = self._active_member_ids(conn, thread_id)
        self.events.emit(
            "group",
            "talk.message.reacted",
            sender,
            "thread",
            thread_id,
            {
                "msg_id": mid,
                "emoji": tok,
                "active": bool(active),
                "thread_type": "group",
                "source": "commons",
                "commons_room": slug,
            },
            audience=members,
        )

    @staticmethod
    def _commons_file_kind_and_mime(path: Path) -> tuple[str, str]:
        ext = path.suffix.lower()
        kind = _COMMONS_EXT_KINDS.get(ext, "text")
        mime, _ = mimetypes.guess_type(path.name)
        if ext in (".md", ".markdown"):
            mime = "text/markdown"
        return kind, mime or "text/plain"

    def _load_commons_files_meta(self, files_dir: Path) -> dict[str, dict[str, Any]]:
        meta_path = files_dir.parent / "files.json"
        if not meta_path.is_file():
            return {}
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def list_thread_files(
        self,
        principal: Principal,
        thread_id: str,
        *,
        prefix: str = "",
    ) -> dict[str, Any]:
        """List shared Commons files for a `th_commons_*` group thread."""
        _require_cap(principal, "talk.use", f"thread:{thread_id}")
        self.legacy.sync_legacy_threads()
        with self.db.lock() as conn:
            self._get_thread_row(conn, thread_id)
            self._require_member(conn, thread_id, principal.participant_id)
        slug = commons_slug_from_thread_id(thread_id)
        if not slug:
            return {"thread_id": str(thread_id), "commons_room": None, "files": []}
        files_dir = self.legacy.commons_files_dir()
        if not files_dir.is_dir():
            return {"thread_id": str(thread_id), "commons_room": slug, "files": []}
        clean_prefix = str(prefix or "").strip().replace("\\", "/").strip("/")
        files_meta = self._load_commons_files_meta(files_dir)
        base = files_dir.resolve()
        out: list[dict[str, Any]] = []
        for p in files_dir.rglob("*"):
            if not p.is_file() or p.is_symlink():
                continue
            try:
                rel = p.resolve().relative_to(base).as_posix()
                st = p.stat()
            except (OSError, ValueError):
                continue
            if clean_prefix and not (rel == clean_prefix or rel.startswith(clean_prefix + "/")):
                continue
            meta = files_meta.get(rel) or {}
            kind, mime = self._commons_file_kind_and_mime(p)
            parent_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
            out.append({
                "path": rel,
                "name": p.name,
                "dir": parent_dir,
                "size": int(st.st_size),
                "updated": float(meta.get("updated") or st.st_mtime),
                "kind": kind,
                "mime": mime,
                "author": str(meta.get("author") or ""),
                "author_name": str(meta.get("author_name") or meta.get("author") or ""),
            })
        out.sort(key=lambda r: (-float(r["updated"]), r["path"]))
        return {"thread_id": str(thread_id), "commons_room": slug, "files": out}

    def read_thread_file(
        self,
        principal: Principal,
        thread_id: str,
        rel_path: str,
    ) -> dict[str, Any]:
        """Read one shared Commons file for a `th_commons_*` group thread (sandboxed)."""
        _require_cap(principal, "talk.use", f"thread:{thread_id}")
        self.legacy.sync_legacy_threads()
        with self.db.lock() as conn:
            self._get_thread_row(conn, thread_id)
            self._require_member(conn, thread_id, principal.participant_id)
        slug = commons_slug_from_thread_id(thread_id)
        if not slug:
            raise NotFoundError(f"thread {thread_id!r} has no shared Commons files", target=f"thread:{thread_id}")
        raw = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
        if not raw or "\x00" in raw or ":" in raw:
            raise ValueError("shared file path must be a clean relative path")
        parts = [p for p in raw.split("/") if p]
        if not parts or any(p in (".", "..") or any(ord(ch) < 32 for ch in p) for p in parts):
            raise ValueError(f"invalid shared file path {rel_path!r}")
        rel = "/".join(parts)
        files_dir = self.legacy.commons_files_dir()
        base = files_dir.resolve()
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            raise PermissionDeniedError("invalid shared file path", target=f"thread:{thread_id}") from None
        if not target.is_file() or target.is_symlink():
            raise NotFoundError(f"shared file not found: {rel}", target=f"file:{rel}")
        st = target.stat()
        if st.st_size > _COMMONS_FILE_MAX_BYTES:
            raise ValueError(f"shared file exceeds {_COMMONS_FILE_MAX_BYTES} bytes limit")
        files_meta = self._load_commons_files_meta(files_dir)
        meta = files_meta.get(rel) or {}
        kind, mime = self._commons_file_kind_and_mime(target)
        raw_bytes = target.read_bytes()
        row: dict[str, Any] = {
            "path": rel,
            "name": target.name,
            "size": len(raw_bytes),
            "updated": float(meta.get("updated") or st.st_mtime),
            "kind": kind,
            "mime": mime,
            "author": str(meta.get("author") or ""),
            "author_name": str(meta.get("author_name") or meta.get("author") or ""),
        }
        if kind == "image" and target.suffix.lower() != ".svg":
            row["content_b64"] = base64.b64encode(raw_bytes).decode("ascii")
        else:
            row["content"] = raw_bytes.decode("utf-8", errors="replace")
        return {"thread_id": str(thread_id), "commons_room": slug, "file": row}

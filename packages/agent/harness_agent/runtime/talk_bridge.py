"""Event-driven live reply bridge between Platform Talk (`/api/talk/*`) and resident Agent Lives.

Listens on `server.platform.events` for `talk.message.created` events, resolves which local
partner identities should answer (DM peer or group participants), runs their turn through
their serialized internal `"talk"` chat in `Life`, emits live `talk.typing` indicators, and
posts the resulting reply back via `platform.talk.send_message(...)`.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json
import logging
import re
import threading
from typing import Any

from harness.host.auth import DEFAULT_PARTICIPANT_PERMISSIONS, Principal
from harness_agent.memory import state
from harness_agent.places.chats import MAIN

_LOG = logging.getLogger(__name__)
_MAX_SEEN_MSGS = 2048
_MAX_GROUP_FANOUT = 4
_SAFE_CHAT_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def talk_chat_id(thread_id: str) -> str:
    """Return a valid `state.identifier`-safe internal chat id for a platform Talk thread."""
    raw = str(thread_id or "").strip()
    cleaned = _SAFE_CHAT_ID_RE.sub("_", raw).strip("_")
    candidate = f"talk_{cleaned}" if cleaned else "talk_thread"
    if len(candidate) <= 64 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", candidate):
        return candidate
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"talk_{digest}"


def _active_local_identities() -> dict[str, dict[str, Any]]:
    """Return `{id: {id, name}}` for all non-retired local identities."""
    out: dict[str, dict[str, Any]] = {}
    try:
        for ident_id in state.identities():
            try:
                ident = state.Identity(ident_id, create=False)
                if (ident.directory / "retired.json").exists():
                    continue
                out[ident.id] = {"id": ident.id, "name": ident.name or ident.id}
            except Exception:
                continue
    except Exception:
        pass
    return out


def select_reply_targets(
    *,
    thread_type: str,
    actor_id: str,
    members: list[str],
    mentions: list[str],
    text: str,
    active_identities: dict[str, dict[str, Any]],
) -> list[str]:
    """Choose which local partner identities should reply to a Talk message.

    Pure helper used by `TalkReplyBridge` and unit tests:
    - Never replies to self (`actor_id`).
    - Never auto-replies to another local agent's message (prevents DM/group ping-pong loops).
    - DM: replies from the peer local partner.
    - Group: honors explicit `@mentions` / `@all`, falls back to name mentions in `text`,
      and if a human addresses the room with no specific mention, wakes up to 4 local partners.
    """
    sender = str(actor_id or "").strip()
    if not sender or sender in active_identities:
        return []

    candidates = [m for m in members if m != sender and m in active_identities]
    if not candidates:
        return []

    ttype = str(thread_type or "dm").strip().lower()
    if ttype == "dm":
        return candidates[:1]

    # Group thread
    norm_mentions = [str(m).strip() for m in (mentions or []) if str(m).strip()]
    if norm_mentions:
        if any(m.lower() == "all" for m in norm_mentions):
            return candidates[:_MAX_GROUP_FANOUT]
        mention_set = set(norm_mentions)
        explicit = [c for c in candidates if c in mention_set]
        if explicit:
            return explicit[:_MAX_GROUP_FANOUT]

    body_lower = str(text or "").casefold()
    if body_lower:
        named = []
        for cid in candidates:
            cname = str(active_identities[cid].get("name") or "").strip()
            if cid.casefold() in body_lower or (cname and len(cname) >= 2 and cname.casefold() in body_lower):
                named.append(cid)
        if named:
            return named[:_MAX_GROUP_FANOUT]

    return candidates[:_MAX_GROUP_FANOUT]


class TalkReplyBridge:
    """In-process EventBus observer connecting Platform Talk messages to Agent Lives."""

    def __init__(self, server: Any, service: Any) -> None:
        self.server = server
        self.service = service
        self._unsub = None
        self._closed = False
        self._lock = threading.Lock()
        self._seen_order: deque[str] = deque()
        self._seen_set: set[str] = set()
        self._lane_locks: dict[tuple[str, str], threading.Lock] = {}

    def start(self) -> bool:
        platform = getattr(self.server, "platform", None)
        events = getattr(platform, "events", None)
        if events is None or not hasattr(events, "subscribe"):
            return False
        if self._unsub is not None:
            return True
        self._closed = False
        self._unsub = events.subscribe(self._on_event)
        return True

    def close(self) -> None:
        self._closed = True
        unsub = self._unsub
        self._unsub = None
        if callable(unsub):
            try:
                unsub()
            except Exception:
                pass

    def _mark_seen(self, msg_id: str) -> bool:
        if not msg_id:
            return True
        with self._lock:
            if msg_id in self._seen_set:
                return False
            self._seen_set.add(msg_id)
            self._seen_order.append(msg_id)
            while len(self._seen_order) > _MAX_SEEN_MSGS:
                old = self._seen_order.popleft()
                self._seen_set.discard(old)
            return True

    def _lane_lock(self, partner_id: str, thread_id: str) -> threading.Lock:
        key = (partner_id, thread_id)
        with self._lock:
            lock = self._lane_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._lane_locks[key] = lock
            return lock

    def _on_event(self, envelope: dict[str, Any]) -> None:
        if self._closed or not isinstance(envelope, dict):
            return
        if envelope.get("type") != "talk.message.created":
            return
        payload = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {}
        kind = str(payload.get("kind") or "text").strip().lower()
        if kind in ("system", "recalled"):
            return

        target = envelope.get("target") if isinstance(envelope.get("target"), dict) else {}
        thread_id = str(target.get("id") or payload.get("thread_id") or "").strip()
        msg_id = str(payload.get("msg_id") or "").strip()
        actor_id = str(envelope.get("actor_id") or "").strip()
        if not thread_id or not actor_id:
            return
        if msg_id and not self._mark_seen(msg_id):
            return

        ctx = self._load_message_context(thread_id, msg_id, actor_id, payload)
        if ctx is None:
            return

        active_ids = _active_local_identities()
        targets = select_reply_targets(
            thread_type=ctx["thread_type"],
            actor_id=actor_id,
            members=ctx["members"],
            mentions=ctx["mentions"],
            text=ctx["text"],
            active_identities=active_ids,
        )
        for partner_id in targets:
            t = threading.Thread(
                target=self._run_partner_reply,
                args=(partner_id, ctx),
                name=f"talk-reply-{partner_id}-{thread_id[:12]}",
                daemon=True,
            )
            t.start()

    def _load_message_context(
        self,
        thread_id: str,
        msg_id: str,
        actor_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        platform = getattr(self.server, "platform", None)
        talk = getattr(platform, "talk", None)
        if talk is None:
            return None
        try:
            with talk.db.lock() as conn:
                trow = conn.execute(
                    "SELECT thread_id, thread_type, title FROM talk_threads WHERE thread_id = ?",
                    (thread_id,),
                ).fetchone()
                if trow is None:
                    return None
                members = [
                    str(r["participant_id"])
                    for r in conn.execute(
                        "SELECT participant_id FROM talk_members "
                        "WHERE thread_id = ? AND left_at IS NULL ORDER BY participant_id ASC",
                        (thread_id,),
                    ).fetchall()
                ]
                mrow = None
                if msg_id:
                    mrow = conn.execute(
                        "SELECT * FROM talk_messages WHERE msg_id = ?",
                        (msg_id,),
                    ).fetchone()
                text = str(mrow["text"] or "") if mrow is not None else str(payload.get("text") or "")
                kind = str(mrow["kind"] or "text") if mrow is not None else str(payload.get("kind") or "text")
                sticker_id = (
                    str(mrow["sticker_id"] or "")
                    if (mrow is not None and "sticker_id" in mrow.keys() and mrow["sticker_id"])
                    else str(payload.get("sticker_id") or "")
                )
                reply_to_id = str(mrow["reply_to_id"]) if (mrow is not None and mrow["reply_to_id"]) else None
                reply_snippet = ""
                if reply_to_id:
                    qrow = conn.execute(
                        "SELECT text FROM talk_messages WHERE msg_id = ?",
                        (reply_to_id,),
                    ).fetchone()
                    if qrow is not None and qrow["text"]:
                        reply_snippet = str(qrow["text"])[:200]
                attachments: list[dict[str, Any]] = []
                if mrow is not None and mrow["attachments_json"]:
                    try:
                        parsed = json.loads(mrow["attachments_json"])
                        if isinstance(parsed, list):
                            attachments = [a for a in parsed if isinstance(a, dict)]
                    except ValueError:
                        pass
                mentions: list[str] = []
                if mrow is not None and mrow["mentions_json"]:
                    try:
                        parsed = json.loads(mrow["mentions_json"])
                        if isinstance(parsed, list):
                            mentions = [str(x).strip() for x in parsed if str(x).strip()]
                    except ValueError:
                        pass
                elif isinstance(payload.get("mentions"), list):
                    mentions = [str(x).strip() for x in payload["mentions"] if str(x).strip()]
                recent_rows = []
                if str(trow["thread_type"]) == "group":
                    recent_rows = conn.execute(
                        "SELECT msg_id, sender_id, kind, text FROM talk_messages "
                        "WHERE thread_id = ? AND recalled = 0 AND kind != 'system' "
                        "ORDER BY msg_seq DESC LIMIT 8",
                        (thread_id,),
                    ).fetchall()
                    recent_rows = list(reversed(recent_rows))
        except Exception:
            _LOG.exception("TalkReplyBridge failed to load context for thread %s", thread_id)
            return None

        sender_name = self._participant_name(actor_id)
        recent_context = []
        for r in recent_rows:
            if msg_id and str(r["msg_id"]) == msg_id:
                continue
            rtext = str(r["text"] or "").strip()
            if rtext:
                recent_context.append(f"{self._participant_name(str(r['sender_id']))}: {rtext[:300]}")

        return {
            "thread_id": thread_id,
            "thread_type": str(trow["thread_type"]),
            "title": str(trow["title"] or ""),
            "members": members,
            "msg_id": msg_id,
            "actor_id": actor_id,
            "sender_name": sender_name,
            "kind": kind,
            "sticker_id": sticker_id,
            "text": text,
            "reply_snippet": reply_snippet,
            "attachments": attachments,
            "mentions": mentions,
            "recent_context": recent_context,
        }

    def _participant_name(self, participant_id: str) -> str:
        platform = getattr(self.server, "platform", None)
        auth = getattr(platform, "auth", None)
        if auth is not None:
            try:
                info = auth.get_participant(participant_id, include_permissions=False)
                if info and info.get("display_name"):
                    return str(info["display_name"])
            except Exception:
                pass
        return participant_id

    def _partner_principal(self, partner_id: str, display_name: str) -> Principal:
        platform = getattr(self.server, "platform", None)
        auth = getattr(platform, "auth", None)
        perms = set(DEFAULT_PARTICIPANT_PERMISSIONS)
        perms.add("talk.use")
        name = display_name or partner_id
        if auth is not None:
            try:
                info = auth.get_participant(partner_id, include_permissions=True)
                if info is None:
                    info = auth.create_participant(
                        participant_id=partner_id,
                        display_name=name,
                        permissions=sorted(perms),
                    )
                if isinstance(info, dict):
                    name = str(info.get("display_name") or name)
                    if isinstance(info.get("permissions"), list):
                        perms.update(str(p) for p in info["permissions"])
            except Exception:
                pass
        return Principal(
            participant_id=partner_id,
            display_name=name,
            permissions=frozenset(perms),
            status="active",
        )

    @staticmethod
    def _detect_typing_phase(life, chat_id: str) -> str:
        """Classify current partner turn into a calm, human-readable chat phase without leaking tool logs."""
        try:
            live_map = getattr(life, "live", None) or {}
            live_rec = live_map.get(chat_id)
            if isinstance(live_rec, dict):
                if str(live_rec.get("text") or "").strip():
                    return "typing"
                if live_rec.get("step"):
                    return "working"
            current_map = getattr(life, "current", None) or {}
            if chat_id in current_map:
                return "working"
        except Exception:
            pass
        return "thinking"

    def _emit_typing(
        self,
        partner_id: str,
        thread_id: str,
        members: list[str],
        *,
        typing: bool,
        phase: str | None = None,
    ) -> None:
        platform = getattr(self.server, "platform", None)
        events = getattr(platform, "events", None)
        if events is None:
            return
        payload: dict[str, Any] = {
            "thread_id": thread_id,
            "participant_id": partner_id,
            "typing": bool(typing),
        }
        if typing and phase in ("thinking", "working", "typing"):
            payload["phase"] = phase
        try:
            events.emit(
                "talk",
                "talk.typing",
                partner_id,
                "thread",
                thread_id,
                payload,
                audience=members,
            )
        except Exception:
            pass

    @staticmethod
    def _build_prompt(ctx: dict[str, Any]) -> str:
        parts: list[str] = []
        if ctx["thread_type"] == "group":
            title = ctx["title"] or ctx["thread_id"]
            if ctx["recent_context"]:
                parts.append(f"[群聊「{title}」最近消息]\n" + "\n".join(ctx["recent_context"]))
            header = f"[群聊「{title}」 · {ctx['sender_name']}]"
        else:
            header = ""

        body = str(ctx["text"] or "").strip()
        if not body:
            if ctx["kind"] == "sticker":
                label = ""
                sid = str(ctx.get("sticker_id") or "").strip()
                if sid:
                    try:
                        from harness_app.stickers import describe_sticker
                        label = describe_sticker(sid)
                    except Exception:
                        label = ""
                body = f"[发送了一个表情包：{label}]" if label else "[发送了一个表情贴纸]"
            elif ctx["attachments"]:
                names = ", ".join(str(a.get("filename") or a.get("name") or "attachment") for a in ctx["attachments"][:5])
                body = f"[发送了附件: {names}]"
            else:
                return ""
        elif ctx["attachments"]:
            names = ", ".join(str(a.get("filename") or a.get("name") or "attachment") for a in ctx["attachments"][:5])
            body = f"{body}\n[附件: {names}]"

        if ctx["reply_snippet"]:
            body = f"> {ctx['reply_snippet']}\n\n{body}"

        if header:
            parts.append(f"{header}\n{body}")
        else:
            parts.append(body)
        return "\n\n".join(parts)

    def _run_partner_reply(self, partner_id: str, ctx: dict[str, Any]) -> None:
        if self._closed:
            return
        thread_id = ctx["thread_id"]
        lane = self._lane_lock(partner_id, thread_id)
        with lane:
            if self._closed:
                return
            try:
                life = self.service.life(partner_id)
            except Exception:
                _LOG.warning("TalkReplyBridge could not start life for %s", partner_id, exc_info=True)
                return

            if getattr(life, "paused", False) or not getattr(life, "alive", True):
                return

            model_ready_fn = getattr(life, "model_ready_fn", None)
            if callable(model_ready_fn):
                try:
                    ready = bool(
                        model_ready_fn(MAIN)
                        if getattr(life, "_model_ready_takes_chat", False)
                        else model_ready_fn()
                    )
                except Exception:
                    ready = True
                if not ready:
                    return

            prompt = self._build_prompt(ctx)
            if not prompt:
                return

            cid = talk_chat_id(thread_id)
            thing = f"talk_group:{thread_id}" if ctx["thread_type"] == "group" else None
            life.chats.ensure(
                cid,
                kind="talk",
                title=ctx["title"] or f"Talk {thread_id}",
                thing=thing,
            )

            stop_typing = threading.Event()
            self._emit_typing(
                partner_id,
                thread_id,
                ctx["members"],
                typing=True,
                phase=self._detect_typing_phase(life, cid),
            )

            def _typing_heartbeat() -> None:
                while not stop_typing.wait(2.5):
                    if self._closed:
                        break
                    self._emit_typing(
                        partner_id,
                        thread_id,
                        ctx["members"],
                        typing=True,
                        phase=self._detect_typing_phase(life, cid),
                    )

            hb_thread = threading.Thread(
                target=_typing_heartbeat,
                name=f"talk-typing-{partner_id}-{thread_id[:10]}",
                daemon=True,
            )
            hb_thread.start()
            try:
                result = life.say(
                    cid,
                    prompt,
                    channel="talk",
                    wait=True,
                    timeout=600,
                    allow_internal=True,
                ) or {}
                if self._closed:
                    return
                answer = str(result.get("answer") or "").strip()
                if not answer:
                    return
                platform = getattr(self.server, "platform", None)
                talk = getattr(platform, "talk", None)
                if talk is None:
                    return
                principal = self._partner_principal(partner_id, getattr(life.identity, "name", partner_id))
                talk.send_message(
                    principal,
                    {
                        "thread_id": thread_id,
                        "kind": "text",
                        "text": answer,
                    },
                )
            except Exception:
                _LOG.warning("TalkReplyBridge turn failed for partner %s thread %s", partner_id, thread_id, exc_info=True)
            finally:
                stop_typing.set()
                self._emit_typing(partner_id, thread_id, ctx["members"], typing=False)

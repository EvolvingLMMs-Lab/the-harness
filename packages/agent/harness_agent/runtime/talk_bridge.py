"""Event-driven live bridge between Platform Talk (`/api/talk/*`), CommonsSpace, and resident Agent Lives.

Responsibilities:
1. Listens on `server.platform.events` for `talk.message.created`, `talk.message.reacted`,
   `group.updated`, `talk.peer.nudged`, and `talk.peer.patted`.
2. Bidirectional live sync with `CommonsSpace`:
   - Commons room messages/rooms/reactions/file updates mirror live into `th_commons_<slug>` in
     `platform.talk` with unread counts and SSE events.
   - Talk replies/reactions/renames in `th_commons_<slug>` mirror back into `CommonsSpace` and
     wake member agents in their real Commons room seat (without duplicate replies).
3. DM and non-Commons group live replies:
   - Resolves actual attachment file paths from `platform.resolve_attachment_path` and passes them
     into `life.say(..., files=...)`.
   - Inherits the partner's `main` place/workspace metadata in DM `talk_<thread_id>` chats.
   - Wakes partners on `talk.peer.nudged` (`wake_peer`) and `talk.peer.patted` (`pat`).
   - Mirrors proactive agent DM sends, reminders, and morning summaries into `platform.talk`
     (`talk_messages`) so ordering, unread counts, and SSE events work cleanly.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json
import logging
import re
import threading
from typing import Any

from harness.app_services.talk import COMMONS_THREAD_PREFIX, commons_slug_from_thread_id
from harness.host.auth import DEFAULT_PARTICIPANT_PERMISSIONS, Principal
from harness_agent.memory import state
from harness_agent.places.chats import MAIN

_LOG = logging.getLogger(__name__)
_MAX_SEEN_MSGS = 2048
_MAX_GROUP_FANOUT = 4
_SAFE_CHAT_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
_ATT_URL_RE = re.compile(r"/api/app/attachments/([A-Za-z0-9_-]{4,64})(?:\?|$)")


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


def extract_attachment_id(att: dict[str, Any]) -> str:
    """Extract a platform attachment ID from an attachment payload dict."""
    if not isinstance(att, dict):
        return ""
    for key in ("attachment_id", "id"):
        val = str(att.get(key) or "").strip()
        if val:
            return val
    url = str(att.get("url") or "").strip()
    if url:
        m = _ATT_URL_RE.search(url)
        if m:
            return m.group(1)
    return ""


class TalkReplyBridge:
    """In-process EventBus + CommonsSpace observer connecting Platform Talk to Agent Lives."""

    def __init__(self, server: Any, service: Any) -> None:
        self.server = server
        self.service = service
        self._unsub = None
        self._closed = False
        self._lock = threading.Lock()
        self._seen_order: deque[str] = deque()
        self._seen_set: set[str] = set()
        self._lane_locks: dict[tuple[str, str], threading.Lock] = {}

    def bind_life(self, life_obj: Any) -> None:
        """Bind proactive DM mirroring hook onto a `Life` instance."""
        hooks = getattr(life_obj, "hooks", None)
        if not isinstance(hooks, dict):
            return
        hooks["talk_dm_mirror"] = lambda lo, txt, **kw: self.mirror_proactive_dm(
            lo.identity.id,
            getattr(lo.identity, "name", lo.identity.id),
            txt,
            **kw,
        )

    def on_commons_ready(self, space: Any) -> None:
        """Attach the live Commons->Talk listener to `space` and ensure existing rooms are synced."""
        if self._closed or space is None:
            return
        if hasattr(space, "add_event_listener"):
            space.add_event_listener(self._on_commons_event)
        platform = getattr(self.server, "platform", None)
        legacy = getattr(platform, "legacy_chats", None)
        if legacy is not None and hasattr(legacy, "sync_legacy_threads"):
            try:
                legacy.sync_legacy_threads()
            except Exception:
                pass

    def start(self) -> bool:
        platform = getattr(self.server, "platform", None)
        events = getattr(platform, "events", None)
        if events is None or not hasattr(events, "subscribe"):
            return False
        if self._unsub is not None:
            return True
        self._closed = False
        self._unsub = events.subscribe(self._on_event)
        for live in (self.service.active() if hasattr(self.service, "active") else ()):
            self.bind_life(live)
        space = getattr(self.service, "_commons", None)
        if space is not None:
            self.on_commons_ready(space)
        else:
            legacy = getattr(platform, "legacy_chats", None)
            if legacy is not None and hasattr(legacy, "sync_legacy_threads"):
                try:
                    legacy.sync_legacy_threads()
                except Exception:
                    pass
        return True

    def close(self) -> None:
        self._closed = True
        space = getattr(self.service, "_commons", None)
        if space is not None and hasattr(space, "remove_event_listener"):
            try:
                space.remove_event_listener(self._on_commons_event)
            except Exception:
                pass
        unsub = self._unsub
        self._unsub = None
        if callable(unsub):
            try:
                unsub()
            except Exception:
                pass

    def _bootstrap_admin_id(self) -> str:
        platform = getattr(self.server, "platform", None)
        bid = getattr(platform, "bootstrap_admin_id", None) or getattr(self.server, "bootstrap_admin_id", None)
        return str(bid or "owner").strip() or "owner"

    def _normalize_commons_actor(self, raw_id: Any, *, from_owner: bool = False) -> str:
        sid = str(raw_id or "").strip()
        admin = self._bootstrap_admin_id()
        if from_owner and sid in ("", "owner", "local"):
            return admin
        if sid in ("", "owner", "local"):
            return admin
        return sid

    def _mark_seen(self, key: str) -> bool:
        if not key:
            return True
        with self._lock:
            if key in self._seen_set:
                return False
            self._seen_set.add(key)
            self._seen_order.append(key)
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

    # ── CommonsSpace -> Platform Talk live sync ──

    def _commons_room_members(self, commons, slug: str, *, extra: list[str] | None = None) -> tuple[str, str, list[str]]:
        """Resolve `(title, creator_id, members)` for a Commons room."""
        admin = self._bootstrap_admin_id()
        title = slug
        creator_id = admin
        members: set[str] = set()
        mode = "open_default"
        try:
            with commons._lock:
                commons._sync_rooms_meta_from_disk_unlocked()
                info = dict(commons._rooms.get(slug) or {})
        except Exception:
            info = {}
        if info:
            title = str(info.get("title") or slug).strip() or slug
            raw_creator = info.get("creator") or admin
            creator_id = self._normalize_commons_actor(raw_creator, from_owner=(str(raw_creator) in ("owner", "local")))
            mode = str(info.get("membership_mode") or "open_default").strip().lower()
            for m in info.get("members") or ():
                norm_m = self._normalize_commons_actor(m)
                if norm_m:
                    members.add(norm_m)
        if mode != "explicit":
            members.add(admin)
            members.add(creator_id)
            members.update(_active_local_identities().keys())
        else:
            if creator_id:
                members.add(creator_id)
        for item in extra or ():
            clean = str(item or "").strip()
            if clean and (mode != "explicit" or clean in members):
                members.add(clean)
        return title, creator_id, sorted(m for m in members if m)

    def _on_commons_event(self, event_type: str, data: dict[str, Any]) -> None:
        if self._closed or not isinstance(data, dict):
            return
        platform = getattr(self.server, "platform", None)
        talk = getattr(platform, "talk", None)
        if talk is None:
            return
        commons = getattr(self.service, "_commons", None)

        try:
            if event_type == "commons.message":
                # Skip messages that were mirrored from Platform Talk into CommonsSpace.
                if data.get("talk_msg_id"):
                    return
                slug = str(data.get("room") or "lounge").strip()
                raw_mid = str(data.get("id") or "").strip()
                text = str(data.get("text") or "").strip()
                if not slug or not raw_mid or not text:
                    return
                sender_id = self._normalize_commons_actor(
                    data.get("sender") or data.get("from"),
                    from_owner=bool(data.get("owner")),
                )
                title = str(data.get("group_name") or slug).lstrip("#").strip() or slug
                creator_id = self._bootstrap_admin_id()
                members = [self._bootstrap_admin_id(), sender_id, *_active_local_identities().keys()]
                if commons is not None:
                    title, creator_id, members = self._commons_room_members(commons, slug, extra=[sender_id])
                raw_mentions = data.get("mentions") if isinstance(data.get("mentions"), list) else []
                admin = self._bootstrap_admin_id()
                mentions = [
                    admin if str(m).strip() == "owner" else str(m).strip()
                    for m in raw_mentions
                    if str(m).strip()
                ]
                reply_to_id = None
                raw_reply = str(data.get("reply_to") or "").strip()
                if raw_reply:
                    if commons is not None:
                        target_msg = commons.get_message(raw_reply, room=slug)
                        if isinstance(target_msg, dict) and target_msg.get("talk_msg_id"):
                            reply_to_id = str(target_msg["talk_msg_id"])
                    if not reply_to_id:
                        reply_to_id = f"m_commons_{slug}_{raw_reply}"
                ts = float(data["time"]) if isinstance(data.get("time"), (int, float)) else None
                talk.ingest_commons_message(
                    room_slug=slug,
                    room_title=title,
                    commons_msg_id=raw_mid,
                    sender_id=sender_id,
                    text=text,
                    created_at=ts,
                    mentions=mentions,
                    reply_to_id=reply_to_id,
                    members=members,
                    creator_id=creator_id,
                )
                return

            if event_type in ("commons.room_created", "commons.room_renamed", "commons.room_members_updated"):
                if data.get("from_talk"):
                    return
                slug = str(data.get("room") or "").strip()
                if not slug:
                    return
                title = str(data.get("title") or slug).strip() or slug
                creator_id = self._bootstrap_admin_id()
                members = [creator_id, *_active_local_identities().keys()]
                if commons is not None:
                    title, creator_id, members = self._commons_room_members(commons, slug)
                action = (
                    "created" if event_type == "commons.room_created"
                    else ("renamed" if event_type == "commons.room_renamed" else "update_members")
                )
                talk.ingest_commons_room(
                    room_slug=slug,
                    title=title,
                    creator_id=creator_id,
                    members=members,
                    emit_event=True,
                    action=action,
                )
                return

            if event_type == "commons.reaction":
                if data.get("from_talk"):
                    return
                slug = str(data.get("room") or "").strip()
                raw_mid = str(data.get("message_id") or "").strip()
                emoji = str(data.get("reaction") or "").strip()
                if not slug or not raw_mid or not emoji:
                    return
                sender_id = self._normalize_commons_actor(data.get("sender"))
                target_mid = f"m_commons_{slug}_{raw_mid}"
                if commons is not None:
                    orig = commons.get_message(raw_mid, room=slug)
                    if isinstance(orig, dict) and orig.get("talk_msg_id"):
                        target_mid = str(orig["talk_msg_id"])
                ts = float(data["time"]) if isinstance(data.get("time"), (int, float)) else None
                talk.ingest_commons_reaction(
                    room_slug=slug,
                    target_msg_id=target_mid,
                    emoji=emoji,
                    sender_id=sender_id,
                    active=data.get("active") is not False,
                    created_at=ts,
                )
                return

            if event_type == "commons.file_updated":
                events = getattr(platform, "events", None)
                if events is None:
                    return
                with talk.db.lock() as conn:
                    rows = conn.execute(
                        "SELECT thread_id FROM talk_threads WHERE thread_id LIKE ?",
                        (f"{COMMONS_THREAD_PREFIX}%",),
                    ).fetchall()
                    thread_ids = [str(r["thread_id"]) for r in rows]
                    aud_map = {
                        tid: [
                            str(mr["participant_id"])
                            for mr in conn.execute(
                                "SELECT participant_id FROM talk_members WHERE thread_id = ? AND left_at IS NULL",
                                (tid,),
                            ).fetchall()
                        ]
                        for tid in thread_ids
                    }
                actor = self._normalize_commons_actor(data.get("sender"))
                for tid in thread_ids:
                    events.emit(
                        "group",
                        "group.updated",
                        actor,
                        "group",
                        tid,
                        {
                            "action": "files_updated",
                            "path": str(data.get("path") or ""),
                            "op": str(data.get("op") or "write"),
                            "source": "commons",
                            "thread_type": "group",
                        },
                        audience=aud_map.get(tid) or None,
                    )
        except Exception:
            _LOG.warning("TalkReplyBridge failed to sync Commons event %s", event_type, exc_info=True)

    # ── Platform Talk -> CommonsSpace / Agent Lives ──

    def _on_event(self, envelope: dict[str, Any]) -> None:
        if self._closed or not isinstance(envelope, dict):
            return
        ev_type = str(envelope.get("type") or "").strip()
        payload = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {}
        target = envelope.get("target") if isinstance(envelope.get("target"), dict) else {}
        thread_id = str(target.get("id") or payload.get("thread_id") or "").strip()
        actor_id = str(envelope.get("actor_id") or "").strip()

        if ev_type == "talk.message.created":
            kind = str(payload.get("kind") or "text").strip().lower()
            if kind in ("system", "recalled"):
                return
            msg_id = str(payload.get("msg_id") or "").strip()
            if not thread_id or not actor_id:
                return
            if msg_id and not self._mark_seen(f"msg:{msg_id}"):
                return

            commons_slug = commons_slug_from_thread_id(thread_id)
            if commons_slug is not None:
                # Messages already mirrored from CommonsSpace never echo back or double-reply.
                if payload.get("source") == "commons" or msg_id.startswith("m_commons_"):
                    return
                ctx = self._load_message_context(thread_id, msg_id, actor_id, payload)
                if ctx is None:
                    return
                t = threading.Thread(
                    target=self._mirror_talk_to_commons,
                    args=(commons_slug, ctx),
                    name=f"talk-commons-{commons_slug[:16]}",
                    daemon=True,
                )
                t.start()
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
            return

        if ev_type in ("talk.peer.nudged", "talk.peer.patted"):
            if not thread_id or not actor_id:
                return
            ev_key = str(envelope.get("event_id") or payload.get("msg_id") or f"{ev_type}:{thread_id}:{envelope.get('seq') or ''}")
            if ev_key and not self._mark_seen(f"poke:{ev_key}"):
                return
            active_ids = _active_local_identities()
            if actor_id in active_ids:
                return
            target_id = str(payload.get("target_id") or "").strip()
            if not target_id or target_id == actor_id or target_id not in active_ids:
                return
            poke_ctx = self._load_thread_basic_context(thread_id, actor_id)
            if poke_ctx is None or target_id not in poke_ctx["members"]:
                return
            poke_ctx["poke_kind"] = ev_type
            poke_ctx["target_id"] = target_id
            t = threading.Thread(
                target=self._run_partner_poke,
                args=(target_id, poke_ctx),
                name=f"talk-poke-{target_id}-{thread_id[:12]}",
                daemon=True,
            )
            t.start()
            return

        if ev_type == "talk.message.reacted":
            commons_slug = commons_slug_from_thread_id(thread_id)
            if commons_slug is None or payload.get("source") == "commons":
                return
            msg_id = str(payload.get("msg_id") or "").strip()
            emoji = str(payload.get("emoji") or "").strip()
            if not msg_id or not emoji or not actor_id:
                return
            threading.Thread(
                target=self._mirror_talk_reaction_to_commons,
                args=(commons_slug, msg_id, emoji, actor_id, payload.get("active") is not False),
                name=f"talk-commons-react-{commons_slug[:12]}",
                daemon=True,
            ).start()
            return

        if ev_type == "group.updated":
            commons_slug = commons_slug_from_thread_id(thread_id)
            if commons_slug is None or payload.get("source") == "commons":
                return
            if payload.get("action") == "rename_group" and payload.get("title"):
                threading.Thread(
                    target=self._mirror_talk_rename_to_commons,
                    args=(commons_slug, str(payload["title"])),
                    name=f"talk-commons-rename-{commons_slug[:12]}",
                    daemon=True,
                ).start()

    def _mirror_talk_to_commons(self, slug: str, ctx: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            commons = self.service.get_commons()
        except Exception:
            _LOG.warning("TalkReplyBridge could not access CommonsSpace for #%s", slug, exc_info=True)
            return

        body = str(ctx.get("text") or "").strip()
        if not body:
            if ctx.get("kind") == "sticker":
                body = "[Sticker]"
            elif ctx.get("attachments"):
                names = ", ".join(str(a.get("filename") or a.get("name") or "attachment") for a in ctx["attachments"][:5])
                body = f"[Attachment: {names}]"
            else:
                return
        elif ctx.get("attachments"):
            names = ", ".join(str(a.get("filename") or a.get("name") or "attachment") for a in ctx["attachments"][:5])
            body = f"{body}\n[Attachment: {names}]"

        actor_id = str(ctx["actor_id"])
        admin = self._bootstrap_admin_id()
        from_owner = actor_id == admin or actor_id == "owner"

        commons_reply_to: str | None = None
        reply_to_id = str(ctx.get("reply_to_id") or "").strip()
        if reply_to_id:
            prefix = f"m_commons_{slug}_"
            if reply_to_id.startswith(prefix):
                commons_reply_to = reply_to_id[len(prefix):]
            else:
                found = commons.find_by_talk_msg_id(slug, reply_to_id)
                if isinstance(found, dict) and found.get("id"):
                    commons_reply_to = str(found["id"])

        try:
            with commons._lock:
                commons._sync_rooms_meta_from_disk_unlocked()
                room_exists = slug in commons._rooms
            if not room_exists:
                commons.ensure_room(
                    slug,
                    ctx.get("title") or slug,
                    creator_id=actor_id,
                    actor_id=actor_id,
                )
            msg = commons.post_message(
                slug,
                body,
                sender_id=actor_id,
                sender_name=ctx.get("sender_name") or actor_id,
                from_owner=from_owner,
                reply_to=commons_reply_to,
                idempotency_key=f"talk:{ctx['msg_id']}" if ctx.get("msg_id") else None,
                talk_msg_id=ctx.get("msg_id") or None,
            )
        except Exception:
            _LOG.warning("TalkReplyBridge failed to mirror Talk msg to Commons #%s", slug, exc_info=True)
            return

        if msg.get("deduplicated"):
            return

        # Ensure member agents are alive and receive the message even if their ASP SpacePlace
        # WebSocket hasn't finished handshaking yet.
        active_ids = _active_local_identities()
        if actor_id in active_ids:
            return
        member_agents = [m for m in ctx.get("members") or [] if m != actor_id and m in active_ids]
        ev_data = {
            "chat": f"room:{slug}",
            "group_name": f"#{ctx.get('title') or slug}",
            "room": slug,
            "id": msg["id"],
            "seq": msg["seq"],
            "from": str(actor_id),
            "sender": str(actor_id),
            "name": str(ctx.get("sender_name") or actor_id),
            "owner": bool(from_owner),
            "others": True,
            "addressed": False,
            "mentions": list(msg.get("mentions") or ctx.get("mentions") or ()),
            "text": msg["text"],
            "has_shared_artifact": bool(msg.get("has_shared_artifact", False)),
            "time": msg["time"],
            **({"reply_to": msg["reply_to"], "reply_preview": msg["reply_preview"]} if msg.get("reply_to") and msg.get("reply_preview") else {}),
            **({"talk_msg_id": ctx["msg_id"]} if ctx.get("msg_id") else {}),
        }
        for partner_id in member_agents:
            try:
                life = self.service.life(partner_id)
            except Exception:
                continue
            if getattr(life, "paused", False) or not getattr(life, "alive", True):
                continue
            place_obj = (getattr(life, "places", None) or {}).get("commons")
            asp_online = bool(
                place_obj is not None
                and getattr(place_obj, "online", False)
                and getattr(place_obj, "presence", None) is not None
            )
            if not asp_online:
                try:
                    life.tell("commons", {"type": "commons.message", "data": dict(ev_data), "source": "outside"})
                except Exception:
                    pass

    def _mirror_talk_reaction_to_commons(
        self,
        slug: str,
        talk_msg_id: str,
        emoji: str,
        actor_id: str,
        active: bool,
    ) -> None:
        if self._closed:
            return
        try:
            commons = self.service.get_commons()
            prefix = f"m_commons_{slug}_"
            commons_mid = talk_msg_id[len(prefix):] if talk_msg_id.startswith(prefix) else None
            if not commons_mid:
                found = commons.find_by_talk_msg_id(slug, talk_msg_id)
                if isinstance(found, dict) and found.get("id"):
                    commons_mid = str(found["id"])
            if not commons_mid:
                return
            admin = self._bootstrap_admin_id()
            commons.set_reaction(
                slug,
                emoji,
                active=bool(active),
                message_id=commons_mid,
                sender_id=actor_id,
                sender_name=self._participant_name(actor_id),
                from_owner=(actor_id == admin or actor_id == "owner"),
                from_talk=True,
            )
        except Exception:
            _LOG.debug("TalkReplyBridge skipped mirroring reaction to Commons #%s", slug, exc_info=True)

    def _mirror_talk_rename_to_commons(self, slug: str, new_title: str) -> None:
        if self._closed:
            return
        try:
            commons = self.service.get_commons()
            commons.rename_room(slug, new_title, has_manage_override=True, from_talk=True)
        except Exception:
            _LOG.debug("TalkReplyBridge skipped mirroring rename to Commons #%s", slug, exc_info=True)

    # ── Proactive Agent DM -> Platform Talk mirroring ──

    def mirror_proactive_dm(
        self,
        partner_id: str,
        display_name: str,
        text: str,
        *,
        source: str = "proactive",
        chat: str = MAIN,
    ) -> str | None:
        """Mirror a proactive partner DM send / morning summary / reminder into `platform.talk`."""
        if self._closed:
            return None
        body = str(text or "").strip()
        pid = str(partner_id or "").strip()
        if not body or not pid:
            return None
        platform = getattr(self.server, "platform", None)
        talk = getattr(platform, "talk", None)
        if talk is None:
            return None
        admin_id = self._bootstrap_admin_id()
        if pid == admin_id:
            return None
        try:
            principal = self._partner_principal(pid, display_name or pid)
            dm_res = talk.get_or_create_dm(principal, admin_id)
            thread = dm_res.get("thread") if isinstance(dm_res, dict) else None
            thread_id = str((thread or {}).get("thread_id") or "").strip()
            if not thread_id:
                return None
            sent = talk.send_message(
                principal,
                {
                    "thread_id": thread_id,
                    "kind": "text",
                    "text": body,
                },
            )
            msg = sent.get("message") if isinstance(sent, dict) else None
            return str((msg or {}).get("msg_id") or "").strip() or None
        except Exception:
            _LOG.warning("TalkReplyBridge failed to mirror proactive DM (%s) for %s", source, pid, exc_info=True)
            return None

    # ── Context loaders & attachment resolution ──

    def _load_thread_basic_context(self, thread_id: str, actor_id: str) -> dict[str, Any] | None:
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
        except Exception:
            _LOG.exception("TalkReplyBridge failed to load thread %s", thread_id)
            return None
        return {
            "thread_id": thread_id,
            "thread_type": str(trow["thread_type"]),
            "title": str(trow["title"] or ""),
            "members": members,
            "actor_id": actor_id,
            "sender_name": self._participant_name(actor_id),
        }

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
            "reply_to_id": reply_to_id,
            "reply_snippet": reply_snippet,
            "attachments": attachments,
            "mentions": mentions,
            "recent_context": recent_context,
        }

    def _resolve_attachment_files(
        self,
        partner_principal: Principal,
        attachments: list[dict[str, Any]],
    ) -> list[str]:
        """Resolve platform attachment IDs to verified local file paths under `platform.attachments_dir`."""
        platform = getattr(self.server, "platform", None)
        resolver = getattr(platform, "resolve_attachment_path", None)
        if not callable(resolver) or not attachments:
            return []
        paths: list[str] = []
        seen: set[str] = set()
        for att in attachments:
            att_id = extract_attachment_id(att)
            if not att_id:
                continue
            try:
                found = resolver(partner_principal, att_id)
            except Exception:
                continue
            if not found:
                continue
            resolved_path = str(found[0])
            if resolved_path and resolved_path not in seen:
                seen.add(resolved_path)
                paths.append(resolved_path)
        return paths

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
    def _ensure_talk_chat(life, thread_id: str, *, thread_type: str, title: str) -> str:
        """Ensure internal `talk_<thread_id>` chat exists; for DMs inherit `main`'s place/workspace metadata."""
        cid = talk_chat_id(thread_id)
        is_group = str(thread_type or "dm").strip().lower() == "group"
        thing = f"talk_group:{thread_id}" if is_group else None
        inherited_place = None
        main_meta: dict[str, Any] = {}
        if not is_group:
            try:
                raw_main = life.chats.meta(MAIN)
                if isinstance(raw_main, dict):
                    main_meta = raw_main
            except Exception:
                main_meta = {}
            cand_place = main_meta.get("place")
            if cand_place and str(cand_place).strip() != "commons":
                inherited_place = str(cand_place).strip()

        life.chats.ensure(
            cid,
            kind="talk",
            title=title or f"Talk {thread_id}",
            place=inherited_place,
            thing=thing,
        )

        if not is_group and main_meta:
            try:
                cur_meta = life.chats.meta(cid) or {}
                updates: dict[str, Any] = {}
                if cur_meta.get("place") != inherited_place:
                    updates["place"] = inherited_place
                for key in ("isolation", "copy", "folder"):
                    if key in main_meta and cur_meta.get(key) != main_meta.get(key):
                        updates[key] = main_meta.get(key)
                if main_meta.get("mode") and not cur_meta.get("mode"):
                    updates["mode"] = main_meta.get("mode")
                if updates:
                    place_changed = "place" in updates and cur_meta.get("place") != updates["place"]
                    life.chats.update(cid, **updates)
                    if place_changed and cid not in (getattr(life, "busy", None) or ()):
                        old_sess = (getattr(life, "sessions", None) or {}).pop(cid, None)
                        if old_sess is not None and hasattr(old_sess, "close"):
                            try:
                                old_sess.close()
                            except Exception:
                                pass
            except Exception:
                pass
        return cid

    @staticmethod
    def _build_prompt(ctx: dict[str, Any]) -> str:
        parts: list[str] = []
        if ctx["thread_type"] == "group":
            title = ctx["title"] or ctx["thread_id"]
            if ctx["recent_context"]:
                parts.append(f"[Group \"{title}\" recent messages]\n" + "\n".join(ctx["recent_context"]))
            header = f"[Group \"{title}\" · {ctx['sender_name']}]"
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
                body = f"[Sent a sticker: {label}]" if label else "[Sent a sticker]"
            elif ctx["attachments"]:
                names = ", ".join(str(a.get("filename") or a.get("name") or "attachment") for a in ctx["attachments"][:5])
                body = f"[Sent attachment: {names}]"
            else:
                return ""
        elif ctx["attachments"]:
            names = ", ".join(str(a.get("filename") or a.get("name") or "attachment") for a in ctx["attachments"][:5])
            body = f"{body}\n[Attachment: {names}]"

        if ctx["reply_snippet"]:
            body = f"> {ctx['reply_snippet']}\n\n{body}"

        if header:
            parts.append(f"{header}\n{body}")
        else:
            parts.append(body)
        return "\n\n".join(parts)

    def _run_partner_turn(
        self,
        partner_id: str,
        *,
        thread_id: str,
        thread_type: str,
        title: str,
        members: list[str],
        prompt: str,
        attachments: list[dict[str, Any]] | None = None,
        clear_backoff: bool = False,
    ) -> None:
        if self._closed:
            return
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

            if not prompt:
                return

            cid = self._ensure_talk_chat(life, thread_id, thread_type=thread_type, title=title)
            if clear_backoff and hasattr(life, "_clear_fault_backoff"):
                try:
                    life._clear_fault_backoff(cid, force=True)
                except Exception:
                    pass

            principal = self._partner_principal(partner_id, getattr(life.identity, "name", partner_id))
            file_paths = self._resolve_attachment_files(principal, attachments or [])

            stop_typing = threading.Event()
            self._emit_typing(
                partner_id,
                thread_id,
                members,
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
                        members,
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
                say_kwargs: dict[str, Any] = {
                    "channel": "talk",
                    "wait": True,
                    "timeout": 600,
                    "allow_internal": True,
                }
                if file_paths:
                    say_kwargs["files"] = file_paths
                result = life.say(cid, prompt, **say_kwargs) or {}
                if self._closed:
                    return
                answer = str(result.get("answer") or "").strip()
                if not answer:
                    return
                platform = getattr(self.server, "platform", None)
                talk = getattr(platform, "talk", None)
                if talk is None:
                    return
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
                self._emit_typing(partner_id, thread_id, members, typing=False)

    def _run_partner_reply(self, partner_id: str, ctx: dict[str, Any]) -> None:
        prompt = self._build_prompt(ctx)
        if not prompt:
            return
        self._run_partner_turn(
            partner_id,
            thread_id=ctx["thread_id"],
            thread_type=ctx["thread_type"],
            title=ctx["title"],
            members=ctx["members"],
            prompt=prompt,
            attachments=ctx.get("attachments") or [],
        )

    def _run_partner_poke(self, partner_id: str, ctx: dict[str, Any]) -> None:
        poke_kind = str(ctx.get("poke_kind") or "")
        sender_name = str(ctx.get("sender_name") or ctx.get("actor_id") or "")
        if poke_kind == "talk.peer.nudged":
            prompt = f"[{sender_name} nudged you, expecting a reply]"
        else:
            prompt = f"[{sender_name} patted you]"
        if ctx["thread_type"] == "group":
            title = ctx["title"] or ctx["thread_id"]
            prompt = f"[Group \"{title}\"]\n{prompt}"
        self._run_partner_turn(
            partner_id,
            thread_id=ctx["thread_id"],
            thread_type=ctx["thread_type"],
            title=ctx["title"],
            members=ctx["members"],
            prompt=prompt,
            clear_backoff=(poke_kind == "talk.peer.nudged"),
        )

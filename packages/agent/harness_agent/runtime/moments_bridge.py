"""Event-driven live reply bridge between Platform Moments (`/api/moments/*`) and resident Agent Lives.

Listens on `server.platform.events` for `moments.post.created` and `moments.comment.created`
events, resolves which local partner identities should react, runs their turn through a
serialized internal `"moments"` chat in `Life`, and posts the resulting comment back via
`platform.moments.comment(...)`.
"""

from __future__ import annotations

from collections import deque
import hashlib
import logging
import re
import threading
from typing import Any

from harness.app_services.moments import MAX_COMMENT_TEXT_CHARS
from harness.host.auth import DEFAULT_PARTICIPANT_PERMISSIONS, Principal
from harness_agent.memory import state
from harness_agent.places.chats import MAIN

_LOG = logging.getLogger(__name__)
_MAX_SEEN_EVENTS = 2048
_MAX_MOMENT_FANOUT = 4
_SAFE_CHAT_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def moments_chat_id(moment_id: str) -> str:
    """Return a valid `state.identifier`-safe internal chat id for a platform Moment."""
    raw = str(moment_id or "").strip()
    cleaned = _SAFE_CHAT_ID_RE.sub("_", raw).strip("_")
    candidate = f"moments_{cleaned}" if cleaned else "moments_post"
    if len(candidate) <= 64 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", candidate):
        return candidate
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"moments_{digest}"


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


def _named_in_text(text: str, candidates: list[str], active_identities: dict[str, dict[str, Any]]) -> list[str]:
    body_lower = str(text or "").casefold()
    if not body_lower:
        return []
    named: list[str] = []
    for cid in candidates:
        cname = str(active_identities[cid].get("name") or "").strip()
        if cid.casefold() in body_lower or (cname and len(cname) >= 2 and cname.casefold() in body_lower):
            named.append(cid)
    return named


def select_moment_targets(
    *,
    event_type: str,
    actor_id: str,
    moment_author_id: str,
    text: str,
    active_identities: dict[str, dict[str, Any]],
    reply_to_author: str | None = None,
    existing_comment_authors: list[str] | None = None,
) -> list[str]:
    """Choose which local partner identities should comment on a Moment post or comment.

    Pure helper used by `MomentsReplyBridge` and unit tests:
    - Never replies to self (`actor_id`).
    - Never auto-replies to another local agent's post or comment (prevents agent-to-agent
      comment loops).
    - New human post (`moments.post.created`): prefers explicitly mentioned local partners,
      otherwise wakes up to `_MAX_MOMENT_FANOUT` active local partners.
    - New human comment (`moments.comment.created`): prioritizes the replied-to local partner,
      then explicitly mentioned partners, then the agent author of the Moment, then local
      partners already participating in the thread, and finally falls back to active partners.
    """
    sender = str(actor_id or "").strip()
    if not sender or sender in active_identities:
        return []

    candidates = [cid for cid in sorted(active_identities) if cid != sender]
    if not candidates:
        return []

    etype = str(event_type or "").strip()
    if etype == "moments.post.created":
        named = _named_in_text(text, candidates, active_identities)
        if named:
            return named[:_MAX_MOMENT_FANOUT]
        return candidates[:_MAX_MOMENT_FANOUT]

    if etype == "moments.comment.created":
        selected: list[str] = []
        reply_target = str(reply_to_author or "").strip()
        if reply_target and reply_target in candidates:
            selected.append(reply_target)

        for cid in _named_in_text(text, candidates, active_identities):
            if cid not in selected:
                selected.append(cid)
        if selected:
            return selected[:_MAX_MOMENT_FANOUT]

        post_author = str(moment_author_id or "").strip()
        if post_author and post_author in candidates:
            return [post_author]

        participants = []
        for cid in (existing_comment_authors or []):
            clean = str(cid or "").strip()
            if clean in candidates and clean not in participants:
                participants.append(clean)
        if participants:
            return participants[:_MAX_MOMENT_FANOUT]

        return candidates[:_MAX_MOMENT_FANOUT]

    return []


class MomentsReplyBridge:
    """In-process EventBus observer connecting Platform Moments to Agent Lives."""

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

    def _mark_seen(self, key: str) -> bool:
        if not key:
            return True
        with self._lock:
            if key in self._seen_set:
                return False
            self._seen_set.add(key)
            self._seen_order.append(key)
            while len(self._seen_order) > _MAX_SEEN_EVENTS:
                old = self._seen_order.popleft()
                self._seen_set.discard(old)
            return True

    def _lane_lock(self, partner_id: str, moment_id: str) -> threading.Lock:
        key = (partner_id, moment_id)
        with self._lock:
            lock = self._lane_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._lane_locks[key] = lock
            return lock

    def _on_event(self, envelope: dict[str, Any]) -> None:
        if self._closed or not isinstance(envelope, dict):
            return
        event_type = str(envelope.get("type") or "").strip()
        if event_type not in ("moments.post.created", "moments.comment.created"):
            return

        payload = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {}
        target = envelope.get("target") if isinstance(envelope.get("target"), dict) else {}
        moment_id = str(target.get("id") or payload.get("moment_id") or "").strip()
        actor_id = str(envelope.get("actor_id") or "").strip()
        if not moment_id or not actor_id:
            return

        comment_id = str(payload.get("comment_id") or "").strip() if event_type == "moments.comment.created" else ""
        seen_key = f"comment:{comment_id}" if comment_id else f"post:{moment_id}"
        if not self._mark_seen(seen_key):
            return

        ctx = self._load_moment_context(event_type, moment_id, comment_id, actor_id, payload)
        if ctx is None:
            return

        active_ids = _active_local_identities()
        targets = select_moment_targets(
            event_type=event_type,
            actor_id=actor_id,
            moment_author_id=ctx["moment_author_id"],
            text=ctx["trigger_text"],
            active_identities=active_ids,
            reply_to_author=ctx.get("reply_to_author"),
            existing_comment_authors=ctx.get("existing_comment_authors"),
        )
        for partner_id in targets:
            t = threading.Thread(
                target=self._run_partner_reply,
                args=(partner_id, ctx),
                name=f"moments-reply-{partner_id}-{moment_id[:12]}",
                daemon=True,
            )
            t.start()

    def _load_moment_context(
        self,
        event_type: str,
        moment_id: str,
        comment_id: str,
        actor_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        platform = getattr(self.server, "platform", None)
        moments_svc = getattr(platform, "moments", None)
        if moments_svc is None:
            return None
        try:
            with moments_svc.db.lock() as conn:
                mrow = conn.execute(
                    "SELECT moment_id, author_id, text, image_url FROM moments "
                    "WHERE moment_id = ? AND deleted_at IS NULL",
                    (moment_id,),
                ).fetchone()
                if mrow is None:
                    return None
                comment_rows = conn.execute(
                    "SELECT comment_id, author_id, text, reply_to_id FROM moment_comments "
                    "WHERE moment_id = ? AND deleted_at IS NULL ORDER BY created_at ASC",
                    (moment_id,),
                ).fetchall()
        except Exception:
            _LOG.exception("MomentsReplyBridge failed to load context for moment %s", moment_id)
            return None

        moment_author_id = str(mrow["author_id"])
        moment_text = str(mrow["text"] or "").strip()
        has_image = bool(mrow["image_url"])

        comments_by_id = {str(r["comment_id"]): r for r in comment_rows}
        trigger_comment_text = ""
        reply_to_id: str | None = None
        reply_to_author: str | None = None
        reply_to_snippet = ""

        if event_type == "moments.comment.created":
            crow = comments_by_id.get(comment_id) if comment_id else None
            if crow is not None:
                trigger_comment_text = str(crow["text"] or "").strip()
                reply_to_id = str(crow["reply_to_id"]) if crow["reply_to_id"] else None
            else:
                trigger_comment_text = str(payload.get("text") or "").strip()
                raw_reply = payload.get("reply_to")
                reply_to_id = str(raw_reply).strip() if raw_reply else None
            if reply_to_id and reply_to_id in comments_by_id:
                parent = comments_by_id[reply_to_id]
                reply_to_author = str(parent["author_id"])
                reply_to_snippet = str(parent["text"] or "").strip()[:200]

        existing_comment_authors: list[str] = []
        recent_comments: list[str] = []
        for r in comment_rows[-8:]:
            cid = str(r["comment_id"])
            cauthor = str(r["author_id"])
            if comment_id and cid == comment_id:
                continue
            if cauthor not in existing_comment_authors:
                existing_comment_authors.append(cauthor)
            ctext = str(r["text"] or "").strip()
            if ctext:
                recent_comments.append(f"{self._participant_name(cauthor)}: {ctext[:240]}")

        return {
            "event_type": event_type,
            "moment_id": moment_id,
            "moment_author_id": moment_author_id,
            "moment_author_name": self._participant_name(moment_author_id),
            "moment_text": moment_text,
            "has_image": has_image,
            "actor_id": actor_id,
            "actor_name": self._participant_name(actor_id),
            "comment_id": comment_id or None,
            "trigger_text": trigger_comment_text if event_type == "moments.comment.created" else moment_text,
            "reply_to_id": reply_to_id,
            "reply_to_author": reply_to_author,
            "reply_to_author_name": self._participant_name(reply_to_author) if reply_to_author else None,
            "reply_to_snippet": reply_to_snippet,
            "existing_comment_authors": existing_comment_authors,
            "recent_comments": recent_comments[-6:],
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
        perms.add("moments.use")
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
    def _build_prompt(ctx: dict[str, Any]) -> str:
        post_body = ctx["moment_text"]
        if ctx["has_image"]:
            post_body = f"{post_body}\n[附带了一张图片]" if post_body else "[发布了一张图片]"
        if not post_body:
            return ""

        if ctx["event_type"] == "moments.post.created":
            return (
                f"[动态 · {ctx['actor_name']} 发了一条新动态]\n"
                f"{post_body}\n\n"
                "请以你自己的性格和口吻，直接回复一条简短、自然的朋友圈/动态评论（纯文本，不要加引号或多余前缀）。"
            )

        comment_text = str(ctx.get("trigger_text") or "").strip()
        if not comment_text:
            return ""
        parts = [f"[动态 · {ctx['moment_author_name']} 的原帖]\n{post_body}"]
        if ctx.get("recent_comments"):
            parts.append("[已有评论]\n" + "\n".join(ctx["recent_comments"]))
        if ctx.get("reply_to_snippet") and ctx.get("reply_to_author_name"):
            header = f"[{ctx['actor_name']} 回复了 {ctx['reply_to_author_name']}]"
            body = f"> {ctx['reply_to_snippet']}\n\n{comment_text}"
        else:
            header = f"[{ctx['actor_name']} 评论了这条动态]"
            body = comment_text
        parts.append(
            f"{header}\n{body}\n\n"
            "请以你自己的性格和口吻，直接回复一条简短、自然的评论（纯文本，不要加引号或多余前缀）。"
        )
        return "\n\n".join(parts)

    def _run_partner_reply(self, partner_id: str, ctx: dict[str, Any]) -> None:
        if self._closed:
            return
        moment_id = ctx["moment_id"]
        lane = self._lane_lock(partner_id, moment_id)
        with lane:
            if self._closed:
                return
            try:
                life = self.service.life(partner_id)
            except Exception:
                _LOG.warning("MomentsReplyBridge could not start life for %s", partner_id, exc_info=True)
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

            cid = moments_chat_id(moment_id)
            life.chats.ensure(
                cid,
                kind="moments",
                title=f"Moment {moment_id}",
                thing=f"moment:{moment_id}",
            )

            try:
                result = life.say(
                    cid,
                    prompt,
                    channel="moments",
                    wait=True,
                    timeout=600,
                    allow_internal=True,
                ) or {}
                if self._closed:
                    return
                answer = str(result.get("answer") or "").strip()
                if not answer:
                    return
                if len(answer) > MAX_COMMENT_TEXT_CHARS:
                    answer = answer[:MAX_COMMENT_TEXT_CHARS].rstrip()
                platform = getattr(self.server, "platform", None)
                moments_svc = getattr(platform, "moments", None)
                if moments_svc is None:
                    return
                principal = self._partner_principal(partner_id, getattr(life.identity, "name", partner_id))
                reply_to = ctx["comment_id"] if ctx["event_type"] == "moments.comment.created" else None
                moments_svc.comment(principal, moment_id, answer, reply_to=reply_to)
            except Exception:
                _LOG.warning(
                    "MomentsReplyBridge turn failed for partner %s moment %s",
                    partner_id,
                    moment_id,
                    exc_info=True,
                )

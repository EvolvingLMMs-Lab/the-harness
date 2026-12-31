"""Unified App Protocol client shared by TUI, CLI, and Python callers.

All 6 core domains (Talk, Moments, Calendar, Partners, Settings, Approvals) plus `/api/me`,
`/api/events*`, `/api/showcase/*`, `/api/browser/subscriptions*`, and `/api/search` go
through the exact same HTTP + SSE contract on `Host` with `Authorization: Bearer <token>`.
Zero dependency on `packages/agent/`.
"""

from __future__ import annotations

import json
import secrets
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from ..core.http import open_url, read_sse
from .client import _auth_headers, _refused


def _qs(params: dict[str, Any]) -> str:
    clean = {k: str(v) for k, v in params.items() if v is not None and v != ""}
    return f"?{urlencode(clean)}" if clean else ""


def normalize_calendar_scope(scope: str | None) -> str:
    """Normalize calendar query scope to 'self', 'all', or 'participant:<id>'."""
    raw = str(scope or "self").strip()
    if not raw:
        return "self"
    if raw in ("self", "all") or raw.startswith("participant:"):
        return raw
    return f"participant:{raw}"


def normalize_approval_decision(decision: str) -> str:
    """Normalize approval decision aliases ('allow' -> 'approve', 'reject' -> 'deny')."""
    clean = str(decision or "").strip().lower()
    if clean in ("allow", "approve", "yes", "accept"):
        return "approve"
    if clean in ("deny", "reject", "no"):
        return "deny"
    return clean


class AppClient:
    """Thin, stateless wrapper around `Host` targeting the unified v2 App HTTP API."""

    def __init__(self, host) -> None:
        self.host = host

    def _post(self, path: str, body: dict, *, headers: dict | None = None) -> dict:
        if headers:
            return self.host.post(path, body, headers=headers)
        return self.host.post(path, body)

    def _patch(self, path: str, body: dict, *, headers: dict | None = None) -> dict:
        if headers:
            return self.host.patch(path, body, headers=headers)
        return self.host.patch(path, body)

    def _delete(self, path: str, body: dict | None = None, *, headers: dict | None = None) -> dict:
        if headers:
            return self.host.delete(path, body, headers=headers)
        return self.host.delete(path, body)

    # ── Profile & Events ───────────────────────────────────────────────────────────────

    def me(self) -> dict:
        return self.host.get("/api/me")

    def update_me(
        self,
        *,
        display_name: str | None = None,
        avatar: str | None = None,
        presence: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {}
        if display_name is not None:
            body["display_name"] = display_name
        if avatar is not None:
            body["avatar"] = avatar
        if presence is not None:
            body["presence"] = {"status": presence.strip()} if isinstance(presence, str) else dict(presence)
        return self._patch("/api/me", body)

    def events_poll(self, *, after: int = 0, limit: int = 100, topics: str | None = None) -> dict:
        return self.host.get(f"/api/events{_qs({'after': after, 'limit': limit, 'topics': topics})}")

    def events_stream(self, *, after: int = 0, topics: str | None = None, stop=None, timeout: float = 60.0):
        """Yield `(event_name, parsed_payload)` pairs from `GET /api/events/stream`."""
        url = f"{self.host.url}/api/events/stream{_qs({'after': after, 'topics': topics})}"
        headers = _auth_headers(self.host.token, extra_headers={"Last-Event-ID": str(after)})
        try:
            with open_url(url, timeout=timeout, headers=headers) as response:
                for event, raw in read_sse(response):
                    if stop is not None and stop.is_set():
                        return
                    if event is None or raw is None:
                        continue
                    try:
                        payload = json.loads(raw) if raw else {}
                    except ValueError:
                        payload = {"raw": raw}
                    yield event, payload
        except HTTPError as error:
            raise _refused(error) from None

    # ── Talk (DM & Group Chat · /api/talk/*) ───────────────────────────────────────────

    def talk_threads(
        self,
        *,
        thread_type: str = "all",
        include_hidden: bool = False,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        return self.host.get(
            f"/api/talk/threads{_qs({'type': thread_type, 'include_hidden': '1' if include_hidden else '', 'cursor': cursor, 'limit': limit})}"
        )

    def talk_messages(
        self,
        thread_id: str,
        *,
        before: str | None = None,
        after: str | None = None,
        limit: int = 50,
    ) -> dict:
        tid = quote(str(thread_id), safe="")
        return self.host.get(f"/api/talk/threads/{tid}/messages{_qs({'before': before, 'after': after, 'limit': limit})}")

    def talk_dm(self, peer_id: str) -> dict:
        return self._post("/api/talk/dm", {"peer_id": str(peer_id)})

    def talk_create_group(self, title: str, members: list[str] | tuple[str, ...] = ()) -> dict:
        return self._post("/api/talk/create_group", {"title": str(title), "members": list(members)})

    def talk_send(
        self,
        thread_id: str,
        text: str = "",
        *,
        kind: str = "text",
        reply_to_id: str | None = None,
        attachments: list[dict] | None = None,
        sticker_id: str | None = None,
        task_ref: dict | None = None,
        mentions: list[str] | None = None,
        wake_sleeping: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {"thread_id": str(thread_id), "kind": kind, "text": str(text)}
        if reply_to_id:
            body["reply_to_id"] = str(reply_to_id)
        if attachments:
            body["attachments"] = list(attachments)
        if sticker_id:
            body["sticker_id"] = str(sticker_id)
        if task_ref is not None:
            body["task_ref"] = task_ref
        if mentions:
            body["mentions"] = list(mentions)
        if wake_sleeping:
            body["wake_sleeping"] = True
        hdrs = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self._post("/api/talk/send", body, headers=hdrs)

    def talk_msg_act(
        self,
        thread_id: str,
        action: str,
        *,
        msg_id: str | None = None,
        msg_ids: list[str] | None = None,
        emoji: str | None = None,
        target_thread_ids: list[str] | None = None,
        mode: str | None = None,
        note: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {"thread_id": str(thread_id), "action": str(action)}
        if msg_id is not None:
            body["msg_id"] = str(msg_id)
        if msg_ids is not None:
            body["msg_ids"] = list(msg_ids)
        if emoji is not None:
            body["emoji"] = str(emoji)
        if target_thread_ids is not None:
            body["target_thread_ids"] = list(target_thread_ids)
        if mode is not None:
            body["mode"] = str(mode)
        if note is not None:
            body["note"] = str(note)
        return self._post("/api/talk/msg_act", body)

    def talk_thread_act(self, thread_id: str, action: str, **extra: Any) -> dict:
        body: dict[str, Any] = {"thread_id": str(thread_id), "action": str(action)}
        body.update({k: v for k, v in extra.items() if v is not None})
        return self._post("/api/talk/thread_act", body)

    def talk_read(
        self,
        *,
        thread_id: str | None = None,
        last_read_msg_id: str | None = None,
        mark_all: bool = False,
    ) -> dict:
        body: dict[str, Any] = {}
        if mark_all:
            body["all"] = True
        if thread_id:
            body["thread_id"] = str(thread_id)
        if last_read_msg_id:
            body["last_read_msg_id"] = str(last_read_msg_id)
        return self._post("/api/talk/read", body)

    def talk_search(
        self,
        thread_id: str,
        q: str,
        *,
        kind: str = "all",
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        return self.host.get(
            f"/api/talk/search{_qs({'thread_id': thread_id, 'q': q, 'kind': kind, 'cursor': cursor, 'limit': limit})}"
        )

    # ── Moments (/api/moments/* · no location field per A4.2) ──────────────────────────

    def moments_feed(
        self,
        *,
        author_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        return self.host.get(f"/api/moments/feed{_qs({'author_id': author_id, 'cursor': cursor, 'limit': limit})}")

    def moments_publish(
        self,
        text: str = "",
        *,
        image_url: str | None = None,
        image_kind: str | None = None,
        media_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {"text": str(text)}
        if image_url:
            body["image_url"] = str(image_url)
        if image_kind:
            body["image_kind"] = str(image_kind)
        if media_id:
            body["media_id"] = str(media_id)
        hdrs = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self._post("/api/moments/publish", body, headers=hdrs)

    def moments_delete(self, moment_id: str) -> dict:
        return self._post("/api/moments/delete", {"moment_id": str(moment_id)})

    def moments_like(self, moment_id: str, *, liked: bool | None = None) -> dict:
        body: dict[str, Any] = {"moment_id": str(moment_id)}
        if liked is not None:
            body["liked"] = bool(liked)
        return self._post("/api/moments/like", body)

    def moments_comment(self, moment_id: str, text: str, *, reply_to: str | None = None) -> dict:
        body: dict[str, Any] = {"moment_id": str(moment_id), "text": str(text)}
        if reply_to:
            body["reply_to"] = str(reply_to)
        return self._post("/api/moments/comment", body)

    def moments_delete_comment(self, moment_id: str, comment_id: str) -> dict:
        return self._post("/api/moments/delete_comment", {"moment_id": str(moment_id), "comment_id": str(comment_id)})

    def moments_read(
        self,
        *,
        author_id: str | None = None,
        last_moment_id: str | None = None,
        interactions: bool = False,
        moment_ids: list[str] | None = None,
    ) -> dict:
        body: dict[str, Any] = {}
        if interactions:
            body["interactions"] = True
        if author_id:
            body["author_id"] = str(author_id)
        if last_moment_id:
            body["last_moment_id"] = str(last_moment_id)
        if moment_ids:
            body["moment_ids"] = list(moment_ids)
        return self._post("/api/moments/read", body)

    # ── Calendar (/api/calendar/events*) ───────────────────────────────────────────────

    def calendar_events(
        self,
        *,
        scope: str = "self",
        from_iso: str | None = None,
        to_iso: str | None = None,
        tz: str | None = None,
        q: str | None = None,
    ) -> dict:
        norm_scope = normalize_calendar_scope(scope)
        return self.host.get(
            f"/api/calendar/events{_qs({'scope': norm_scope, 'from': from_iso, 'to': to_iso, 'tz': tz, 'q': q})}"
        )

    def calendar_create(
        self,
        title: str,
        start: Any,
        *,
        end: Any = None,
        all_day: bool = False,
        rrule: str | None = None,
        participants: list[str] | None = None,
        notes: str = "",
        owner_id: str | None = None,
        status: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {"title": str(title), "start": start}
        if end is not None and end != "":
            body["end"] = end
        if all_day:
            body["all_day"] = True
        if rrule is not None and rrule != "":
            body["rrule"] = str(rrule)
        if participants:
            body["participants"] = list(participants)
        if notes:
            body["notes"] = str(notes)
        if owner_id:
            body["owner_id"] = str(owner_id)
        if status:
            body["status"] = str(status)
        return self._post("/api/calendar/events", body)

    def calendar_update(self, event_id: str, patch: dict) -> dict:
        eid = quote(str(event_id), safe="")
        return self._patch(f"/api/calendar/events/{eid}", dict(patch))

    def calendar_delete(self, event_id: str) -> dict:
        eid = quote(str(event_id), safe="")
        return self._delete(f"/api/calendar/events/{eid}")

    def calendar_restore(self, event_id: str) -> dict:
        eid = quote(str(event_id), safe="")
        return self._post(f"/api/calendar/events/{eid}/restore", {})

    # ── Partners (/api/partners*) ──────────────────────────────────────────────────────

    def partners_list(self) -> dict:
        return self.host.get("/api/partners")

    def partner_get(self, partner_id: str) -> dict:
        pid = quote(str(partner_id), safe="")
        return self.host.get(f"/api/partners/{pid}")

    def partner_create(
        self,
        display_name: str,
        *,
        partner_id: str | None = None,
        default_model: str | None = None,
        persona_summary: str = "",
        clone_from: str | None = None,
        avatar: dict | None = None,
        appearance: dict | None = None,
        workspace_dir: str | None = None,
    ) -> dict:
        body: dict[str, Any] = {"display_name": str(display_name)}
        if partner_id:
            body["partner_id"] = str(partner_id)
        if default_model:
            body["default_model"] = str(default_model)
        if persona_summary:
            body["persona_summary"] = str(persona_summary)
        if clone_from:
            body["clone_from"] = str(clone_from)
        if avatar is not None:
            body["avatar"] = dict(avatar)
        if appearance is not None:
            body["appearance"] = dict(appearance)
        if workspace_dir:
            body["workspace_dir"] = str(workspace_dir)
        return self._post("/api/partners", body)

    def partner_update(self, partner_id: str, patch: dict) -> dict:
        pid = quote(str(partner_id), safe="")
        return self._patch(f"/api/partners/{pid}", dict(patch))

    def partner_delete(self, partner_id: str) -> dict:
        pid = quote(str(partner_id), safe="")
        return self._delete(f"/api/partners/{pid}")

    # ── Settings (/api/settings/*) ─────────────────────────────────────────────────────

    def settings_schema(self, *, surface: str | None = None) -> dict:
        return self.host.get(f"/api/settings/schema{_qs({'surface': surface})}")

    def settings_global(self, *, surface: str | None = None) -> dict:
        return self.host.get(f"/api/settings/global{_qs({'surface': surface})}")

    def settings_patch_global(self, patch: dict) -> dict:
        return self._patch("/api/settings/global", dict(patch))

    def settings_identity(self, partner_id: str, *, surface: str | None = None) -> dict:
        pid = quote(str(partner_id), safe="")
        return self.host.get(f"/api/settings/identity/{pid}{_qs({'surface': surface})}")

    def settings_patch_identity(self, partner_id: str, patch: dict) -> dict:
        pid = quote(str(partner_id), safe="")
        return self._patch(f"/api/settings/identity/{pid}", dict(patch))

    # ── Approvals (/api/approvals*) ────────────────────────────────────────────────────

    def approvals_list(self, *, status: str = "pending", limit: int = 100) -> dict:
        return self.host.get(f"/api/approvals{_qs({'status': status, 'limit': limit})}")

    def approval_decide(
        self,
        approval_id: str,
        decision: str,
        *,
        reason: str = "",
        remember_scope: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        aid = quote(str(approval_id), safe="")
        norm = normalize_approval_decision(decision)
        body: dict[str, Any] = {"decision": norm, "reason": str(reason or "")}
        if remember_scope:
            body["remember_scope"] = str(remember_scope)
        idem = str(idempotency_key or f"apr-{approval_id}-{secrets.token_hex(8)}")
        return self._post(f"/api/approvals/{aid}/decide", body, headers={"Idempotency-Key": idem})

    # ── Showcase, Browser Subscriptions & Search ───────────────────────────────────────

    def showcase_items(
        self,
        *,
        kind: str = "all",
        author_id: str | None = None,
        tag: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        return self.host.get(
            f"/api/showcase/items{_qs({'kind': kind, 'author_id': author_id, 'tag': tag, 'cursor': cursor, 'limit': limit})}"
        )

    def showcase_item(self, item_id: str) -> dict:
        iid = quote(str(item_id), safe="")
        return self.host.get(f"/api/showcase/items/{iid}")

    def showcase_delete(self, item_id: str) -> dict:
        iid = quote(str(item_id), safe="")
        return self._delete(f"/api/showcase/items/{iid}")

    def browser_subscriptions(self, *, cursor: str | None = None, limit: int = 50) -> dict:
        return self.host.get(f"/api/browser/subscriptions{_qs({'cursor': cursor, 'limit': limit})}")

    def browser_subscribe(self, url: str, *, title: str | None = None) -> dict:
        body: dict[str, Any] = {"url": str(url)}
        if title:
            body["title"] = str(title)
        return self._post("/api/browser/subscriptions", body)

    def browser_poll(self, sub_id: str) -> dict:
        sid = quote(str(sub_id), safe="")
        return self._post(f"/api/browser/subscriptions/{sid}/poll", {})

    def browser_unsubscribe(self, sub_id: str) -> dict:
        sid = quote(str(sub_id), safe="")
        return self._delete(f"/api/browser/subscriptions/{sid}")

    def search(self, q: str, *, scopes: str | None = None, limit: int = 20) -> dict:
        return self.host.get(f"/api/search{_qs({'q': q, 'scopes': scopes, 'limit': limit})}")

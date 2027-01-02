"""Unified App Event Bus (`app_events` SQLite WAL + in-memory Condition SSE broadcast).

Implements v2 Contract §3.4:
- Persistent monotonic `seq` envelope: `{seq, event_id, ts, capability, type, actor_id, target, payload}`.
- Strict per-subscriber visibility filtering by `principal.participant_id` and capability permissions.
- Real-time SSE (`GET /api/events/stream`) with `Last-Event-ID` / `?after=` replay & `: ping` keepalive.
- Deterministic polling (`GET /api/events?after=&limit=&topics=`).
- Automatic SSE connection presence tracking (disconnect drops effective display to `offline`
  without overwriting persisted `focus`/`resting`/`away` preferences).
"""

from __future__ import annotations

import copy
from http import HTTPStatus
import json
import logging
import secrets
import threading
import time
from typing import Any, Callable, Iterable

from ..host.auth import Principal
from .db import PlatformDB, clamp_limit

_LOG = logging.getLogger(__name__)
EventObserver = Callable[[dict[str, Any]], None]
_MAX_OBSERVER_DISPATCH_DEPTH = 4


def _parse_topics(raw: str | Iterable[str] | None) -> set[str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
    else:
        parts = [str(p).strip() for p in raw if str(p).strip()]
    return set(parts) if parts else None


def _matches_topics(capability: str, event_type: str, topics: set[str] | None) -> bool:
    if not topics:
        return True
    if capability in topics or event_type in topics:
        return True
    for topic in topics:
        if topic.endswith(".*") and event_type.startswith(topic[:-1]):
            return True
    return False


class EventBus:
    """Persistent + real-time filtered event bus for App capabilities."""

    def __init__(self, db: PlatformDB, *, auth=None) -> None:
        self.db = db
        self.auth = auth
        self._cond = threading.Condition()
        self._closed = False
        self._stream_counts: dict[str, int] = {}
        self._disconnected_streams: set[str] = set()
        self._observers_lock = threading.RLock()
        self._observers: list[EventObserver] = []
        self._dispatch_local = threading.local()

    def subscribe(self, callback: EventObserver) -> Callable[[], None]:
        """Register an in-process read-only listener called after event commit; returns unsubscribe fn."""
        if not callable(callback):
            raise TypeError("EventBus observer callback must be callable")
        with self._observers_lock:
            if callback not in self._observers:
                self._observers.append(callback)
        return lambda: self.unsubscribe(callback)

    def unsubscribe(self, callback: EventObserver) -> None:
        """Remove a previously registered in-process listener."""
        with self._observers_lock:
            try:
                self._observers.remove(callback)
            except ValueError:
                pass

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        with self._observers_lock:
            self._observers.clear()

    @staticmethod
    def _row_to_envelope(row) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
        except ValueError:
            payload = {}
        return {
            "seq": int(row["seq"]),
            "event_id": str(row["event_id"]),
            "ts": float(row["ts"]),
            "capability": str(row["capability"]),
            "type": str(row["type"]),
            "actor_id": str(row["actor_id"]),
            "target": {
                "kind": str(row["target_kind"]),
                "id": str(row["target_id"]),
                "parent_id": str(row["target_parent_id"]) if row["target_parent_id"] is not None else None,
            },
            "payload": payload if isinstance(payload, dict) else {},
        }

    @staticmethod
    def _is_visible(audience_json: str | None, principal: Principal) -> bool:
        if audience_json is None:
            return True
        try:
            aud = json.loads(audience_json)
        except ValueError:
            return False
        if aud is None:
            return True
        if isinstance(aud, list):
            return principal.participant_id in aud
        if isinstance(aud, dict):
            participants = aud.get("participants")
            if isinstance(participants, list) and principal.participant_id in participants:
                return True
            perm = aud.get("perm")
            if isinstance(perm, str) and perm and principal.has_permission(perm):
                return True
            perms = aud.get("perms")
            if isinstance(perms, list) and any(principal.has_permission(str(p)) for p in perms):
                return True
            return False
        return False

    def emit(
        self,
        capability: str,
        event_type: str,
        actor_id: str,
        target_kind: str,
        target_id: str,
        payload: dict[str, Any] | None = None,
        *,
        target_parent_id: str | None = None,
        audience: list[str] | set[str] | tuple[str, ...] | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = self.db.now()
        event_id = f"evt_{secrets.token_hex(12)}"
        payload_dict = dict(payload) if isinstance(payload, dict) else {}
        if audience is None:
            audience_json = None
        elif isinstance(audience, dict):
            audience_json = json.dumps(audience, ensure_ascii=False)
        else:
            audience_json = json.dumps(sorted({str(p) for p in audience if str(p).strip()}), ensure_ascii=False)

        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO app_events "
                "(event_id, ts, capability, type, actor_id, target_kind, target_id, target_parent_id, payload_json, audience_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    ts,
                    str(capability),
                    str(event_type),
                    str(actor_id),
                    str(target_kind),
                    str(target_id),
                    str(target_parent_id) if target_parent_id is not None else None,
                    json.dumps(payload_dict, ensure_ascii=False),
                    audience_json,
                ),
            )
            seq = int(cur.lastrowid)

        envelope = {
            "seq": seq,
            "event_id": event_id,
            "ts": ts,
            "capability": str(capability),
            "type": str(event_type),
            "actor_id": str(actor_id),
            "target": {
                "kind": str(target_kind),
                "id": str(target_id),
                "parent_id": str(target_parent_id) if target_parent_id is not None else None,
            },
            "payload": payload_dict,
        }
        with self._cond:
            self._cond.notify_all()
        self._dispatch_observers(envelope)
        return envelope

    def _dispatch_observers(self, envelope: dict[str, Any]) -> None:
        if self._closed:
            return
        depth = int(getattr(self._dispatch_local, "depth", 0))
        if depth >= _MAX_OBSERVER_DISPATCH_DEPTH:
            return
        with self._observers_lock:
            observers = list(self._observers)
        if not observers:
            return
        self._dispatch_local.depth = depth + 1
        try:
            for callback in observers:
                if self._closed:
                    break
                try:
                    callback(copy.deepcopy(envelope))
                except Exception:
                    _LOG.exception("EventBus observer failed for event %s (%s)", envelope.get("event_id"), envelope.get("type"))
        finally:
            self._dispatch_local.depth = depth

    def latest_seq(self) -> int:
        with self.db.lock() as conn:
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM app_events").fetchone()
            return int(row["s"]) if row is not None else 0

    def poll(
        self,
        principal: Principal,
        *,
        after: int = 0,
        limit: int = 100,
        topics: str | Iterable[str] | None = None,
    ) -> dict[str, Any]:
        topic_set = _parse_topics(topics)
        max_items = clamp_limit(limit, default=100, maximum=500)
        after_seq = max(0, int(after))
        events: list[dict[str, Any]] = []
        cursor_seq = after_seq
        has_more = False

        # Scan in batches so strict visibility filtering never under-fills a page.
        batch_size = max(max_items * 2, 100)
        while len(events) < max_items:
            with self.db.lock() as conn:
                rows = conn.execute(
                    "SELECT * FROM app_events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
                    (cursor_seq, batch_size),
                ).fetchall()
            if not rows:
                break
            for row in rows:
                row_seq = int(row["seq"])
                cursor_seq = row_seq
                if not self._is_visible(row["audience_json"], principal):
                    continue
                if not _matches_topics(str(row["capability"]), str(row["type"]), topic_set):
                    continue
                if len(events) >= max_items:
                    has_more = True
                    break
                events.append(self._row_to_envelope(row))
            if has_more or len(rows) < batch_size:
                break

        last_seq = events[-1]["seq"] if events else after_seq
        return {
            "events": events,
            "last_seq": last_seq,
            "has_more": has_more,
        }

    def wait_next(
        self,
        principal: Principal,
        *,
        after: int = 0,
        topics: str | Iterable[str] | None = None,
        timeout: float = 15.0,
        limit: int = 100,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return `(visible_events, scan_cursor)` after `after`, waiting up to `timeout` seconds."""
        deadline = time.monotonic() + max(0.05, float(timeout))
        scan_cursor = max(0, int(after))
        while True:
            if self._closed:
                return [], scan_cursor
            with self.db.lock() as conn:
                rows = conn.execute(
                    "SELECT * FROM app_events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
                    (scan_cursor, max(limit * 2, 100)),
                ).fetchall()
            if rows:
                topic_set = _parse_topics(topics)
                visible: list[dict[str, Any]] = []
                for row in rows:
                    scan_cursor = int(row["seq"])
                    if not self._is_visible(row["audience_json"], principal):
                        continue
                    if not _matches_topics(str(row["capability"]), str(row["type"]), topic_set):
                        continue
                    visible.append(self._row_to_envelope(row))
                    if len(visible) >= limit:
                        break
                if visible:
                    return visible, scan_cursor
                # All rows were invisible/filtered; continue waiting from updated scan_cursor.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return [], scan_cursor
            with self._cond:
                if self._closed:
                    return [], scan_cursor
                self._cond.wait(timeout=min(remaining, 0.5))

    # ── SSE Connection Presence Tracking ──

    def connect_stream(self, participant_id: str) -> None:
        pid = str(participant_id)
        became_online = False
        with self._cond:
            prev = self._stream_counts.get(pid, 0)
            self._stream_counts[pid] = prev + 1
            was_disconnected = pid in self._disconnected_streams
            self._disconnected_streams.discard(pid)
            became_online = prev == 0 and was_disconnected
        if became_online:
            eff = self.effective_presence(pid)
            self.emit(
                "presence",
                "presence.updated",
                pid,
                "participant",
                pid,
                {"presence": eff, "connected": True},
                audience=None,
            )

    def disconnect_stream(self, participant_id: str) -> None:
        pid = str(participant_id)
        went_offline = False
        with self._cond:
            prev = self._stream_counts.get(pid, 0)
            if prev <= 1:
                self._stream_counts.pop(pid, None)
                self._disconnected_streams.add(pid)
                went_offline = prev == 1
            else:
                self._stream_counts[pid] = prev - 1
        if went_offline and not self._closed:
            eff = self.effective_presence(pid)
            try:
                self.emit(
                    "presence",
                    "presence.updated",
                    pid,
                    "participant",
                    pid,
                    {"presence": eff, "connected": False},
                    audience=None,
                )
            except Exception:
                pass

    def active_connection_count(self, participant_id: str) -> int:
        with self._cond:
            return int(self._stream_counts.get(str(participant_id), 0))

    def effective_presence(self, participant_id: str, raw_presence: dict[str, Any] | None = None) -> dict[str, Any]:
        """Compute effective displayed presence without mutating persisted `focus`/`resting`/`away`."""
        pid = str(participant_id)
        base = dict(raw_presence) if isinstance(raw_presence, dict) else None
        if base is None and self.auth is not None:
            prof = self.auth.get_participant(pid, include_permissions=False)
            if prof and isinstance(prof.get("presence"), dict):
                base = dict(prof["presence"])
        if base is None:
            base = {"status": "online", "delivery_mode": "normal", "updated_at": 0.0}
        with self._cond:
            count = self._stream_counts.get(pid, 0)
            disconnected = pid in self._disconnected_streams
        status = str(base.get("status") or "online")
        # Preserve persisted focus/resting/away preferences; only drop online -> offline when stream closed.
        if count == 0 and disconnected and status == "online":
            base["status"] = "offline"
        elif count > 0 and status == "offline":
            base["status"] = "online"
        return base

    def stream_sse(
        self,
        handler,
        principal: Principal,
        *,
        after: int = 0,
        topics: str | Iterable[str] | None = None,
        heartbeat_sec: float = 15.0,
    ) -> None:
        """Serve `GET /api/events/stream` SSE over an HTTP handler."""
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.close_connection = True

        self.connect_stream(principal.participant_id)
        cursor = max(0, int(after))
        try:
            # Send initial comment immediately so clients know the stream is established.
            handler.wfile.write(f": connected {self.db.now():.3f}\n\n".encode("utf-8"))
            handler.wfile.flush()

            # Replay backlog first.
            while not self._closed:
                page = self.poll(principal, after=cursor, limit=200, topics=topics)
                batch = page["events"]
                if not batch:
                    cursor = max(cursor, self.latest_seq())
                    break
                for ev in batch:
                    cursor = max(cursor, int(ev["seq"]))
                    frame = f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    handler.wfile.write(frame.encode("utf-8"))
                handler.wfile.flush()
                if not page["has_more"]:
                    break

            # Live tail loop.
            while not self._closed:
                events, cursor = self.wait_next(
                    principal,
                    after=cursor,
                    topics=topics,
                    timeout=heartbeat_sec,
                    limit=100,
                )
                if self._closed:
                    break
                if events:
                    for ev in events:
                        frame = f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                        handler.wfile.write(frame.encode("utf-8"))
                    handler.wfile.flush()
                else:
                    handler.wfile.write(f": ping {self.db.now():.3f}\n\n".encode("utf-8"))
                    handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.disconnect_stream(principal.participant_id)

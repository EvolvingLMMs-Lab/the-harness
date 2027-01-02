"""Capability 4: Unified Calendar Service (`/api/calendar/*`).

Implements v2 Contract §3.2(4):
- Unified cross-participant calendar storage in `platform.sqlite3`.
- Scope & permission isolation: `self` (`calendar.self`), `all` (`calendar.all.read`),
  `participant:<id>` (`calendar.all.read` or object ACL `read`); writes for others require
  `calendar.all.write` or object ACL `write`.
- Local wall-clock recurring expansion (`daily` / `weekly` / `FREQ=DAILY` / `FREQ=WEEKLY`).
- Soft delete and restore.
- One-time lossless import of existing `agents/<id>/calendar.json`.
- Zero model-wakeup clocks (Contract §4.2).
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import secrets
from typing import Any

from ..host.acl import AclStore
from ..host.auth import NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB
from .events import EventBus

_REPEAT_DAYS = {
    "daily": 1,
    "weekly": 7,
    "freq=daily": 1,
    "freq=weekly": 7,
}


def _parse_ts(value: Any, *, default: float | None = None) -> float:
    if value is None or value == "":
        if default is not None:
            return float(default)
        raise ValueError("timestamp is required")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value)
        if not math.isfinite(ts):
            raise ValueError(f"timestamp must be finite: {value!r}")
        return ts
    text = str(value).strip()
    try:
        ts = float(text)
    except ValueError:
        pass
    else:
        if not math.isfinite(ts):
            raise ValueError(f"timestamp must be finite: {value!r}")
        return ts
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError as exc:
        raise ValueError(f"invalid timestamp: {value!r}") from exc


def _normalize_rrule(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    text = str(raw).strip()
    if not text:
        return None
    low = text.lower()
    if low in ("daily", "freq=daily"):
        return "FREQ=DAILY"
    if low in ("weekly", "freq=weekly"):
        return "FREQ=WEEKLY"
    if low.startswith("freq=daily"):
        return "FREQ=DAILY"
    if low.startswith("freq=weekly"):
        return "FREQ=WEEKLY"
    raise ValueError("rrule must be daily, weekly, FREQ=DAILY, or FREQ=WEEKLY")


def _rrule_days(rrule: str | None) -> int | None:
    if not rrule:
        return None
    return _REPEAT_DAYS.get(str(rrule).strip().lower())


def _latest_occurrence_ts(start_ts: float, rrule: str | None, when: float) -> float:
    """Latest scheduled local-wall-clock occurrence start <= `when`, or `start_ts` if still upcoming."""
    days_step = _rrule_days(rrule)
    if not days_step or when <= start_ts:
        return start_ts
    step_secs = days_step * 86400.0
    base_dt = datetime.fromtimestamp(start_ts)
    k = max(0, int((when - start_ts) // step_secs))
    while k > 0 and (base_dt + timedelta(days=days_step * k)).timestamp() > when:
        k -= 1
    while (base_dt + timedelta(days=days_step * (k + 1))).timestamp() <= when:
        k += 1
    return start_ts if k == 0 else (base_dt + timedelta(days=days_step * k)).timestamp()


def _parse_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _expand_occurrences(event: dict[str, Any], low: float, high: float) -> list[dict[str, Any]]:
    """Expand an event across `[low, high)` preserving local wall-clock time."""
    start = float(event["start_ts"])
    end = float(event["end_ts"])
    duration = max(0.0, end - start)
    days_step = _rrule_days(event.get("rrule"))
    if not days_step:
        if end >= low and start <= high:
            return [{
                **event,
                "occurrence_start": start,
                "occurrence_end": end,
            }]
        return []

    step_secs = days_step * 86400.0
    k = max(0, int((low - start) // step_secs) - 1)
    base_dt = datetime.fromtimestamp(start)
    out: list[dict[str, Any]] = []
    # Cap expansion to avoid runaway ranges (e.g., 100-year queries).
    max_occ = 500
    while len(out) < max_occ:
        occ_start = start if k == 0 else (base_dt + timedelta(days=days_step * k)).timestamp()
        occ_end = occ_start + duration
        if occ_start > high:
            break
        if occ_end >= low:
            out.append({
                **event,
                "start": occ_start,
                "end": occ_end,
                "occurrence_start": occ_start,
                "occurrence_end": occ_end,
                "occurrence_index": k,
            })
        k += 1
    return out


class CalendarService:
    """Unified cross-participant calendar CRUD & expansion service."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents")
        self.db = db
        self.events = events
        self.acl = acl
        self._ensure_schema()
        self._import_legacy_once()

    def _ensure_schema(self) -> None:
        with self.db.transaction() as conn:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(calendar_events)").fetchall()}
            if "metadata_json" not in cols:
                conn.execute("ALTER TABLE calendar_events ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'")

    def _import_legacy_once(self) -> None:
        if self.db.meta_get("migrated_calendar") == "1":
            return
        agents_dir = self._agents_root
        if not agents_dir.is_dir():
            self.db.meta_set("migrated_calendar", "1")
            return
        now = self.db.now()
        with self.db.transaction() as conn:
            for entry in sorted(agents_dir.iterdir()):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                cal_file = entry / "calendar.json"
                if not cal_file.is_file():
                    continue
                try:
                    rows = json.loads(cal_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(rows, list):
                    continue
                owner_id = entry.name
                for r in rows:
                    if not isinstance(r, dict) or not r.get("title"):
                        continue
                    eid = str(r.get("id") or f"cal_{secrets.token_hex(8)}")
                    try:
                        start_ts = float(r.get("at") or now)
                    except (TypeError, ValueError):
                        continue
                    end_raw = r.get("until")
                    has_end = end_raw not in (None, "")
                    end_ts = float(end_raw) if has_end else start_ts + 3600.0
                    rrule = None
                    try:
                        rrule = _normalize_rrule(r.get("repeat"))
                    except ValueError:
                        rrule = None
                    raw_by = str(r.get("by") or "").strip()
                    if raw_by == "agent":
                        created_by = owner_id
                        by_role = "agent"
                    elif raw_by in ("", "owner", "local"):
                        created_by = "owner"
                        by_role = "owner"
                    else:
                        created_by = raw_by
                        by_role = raw_by
                    created_at = float(r.get("created") or now)
                    meta: dict[str, Any] = {
                        "kind": str(r.get("kind") or ("plan" if by_role == "agent" else "task")),
                        "has_end": has_end,
                        "by": by_role,
                    }
                    if r.get("chat"):
                        meta["chat"] = str(r["chat"])
                    if r.get("place"):
                        meta["place"] = str(r["place"])
                    for mkey in ("missed", "done", "done_through", "outcome", "completed_at", "occurrence_results"):
                        if r.get(mkey) is not None:
                            meta[mkey] = r[mkey]
                    conn.execute(
                        "INSERT OR IGNORE INTO calendar_events "
                        "(event_id, owner_id, created_by, title, start_ts, end_ts, all_day, rrule, "
                        "participants_json, notes, status, metadata_json, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, 0, ?, '[]', ?, 'active', ?, ?, ?)",
                        (
                            f"leg_{owner_id}_{eid}",
                            owner_id,
                            created_by,
                            str(r["title"])[:200],
                            start_ts,
                            max(start_ts, end_ts),
                            rrule,
                            str(r.get("note") or "")[:1000],
                            json.dumps(meta, ensure_ascii=False),
                            created_at,
                            created_at,
                        ),
                    )
        self.db.meta_set("migrated_calendar", "1")

    def _can_read_owner(self, principal: Principal, owner_id: str) -> bool:
        if owner_id == principal.participant_id:
            return principal.has_permission("calendar.self")
        if principal.has_permission("calendar.all.read"):
            return True
        return self.acl.evaluate("calendar", owner_id, principal.participant_id, "read", default="deny").effect == "allow"

    def _can_write_owner(self, principal: Principal, owner_id: str, event_id: str | None = None) -> bool:
        if owner_id == principal.participant_id:
            return principal.has_permission("calendar.self")
        if principal.has_permission("calendar.all.write"):
            return True
        if self.acl.evaluate("calendar", owner_id, principal.participant_id, "write", default="deny").effect == "allow":
            return True
        if event_id and self.acl.evaluate("calendar", event_id, principal.participant_id, "write", default="deny").effect == "allow":
            return True
        return False

    @staticmethod
    def _format_row(row) -> dict[str, Any]:
        try:
            participants = json.loads(row["participants_json"]) if row["participants_json"] else []
        except ValueError:
            participants = []
        try:
            raw_meta = row["metadata_json"]
        except (IndexError, KeyError):
            raw_meta = None
        meta = _parse_metadata(raw_meta)
        out = {
            "id": str(row["event_id"]),
            "event_id": str(row["event_id"]),
            "owner_id": str(row["owner_id"]),
            "created_by": str(row["created_by"]),
            "title": str(row["title"]),
            "start": float(row["start_ts"]),
            "end": float(row["end_ts"]),
            "start_ts": float(row["start_ts"]),
            "end_ts": float(row["end_ts"]),
            "all_day": bool(row["all_day"]),
            "rrule": str(row["rrule"]) if row["rrule"] else None,
            "participants": participants if isinstance(participants, list) else [],
            "notes": str(row["notes"] or ""),
            "status": str(row["status"] or "active"),
            "kind": str(meta.get("kind") or "task"),
            "has_end": bool(meta["has_end"]) if "has_end" in meta else True,
            "metadata": meta,
            "deleted": row["deleted_at"] is not None,
            "deleted_at": float(row["deleted_at"]) if row["deleted_at"] is not None else None,
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        if meta.get("chat"):
            out["chat"] = str(meta["chat"])
        if meta.get("place"):
            out["place"] = str(meta["place"])
        return out

    def list_owner_events(self, owner_id: str, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        """Read unexpanded events owned by `owner_id` (used by the resident agent runtime bridge)."""
        oid = str(owner_id or "").strip()
        if not oid:
            return []
        with self.db.lock() as conn:
            sql = "SELECT * FROM calendar_events WHERE owner_id = ? "
            if not include_deleted:
                sql += "AND deleted_at IS NULL "
            sql += "ORDER BY start_ts ASC, event_id ASC"
            rows = conn.execute(sql, (oid,)).fetchall()
        return [self._format_row(r) for r in rows]

    def get_owner_event(
        self,
        owner_id: str,
        event_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        """Fetch a single event owned by `owner_id`, or `None` if absent."""
        oid = str(owner_id or "").strip()
        eid = str(event_id or "").strip()
        if not oid or not eid:
            return None
        with self.db.lock() as conn:
            sql = "SELECT * FROM calendar_events WHERE owner_id = ? AND event_id = ? "
            if not include_deleted:
                sql += "AND deleted_at IS NULL"
            row = conn.execute(sql, (oid, eid)).fetchone()
        return self._format_row(row) if row is not None else None

    def update_owner_metadata(
        self,
        owner_id: str,
        event_id: str,
        metadata: dict[str, Any],
        *,
        note: str | None = None,
        emit: bool = False,
    ) -> dict[str, Any] | None:
        """Persist runtime execution metadata (`done`, `done_through`, `outcome`, etc.) on an owner's event."""
        oid = str(owner_id or "").strip()
        eid = str(event_id or "").strip()
        if not oid or not eid:
            return None
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM calendar_events WHERE owner_id = ? AND event_id = ? AND deleted_at IS NULL",
                (oid, eid),
            ).fetchone()
            if row is None:
                return None
            clean_meta = {k: v for k, v in dict(metadata or {}).items() if v is not None}
            new_notes = str(row["notes"] or "")
            if note is not None and not new_notes.strip():
                new_notes = str(note).strip()[:2000]
            conn.execute(
                "UPDATE calendar_events SET metadata_json = ?, notes = ?, updated_at = ? WHERE event_id = ?",
                (json.dumps(clean_meta, ensure_ascii=False), new_notes, now, eid),
            )
            updated = self._format_row(conn.execute("SELECT * FROM calendar_events WHERE event_id = ?", (eid,)).fetchone())
        if emit:
            aud_participants = sorted({updated["owner_id"], updated["created_by"], *updated["participants"]})
            self.events.emit(
                "calendar",
                "calendar.event.updated",
                oid,
                "calendar",
                eid,
                {"owner_id": updated["owner_id"], "title": updated["title"], "start": updated["start"], "end": updated["end"]},
                audience={"participants": aud_participants, "perm": "calendar.all.read"},
            )
        return updated

    def list_events(
        self,
        principal: Principal,
        *,
        scope: str = "self",
        from_raw: Any = None,
        to_raw: Any = None,
        tz: str | None = None,
        q: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        raw_scope = str(scope or "self").strip()
        target_owner: str | None = None
        if raw_scope == "self":
            _require_cap(principal, "calendar.self", "calendar:self")
            target_owner = principal.participant_id
        elif raw_scope == "all":
            _require_cap(principal, "calendar.all.read", "calendar:all")
            target_owner = None
        elif raw_scope.startswith("participant:"):
            target_owner = raw_scope.split(":", 1)[1].strip()
            if not target_owner:
                raise ValueError("scope participant:<id> requires a participant id")
            if not self._can_read_owner(principal, target_owner):
                perm = "calendar.self" if target_owner == principal.participant_id else "calendar.all.read"
                raise PermissionDeniedError(
                    f"not authorized to read calendar for {target_owner!r}",
                    permission=perm,
                    target=f"calendar:{target_owner}",
                )
        else:
            raise ValueError("scope must be self, all, or participant:<id>")

        now = self.db.now()
        from_ts = _parse_ts(from_raw, default=now - 365 * 86400.0) if from_raw not in (None, "") else None
        to_ts = _parse_ts(to_raw, default=now + 365 * 86400.0) if to_raw not in (None, "") else None
        needle = str(q or "").strip().casefold()

        with self.db.lock() as conn:
            sql = "SELECT * FROM calendar_events WHERE 1=1 "
            params: list[Any] = []
            if not include_deleted:
                sql += "AND deleted_at IS NULL "
            if target_owner is not None:
                sql += "AND owner_id = ? "
                params.append(target_owner)
            sql += "ORDER BY start_ts ASC, event_id ASC"
            rows = conn.execute(sql, params).fetchall()

        events_out: list[dict[str, Any]] = []
        for r in rows:
            ev = self._format_row(r)
            if needle:
                if needle not in ev["title"].casefold() and needle not in ev["notes"].casefold():
                    continue
            if from_ts is not None and to_ts is not None:
                events_out.extend(_expand_occurrences(ev, from_ts, to_ts))
            else:
                events_out.append(ev)

        events_out.sort(key=lambda item: (float(item.get("occurrence_start", item["start_ts"])), item["event_id"]))
        return {
            "ok": True,
            "scope": raw_scope,
            "items": events_out,
            "events": events_out,
        }

    def create_event(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        owner_id = str(body.get("owner_id") or principal.participant_id).strip()
        if not owner_id:
            owner_id = principal.participant_id
        if not self._can_write_owner(principal, owner_id):
            perm = "calendar.self" if owner_id == principal.participant_id else "calendar.all.write"
            raise PermissionDeniedError(
                f"not authorized to create calendar event for {owner_id!r}",
                permission=perm,
                target=f"calendar:{owner_id}",
            )

        title = " ".join(str(body.get("title") or "").split()).strip()[:200]
        if not title:
            raise ValueError("calendar event title is required")
        start_ts = _parse_ts(body.get("start") if "start" in body else body.get("at"))
        raw_end = body.get("end") if "end" in body else body.get("until")
        end_ts = _parse_ts(raw_end) if raw_end not in (None, "") else start_ts + 3600.0
        if end_ts < start_ts:
            raise ValueError("calendar event end must be >= start")
        all_day = bool(body.get("all_day"))
        rrule = _normalize_rrule(body.get("rrule") if "rrule" in body else body.get("repeat"))
        participants = [str(p).strip() for p in (body.get("participants") or []) if str(p or "").strip()]
        notes = str(body.get("notes") if "notes" in body else (body.get("note") or ""))[:2000]
        status = str(body.get("status") or "active").strip() or "active"

        now = self.db.now()
        placed_at = _parse_ts(body["placed_at"]) if body.get("placed_at") not in (None, "") else now
        raw_meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else None
        meta = dict(raw_meta) if raw_meta is not None else {}
        if "has_end" in body:
            meta["has_end"] = bool(body["has_end"])
        elif "has_end" not in meta:
            meta["has_end"] = raw_end not in (None, "")
        if body.get("kind"):
            meta["kind"] = str(body["kind"]).strip()
        elif "kind" not in meta:
            meta["kind"] = "task"
        if body.get("chat"):
            meta["chat"] = str(body["chat"]).strip()
        if body.get("place"):
            meta["place"] = str(body["place"]).strip()
        if raw_meta is None or ("missed" not in raw_meta and "done" not in raw_meta):
            if start_ts <= placed_at:
                meta["missed"] = placed_at
                meta["done"] = placed_at
                meta["done_through"] = _latest_occurrence_ts(start_ts, rrule, placed_at)
        clean_meta = {k: v for k, v in meta.items() if v is not None}

        event_id = f"cal_{secrets.token_hex(10)}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO calendar_events "
                "(event_id, owner_id, created_by, title, start_ts, end_ts, all_day, rrule, "
                "participants_json, notes, status, metadata_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    owner_id,
                    principal.participant_id,
                    title,
                    start_ts,
                    end_ts,
                    1 if all_day else 0,
                    rrule,
                    json.dumps(participants, ensure_ascii=False),
                    notes,
                    status,
                    json.dumps(clean_meta, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM calendar_events WHERE event_id = ?", (event_id,)).fetchone()
            ev = self._format_row(row)

        aud_participants = sorted({owner_id, principal.participant_id, *participants})
        self.events.emit(
            "calendar",
            "calendar.event.created",
            principal.participant_id,
            "calendar",
            event_id,
            {"owner_id": owner_id, "title": title, "start": start_ts, "end": end_ts, "rrule": rrule},
            audience={"participants": aud_participants, "perm": "calendar.all.read"},
        )
        return {"ok": True, "event": ev}

    def update_event(self, principal: Principal, event_id: str, body: dict[str, Any]) -> dict[str, Any]:
        eid = str(event_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM calendar_events WHERE event_id = ? AND deleted_at IS NULL", (eid,)).fetchone()
            if row is None:
                raise NotFoundError(f"calendar event {eid!r} not found", target=f"calendar:{eid}")
            owner_id = str(row["owner_id"])
            if not self._can_write_owner(principal, owner_id, eid):
                perm = "calendar.self" if owner_id == principal.participant_id else "calendar.all.write"
                raise PermissionDeniedError(
                    f"not authorized to modify calendar event {eid!r}",
                    permission=perm,
                    target=f"calendar:{eid}",
                )

            title = str(row["title"])
            if "title" in body:
                title = " ".join(str(body["title"] or "").split()).strip()[:200]
                if not title:
                    raise ValueError("calendar event title cannot be empty")
            start_ts = _parse_ts(body["start"]) if "start" in body else (_parse_ts(body["at"]) if "at" in body else float(row["start_ts"]))
            if "end" in body:
                end_ts = _parse_ts(body["end"]) if body["end"] not in (None, "") else start_ts + 3600.0
            elif "until" in body:
                end_ts = _parse_ts(body["until"]) if body["until"] not in (None, "") else start_ts + 3600.0
            else:
                end_ts = float(row["end_ts"])
            if end_ts < start_ts:
                raise ValueError("calendar event end must be >= start")
            all_day = bool(body["all_day"]) if "all_day" in body else bool(row["all_day"])
            rrule = _normalize_rrule(body["rrule"]) if "rrule" in body else (_normalize_rrule(body["repeat"]) if "repeat" in body else row["rrule"])
            participants_raw = body.get("participants")
            participants_json = (
                json.dumps([str(p).strip() for p in participants_raw if str(p or "").strip()], ensure_ascii=False)
                if isinstance(participants_raw, list)
                else str(row["participants_json"])
            )
            notes = str(body["notes"])[:2000] if "notes" in body else (str(body["note"])[:2000] if "note" in body else str(row["notes"]))
            status = str(body["status"]).strip() if "status" in body and str(body["status"]).strip() else str(row["status"])

            existing_meta = _parse_metadata(row["metadata_json"])
            raw_meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else None
            meta = dict(raw_meta) if raw_meta is not None else dict(existing_meta)
            placed_at = _parse_ts(body["placed_at"]) if body.get("placed_at") not in (None, "") else now
            if "has_end" in body:
                meta["has_end"] = bool(body["has_end"])
            elif "end" in body:
                meta["has_end"] = body["end"] not in (None, "")
            elif "until" in body:
                meta["has_end"] = body["until"] not in (None, "")
            if "kind" in body and str(body["kind"] or "").strip():
                meta["kind"] = str(body["kind"]).strip()
            if "chat" in body:
                chat_val = str(body["chat"] or "").strip()
                if chat_val:
                    meta["chat"] = chat_val
                else:
                    meta.pop("chat", None)
            if "place" in body:
                place_val = str(body["place"] or "").strip()
                if place_val:
                    meta["place"] = place_val
                else:
                    meta.pop("place", None)

            start_changed = ("start" in body or "at" in body) and start_ts != float(row["start_ts"])
            rrule_changed = ("rrule" in body or "repeat" in body) and rrule != row["rrule"]
            if raw_meta is None:
                if start_changed:
                    for key in ("done", "done_through", "completed_at", "outcome", "occurrence_results", "missed"):
                        meta.pop(key, None)
                    if start_ts <= placed_at:
                        meta["missed"] = placed_at
                        meta["done"] = placed_at
                        meta["done_through"] = _latest_occurrence_ts(start_ts, rrule, placed_at)
                elif rrule_changed:
                    meta.pop("occurrence_results", None)
                    if meta.get("done") is not None:
                        done_ts = float(meta["done"])
                        meta["done_through"] = _latest_occurrence_ts(start_ts, rrule, done_ts) if done_ts >= start_ts else done_ts
            clean_meta = {k: v for k, v in meta.items() if v is not None}

            conn.execute(
                "UPDATE calendar_events SET title = ?, start_ts = ?, end_ts = ?, all_day = ?, rrule = ?, "
                "participants_json = ?, notes = ?, status = ?, metadata_json = ?, updated_at = ? WHERE event_id = ?",
                (
                    title,
                    start_ts,
                    end_ts,
                    1 if all_day else 0,
                    rrule,
                    participants_json,
                    notes,
                    status,
                    json.dumps(clean_meta, ensure_ascii=False),
                    now,
                    eid,
                ),
            )
            updated = self._format_row(conn.execute("SELECT * FROM calendar_events WHERE event_id = ?", (eid,)).fetchone())

        aud_participants = sorted({updated["owner_id"], principal.participant_id, *updated["participants"]})
        self.events.emit(
            "calendar",
            "calendar.event.updated",
            principal.participant_id,
            "calendar",
            eid,
            {"owner_id": updated["owner_id"], "title": updated["title"], "start": updated["start"], "end": updated["end"]},
            audience={"participants": aud_participants, "perm": "calendar.all.read"},
        )
        return {"ok": True, "event": updated}

    def delete_event(self, principal: Principal, event_id: str) -> dict[str, Any]:
        eid = str(event_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM calendar_events WHERE event_id = ? AND deleted_at IS NULL", (eid,)).fetchone()
            if row is None:
                raise NotFoundError(f"calendar event {eid!r} not found", target=f"calendar:{eid}")
            owner_id = str(row["owner_id"])
            if not self._can_write_owner(principal, owner_id, eid):
                perm = "calendar.self" if owner_id == principal.participant_id else "calendar.all.write"
                raise PermissionDeniedError(
                    f"not authorized to delete calendar event {eid!r}",
                    permission=perm,
                    target=f"calendar:{eid}",
                )
            conn.execute("UPDATE calendar_events SET deleted_at = ?, updated_at = ? WHERE event_id = ?", (now, now, eid))
            ev = self._format_row(conn.execute("SELECT * FROM calendar_events WHERE event_id = ?", (eid,)).fetchone())

        aud_participants = sorted({ev["owner_id"], principal.participant_id, *ev["participants"]})
        self.events.emit(
            "calendar",
            "calendar.event.deleted",
            principal.participant_id,
            "calendar",
            eid,
            {"owner_id": ev["owner_id"], "event_id": eid},
            audience={"participants": aud_participants, "perm": "calendar.all.read"},
        )
        return {"ok": True, "event_id": eid, "deleted": True, "event": ev}

    def restore_event(self, principal: Principal, event_id: str) -> dict[str, Any]:
        eid = str(event_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM calendar_events WHERE event_id = ?", (eid,)).fetchone()
            if row is None:
                raise NotFoundError(f"calendar event {eid!r} not found", target=f"calendar:{eid}")
            owner_id = str(row["owner_id"])
            if not self._can_write_owner(principal, owner_id, eid):
                perm = "calendar.self" if owner_id == principal.participant_id else "calendar.all.write"
                raise PermissionDeniedError(
                    f"not authorized to restore calendar event {eid!r}",
                    permission=perm,
                    target=f"calendar:{eid}",
                )
            conn.execute("UPDATE calendar_events SET deleted_at = NULL, updated_at = ? WHERE event_id = ?", (now, eid))
            ev = self._format_row(conn.execute("SELECT * FROM calendar_events WHERE event_id = ?", (eid,)).fetchone())

        aud_participants = sorted({ev["owner_id"], principal.participant_id, *ev["participants"]})
        self.events.emit(
            "calendar",
            "calendar.event.updated",
            principal.participant_id,
            "calendar",
            eid,
            {"owner_id": ev["owner_id"], "restored": True, "title": ev["title"]},
            audience={"participants": aud_participants, "perm": "calendar.all.read"},
        )
        return {"ok": True, "event": ev}

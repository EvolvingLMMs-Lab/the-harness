"""Unified Live Task Board (`tasks.json`) — Push-over-Ask read-only projections (Unified Self v4).

Stores per-identity live tasks in `<identity>/tasks.json` using atomic writes plus thread +
file locks (zero SQLite handles), and computes audience-filtered, read-only projections with
live heartbeat staleness (`heartbeat_stale`) at read time.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock

from .experience import scrub_secrets

TASK_STATES = ("queued", "running", "blocked", "completed", "failed", "cancelled")
_VALID_TASK_STATES = frozenset(TASK_STATES)
_ACTIVE_TASK_STATES = frozenset({"queued", "running", "blocked"})
DEFAULT_HEARTBEAT_STALE_SECONDS = 120.0
MAX_TASKS = 200
_ROOM_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")

_SHARED_PROJECTION_FIELDS = (
    "task_id",
    "task_name",
    "state",
    "outline",
    "last_progress",
    "last_reported_at",
    "heartbeat_stale",
    "exit_code",
)


def normalize_audience(audience: str | None) -> str:
    """Validate and normalize task audience: `'private'` (default), `'shared'`, or `'room:<slug>'`."""
    raw = str(audience or "private").strip()
    if not raw:
        return "private"
    low = raw.lower()
    if low in ("private", "shared"):
        return low
    if low.startswith("room:"):
        slug = low.split(":", 1)[1].strip().lstrip("#")
        if not slug or not _ROOM_SLUG_RE.fullmatch(slug):
            raise ValueError(f"invalid room audience slug: {audience!r}")
        return f"room:{slug}"
    raise ValueError(f"invalid task audience {audience!r}; expected 'private', 'shared', or 'room:<slug>'")


def normalize_state(state: str | None) -> str:
    raw = str(state or "queued").strip().lower()
    if raw not in _VALID_TASK_STATES:
        raise ValueError(f"invalid task state {state!r}; expected one of {', '.join(TASK_STATES)}")
    return raw


def _clean_text(value: Any, max_chars: int) -> str:
    scrubbed = scrub_secrets(str(value or ""))
    collapsed = " ".join(scrubbed.split()).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max(1, max_chars - 1)].rstrip() + "…"


def _format_hms(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(float(ts)))


class TaskBoard:
    """Per-identity persistent Live Task Board backed by `<identity>/tasks.json`."""

    def __init__(self, identity_or_dir: Any, *, clock=time.time) -> None:
        if hasattr(identity_or_dir, "directory"):
            self.directory = Path(identity_or_dir.directory)
        else:
            self.directory = Path(identity_or_dir)
        self.path = self.directory / "tasks.json"
        self._lock_path = self.directory / ".tasks.lock"
        self._lock = threading.RLock()
        self.clock = clock

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(atomic_read_text(self.path))
        except (OSError, ValueError):
            return []
        if isinstance(raw, dict) and isinstance(raw.get("tasks"), list):
            return [dict(item) for item in raw["tasks"] if isinstance(item, dict) and item.get("task_id")]
        return []

    def _write_unlocked(self, tasks: list[dict[str, Any]]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        trimmed = tasks[-MAX_TASKS:]
        payload = {"schema": 1, "tasks": trimmed}
        atomic_write(
            self.path,
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            private=True,
        )

    def _snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                return []
            if not self._lock_path.exists():
                return self._read_unlocked()
            with file_lock(self._lock_path):
                return self._read_unlocked()

    def get(self, task_id: str) -> dict[str, Any] | None:
        tid = str(task_id or "").strip()
        if not tid:
            return None
        for row in self._snapshot():
            if str(row.get("task_id") or "") == tid:
                return dict(row)
        return None

    def upsert(
        self,
        *,
        task_name: str | None = None,
        task_id: str | None = None,
        audience: str | None = None,
        state: str | None = None,
        auth_rev: int | None = None,
        outline: str | None = None,
        last_progress: str | None = None,
        last_reported_at: float | None = None,
        heartbeat_stale_seconds: float | None = None,
        exit_code: int | None = None,
        raw_evidence_ref: str | None = None,
        origin_chat: str | None = None,
        origin_place: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a task on the unified Live Task Board atomically."""
        now = float(self.clock())
        clean_tid = str(task_id or "").strip()
        if clean_tid:
            if not _TASK_ID_RE.fullmatch(clean_tid):
                raise ValueError("task_id must be 1-64 alphanumeric/underscore/hyphen/colon/dot characters")
        else:
            clean_tid = f"tsk-{secrets.token_hex(4)}"

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                existing_idx = next((i for i, r in enumerate(rows) if str(r.get("task_id") or "") == clean_tid), None)
                existing = dict(rows[existing_idx]) if existing_idx is not None else None

                eff_name = (
                    _clean_text(task_name, 140)
                    if task_name is not None
                    else (str(existing.get("task_name") or "") if existing else "")
                )
                if not eff_name:
                    raise ValueError("task_name is required")

                eff_audience = (
                    normalize_audience(audience)
                    if audience is not None
                    else (normalize_audience(existing.get("audience")) if existing else "private")
                )
                eff_state = (
                    normalize_state(state)
                    if state is not None
                    else (normalize_state(existing.get("state")) if existing else "queued")
                )
                eff_auth_rev = (
                    max(1, int(auth_rev))
                    if auth_rev is not None
                    else max(1, int(existing.get("auth_rev") or 1) if existing else 1)
                )
                eff_outline = (
                    _clean_text(outline, 300)
                    if outline is not None
                    else (str(existing.get("outline") or "") if existing else "")
                )
                eff_progress = (
                    _clean_text(last_progress, 240)
                    if last_progress is not None
                    else (str(existing.get("last_progress") or "") if existing else "")
                )
                eff_reported_at = float(last_reported_at) if last_reported_at is not None else now
                if heartbeat_stale_seconds is not None:
                    eff_stale_sec = max(1.0, float(heartbeat_stale_seconds))
                elif existing is not None and existing.get("heartbeat_stale_seconds") is not None:
                    eff_stale_sec = max(1.0, float(existing["heartbeat_stale_seconds"]))
                else:
                    eff_stale_sec = DEFAULT_HEARTBEAT_STALE_SECONDS
                eff_exit_code = (
                    int(exit_code)
                    if exit_code is not None
                    else (existing.get("exit_code") if existing else None)
                )
                eff_evidence = (
                    str(raw_evidence_ref).strip()
                    if raw_evidence_ref is not None
                    else (str(existing.get("raw_evidence_ref") or "").strip() if existing else "")
                )
                eff_origin_chat = (
                    str(origin_chat).strip()
                    if origin_chat is not None
                    else (str(existing.get("origin_chat") or "").strip() if existing else "")
                )
                eff_origin_place = (
                    str(origin_place).strip()
                    if origin_place is not None
                    else (str(existing.get("origin_place") or "").strip() if existing else "")
                )

                record: dict[str, Any] = {
                    "task_id": clean_tid,
                    "task_name": eff_name,
                    "audience": eff_audience,
                    "state": eff_state,
                    "auth_rev": eff_auth_rev,
                    "outline": eff_outline,
                    "last_progress": eff_progress,
                    "last_reported_at": eff_reported_at,
                    "heartbeat_stale_seconds": eff_stale_sec,
                    "exit_code": eff_exit_code,
                    "raw_evidence_ref": eff_evidence or None,
                    "created_at": float(existing.get("created_at") or now) if existing else now,
                    "updated_at": now,
                }
                if eff_origin_chat:
                    record["origin_chat"] = eff_origin_chat
                if eff_origin_place:
                    record["origin_place"] = eff_origin_place

                if existing_idx is not None:
                    rows[existing_idx] = record
                else:
                    rows.append(record)
                self._write_unlocked(rows)
                return dict(record)

    def remove(self, task_id: str) -> bool:
        tid = str(task_id or "").strip()
        if not tid:
            return False
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                kept = [r for r in rows if str(r.get("task_id") or "") != tid]
                if len(kept) == len(rows):
                    return False
                self._write_unlocked(kept)
                return True

    def project(
        self,
        *,
        trust: str,
        room: str | None = None,
        now: float | None = None,
        include_terminal: bool = True,
    ) -> list[dict[str, Any]]:
        """Read-only audience-filtered projection with dynamic read-time `heartbeat_stale`.

        - `trust == 'private_owner'`: full visibility across all audiences and fields.
        - Shared / untrusted rooms: strictly filters to `audience in ('shared', f'room:{room}')`
          and projects ONLY whitelisted non-sensitive fields (never `raw_evidence_ref`, never
          private tasks, never other rooms' tasks)."""
        clean_trust = str(trust or "external_shared").strip()
        is_private = clean_trust == "private_owner"
        clean_room = str(room or "").strip().lstrip("#").lower()
        allowed_audiences = {"shared"}
        if clean_room:
            allowed_audiences.add(f"room:{clean_room}")
        cur_now = float(self.clock() if now is None else now)

        out: list[dict[str, Any]] = []
        for row in self._snapshot():
            state = str(row.get("state") or "queued")
            if not include_terminal and state not in _ACTIVE_TASK_STATES:
                continue
            aud = str(row.get("audience") or "private")
            if not is_private and aud not in allowed_audiences:
                continue
            last_rep = float(row.get("last_reported_at") or row.get("updated_at") or 0.0)
            stale_sec = max(1.0, float(row.get("heartbeat_stale_seconds") or DEFAULT_HEARTBEAT_STALE_SECONDS))
            stale = bool(state in _ACTIVE_TASK_STATES and (cur_now - last_rep) > stale_sec)
            projected: dict[str, Any] = {
                "task_id": str(row.get("task_id") or ""),
                "task_name": str(row.get("task_name") or ""),
                "state": state,
                "outline": str(row.get("outline") or ""),
                "last_progress": str(row.get("last_progress") or ""),
                "last_reported_at": last_rep,
                "heartbeat_stale": stale,
                "exit_code": row.get("exit_code"),
            }
            if stale:
                projected["stale_note"] = f"最后一次上报于 {_format_hms(last_rep)}"
            if is_private:
                projected["audience"] = aud
                projected["auth_rev"] = int(row.get("auth_rev") or 1)
                projected["heartbeat_stale_seconds"] = stale_sec
                if row.get("raw_evidence_ref"):
                    projected["raw_evidence_ref"] = str(row["raw_evidence_ref"])
                if row.get("origin_place"):
                    projected["origin_place"] = str(row["origin_place"])
            else:
                # Defensive whitelist enforcement: never leak raw_evidence_ref or private metadata.
                projected = {
                    k: v for k, v in projected.items()
                    if k in _SHARED_PROJECTION_FIELDS or k == "stale_note"
                }
            out.append(projected)
        return out

    def render_projection(
        self,
        *,
        trust: str,
        room: str | None = None,
        now: float | None = None,
        max_items: int = 16,
    ) -> str:
        """Render the read-only Live Task Board block for turn-context injection."""
        items = self.project(trust=trust, room=room, now=now)
        if not items:
            return ""
        is_private = str(trust or "external_shared").strip() == "private_owner"
        # Prioritize active tasks first, then most recently reported.
        items.sort(
            key=lambda item: (
                0 if item.get("state") in _ACTIVE_TASK_STATES else 1,
                -float(item.get("last_reported_at") or 0.0),
            )
        )
        lines = ["Live Task Board (read-only projection):"]
        for item in items[: max(1, int(max_items))]:
            tid = item["task_id"]
            name = item["task_name"]
            state = item["state"]
            details: list[str] = []
            if is_private and item.get("audience"):
                details.append(f"audience={item['audience']}")
            if item.get("outline"):
                details.append(f"outline={item['outline']}")
            if item.get("last_progress"):
                details.append(f"progress={item['last_progress']}")
            if item.get("exit_code") is not None:
                details.append(f"exit_code={item['exit_code']}")
            last_rep = float(item.get("last_reported_at") or 0.0)
            if item.get("heartbeat_stale"):
                details.append(f"heartbeat_stale=true ({item.get('stale_note') or ('最后一次上报于 ' + _format_hms(last_rep))})")
            elif last_rep > 0:
                details.append(f"last_reported={_format_hms(last_rep)}")
            if is_private and item.get("raw_evidence_ref"):
                details.append(f"evidence_ref={item['raw_evidence_ref']}")
            suffix = " | " + " | ".join(details) if details else ""
            lines.append(f"- [{tid} | {state}] {name}{suffix}")
        return "\n".join(lines)

"""Unified Live Task Board (`tasks.json`) & Outbox (`task_outbox.json`) — Unified Self v4.

Stores per-identity live tasks in `<identity>/tasks.json` and step-level outbox claims in
`<identity>/task_outbox.json` using atomic writes plus thread + file locks (zero SQLite
handles). Provides:
  - Read-only audience-filtered projections with live heartbeat staleness (`heartbeat_stale`).
    Both `outline` and `last_progress` are projected verbatim to shared rooms for room-visible
    tasks (`shared` / `room:<slug>`), so neither field may carry sensitive raw text or local paths.
  - Optimistic version CAS (`version` / `expected_version` -> `stale`).
  - Fail-closed task-level authorization CAS (`auth_rev` / `expected_auth_rev` / `revoked`):
    once a task's `auth_rev > 1` (tightened via `bump_auth` or scoped norm changes), omitting
    `expected_auth_rev` fails closed with `auth_rev_required`.
  - Atomic Outbox `Claim(task_id:step_seq)` with idempotent replay and crash recovery
    that forces interrupted non-idempotent steps into `outcome_unverified`.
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

from harness_agent.memory.experience import scrub_secrets

TASK_STATES = ("queued", "running", "blocked", "completed", "failed", "cancelled")
_VALID_TASK_STATES = frozenset(TASK_STATES)
_ACTIVE_TASK_STATES = frozenset({"queued", "running", "blocked"})
OUTBOX_STATES = ("claimed", "committed", "outcome_unverified", "failed")
_VALID_OUTBOX_STATES = frozenset(OUTBOX_STATES)
DEFAULT_HEARTBEAT_STALE_SECONDS = 120.0
MAX_TASKS = 200
MAX_OUTBOX_STEPS = 500
_ROOM_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")

# Whitelisted fields projected verbatim into shared-room contexts for `shared` / `room:<slug>` tasks.
# NOTE: `last_progress` has the exact same public exposure level as `outline`; never write
# sensitive raw content, secrets, or local filesystem paths into either field.
_SHARED_PROJECTION_FIELDS = (
    "task_id",
    "task_name",
    "state",
    "outline",
    "last_progress",
    "result_summary",
    "last_reported_at",
    "heartbeat_stale",
    "exit_code",
)


class TaskStaleError(ValueError):
    """Raised when optimistic task version CAS (`expected_version`) detects concurrent drift."""

    def __init__(
        self,
        task_id: str,
        *,
        expected_version: int,
        current_version: int,
        current_state: str = "",
        auth_rev: int = 1,
    ) -> None:
        self.task_id = str(task_id)
        self.expected_version = int(expected_version)
        self.current_version = int(current_version)
        self.current_state = str(current_state or "")
        self.auth_rev = int(auth_rev)
        super().__init__(
            f"stale task update for {self.task_id!r}: expected_version={self.expected_version}, "
            f"current_version={self.current_version} (state={self.current_state or 'unknown'})"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": "stale",
            "stale": True,
            "task_id": self.task_id,
            "expected_version": self.expected_version,
            "current_version": self.current_version,
            "current_state": self.current_state,
            "auth_rev": self.auth_rev,
        }


class TaskAuthError(ValueError):
    """Raised when task-level authorization CAS (`expected_auth_rev` / `revoked`) fails closed."""

    def __init__(
        self,
        task_id: str,
        *,
        reason: str = "auth_rev_mismatch",
        expected_auth_rev: int | None = None,
        current_auth_rev: int = 1,
        revoked: bool = False,
        revocation_reason: str | None = None,
    ) -> None:
        self.task_id = str(task_id)
        self.reason = str(reason or "auth_rev_mismatch")
        self.expected_auth_rev = int(expected_auth_rev) if expected_auth_rev is not None else None
        self.current_auth_rev = int(current_auth_rev)
        self.revoked = bool(revoked)
        self.revocation_reason = str(revocation_reason or "").strip() or None
        if self.reason == "task_revoked":
            detail = f" ({self.revocation_reason})" if self.revocation_reason else ""
            msg = f"task {self.task_id!r} authorization revoked (auth_rev={self.current_auth_rev}){detail}"
        elif self.reason == "auth_rev_required":
            msg = (
                f"task {self.task_id!r} requires explicit expected_auth_rev "
                f"(current_auth_rev={self.current_auth_rev} > 1 after authorization tightening)"
            )
        else:
            msg = (
                f"task {self.task_id!r} auth_rev mismatch: expected_auth_rev={self.expected_auth_rev}, "
                f"current_auth_rev={self.current_auth_rev}"
            )
        super().__init__(msg)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "error": self.reason,
            "reason": self.reason,
            "task_id": self.task_id,
            "expected_auth_rev": self.expected_auth_rev,
            "current_auth_rev": self.current_auth_rev,
            "revoked": self.revoked,
        }
        if self.revocation_reason:
            out["revocation_reason"] = self.revocation_reason
        return out


class OutboxTransitionError(ValueError):
    """Raised when an outbox step or parent task attempts an illegal state transition."""

    def __init__(
        self,
        task_id: str,
        step_seq: int,
        *,
        state: str,
        reason: str,
        idempotency_key: str | None = None,
    ) -> None:
        self.task_id = str(task_id)
        self.step_seq = int(step_seq)
        self.state = str(state)
        self.reason = str(reason)
        self.idempotency_key = str(idempotency_key or "").strip() or None
        super().__init__(
            f"outbox transition denied for {self.task_id}:{self.step_seq} "
            f"(state={self.state}, reason={self.reason})"
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "error": self.reason,
            "reason": self.reason,
            "task_id": self.task_id,
            "step_seq": self.step_seq,
            "state": self.state,
        }
        if self.idempotency_key:
            out["idempotency_key"] = self.idempotency_key
        return out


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


def _parse_optional_int(raw: Any, *, name: str, minimum: int = 0) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be an integer >= {minimum}")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer >= {minimum}") from exc
    if val < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return val


def _clean_text(value: Any, max_chars: int) -> str:
    scrubbed = scrub_secrets(str(value or ""))
    collapsed = " ".join(scrubbed.split()).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max(1, max_chars - 1)].rstrip() + "…"


def _format_hms(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(float(ts)))


def _format_hm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(float(ts)))


def _normalize_step_key(task_id: str, step_seq: int) -> tuple[str, int, str]:
    clean_tid = str(task_id or "").strip()
    if not clean_tid or not _TASK_ID_RE.fullmatch(clean_tid):
        raise ValueError("task_id must be 1-64 alphanumeric/underscore/hyphen/colon/dot characters")
    seq = _parse_optional_int(step_seq, name="step_seq", minimum=1)
    assert seq is not None
    return clean_tid, seq, f"{clean_tid}:{seq}"


def _assert_row_authorized(task_id: str, row: dict[str, Any], expected_auth_rev: int | None) -> int:
    """Shared fail-closed L4 task authorization CAS check.

    - Revoked tasks always raise `TaskAuthError(reason="task_revoked")`.
    - Tightened tasks (`auth_rev > 1`) fail closed with `auth_rev_required` when
      `expected_auth_rev` is omitted (`None`).
    - Any explicit `expected_auth_rev` mismatch raises `auth_rev_mismatch`.
    - Unrevoked baseline tasks (`auth_rev == 1`) still permit omitting `expected_auth_rev`.
    """
    cur_rev = max(1, int(row.get("auth_rev") or 1))
    if row.get("revoked") is True:
        raise TaskAuthError(
            task_id,
            reason="task_revoked",
            expected_auth_rev=expected_auth_rev,
            current_auth_rev=cur_rev,
            revoked=True,
            revocation_reason=row.get("revocation_reason"),
        )
    if expected_auth_rev is None and cur_rev > 1:
        raise TaskAuthError(
            task_id,
            reason="auth_rev_required",
            expected_auth_rev=None,
            current_auth_rev=cur_rev,
            revoked=False,
        )
    if expected_auth_rev is not None and cur_rev != expected_auth_rev:
        raise TaskAuthError(
            task_id,
            reason="auth_rev_mismatch",
            expected_auth_rev=expected_auth_rev,
            current_auth_rev=cur_rev,
            revoked=False,
        )
    return cur_rev


class TaskOutbox:
    """Persistent atomic Outbox for task steps (`<identity>/task_outbox.json`, zero SQLite handles).

    Enforces:
      - Unique `(task_id, step_seq)` claim before side-effect execution with stable `idempotency_key`.
      - Idempotent steps (`idempotent=True`) safely reclaim/replay using the identical `idempotency_key`.
      - Non-idempotent steps (`idempotent=False`) found still `claimed` after crash/restart transition
        automatically into `outcome_unverified` and refuse silent retries or direct completion until
        explicitly verified via `resolve_unverified(...)`.
    """

    def __init__(
        self,
        identity_or_dir: Any,
        *,
        task_board: TaskBoard | None = None,
        clock=time.time,
        auto_recover: bool = True,
    ) -> None:
        if hasattr(identity_or_dir, "directory"):
            self.directory = Path(identity_or_dir.directory)
        else:
            self.directory = Path(identity_or_dir)
        self.path = self.directory / "task_outbox.json"
        self._lock_path = self.directory / ".task_outbox.lock"
        self._lock = threading.RLock()
        self.clock = clock
        self.task_board = task_board
        self.epoch = secrets.token_hex(6)
        if auto_recover and self.path.exists():
            self.recover_inflight()

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(atomic_read_text(self.path))
        except (OSError, ValueError):
            return []
        if isinstance(raw, dict) and isinstance(raw.get("steps"), list):
            return [dict(item) for item in raw["steps"] if isinstance(item, dict) and item.get("step_key")]
        return []

    def _write_unlocked(self, steps: list[dict[str, Any]]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        trimmed = steps[-MAX_OUTBOX_STEPS:]
        payload = {"schema": 1, "steps": trimmed}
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

    def get(self, task_id: str, step_seq: int) -> dict[str, Any] | None:
        _, _, key = _normalize_step_key(task_id, step_seq)
        for row in self._snapshot():
            if str(row.get("step_key") or "") == key:
                return dict(row)
        return None

    def list_steps(self, task_id: str | None = None) -> list[dict[str, Any]]:
        clean_tid = str(task_id or "").strip()
        rows = self._snapshot()
        if clean_tid:
            rows = [r for r in rows if str(r.get("task_id") or "") == clean_tid]
        return [dict(r) for r in rows]

    def has_unverified(self, task_id: str) -> bool:
        clean_tid = str(task_id or "").strip()
        if not clean_tid:
            return False
        return any(
            str(r.get("task_id") or "") == clean_tid and str(r.get("state") or "") == "outcome_unverified"
            for r in self._snapshot()
        )

    def _check_task_auth(self, task_id: str, expected_auth_rev: int | None) -> int:
        exp_rev = _parse_optional_int(expected_auth_rev, name="expected_auth_rev", minimum=1)
        if self.task_board is None:
            return exp_rev if exp_rev is not None else 1
        row = self.task_board.assert_authorized(
            task_id,
            expected_auth_rev=exp_rev,
            allow_missing=(exp_rev is None),
        )
        if row is None:
            return 1
        return max(1, int(row.get("auth_rev") or 1))

    def claim(
        self,
        task_id: str,
        step_seq: int,
        *,
        kind: str = "action",
        idempotent: bool = True,
        expected_auth_rev: int | None = None,
        target: str = "",
        payload_summary: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Atomically claim `(task_id, step_seq)` before executing a side-effecting step."""
        clean_tid, seq, step_key = _normalize_step_key(task_id, step_seq)
        eff_auth_rev = self._check_task_auth(clean_tid, expected_auth_rev)
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str):
                raise ValueError("idempotency_key must be a string")
            eff_idem_key = idempotency_key.strip() or step_key
        else:
            eff_idem_key = step_key
        if len(eff_idem_key) > 128 or any(ord(ch) < 32 for ch in eff_idem_key):
            raise ValueError("idempotency_key must be 1..128 printable characters")
        is_idempotent = bool(idempotent)
        now = float(self.clock())

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                steps = self._read_unlocked()
                idx = next((i for i, r in enumerate(steps) if str(r.get("step_key") or "") == step_key), None)
                if idx is not None:
                    existing = dict(steps[idx])
                    cur_state = str(existing.get("state") or "claimed")
                    existing_idem = str(existing.get("idempotency_key") or step_key)
                    if cur_state == "committed":
                        out = dict(existing)
                        out["already_committed"] = True
                        return out
                    if cur_state == "outcome_unverified":
                        raise OutboxTransitionError(
                            clean_tid,
                            seq,
                            state="outcome_unverified",
                            reason="outcome_unverified_requires_verification",
                            idempotency_key=existing_idem,
                        )
                    if cur_state == "claimed":
                        if existing.get("idempotent") is True and is_idempotent:
                            existing["attempts"] = int(existing.get("attempts") or 1) + 1
                            existing["claim_epoch"] = self.epoch
                            existing["auth_rev"] = eff_auth_rev
                            existing["updated_at"] = now
                            steps[idx] = existing
                            self._write_unlocked(steps)
                            out = dict(existing)
                            out["reclaimed"] = True
                            return out
                        # Non-idempotent step left in-flight: force into outcome_unverified and refuse retry.
                        existing["state"] = "outcome_unverified"
                        existing["error"] = (
                            "non-idempotent step interrupted while in-flight; "
                            "outcome unverified — explicit verification required"
                        )
                        existing["updated_at"] = now
                        steps[idx] = existing
                        self._write_unlocked(steps)
                        raise OutboxTransitionError(
                            clean_tid,
                            seq,
                            state="outcome_unverified",
                            reason="non_idempotent_claim_interrupted",
                            idempotency_key=existing_idem,
                        )
                    if cur_state == "failed":
                        if existing.get("idempotent") is True and is_idempotent:
                            existing["state"] = "claimed"
                            existing["attempts"] = int(existing.get("attempts") or 1) + 1
                            existing["claim_epoch"] = self.epoch
                            existing["auth_rev"] = eff_auth_rev
                            existing["error"] = None
                            existing["updated_at"] = now
                            steps[idx] = existing
                            self._write_unlocked(steps)
                            out = dict(existing)
                            out["reclaimed"] = True
                            return out
                        raise OutboxTransitionError(
                            clean_tid,
                            seq,
                            state="failed",
                            reason="non_idempotent_step_already_failed",
                            idempotency_key=existing_idem,
                        )

                record: dict[str, Any] = {
                    "step_key": step_key,
                    "task_id": clean_tid,
                    "step_seq": seq,
                    "idempotency_key": eff_idem_key,
                    "kind": _clean_text(kind or "action", 80) or "action",
                    "idempotent": is_idempotent,
                    "state": "claimed",
                    "auth_rev": eff_auth_rev,
                    "target": _clean_text(target, 160),
                    "payload_summary": _clean_text(payload_summary, 240),
                    "claim_epoch": self.epoch,
                    "attempts": 1,
                    "receipt": None,
                    "error": None,
                    "verified_by": None,
                    "verification_note": None,
                    "created_at": now,
                    "updated_at": now,
                }
                steps.append(record)
                self._write_unlocked(steps)
                return dict(record)

    def commit(
        self,
        task_id: str,
        step_seq: int,
        *,
        expected_auth_rev: int | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Mark a `claimed` step as `committed` (fail-closed on revoked/mismatched auth_rev or unverified state)."""
        clean_tid, seq, step_key = _normalize_step_key(task_id, step_seq)
        self._check_task_auth(clean_tid, expected_auth_rev)
        now = float(self.clock())

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                steps = self._read_unlocked()
                idx = next((i for i, r in enumerate(steps) if str(r.get("step_key") or "") == step_key), None)
                if idx is None:
                    raise ValueError(f"outbox step not found: {step_key!r}")
                existing = dict(steps[idx])
                cur_state = str(existing.get("state") or "")
                existing_idem = str(existing.get("idempotency_key") or step_key)
                if cur_state == "committed":
                    return dict(existing)
                if cur_state == "outcome_unverified":
                    raise OutboxTransitionError(
                        clean_tid,
                        seq,
                        state="outcome_unverified",
                        reason="cannot_commit_unverified_step",
                        idempotency_key=existing_idem,
                    )
                if cur_state != "claimed":
                    raise OutboxTransitionError(
                        clean_tid,
                        seq,
                        state=cur_state,
                        reason=f"cannot_commit_from_{cur_state}",
                        idempotency_key=existing_idem,
                    )
                existing["state"] = "committed"
                existing["receipt"] = dict(receipt) if isinstance(receipt, dict) else receipt
                existing["error"] = None
                existing["updated_at"] = now
                steps[idx] = existing
                self._write_unlocked(steps)
                return dict(existing)

    def fail(self, task_id: str, step_seq: int, *, error: str) -> dict[str, Any]:
        """Record a confirmed pre-execution or explicit rejection failure on a `claimed` step."""
        clean_tid, seq, step_key = _normalize_step_key(task_id, step_seq)
        now = float(self.clock())

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                steps = self._read_unlocked()
                idx = next((i for i, r in enumerate(steps) if str(r.get("step_key") or "") == step_key), None)
                if idx is None:
                    raise ValueError(f"outbox step not found: {step_key!r}")
                existing = dict(steps[idx])
                cur_state = str(existing.get("state") or "")
                if cur_state in ("committed", "outcome_unverified"):
                    raise OutboxTransitionError(
                        clean_tid,
                        seq,
                        state=cur_state,
                        reason=f"cannot_fail_from_{cur_state}",
                        idempotency_key=existing.get("idempotency_key"),
                    )
                existing["state"] = "failed"
                existing["error"] = _clean_text(error, 240)
                existing["updated_at"] = now
                steps[idx] = existing
                self._write_unlocked(steps)
                return dict(existing)

    def recover_inflight(self, *, include_current_epoch: bool = False) -> dict[str, list[dict[str, Any]]]:
        """Crash/restart recovery scan over persisted `claimed` steps.

        - Idempotent steps (`idempotent=True`) stay `claimed` and are returned in `replayable`
          with their original `idempotency_key`.
        - Non-idempotent steps (`idempotent=False`) transition immediately to `outcome_unverified`
          and are returned in `marked_unverified` (never silently retried or marked completed).
        """
        now = float(self.clock())
        replayable: list[dict[str, Any]] = []
        marked_unverified: list[dict[str, Any]] = []

        with self._lock:
            if not self.path.exists():
                return {"replayable": [], "marked_unverified": []}
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                steps = self._read_unlocked()
                changed = False
                for idx, row in enumerate(steps):
                    if str(row.get("state") or "") != "claimed":
                        continue
                    if not include_current_epoch and str(row.get("claim_epoch") or "") == self.epoch:
                        continue
                    if row.get("idempotent") is True:
                        replayable.append(dict(row))
                    else:
                        updated = dict(row)
                        updated["state"] = "outcome_unverified"
                        updated["error"] = (
                            "interrupted while in-flight; outcome unverified — "
                            "explicit private/owner verification required before closure"
                        )
                        updated["updated_at"] = now
                        steps[idx] = updated
                        marked_unverified.append(dict(updated))
                        changed = True
                if changed:
                    self._write_unlocked(steps)
        return {"replayable": replayable, "marked_unverified": marked_unverified}

    def resolve_unverified(
        self,
        task_id: str,
        step_seq: int,
        *,
        outcome: str,
        verified_by: str = "owner",
        note: str = "",
    ) -> dict[str, Any]:
        """Explicitly close an `outcome_unverified` step after real-world/owner verification."""
        clean_tid, seq, step_key = _normalize_step_key(task_id, step_seq)
        clean_outcome = str(outcome or "").strip().lower()
        if clean_outcome not in ("committed", "failed"):
            raise ValueError("resolve_unverified outcome must be 'committed' or 'failed'")
        now = float(self.clock())

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                steps = self._read_unlocked()
                idx = next((i for i, r in enumerate(steps) if str(r.get("step_key") or "") == step_key), None)
                if idx is None:
                    raise ValueError(f"outbox step not found: {step_key!r}")
                existing = dict(steps[idx])
                cur_state = str(existing.get("state") or "")
                if cur_state != "outcome_unverified":
                    raise OutboxTransitionError(
                        clean_tid,
                        seq,
                        state=cur_state,
                        reason="step_is_not_outcome_unverified",
                        idempotency_key=existing.get("idempotency_key"),
                    )
                existing["state"] = clean_outcome
                existing["verified_by"] = _clean_text(verified_by or "owner", 80) or "owner"
                existing["verification_note"] = _clean_text(note, 240)
                if clean_outcome == "committed":
                    existing["error"] = None
                existing["updated_at"] = now
                steps[idx] = existing
                self._write_unlocked(steps)
                return dict(existing)


def _clean_departure_anchor(anchor: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(anchor, dict) or not anchor:
        return None
    out: dict[str, Any] = {}
    origin_room = _clean_text(str(anchor.get("origin_room") or "").strip().lstrip("#").lower(), 64)
    if origin_room:
        out["origin_room"] = origin_room
    origin_chat = _clean_text(anchor.get("origin_chat"), 120)
    if origin_chat:
        out["origin_chat"] = origin_chat
    what = _clean_text(anchor.get("what"), 160)
    if what:
        out["what"] = what
    anchor_msg_id = _clean_text(anchor.get("anchor_msg_id"), 64)
    if anchor_msg_id:
        out["anchor_msg_id"] = anchor_msg_id
    raw_seq = anchor.get("anchor_seq")
    if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq > 0:
        out["anchor_seq"] = raw_seq
    anchor_excerpt = _clean_text(anchor.get("anchor_excerpt"), 160)
    if anchor_excerpt:
        out["anchor_excerpt"] = anchor_excerpt
    raw_dep = anchor.get("departed_at")
    if isinstance(raw_dep, (int, float)) and not isinstance(raw_dep, bool) and raw_dep > 0:
        out["departed_at"] = float(raw_dep)
    return out or None


class TaskBoard:
    """Per-identity persistent Live Task Board backed by `<identity>/tasks.json`
    (with optional read-through projection of mounted `platform.tasks`)."""

    def __init__(self, identity_or_dir: Any, *, clock=time.time, platform=None, owner_id: str | None = None) -> None:
        if hasattr(identity_or_dir, "directory"):
            self.directory = Path(identity_or_dir.directory)
            default_owner = str(getattr(identity_or_dir, "id", "") or "").strip() or self.directory.name
            default_name = str(getattr(identity_or_dir, "name", "") or default_owner).strip() or default_owner
        else:
            self.directory = Path(identity_or_dir)
            default_owner = self.directory.name
            default_name = default_owner
        self.path = self.directory / "tasks.json"
        self._lock_path = self.directory / ".tasks.lock"
        self._lock = threading.RLock()
        self.clock = clock
        self._platform = platform
        self._owner_id = str(owner_id or default_owner).strip() or default_owner
        self._owner_name = default_name
        self.outbox = TaskOutbox(self.directory, task_board=self, clock=clock, auto_recover=True)

    def attach_platform(self, platform, *, owner_id: str | None = None) -> None:
        with self._lock:
            self._platform = platform
            if owner_id:
                self._owner_id = str(owner_id).strip()

    def _platform_tasks(self):
        plat = self._platform
        if plat is None:
            return None
        return getattr(plat, "tasks", None)

    def _platform_principal(self):
        from harness.sdk import DEFAULT_PARTICIPANT_PERMISSIONS, Principal

        pid = self._owner_id or "agent"
        auth = getattr(self._platform, "auth", None)
        if auth is not None:
            try:
                row = auth.get_participant(pid)
                if row is not None and isinstance(row.get("permissions"), (list, tuple, set, frozenset)):
                    return Principal(
                        participant_id=pid,
                        display_name=str(row.get("display_name") or self._owner_name or pid),
                        permissions=frozenset(row["permissions"]),
                        token_id="agent-runtime",
                    )
            except Exception:
                pass
        return Principal(
            participant_id=pid,
            display_name=self._owner_name or pid,
            permissions=frozenset(DEFAULT_PARTICIPANT_PERMISSIONS),
            token_id="agent-runtime",
        )

    @staticmethod
    def _platform_status_to_state(status: str) -> str:
        low = str(status or "open").strip().lower()
        return {
            "open": "queued",
            "claimed": "running",
            "completed": "completed",
            "cancelled": "cancelled",
        }.get(low, "queued")

    def _project_platform_tasks(
        self,
        *,
        is_private: bool,
        include_terminal: bool,
        existing_ids: set[str],
    ) -> list[dict[str, Any]]:
        ptasks = self._platform_tasks()
        if ptasks is None:
            return []
        try:
            principal = self._platform_principal()
            res = ptasks.list_tasks(principal, limit=200)
        except Exception:
            return []
        items = res.get("items") if isinstance(res, dict) else None
        if not isinstance(items, list):
            return []
        projected_rows: list[dict[str, Any]] = []
        for row in items:
            if not isinstance(row, dict):
                continue
            tid = str(row.get("task_id") or row.get("id") or "").strip()
            if not tid or tid in existing_ids:
                continue
            meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            visibility = str(meta.get("visibility") or "public").strip().lower()
            if not is_private and visibility == "assignee_only":
                continue
            board_status = str(row.get("status") or "open").strip().lower()
            state = self._platform_status_to_state(board_status)
            if not include_terminal and state not in _ACTIVE_TASK_STATES:
                continue
            raw_res = row.get("result")
            if isinstance(raw_res, dict):
                res_summary = _clean_text(raw_res.get("summary") or json.dumps(raw_res, ensure_ascii=False), 240)
            elif raw_res is not None:
                res_summary = _clean_text(raw_res, 240)
            else:
                res_summary = ""
            last_prog = _clean_text(meta.get("last_progress") or "", 240)
            updated_at = float(row.get("updated_at") or row.get("created_at") or 0.0)
            projected: dict[str, Any] = {
                "task_id": tid,
                "task_name": _clean_text(row.get("title") or tid, 140),
                "state": state,
                "outline": _clean_text(row.get("description") or "", 300),
                "last_progress": last_prog,
                "result_summary": res_summary,
                "last_reported_at": updated_at,
                "heartbeat_stale": False,
                "exit_code": meta.get("exit_code"),
            }
            if is_private:
                projected.update({
                    "id": tid,
                    "source": "platform",
                    "status": board_status,
                    "title": str(row.get("title") or ""),
                    "description": str(row.get("description") or ""),
                    "creator_id": str(row.get("creator_id") or ""),
                    "assignee_id": row.get("assignee_id"),
                    "audience": "private" if visibility == "assignee_only" else "shared",
                    "target_ref": row.get("target_ref"),
                    "condition": row.get("condition"),
                    "prerequisites": row.get("prerequisites"),
                    "reward_spec": row.get("reward_spec"),
                    "result": raw_res,
                    "metadata": dict(meta),
                    "created_at": float(row.get("created_at") or updated_at),
                    "updated_at": updated_at,
                })
            else:
                projected = {k: v for k, v in projected.items() if k in _SHARED_PROJECTION_FIELDS}
            projected_rows.append(projected)
        return projected_rows

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(atomic_read_text(self.path))
        except (OSError, ValueError):
            return []
        if isinstance(raw, dict) and isinstance(raw.get("tasks"), list):
            out: list[dict[str, Any]] = []
            for item in raw["tasks"]:
                if isinstance(item, dict) and item.get("task_id"):
                    row = dict(item)
                    row.setdefault("version", 1)
                    row.setdefault("auth_rev", 1)
                    row.setdefault("revoked", False)
                    out.append(row)
            return out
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

    def list_rows(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        """Internal host read of full task rows (never pass raw output to shared rooms)."""
        rows = self._snapshot()
        if active_only:
            return [dict(r) for r in rows if str(r.get("state") or "") in _ACTIVE_TASK_STATES]
        return [dict(r) for r in rows]

    def find_by_intention_id(self, intention_id: str) -> dict[str, Any] | None:
        """Find a task linked to `intention_id` via `handoff-<id>` or `linked_intention_ids`."""
        iid = str(intention_id or "").strip()
        if not iid:
            return None
        direct_tid = f"handoff-{iid}"
        matches: list[dict[str, Any]] = []
        for row in self._snapshot():
            tid = str(row.get("task_id") or "")
            linked = row.get("linked_intention_ids")
            if tid == direct_tid or (isinstance(linked, list) and iid in linked):
                matches.append(dict(row))
        if not matches:
            return None
        matches.sort(
            key=lambda r: (
                0 if str(r.get("state") or "") in _ACTIVE_TASK_STATES else 1,
                -float(r.get("updated_at") or 0.0),
            )
        )
        return matches[0]

    def assert_authorized(
        self,
        task_id: str,
        *,
        expected_auth_rev: int | None = None,
        allow_missing: bool = False,
    ) -> dict[str, Any] | None:
        """L4 fail-closed authorization check for a task's `auth_rev` and revocation state."""
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id is required")
        exp_rev = _parse_optional_int(expected_auth_rev, name="expected_auth_rev", minimum=1)
        row = self.get(tid)
        if row is None:
            if allow_missing:
                return None
            raise ValueError(f"task not found: {tid!r}")
        _assert_row_authorized(tid, row, exp_rev)
        return row

    def upsert(
        self,
        *,
        task_name: str | None = None,
        task_id: str | None = None,
        audience: str | None = None,
        state: str | None = None,
        auth_rev: int | None = None,
        expected_version: int | None = None,
        expected_auth_rev: int | None = None,
        outline: str | None = None,
        last_progress: str | None = None,
        result_summary: str | None = None,
        last_reported_at: float | None = None,
        heartbeat_stale_seconds: float | None = None,
        exit_code: int | None = None,
        raw_evidence_ref: str | None = None,
        origin_chat: str | None = None,
        origin_place: str | None = None,
        place: str | None = None,
        departure_anchor: dict[str, Any] | None = None,
        linked_intention_ids: list[str] | tuple[str, ...] | None = None,
        add_intention_id: str | None = None,
        remove_intention_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a task on the unified Live Task Board atomically with version + auth CAS.

        Note: For shared/room-visible tasks (`audience` in `shared` or `room:<slug>`), both
        `outline` and `last_progress` are projected verbatim into shared-room context; never write
        sensitive raw text, secrets, or local filesystem paths into either field.
        """
        now = float(self.clock())
        clean_tid = str(task_id or "").strip()
        if clean_tid:
            if not _TASK_ID_RE.fullmatch(clean_tid):
                raise ValueError("task_id must be 1-64 alphanumeric/underscore/hyphen/colon/dot characters")
        else:
            clean_tid = f"tsk-{secrets.token_hex(4)}"

        exp_ver = _parse_optional_int(expected_version, name="expected_version", minimum=0)
        exp_auth = _parse_optional_int(expected_auth_rev, name="expected_auth_rev", minimum=1)

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                existing_idx = next((i for i, r in enumerate(rows) if str(r.get("task_id") or "") == clean_tid), None)
                existing = dict(rows[existing_idx]) if existing_idx is not None else None

                if existing is not None:
                    cur_auth = _assert_row_authorized(clean_tid, existing, exp_auth)
                    cur_ver = max(1, int(existing.get("version") or 1))
                    if exp_ver is not None and cur_ver != exp_ver:
                        raise TaskStaleError(
                            clean_tid,
                            expected_version=exp_ver,
                            current_version=cur_ver,
                            current_state=str(existing.get("state") or ""),
                            auth_rev=cur_auth,
                        )
                    next_version = cur_ver + 1
                else:
                    if exp_auth is not None and exp_auth != 1:
                        raise TaskAuthError(
                            clean_tid,
                            reason="auth_rev_mismatch",
                            expected_auth_rev=exp_auth,
                            current_auth_rev=0,
                            revoked=False,
                        )
                    if exp_ver is not None and exp_ver != 0:
                        raise TaskStaleError(
                            clean_tid,
                            expected_version=exp_ver,
                            current_version=0,
                            current_state="missing",
                            auth_rev=0,
                        )
                    next_version = 1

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
                if eff_state == "completed" and self.outbox.has_unverified(clean_tid):
                    raise OutboxTransitionError(
                        clean_tid,
                        0,
                        state="outcome_unverified",
                        reason="task_has_unverified_steps",
                    )

                existing_auth = max(1, int(existing.get("auth_rev") or 1)) if existing else 1
                eff_auth_rev = (
                    max(existing_auth, int(auth_rev))
                    if auth_rev is not None
                    else existing_auth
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
                eff_result_summary = (
                    _clean_text(result_summary, 240)
                    if result_summary is not None
                    else (str(existing.get("result_summary") or "") if existing else "")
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
                eff_place = (
                    str(place).strip()
                    if place is not None
                    else (str(existing.get("place") or "").strip() if existing else "")
                )

                record: dict[str, Any] = {
                    "task_id": clean_tid,
                    "task_name": eff_name,
                    "audience": eff_audience,
                    "state": eff_state,
                    "version": next_version,
                    "auth_rev": eff_auth_rev,
                    "revoked": bool(existing.get("revoked", False)) if existing else False,
                    "revocation_reason": existing.get("revocation_reason") if existing else None,
                    "outline": eff_outline,
                    "last_progress": eff_progress,
                    "result_summary": eff_result_summary,
                    "last_reported_at": eff_reported_at,
                    "heartbeat_stale_seconds": eff_stale_sec,
                    "exit_code": eff_exit_code,
                    "raw_evidence_ref": eff_evidence or None,
                    "created_at": float(existing.get("created_at") or now) if existing else now,
                    "updated_at": now,
                }
                if existing and existing.get("revoked_at") is not None:
                    record["revoked_at"] = existing["revoked_at"]
                if existing and isinstance(existing.get("worker_receipts"), list) and existing["worker_receipts"]:
                    record["worker_receipts"] = [dict(r) for r in existing["worker_receipts"][-20:]]
                eff_linked: list[str] = (
                    [str(x).strip() for x in (existing.get("linked_intention_ids") or ()) if str(x).strip()]
                    if existing and isinstance(existing.get("linked_intention_ids"), list)
                    else []
                )
                if linked_intention_ids is not None:
                    eff_linked = []
                    for raw_iid in linked_intention_ids:
                        clean_iid = str(raw_iid or "").strip()
                        if clean_iid and clean_iid not in eff_linked:
                            eff_linked.append(clean_iid)
                if add_intention_id is not None:
                    clean_add = str(add_intention_id or "").strip()
                    if clean_add and clean_add not in eff_linked:
                        eff_linked.append(clean_add)
                if remove_intention_id is not None:
                    clean_rm = str(remove_intention_id or "").strip()
                    if clean_rm:
                        eff_linked = [x for x in eff_linked if x != clean_rm]
                if eff_linked:
                    record["linked_intention_ids"] = eff_linked[-50:]
                if eff_origin_chat:
                    record["origin_chat"] = eff_origin_chat
                if eff_origin_place:
                    record["origin_place"] = eff_origin_place
                if eff_place:
                    record["place"] = eff_place
                eff_departure_anchor = (
                    _clean_departure_anchor(departure_anchor)
                    if departure_anchor is not None
                    else (_clean_departure_anchor(existing.get("departure_anchor")) if existing else None)
                )
                if eff_departure_anchor:
                    record["departure_anchor"] = eff_departure_anchor

                if existing_idx is not None:
                    rows[existing_idx] = record
                else:
                    rows.append(record)
                self._write_unlocked(rows)
                return dict(record)

    def attach_worker_receipt(
        self,
        task_id: str,
        receipt: dict[str, Any],
        *,
        expected_auth_rev: int | None = None,
    ) -> dict[str, Any]:
        """Atomically link a host-minted, unverified (`verified=False`) `worker_receipt` to a task
        after verifying `TaskAuth.auth_rev` CAS fail-closed. Never leaks into shared projections."""
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id is required")
        exp_auth = _parse_optional_int(expected_auth_rev, name="expected_auth_rev", minimum=1)
        now = float(self.clock())
        compact = {
            "receipt_id": str(receipt.get("receipt_id") or ""),
            "kind": "worker_receipt",
            "verified": False,
            "tainted": bool(receipt.get("tainted", False)),
            "worker_id": str(receipt.get("worker_id") or ""),
            "exit_status": str(receipt.get("exit_status") or "completed"),
            "raw_evidence_ref": str(receipt.get("raw_evidence_ref") or ""),
            "created_at": float(receipt.get("created_at") or now),
        }
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                idx = next((i for i, r in enumerate(rows) if str(r.get("task_id") or "") == tid), None)
                if idx is None:
                    raise ValueError(f"task not found: {tid!r}")
                rec = dict(rows[idx])
                _assert_row_authorized(tid, rec, exp_auth)
                existing_receipts = [
                    dict(item) for item in (rec.get("worker_receipts") or ())
                    if isinstance(item, dict)
                ]
                existing_receipts.append(compact)
                rec["worker_receipts"] = existing_receipts[-20:]
                if compact["raw_evidence_ref"]:
                    rec["raw_evidence_ref"] = compact["raw_evidence_ref"]
                rec["version"] = max(1, int(rec.get("version") or 1)) + 1
                rec["updated_at"] = now
                rows[idx] = rec
                self._write_unlocked(rows)
                return dict(rec)

    def update(self, task_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update an existing task (raises ValueError if missing); supports `expected_version` and `expected_auth_rev`."""
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id is required for update")
        if self.get(tid) is None:
            raise ValueError(f"task not found: {tid!r}")
        return self.upsert(task_id=tid, **kwargs)

    def revoke(self, task_id: str, *, reason: str = "", cancel: bool = True) -> dict[str, Any]:
        """Revoke task authorization, increment `auth_rev` + `version`, and cancel if active."""
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id is required for revoke")
        now = float(self.clock())
        clean_reason = _clean_text(reason, 240) or "revoked by owner"
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                idx = next((i for i, r in enumerate(rows) if str(r.get("task_id") or "") == tid), None)
                if idx is None:
                    raise ValueError(f"task not found: {tid!r}")
                rec = dict(rows[idx])
                rec["auth_rev"] = max(1, int(rec.get("auth_rev") or 1)) + 1
                rec["version"] = max(1, int(rec.get("version") or 1)) + 1
                rec["revoked"] = True
                rec["revocation_reason"] = clean_reason
                rec["revoked_at"] = now
                if cancel and str(rec.get("state") or "") in _ACTIVE_TASK_STATES:
                    rec["state"] = "cancelled"
                rec["updated_at"] = now
                rows[idx] = rec
                self._write_unlocked(rows)
                return dict(rec)

    def bump_auth(self, task_id: str, *, reason: str = "") -> dict[str, Any]:
        """Increment a task's `auth_rev` + `version` without marking it revoked."""
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id is required for bump_auth")
        now = float(self.clock())
        clean_reason = _clean_text(reason, 240)
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                idx = next((i for i, r in enumerate(rows) if str(r.get("task_id") or "") == tid), None)
                if idx is None:
                    raise ValueError(f"task not found: {tid!r}")
                rec = dict(rows[idx])
                rec["auth_rev"] = max(1, int(rec.get("auth_rev") or 1)) + 1
                rec["version"] = max(1, int(rec.get("version") or 1)) + 1
                if clean_reason:
                    rec["auth_bump_reason"] = clean_reason
                rec["updated_at"] = now
                rows[idx] = rec
                self._write_unlocked(rows)
                return dict(rec)

    def bump_auth_for_place(self, place_id: str | None, *, reason: str = "") -> list[dict[str, Any]]:
        """Increment `auth_rev` + `version` on every active task bound to `place_id`
        (or all active tasks when `place_id` is empty/global). Preserves local norm isolation."""
        target = str(place_id or "").strip().casefold()
        now = float(self.clock())
        clean_reason = _clean_text(reason, 240)
        bumped: list[dict[str, Any]] = []
        with self._lock:
            if not self.path.exists():
                return []
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                changed = False
                for idx, row in enumerate(rows):
                    if str(row.get("state") or "") not in _ACTIVE_TASK_STATES:
                        continue
                    row_place = str(row.get("place") or "").strip().casefold()
                    row_origin = str(row.get("origin_place") or "").strip().casefold()
                    row_aud = str(row.get("audience") or "private").strip().casefold()
                    matches = (
                        not target
                        or row_place == target
                        or row_origin == target
                        or (target == "commons" and (row_aud == "shared" or row_aud.startswith("room:")))
                    )
                    if not matches:
                        continue
                    rec = dict(row)
                    rec["auth_rev"] = max(1, int(rec.get("auth_rev") or 1)) + 1
                    rec["version"] = max(1, int(rec.get("version") or 1)) + 1
                    if clean_reason:
                        rec["auth_bump_reason"] = clean_reason
                    rec["updated_at"] = now
                    rows[idx] = rec
                    bumped.append(dict(rec))
                    changed = True
                if changed:
                    self._write_unlocked(rows)
        return bumped

    def remove(self, task_id: str, *, expected_version: int | None = None) -> bool:
        tid = str(task_id or "").strip()
        if not tid:
            return False
        exp_ver = _parse_optional_int(expected_version, name="expected_version", minimum=1)
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                rows = self._read_unlocked()
                idx = next((i for i, r in enumerate(rows) if str(r.get("task_id") or "") == tid), None)
                if idx is None:
                    return False
                if exp_ver is not None:
                    cur_ver = max(1, int(rows[idx].get("version") or 1))
                    if cur_ver != exp_ver:
                        raise TaskStaleError(
                            tid,
                            expected_version=exp_ver,
                            current_version=cur_ver,
                            current_state=str(rows[idx].get("state") or ""),
                            auth_rev=max(1, int(rows[idx].get("auth_rev") or 1)),
                        )
                del rows[idx]
                self._write_unlocked(rows)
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
            last_rep = float(row.get("last_reported_at") or row.get("updated_at") or row.get("created_at") or 0.0)
            stale_sec = max(1.0, float(row.get("heartbeat_stale_seconds") or DEFAULT_HEARTBEAT_STALE_SECONDS))
            stale = bool(state in _ACTIVE_TASK_STATES and (cur_now - last_rep) > stale_sec)
            projected: dict[str, Any] = {
                "task_id": str(row.get("task_id") or ""),
                "task_name": str(row.get("task_name") or ""),
                "state": state,
                "outline": str(row.get("outline") or ""),
                "last_progress": str(row.get("last_progress") or ""),
                "result_summary": str(row.get("result_summary") or ""),
                "last_reported_at": last_rep,
                "heartbeat_stale": stale,
                "exit_code": row.get("exit_code"),
            }
            if stale:
                projected["stale_note"] = (
                    f"status unknown; last updated {_format_hm(last_rep)} / 最后一次上报于 {_format_hms(last_rep)}"
                )
            if is_private:
                projected["audience"] = aud
                projected["version"] = max(1, int(row.get("version") or 1))
                projected["auth_rev"] = max(1, int(row.get("auth_rev") or 1))
                projected["revoked"] = bool(row.get("revoked", False))
                if row.get("revocation_reason"):
                    projected["revocation_reason"] = str(row["revocation_reason"])
                projected["heartbeat_stale_seconds"] = stale_sec
                if row.get("raw_evidence_ref"):
                    projected["raw_evidence_ref"] = str(row["raw_evidence_ref"])
                if isinstance(row.get("worker_receipts"), list) and row["worker_receipts"]:
                    projected["worker_receipts"] = [dict(r) for r in row["worker_receipts"]]
                if row.get("origin_place"):
                    projected["origin_place"] = str(row["origin_place"])
                if row.get("place"):
                    projected["place"] = str(row["place"])
                unverified = sum(
                    1
                    for s in self.outbox.list_steps(str(row.get("task_id") or ""))
                    if str(s.get("state") or "") == "outcome_unverified"
                )
                if unverified > 0:
                    projected["unverified_steps"] = unverified
            else:
                # Defensive whitelist enforcement: never leak raw_evidence_ref or private metadata.
                projected = {
                    k: v for k, v in projected.items()
                    if k in _SHARED_PROJECTION_FIELDS or k == "stale_note"
                }
            out.append(projected)
        existing_ids = {str(item.get("task_id") or "") for item in out}
        out.extend(
            self._project_platform_tasks(
                is_private=is_private,
                include_terminal=include_terminal,
                existing_ids=existing_ids,
            )
        )
        return out

    def render_projection(
        self,
        *,
        trust: str,
        room: str | None = None,
        now: float | None = None,
        max_items: int = 16,
        max_recent_terminal: int = 3,
    ) -> str:
        """Render the read-only Live Task Board block for turn-context injection."""
        items = self.project(trust=trust, room=room, now=now)
        if not items:
            return ""
        is_private = str(trust or "external_shared").strip() == "private_owner"
        total_cap = max(1, int(max_items))
        active = [item for item in items if item.get("state") in _ACTIVE_TASK_STATES]
        terminal = [item for item in items if item.get("state") not in _ACTIVE_TASK_STATES]
        active.sort(key=lambda item: -float(item.get("last_reported_at") or 0.0))
        terminal.sort(key=lambda item: -float(item.get("last_reported_at") or 0.0))

        shown_active = active[:total_cap]
        overflow_active = active[len(shown_active):]
        terminal_slots = min(max(0, int(max_recent_terminal)), max(0, total_cap - len(shown_active)))
        shown_terminal = terminal[:terminal_slots]
        folded_terminal = terminal[len(shown_terminal):]

        lines = ["Live Task Board (read-only projection):"]
        for item in shown_active:
            tid = item["task_id"]
            name = item["task_name"]
            state = item["state"]
            details: list[str] = []
            if is_private and item.get("source") == "platform":
                details.append(f"board_status={item.get('status') or state}")
                if item.get("assignee_id"):
                    details.append(f"assignee={item['assignee_id']}")
            if is_private and item.get("audience"):
                details.append(f"audience={item['audience']}")
            if item.get("outline"):
                details.append(f"outline={item['outline']}")
            if item.get("last_progress"):
                details.append(f"progress={item['last_progress']}")
            if item.get("result_summary"):
                details.append(f"result={item['result_summary']}")
            if item.get("exit_code") is not None:
                details.append(f"exit_code={item['exit_code']}")
            last_rep = float(item.get("last_reported_at") or 0.0)
            if item.get("heartbeat_stale"):
                fallback_stale = f"status unknown; last updated {_format_hm(last_rep)} / 最后一次上报于 {_format_hms(last_rep)}"
                details.append(f"heartbeat_stale=true ({item.get('stale_note') or fallback_stale})")
            elif last_rep > 0:
                details.append(f"last_reported={_format_hm(last_rep)}")
            if is_private and item.get("unverified_steps"):
                details.append(f"outcome_unverified={item['unverified_steps']}")
            if is_private and item.get("raw_evidence_ref"):
                details.append(f"evidence_ref={item['raw_evidence_ref']}")
            suffix = " | " + " | ".join(details) if details else ""
            lines.append(f"- [{tid} | {state}] {name}{suffix}")

        for item in shown_terminal:
            tid = item["task_id"]
            name = _clean_text(item["task_name"], 80)
            state = item["state"]
            details = []
            if is_private and item.get("audience"):
                details.append(f"audience={item['audience']}")
            if item.get("result_summary"):
                details.append(f"result={_clean_text(item['result_summary'], 140)}")
            else:
                if item.get("outline"):
                    details.append(f"outline={_clean_text(item['outline'], 120)}")
                if item.get("last_progress") and item.get("last_progress") != item.get("outline"):
                    details.append(f"progress={_clean_text(item['last_progress'], 120)}")
            if item.get("exit_code") is not None:
                details.append(f"exit_code={item['exit_code']}")
            last_rep = float(item.get("last_reported_at") or 0.0)
            if last_rep > 0:
                details.append(f"last_reported={_format_hm(last_rep)}")
            suffix = " | " + " | ".join(details) if details else ""
            lines.append(f"- [{tid} | {state}] {name}{suffix}")

        if overflow_active:
            lines.append(f"- (+{len(overflow_active)} more active tasks)")

        if folded_terminal:
            state_counts: dict[str, int] = {}
            for item in folded_terminal:
                st = str(item.get("state") or "unknown")
                state_counts[st] = state_counts.get(st, 0) + 1
            ordered_states = [s for s in ("completed", "failed", "cancelled") if state_counts.get(s)]
            ordered_states.extend(
                sorted(s for s in state_counts if s not in ("completed", "failed", "cancelled"))
            )
            counts = ", ".join(f"{state_counts[s]} {s}" for s in ordered_states)
            lines.append(f"- (+{len(folded_terminal)} older finished tasks folded: {counts})")

        return "\n".join(lines)

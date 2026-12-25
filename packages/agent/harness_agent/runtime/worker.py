"""Parallel temporary worker (`WorkerRun`) L4 invariants, monotonic capability ceiling,
and unverified evidence receipts — Unified Self & State Consistency v4 (PR 3).

Enforces the four hard L4 worker invariants from a single source of truth:
  1. Zero Identity Write Authority:
     Workers expose strictly read-only `WORKER_ALLOWED_LIFE_TOOLS` and fail-closed on
     every identity/state mutation entrypoint (`memory/`, `tree/`, `SOUL.md`, `USER.md`,
     norms, place policies, intentions, calendar, skills, rooms, showcase, feeds, spawning).
  2. Monotonic Taint & Capability Ceiling Inheritance (`Cap(worker) <= Cap(spawning_turn)`):
     - `mode`:      `plan < ask < auto < full`
     - `authority`: `other < own < owner`
     - `trust`:     `external_shared < local_commons < private_owner`
     - `tainted`:   monotonic (`True` can never revert to `False`; untrusted/other turns are
                    always tainted and cannot spawn write-capable workers)
     - Workers have `allow_spawn=False` and `allow_identity_write=False`.
  3. Workspace & Resource Isolation + `TaskAuth.auth_rev` CAS Linkage:
     Bounded `max_calls` / `max_seconds`, isolated workspace/worktree or read-only scope,
     and strict `expected_auth_rev` verification on spawn and receipt submission.
  4. Evidence-Not-Memory Receipts:
     Worker completion persists ONLY a host-minted, `verified=False` structured
     `worker_receipt` plus a private `raw_evidence_ref` (`worker_evidence:<receipt_id>`)
     under `<identity>/evidence/worker/` (zero SQLite handles; atomic JSON + locks).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock

from harness_agent.memory.experience import scrub_secrets
from harness_agent.memory.task_board import TaskAuthError, TaskBoard

MODE_RANK: dict[str, int] = {"plan": 0, "ask": 1, "auto": 2, "full": 3}
AUTHORITY_RANK: dict[str, int] = {"other": 0, "own": 1, "owner": 2}
TRUST_RANK: dict[str, int] = {"external_shared": 0, "local_commons": 1, "private_owner": 2}

# Strictly read-only host tools allowed inside a WorkerRun tool surface.
WORKER_ALLOWED_LIFE_TOOLS: frozenset[str] = frozenset({
    "recall",
    "state",
    "read_skill",
    "end_turn_silent",
})

# Identity-writing, room-posting, task-mutating, and spawning tools strictly stripped from
# workers and fail-closed at every host entrypoint.
WORKER_IDENTITY_WRITE_TOOLS: frozenset[str] = frozenset({
    "remember",
    "forget",
    "tree_evolve",
    "learn_skill",
    "forget_skill",
    "run_skill",
    "persona",
    "norm",
    "place_policy",
    "reaction",
    "intend",
    "calendar",
    "commons",
    "app_update",
    "contribute",
    "showcase",
    "feeds",
    "world",
    "chat",
    "note_parent",
    "send",
    "react",
    "set_presence",
    "write_artifact",
    "open_preview",
    "task",
    "inspect_evidence",
    "history",
    "act",
})

DEFAULT_WORKER_MAX_CALLS = 12
MAX_WORKER_CALLS = 100
DEFAULT_WORKER_MAX_SECONDS = 300.0
MAX_WORKER_SECONDS = 3600.0
MAX_WORKERS = 200
MAX_RECEIPTS = 300

_WORKER_ID_RE = re.compile(r"^wrk-[a-f0-9]{8,16}$")
_RECEIPT_ID_RE = re.compile(r"^wrc-[a-f0-9]{8,16}$")
_VALID_ISOLATIONS = frozenset({"worktree", "read_only", "ephemeral", "folder"})
_VALID_EXIT_STATUSES = frozenset({"completed", "done", "failed", "interrupted", "timed_out"})


class WorkerPolicyError(PermissionError):
    """Base L4 fail-closed exception for worker invariant violations."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "worker_policy_denied",
        action: str | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.reason = str(reason or "worker_policy_denied")
        self.action = str(action or "").strip() or None
        self.worker_id = str(worker_id or "").strip() or None
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "error": str(self),
            "reason": self.reason,
        }
        if self.action:
            out["action"] = self.action
        if self.worker_id:
            out["worker_id"] = self.worker_id
        return out


class WorkerEscalationError(WorkerPolicyError):
    """Raised fail-closed when a spawn attempts to exceed `Cap(spawning_turn)` or launder taint."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "capability_escalation",
        field: str = "",
        parent_value: Any = None,
        requested_value: Any = None,
    ) -> None:
        self.field = str(field or "")
        self.parent_value = parent_value
        self.requested_value = requested_value
        super().__init__(message, reason=reason, action="spawn")

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        if self.field:
            out["field"] = self.field
        if self.parent_value is not None:
            out["parent_value"] = self.parent_value
        if self.requested_value is not None:
            out["requested_value"] = self.requested_value
        return out


class WorkerResourceLimitError(WorkerPolicyError):
    """Raised fail-closed when a worker exceeds its `max_calls` or `max_seconds` resource envelope."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "worker_resource_limit_exceeded",
        worker_id: str | None = None,
        limit: Any = None,
        current: Any = None,
    ) -> None:
        self.limit = limit
        self.current = current
        super().__init__(message, reason=reason, action="resource_budget", worker_id=worker_id)

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        if self.limit is not None:
            out["limit"] = self.limit
        if self.current is not None:
            out["current"] = self.current
        return out


def normalize_mode(mode: str | None, *, default: str = "auto") -> str:
    raw = str(mode if mode is not None else default).strip().lower()
    if raw not in MODE_RANK:
        raise ValueError(f"unknown mode {mode!r} (expected plan, ask, auto, or full)")
    return raw


def normalize_authority(authority: str | None, *, default: str = "own") -> str:
    raw = str(authority if authority is not None else default).strip().lower()
    if raw not in AUTHORITY_RANK:
        raise ValueError(f"unknown authority {authority!r} (expected other, own, or owner)")
    return raw


def normalize_trust(trust: str | None, *, default: str = "external_shared") -> str:
    raw = str(trust if trust is not None else default).strip().lower()
    if raw not in TRUST_RANK:
        raise ValueError(
            f"unknown trust {trust!r} (expected external_shared, local_commons, or private_owner)"
        )
    return raw


def _clean_text(value: Any, max_chars: int) -> str:
    scrubbed = scrub_secrets(str(value or ""))
    collapsed = " ".join(scrubbed.split()).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max(1, max_chars - 1)].rstrip() + "…"


@dataclass(frozen=True)
class CapabilityCeiling:
    """Serializable monotonic capability & taint ceiling for turns, child windows, and workers."""

    mode: str = "auto"
    authority: str = "own"
    trust: str = "private_owner"
    tainted: bool = False
    allow_spawn: bool = True
    allow_identity_write: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", normalize_mode(self.mode))
        object.__setattr__(self, "authority", normalize_authority(self.authority))
        object.__setattr__(self, "trust", normalize_trust(self.trust))
        # Untrusted trust levels or `other` authority are unconditionally tainted.
        eff_tainted = bool(
            self.tainted or self.trust != "private_owner" or self.authority == "other"
        )
        object.__setattr__(self, "tainted", eff_tainted)
        object.__setattr__(self, "allow_spawn", bool(self.allow_spawn))
        object.__setattr__(self, "allow_identity_write", bool(self.allow_identity_write))

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "authority": self.authority,
            "trust": self.trust,
            "tainted": self.tainted,
            "allow_spawn": self.allow_spawn,
            "allow_identity_write": self.allow_identity_write,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CapabilityCeiling:
        if not isinstance(data, dict):
            return cls(
                mode="plan",
                authority="other",
                trust="external_shared",
                tainted=True,
                allow_spawn=False,
                allow_identity_write=False,
            )
        return cls(
            mode=str(data.get("mode") or "plan"),
            authority=str(data.get("authority") or "other"),
            trust=str(data.get("trust") or "external_shared"),
            tainted=bool(data.get("tainted", True)),
            allow_spawn=bool(data.get("allow_spawn", False)),
            allow_identity_write=bool(data.get("allow_identity_write", False)),
        )

    def intersect(self, other: CapabilityCeiling) -> CapabilityCeiling:
        """Return the strict greatest-lower-bound (meet) of two ceilings."""
        mode = self.mode if MODE_RANK[self.mode] <= MODE_RANK[other.mode] else other.mode
        authority = (
            self.authority
            if AUTHORITY_RANK[self.authority] <= AUTHORITY_RANK[other.authority]
            else other.authority
        )
        trust = self.trust if TRUST_RANK[self.trust] <= TRUST_RANK[other.trust] else other.trust
        return CapabilityCeiling(
            mode=mode,
            authority=authority,
            trust=trust,
            tainted=bool(self.tainted or other.tainted),
            allow_spawn=bool(self.allow_spawn and other.allow_spawn),
            allow_identity_write=bool(self.allow_identity_write and other.allow_identity_write),
        )


def derive_child_ceiling(
    parent: CapabilityCeiling,
    *,
    mode: str | None = None,
    authority: str | None = None,
    trust: str | None = None,
    tainted: bool | None = None,
    worker: bool = False,
) -> CapabilityCeiling:
    """Derive a child/worker `CapabilityCeiling` enforcing `Cap(child) <= Cap(parent)`.

    Fails closed with `WorkerEscalationError` on any attempt to:
      - Spawn from a context with `allow_spawn=False` (e.g. a `WorkerRun`).
      - Escalate `mode` (`plan < ask < auto < full`), `authority` (`other < own < owner`),
        or `trust` (`external_shared < local_commons < private_owner`).
      - Launder `tainted=True` (or untrusted/shared-room provenance) back to `tainted=False`.
      - Spawn a write-capable (`mode != 'plan'`) child/worker from an untrusted or `other`
        authority turn.
    """
    if not isinstance(parent, CapabilityCeiling):
        raise ValueError("parent must be a CapabilityCeiling")

    if not parent.allow_spawn:
        raise WorkerEscalationError(
            "worker or non-spawning context cannot spawn child windows or nested workers",
            reason="worker_cannot_spawn",
            field="allow_spawn",
            parent_value=False,
            requested_value=True,
        )

    untrusted_parent = bool(parent.trust != "private_owner" or parent.authority == "other")

    req_mode = normalize_mode(mode) if mode is not None and str(mode).strip() != "" else None
    req_authority = (
        normalize_authority(authority)
        if authority is not None and str(authority).strip() != ""
        else None
    )
    req_trust = normalize_trust(trust) if trust is not None and str(trust).strip() != "" else None

    if req_mode is not None:
        if MODE_RANK[req_mode] > MODE_RANK[parent.mode]:
            raise WorkerEscalationError(
                f"cannot escalate child mode from {parent.mode!r} to {req_mode!r}",
                reason="mode_escalation",
                field="mode",
                parent_value=parent.mode,
                requested_value=req_mode,
            )
        if untrusted_parent and MODE_RANK[req_mode] > MODE_RANK["plan"]:
            raise WorkerEscalationError(
                f"untrusted/shared parent (trust={parent.trust!r}, authority={parent.authority!r}) "
                f"cannot spawn write-capable mode {req_mode!r}",
                reason="untrusted_write_escalation",
                field="mode",
                parent_value="plan",
                requested_value=req_mode,
            )

    if req_authority is not None and AUTHORITY_RANK[req_authority] > AUTHORITY_RANK[parent.authority]:
        raise WorkerEscalationError(
            f"cannot escalate child authority from {parent.authority!r} to {req_authority!r}",
            reason="authority_escalation",
            field="authority",
            parent_value=parent.authority,
            requested_value=req_authority,
        )

    if req_trust is not None and TRUST_RANK[req_trust] > TRUST_RANK[parent.trust]:
        raise WorkerEscalationError(
            f"cannot escalate child trust from {parent.trust!r} to {req_trust!r}",
            reason="trust_escalation",
            field="trust",
            parent_value=parent.trust,
            requested_value=req_trust,
        )

    parent_effectively_tainted = bool(parent.tainted or untrusted_parent)
    if parent_effectively_tainted and tainted is False:
        raise WorkerEscalationError(
            "cannot clear tainted=True when spawning from a tainted or untrusted turn",
            reason="taint_laundering",
            field="tainted",
            parent_value=True,
            requested_value=False,
        )

    eff_mode = req_mode if req_mode is not None else ("plan" if untrusted_parent else parent.mode)
    eff_authority = req_authority if req_authority is not None else parent.authority
    eff_trust = req_trust if req_trust is not None else parent.trust
    eff_tainted = bool(
        parent_effectively_tainted
        or bool(tainted)
        or eff_trust != "private_owner"
        or eff_authority == "other"
    )

    return CapabilityCeiling(
        mode=eff_mode,
        authority=eff_authority,
        trust=eff_trust,
        tainted=eff_tainted,
        allow_spawn=False if worker else bool(parent.allow_spawn),
        allow_identity_write=False if worker else bool(parent.allow_identity_write),
    )


@dataclass(frozen=True)
class WorkerResourceLimits:
    """Explicit bounded resource envelope for a `WorkerRun`."""

    max_calls: int = DEFAULT_WORKER_MAX_CALLS
    max_seconds: float = DEFAULT_WORKER_MAX_SECONDS
    isolation: str = "worktree"

    def __post_init__(self) -> None:
        if isinstance(self.max_calls, bool):
            raise ValueError("max_calls must be a positive integer")
        try:
            mc = int(self.max_calls)
        except (TypeError, ValueError) as exc:
            raise ValueError("max_calls must be a positive integer") from exc
        if mc < 1 or mc > MAX_WORKER_CALLS:
            raise ValueError(f"max_calls must be between 1 and {MAX_WORKER_CALLS}")
        if isinstance(self.max_seconds, bool):
            raise ValueError("max_seconds must be a positive number")
        try:
            ms = float(self.max_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("max_seconds must be a positive number") from exc
        if ms <= 0.0 or ms > MAX_WORKER_SECONDS:
            raise ValueError(f"max_seconds must be between 0 and {MAX_WORKER_SECONDS}")
        iso = str(self.isolation or "worktree").strip().lower()
        if iso not in _VALID_ISOLATIONS:
            raise ValueError(f"invalid worker isolation {self.isolation!r}")
        object.__setattr__(self, "max_calls", mc)
        object.__setattr__(self, "max_seconds", ms)
        object.__setattr__(self, "isolation", iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_calls": self.max_calls,
            "max_seconds": self.max_seconds,
            "isolation": self.isolation,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> WorkerResourceLimits:
        if not isinstance(data, dict):
            return cls()
        return cls(
            max_calls=data.get("max_calls", DEFAULT_WORKER_MAX_CALLS),
            max_seconds=data.get("max_seconds", DEFAULT_WORKER_MAX_SECONDS),
            isolation=str(data.get("isolation") or "worktree"),
        )


class WorkerRegistry:
    """Per-identity persistent `WorkerRun` and unverified `worker_receipt` store.

    Backed by `<identity>/workers.json` + `<identity>/evidence/worker/<receipt_id>.txt`
    using atomic writes plus thread + file locks (zero SQLite handles).
    """

    def __init__(
        self,
        identity_or_dir: Any,
        *,
        task_board: TaskBoard | None = None,
        clock=time.time,
    ) -> None:
        if hasattr(identity_or_dir, "directory"):
            self.directory = Path(identity_or_dir.directory)
        else:
            self.directory = Path(identity_or_dir)
        self.path = self.directory / "workers.json"
        self.evidence_dir = self.directory / "evidence" / "worker"
        self._lock_path = self.directory / ".workers.lock"
        self._lock = threading.RLock()
        self.task_board = task_board
        self.clock = clock

    def _read_unlocked(self) -> dict[str, list[dict[str, Any]]]:
        if not self.path.exists():
            return {"workers": [], "receipts": []}
        try:
            raw = json.loads(atomic_read_text(self.path))
        except (OSError, ValueError):
            return {"workers": [], "receipts": []}
        if not isinstance(raw, dict):
            return {"workers": [], "receipts": []}
        workers = [
            dict(w) for w in (raw.get("workers") or ())
            if isinstance(w, dict) and w.get("worker_id")
        ]
        receipts = [
            dict(r) for r in (raw.get("receipts") or ())
            if isinstance(r, dict) and r.get("receipt_id")
        ]
        return {"workers": workers, "receipts": receipts}

    def _write_unlocked(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 1,
            "workers": list(data.get("workers") or ())[-MAX_WORKERS:],
            "receipts": list(data.get("receipts") or ())[-MAX_RECEIPTS:],
        }
        atomic_write(
            self.path,
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            private=True,
        )

    def _snapshot(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            if not self.path.exists():
                return {"workers": [], "receipts": []}
            if not self._lock_path.exists():
                return self._read_unlocked()
            with file_lock(self._lock_path):
                return self._read_unlocked()

    def register(
        self,
        *,
        parent_chat: str,
        parent_ceiling: CapabilityCeiling,
        title: str,
        chat_id: str | None = None,
        mode: str | None = None,
        authority: str | None = None,
        trust: str | None = None,
        tainted: bool | None = None,
        max_calls: int | None = None,
        max_seconds: float | None = None,
        isolation: str = "worktree",
        workspace_path: str | None = None,
        branch: str | None = None,
        place: str | None = None,
        task_id: str | None = None,
        expected_auth_rev: int | None = None,
        worker_id: str | None = None,
    ) -> dict[str, Any]:
        """Register a new `WorkerRun` after enforcing all L4 ceiling, resource, and auth checks."""
        ceiling = derive_child_ceiling(
            parent_ceiling,
            mode=mode,
            authority=authority,
            trust=trust,
            tainted=tainted,
            worker=True,
        )
        limits = WorkerResourceLimits(
            max_calls=DEFAULT_WORKER_MAX_CALLS if max_calls is None else max_calls,
            max_seconds=DEFAULT_WORKER_MAX_SECONDS if max_seconds is None else max_seconds,
            isolation=isolation,
        )

        clean_tid = str(task_id or "").strip() or None
        pinned_auth_rev: int | None = None
        if clean_tid is not None:
            if self.task_board is not None:
                row = self.task_board.assert_authorized(
                    clean_tid,
                    expected_auth_rev=expected_auth_rev,
                    allow_missing=False,
                )
                assert row is not None
                pinned_auth_rev = max(1, int(row.get("auth_rev") or 1))
            elif expected_auth_rev is not None:
                pinned_auth_rev = max(1, int(expected_auth_rev))
            else:
                pinned_auth_rev = 1
        elif expected_auth_rev is not None:
            raise ValueError("expected_auth_rev requires task_id")

        wid = str(worker_id or "").strip()
        if wid:
            if not _WORKER_ID_RE.fullmatch(wid):
                raise ValueError(f"invalid worker_id {wid!r}")
        else:
            wid = f"wrk-{secrets.token_hex(4)}"

        now = float(self.clock())
        record: dict[str, Any] = {
            "worker_id": wid,
            "chat_id": str(chat_id or "").strip() or None,
            "parent_chat": str(parent_chat or "").strip(),
            "title": _clean_text(title, 140) or wid,
            "ceiling": ceiling.to_dict(),
            "limits": limits.to_dict(),
            "calls_used": 0,
            "started_at": now,
            "deadline_at": now + limits.max_seconds,
            "workspace_path": str(workspace_path or "").strip() or None,
            "branch": str(branch or "").strip() or None,
            "place": str(place or "").strip() or None,
            "task_id": clean_tid,
            "expected_auth_rev": pinned_auth_rev,
            "state": "running",
            "receipt_id": None,
            "rejection_reason": None,
            "updated_at": now,
        }

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                data = self._read_unlocked()
                data["workers"].append(record)
                self._write_unlocked(data)
        return dict(record)

    def bind_chat(
        self,
        worker_id: str,
        *,
        chat_id: str,
        workspace_path: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """Attach the created chat/worktree metadata to an already-registered worker."""
        wid = str(worker_id or "").strip()
        now = float(self.clock())
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                data = self._read_unlocked()
                idx = next(
                    (i for i, w in enumerate(data["workers"]) if str(w.get("worker_id") or "") == wid),
                    None,
                )
                if idx is None:
                    raise ValueError(f"worker not found: {wid!r}")
                rec = dict(data["workers"][idx])
                rec["chat_id"] = str(chat_id or "").strip() or rec.get("chat_id")
                if workspace_path is not None:
                    rec["workspace_path"] = str(workspace_path).strip() or None
                if branch is not None:
                    rec["branch"] = str(branch).strip() or None
                rec["updated_at"] = now
                data["workers"][idx] = rec
                self._write_unlocked(data)
                return dict(rec)

    def get(self, worker_id: str) -> dict[str, Any] | None:
        wid = str(worker_id or "").strip()
        if not wid:
            return None
        for row in self._snapshot()["workers"]:
            if str(row.get("worker_id") or "") == wid:
                return dict(row)
        return None

    def get_by_chat(self, chat_id: str) -> dict[str, Any] | None:
        cid = str(chat_id or "").strip()
        if not cid:
            return None
        for row in reversed(self._snapshot()["workers"]):
            if str(row.get("chat_id") or "") == cid:
                return dict(row)
        return None

    def list_workers(
        self,
        *,
        task_id: str | None = None,
        parent_chat: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._snapshot()["workers"]
        if task_id:
            clean_tid = str(task_id).strip()
            rows = [r for r in rows if str(r.get("task_id") or "") == clean_tid]
        if parent_chat:
            clean_parent = str(parent_chat).strip()
            rows = [r for r in rows if str(r.get("parent_chat") or "") == clean_parent]
        return [dict(r) for r in rows]

    def consume_call(self, worker_id: str, *, count: int = 1, now: float | None = None) -> dict[str, Any]:
        """Enforce `max_calls` and `max_seconds` resource boundaries fail-closed."""
        wid = str(worker_id or "").strip()
        cur_now = float(self.clock() if now is None else now)
        inc = max(0, int(count))
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                data = self._read_unlocked()
                idx = next(
                    (i for i, w in enumerate(data["workers"]) if str(w.get("worker_id") or "") == wid),
                    None,
                )
                if idx is None:
                    raise ValueError(f"worker not found: {wid!r}")
                rec = dict(data["workers"][idx])
                limits = WorkerResourceLimits.from_dict(rec.get("limits"))
                deadline = float(rec.get("deadline_at") or (float(rec.get("started_at") or cur_now) + limits.max_seconds))
                if cur_now > deadline:
                    rec["state"] = "timed_out"
                    rec["updated_at"] = cur_now
                    data["workers"][idx] = rec
                    self._write_unlocked(data)
                    raise WorkerResourceLimitError(
                        f"worker {wid!r} exceeded max_seconds={limits.max_seconds}",
                        reason="worker_timeout_exceeded",
                        worker_id=wid,
                        limit=limits.max_seconds,
                        current=round(cur_now - float(rec.get("started_at") or cur_now), 3),
                    )
                used = int(rec.get("calls_used") or 0)
                if used + inc > limits.max_calls:
                    rec["state"] = "failed"
                    rec["updated_at"] = cur_now
                    data["workers"][idx] = rec
                    self._write_unlocked(data)
                    raise WorkerResourceLimitError(
                        f"worker {wid!r} exceeded max_calls={limits.max_calls} (attempted {used + inc})",
                        reason="worker_max_calls_exceeded",
                        worker_id=wid,
                        limit=limits.max_calls,
                        current=used + inc,
                    )
                rec["calls_used"] = used + inc
                rec["updated_at"] = cur_now
                data["workers"][idx] = rec
                self._write_unlocked(data)
                return dict(rec)

    def record_receipt(
        self,
        worker_id: str,
        *,
        exit_status: str = "completed",
        raw_output: str = "",
        summary: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Persist a host-minted, unverified (`verified=False`) `worker_receipt` + private
        raw evidence file. Fails closed on `TaskAuth.auth_rev` mismatch or task revocation."""
        wid = str(worker_id or "").strip()
        clean_status = str(exit_status or "completed").strip().lower()
        if clean_status == "done":
            clean_status = "completed"
        if clean_status not in _VALID_EXIT_STATUSES:
            raise ValueError(f"invalid worker exit_status {exit_status!r}")
        cur_now = float(self.clock() if now is None else now)

        worker = self.get(wid)
        if worker is None:
            raise ValueError(f"worker not found: {wid!r}")

        task_id = worker.get("task_id")
        expected_auth_rev = worker.get("expected_auth_rev")
        if task_id and self.task_board is not None:
            try:
                self.task_board.assert_authorized(
                    str(task_id),
                    expected_auth_rev=expected_auth_rev,
                    allow_missing=False,
                )
            except TaskAuthError as err:
                with self._lock:
                    self.directory.mkdir(parents=True, exist_ok=True)
                    with file_lock(self._lock_path):
                        data = self._read_unlocked()
                        idx = next(
                            (i for i, w in enumerate(data["workers"]) if str(w.get("worker_id") or "") == wid),
                            None,
                        )
                        if idx is not None:
                            rec = dict(data["workers"][idx])
                            rec["state"] = "rejected_auth"
                            rec["rejection_reason"] = err.reason
                            rec["updated_at"] = cur_now
                            data["workers"][idx] = rec
                            self._write_unlocked(data)
                raise

        receipt_id = f"wrc-{secrets.token_hex(4)}"
        raw_text = str(raw_output or "")
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        evidence_path = self.evidence_dir / f"{receipt_id}.txt"
        atomic_write(evidence_path, raw_text, private=True)

        ceiling = CapabilityCeiling.from_dict(worker.get("ceiling"))
        clean_summary = _clean_text(summary, 280)
        if not clean_summary:
            clean_summary = (
                f"Worker {wid} finished ({clean_status}); raw output sealed in private evidence "
                f"({len(raw_text)} chars)."
            )

        receipt: dict[str, Any] = {
            "receipt_id": receipt_id,
            "kind": "worker_receipt",
            "host_minted": True,
            "verified": False,
            "tainted": bool(ceiling.tainted),
            "worker_id": wid,
            "chat_id": worker.get("chat_id"),
            "parent_chat": worker.get("parent_chat"),
            "task_id": task_id,
            "auth_rev": expected_auth_rev,
            "exit_status": clean_status,
            "summary": clean_summary,
            "raw_evidence_ref": f"worker_evidence:{receipt_id}",
            "created_at": cur_now,
        }

        if task_id and self.task_board is not None:
            try:
                self.task_board.attach_worker_receipt(
                    str(task_id),
                    receipt,
                    expected_auth_rev=expected_auth_rev,
                )
            except TaskAuthError as err:
                evidence_path.unlink(missing_ok=True)
                with self._lock:
                    self.directory.mkdir(parents=True, exist_ok=True)
                    with file_lock(self._lock_path):
                        data = self._read_unlocked()
                        idx = next(
                            (i for i, w in enumerate(data["workers"]) if str(w.get("worker_id") or "") == wid),
                            None,
                        )
                        if idx is not None:
                            rec = dict(data["workers"][idx])
                            rec["state"] = "rejected_auth"
                            rec["rejection_reason"] = err.reason
                            rec["updated_at"] = cur_now
                            data["workers"][idx] = rec
                            self._write_unlocked(data)
                raise

        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with file_lock(self._lock_path):
                data = self._read_unlocked()
                idx = next(
                    (i for i, w in enumerate(data["workers"]) if str(w.get("worker_id") or "") == wid),
                    None,
                )
                if idx is not None:
                    rec = dict(data["workers"][idx])
                    rec["state"] = clean_status
                    rec["receipt_id"] = receipt_id
                    rec["updated_at"] = cur_now
                    data["workers"][idx] = rec
                data["receipts"].append(receipt)
                self._write_unlocked(data)
        return dict(receipt)

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        rid = str(receipt_id or "").strip()
        if not rid:
            return None
        for row in reversed(self._snapshot()["receipts"]):
            if str(row.get("receipt_id") or "") == rid:
                return dict(row)
        return None

    def list_receipts(
        self,
        *,
        task_id: str | None = None,
        worker_id: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._snapshot()["receipts"]
        if task_id:
            clean_tid = str(task_id).strip()
            rows = [r for r in rows if str(r.get("task_id") or "") == clean_tid]
        if worker_id:
            clean_wid = str(worker_id).strip()
            rows = [r for r in rows if str(r.get("worker_id") or "") == clean_wid]
        return [dict(r) for r in rows]

    def read_raw_evidence(
        self,
        receipt_id: str,
        *,
        trust: str,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        """L4-gated private reader for worker raw evidence (`worker_evidence:<receipt_id>`)."""
        clean_trust = str(trust or "").strip()
        if clean_trust != "private_owner":
            raise WorkerPolicyError(
                f"worker raw evidence read denied for trust={clean_trust!r}",
                reason="worker_evidence_denied",
                action="inspect_evidence",
            )
        rid = str(receipt_id or "").strip()
        for prefix in ("worker_evidence:", "worker_receipt:"):
            if rid.startswith(prefix):
                rid = rid.split(":", 1)[1].strip()
                break
        if not _RECEIPT_ID_RE.fullmatch(rid):
            raise ValueError(f"invalid worker evidence ref: {receipt_id!r}")
        evidence_path = (self.evidence_dir / f"{rid}.txt").resolve()
        root_dir = self.evidence_dir.resolve()
        if root_dir not in evidence_path.parents:
            raise ValueError("worker evidence path escapes evidence directory")
        if not evidence_path.is_file():
            raise ValueError(f"worker evidence not found: {rid!r}")
        raw_content = evidence_path.read_text(encoding="utf-8", errors="replace")
        cap = max(256, min(int(max_chars or 8000), 65536))
        receipt = self.get_receipt(rid)
        return {
            "ok": True,
            "kind": "worker_evidence",
            "ref_id": f"worker_evidence:{rid}",
            "receipt_id": rid,
            "receipt": receipt,
            "content": raw_content[:cap],
            "truncated": len(raw_content) > cap,
        }

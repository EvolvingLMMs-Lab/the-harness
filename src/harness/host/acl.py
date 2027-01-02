"""Object-level ACL evaluator and unified approval inbox (`apr_<hex>`).

Implements Layer 2 of the v2 permission model (Contract §1.3):
- Every resource object (`group`, `terminal`, `workspace`, `calendar`, `partner`, etc.)
  carries dynamic per-subject / per-action rules (`allow` | `deny` | `require_approval`).
- Triggering `require_approval` allocates an opaque `apr_<hex>` approval request persisted
  in `<data>/app/auth.sqlite3`.
- Who can decide an approval is determined solely by the approval's `approvers` list,
  object-level `approve` ACL, or the `approval.decide` capability permission—never by
  hardcoding any literal role name.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Callable, Iterable

from .auth import (
    ApprovalRequiredError,
    GoneError,
    NotFoundError,
    PermissionDeniedError,
    Principal,
    open_auth_db,
)

ACL_EFFECTS: frozenset[str] = frozenset({"allow", "deny", "require_approval"})
APPROVAL_STATUSES: frozenset[str] = frozenset({"pending", "approved", "denied", "expired"})
REMEMBER_SCOPES: frozenset[str] = frozenset({"once", "session", "always"})

_OBJECT_ID_RE = re.compile(r"^[^\x00-\x1f]{1,160}$")
_SECRET_LIKE_RE = re.compile(r"(?:hp_|hbt_|sk-|Bearer\s+)[A-Za-z0-9._-]{8,}", re.I)


def _clean_token(value: str, label: str) -> str:
    clean = str(value or "").strip()
    if not clean or not _OBJECT_ID_RE.fullmatch(clean):
        raise ValueError(f"{label} must be a non-empty printable string (<= 160 chars)")
    return clean


def _scrub_summary(text: str) -> str:
    cleaned = " ".join(str(text or "").split()).strip()
    cleaned = _SECRET_LIKE_RE.sub("[redacted]", cleaned)
    return cleaned[:240]


@dataclass(frozen=True)
class AclDecision:
    effect: str
    approvers: tuple[str, ...] | None = None
    matched_rule: dict[str, Any] | None = None


class AclStore:
    """SQLite WAL backing store for object-level ACL rules (`object_acls`)."""

    def __init__(self, db_path: Path, *, clock=None):
        self.db_path = Path(db_path)
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._conn = open_auth_db(self.db_path)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _now(self) -> float:
        return float(self._clock())

    @staticmethod
    def _format_rule(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "object_kind": str(row["object_kind"]),
            "object_id": str(row["object_id"]),
            "subject_id": str(row["subject_id"]),
            "action": str(row["action"]),
            "effect": str(row["effect"]),
            "approvers": json.loads(row["approvers_json"]) if row["approvers_json"] else None,
            "updated_by": str(row["updated_by"]) if row["updated_by"] is not None else None,
            "updated_at": float(row["updated_at"]),
        }

    def set_rule(
        self,
        object_kind: str,
        object_id: str,
        subject_id: str,
        action: str,
        effect: str,
        *,
        approvers: Iterable[str] | None = None,
        updated_by: str | None = None,
    ) -> dict[str, Any]:
        kind = _clean_token(object_kind, "object_kind")
        oid = _clean_token(object_id, "object_id")
        sid = _clean_token(subject_id, "subject_id")
        act = _clean_token(action, "action")
        eff = str(effect or "").strip().lower()
        if eff not in ACL_EFFECTS:
            raise ValueError(f"effect must be one of {sorted(ACL_EFFECTS)}")
        approvers_list: list[str] | None = None
        if approvers is not None:
            approvers_list = sorted({_clean_token(a, "approver") for a in approvers})
        now = self._now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO object_acls "
                "(object_kind, object_id, subject_id, action, effect, approvers_json, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(object_kind, object_id, subject_id, action) DO UPDATE SET "
                "effect = excluded.effect, approvers_json = excluded.approvers_json, "
                "updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                (
                    kind,
                    oid,
                    sid,
                    act,
                    eff,
                    json.dumps(approvers_list) if approvers_list is not None else None,
                    updated_by,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM object_acls "
                "WHERE object_kind = ? AND object_id = ? AND subject_id = ? AND action = ?",
                (kind, oid, sid, act),
            ).fetchone()
            return self._format_rule(row)

    def delete_rule(
        self,
        object_kind: str,
        object_id: str,
        subject_id: str,
        action: str,
    ) -> bool:
        kind = _clean_token(object_kind, "object_kind")
        oid = _clean_token(object_id, "object_id")
        sid = _clean_token(subject_id, "subject_id")
        act = _clean_token(action, "action")
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM object_acls "
                "WHERE object_kind = ? AND object_id = ? AND subject_id = ? AND action = ?",
                (kind, oid, sid, act),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_rules(self, object_kind: str, object_id: str) -> list[dict[str, Any]]:
        kind = _clean_token(object_kind, "object_kind")
        oid = _clean_token(object_id, "object_id")
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM object_acls WHERE object_kind = ? AND object_id = ? "
                "ORDER BY subject_id ASC, action ASC",
                (kind, oid),
            ).fetchall()
            return [self._format_rule(r) for r in rows]

    def evaluate(
        self,
        object_kind: str,
        object_id: str,
        participant_id: str,
        action: str,
        *,
        default: str = "deny",
    ) -> AclDecision:
        """Evaluate object ACL in strict specificity order:
        Exact object_id first: (oid, pid, act) -> (oid, pid, '*') -> (oid, '*', act) -> (oid, '*', '*');
        then wildcard object_id '*' (when oid != '*'): ('*', pid, act) -> ('*', pid, '*') -> ('*', '*', act) -> ('*', '*', '*');
        then default.
        """
        if default not in ACL_EFFECTS:
            raise ValueError(f"default effect must be one of {sorted(ACL_EFFECTS)}")
        kind = _clean_token(object_kind, "object_kind")
        oid = _clean_token(object_id, "object_id")
        pid = _clean_token(participant_id, "participant_id")
        act = _clean_token(action, "action")

        oid_order = (oid,) if oid == "*" else (oid, "*")
        candidates = tuple(
            (target_oid, subj, act_cand)
            for target_oid in oid_order
            for subj, act_cand in ((pid, act), (pid, "*"), ("*", act), ("*", "*"))
        )
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM object_acls "
                "WHERE object_kind = ? AND object_id IN (?, '*') "
                "  AND subject_id IN (?, '*') AND action IN (?, '*')",
                (kind, oid, pid, act),
            ).fetchall()
        by_key = {
            (str(r["object_id"]), str(r["subject_id"]), str(r["action"])): self._format_rule(r)
            for r in rows
        }
        for key in candidates:
            rule = by_key.get(key)
            if rule is not None:
                approvers = tuple(rule["approvers"]) if rule.get("approvers") else None
                return AclDecision(effect=rule["effect"], approvers=approvers, matched_rule=rule)
        return AclDecision(effect=default, approvers=None, matched_rule=None)

    def can_manage_object(
        self,
        object_kind: str,
        object_id: str,
        principal: Principal,
    ) -> bool:
        if principal.has_permission("participant.manage"):
            return True
        decision = self.evaluate(
            object_kind,
            object_id,
            principal.participant_id,
            "manage",
            default="deny",
        )
        return decision.effect == "allow"

    def enforce(
        self,
        object_kind: str,
        object_id: str,
        principal: Principal,
        action: str,
        *,
        default: str = "deny",
        approval_store: "ApprovalStore | None" = None,
        scope_summary: str = "",
        request_payload: dict[str, Any] | None = None,
        ttl_sec: float = 1800.0,
    ) -> AclDecision:
        """Enforce Layer 2 object ACL: allow -> return, deny -> 403, require_approval -> 202 + apr_<hex>."""
        decision = self.evaluate(object_kind, object_id, principal.participant_id, action, default=default)
        target = f"{object_kind}:{object_id}"
        if decision.effect == "allow":
            return decision
        if decision.effect == "deny":
            raise PermissionDeniedError(
                f"access denied for action {action!r} on {target}",
                target=target,
                next_action="update object ACL via PUT /api/acl",
            )
        # require_approval
        approval_id: str | None = None
        if approval_store is not None:
            created = approval_store.create(
                requester_id=principal.participant_id,
                object_kind=object_kind,
                object_id=object_id,
                action=action,
                scope_summary=scope_summary or f"{action} on {target}",
                request_payload=request_payload,
                approvers=decision.approvers,
                ttl_sec=ttl_sec,
            )
            approval_id = created["approval_id"]
        raise ApprovalRequiredError(
            f"approval required for action {action!r} on {target}",
            target=target,
            approval_id=approval_id,
            next_action=f"POST /api/approvals/{approval_id}/decide" if approval_id else "approve the pending request",
        )


class ApprovalStore:
    """Unified approval inbox (`apr_<hex>`) with first-answer-wins CAS and expiry."""

    def __init__(
        self,
        db_path: Path,
        *,
        acl_store: AclStore | None = None,
        clock=None,
    ):
        self.db_path = Path(db_path)
        self.acl_store = acl_store
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._conn = open_auth_db(self.db_path)
        self._decision_listeners: list[Callable[[dict[str, Any]], None]] = []

    def add_decision_listener(self, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Register a listener notified with the updated approval row after `decide()` commits."""
        with self._lock:
            self._decision_listeners.append(callback)

        def _unsubscribe() -> None:
            self.remove_decision_listener(callback)

        return _unsubscribe

    def remove_decision_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._decision_listeners = [cb for cb in self._decision_listeners if cb is not callback]

    def _notify_decision_listeners(self, row: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._decision_listeners)
        for cb in listeners:
            try:
                cb(dict(row))
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _now(self, override: float | None = None) -> float:
        return float(override if override is not None else self._clock())

    @staticmethod
    def _format_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "approval_id": str(row["approval_id"]),
            "requester_id": str(row["requester_id"]),
            "object_kind": str(row["object_kind"]),
            "object_id": str(row["object_id"]),
            "action": str(row["action"]),
            "scope_summary": str(row["scope_summary"]),
            "request_payload": json.loads(row["request_payload"]) if row["request_payload"] else {},
            "approvers": json.loads(row["approvers_json"]) if row["approvers_json"] else None,
            "status": str(row["status"]),
            "decision_by": str(row["decision_by"]) if row["decision_by"] is not None else None,
            "decision_reason": str(row["decision_reason"]) if row["decision_reason"] is not None else None,
            "remember_scope": str(row["remember_scope"]) if row["remember_scope"] is not None else None,
            "created_at": float(row["created_at"]),
            "expires_at": float(row["expires_at"]),
            "decided_at": float(row["decided_at"]) if row["decided_at"] is not None else None,
        }

    def _sweep_expired_unlocked(self, now: float) -> None:
        self._conn.execute(
            "UPDATE approvals SET status = 'expired', decided_at = ? "
            "WHERE status = 'pending' AND expires_at <= ?",
            (now, now),
        )
        self._conn.commit()

    def create(
        self,
        requester_id: str,
        object_kind: str,
        object_id: str,
        action: str,
        *,
        scope_summary: str = "",
        request_payload: dict[str, Any] | None = None,
        approvers: Iterable[str] | None = None,
        ttl_sec: float = 1800.0,
        now: float | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        req_id = _clean_token(requester_id, "requester_id")
        kind = _clean_token(object_kind, "object_kind")
        oid = _clean_token(object_id, "object_id")
        act = _clean_token(action, "action")
        ts = self._now(now)
        ttl = float(ttl_sec)
        if ttl <= 0:
            raise ValueError("ttl_sec must be positive")
        approvers_list: list[str] | None = None
        if approvers is not None:
            approvers_list = sorted({_clean_token(a, "approver") for a in approvers})
        resolved_id = _clean_token(approval_id, "approval_id") if approval_id is not None else f"apr_{secrets.token_hex(6)}"
        payload_json = json.dumps(request_payload if isinstance(request_payload, dict) else {}, ensure_ascii=False)
        summary = _scrub_summary(scope_summary)
        with self._lock:
            self._conn.execute(
                "INSERT INTO approvals "
                "(approval_id, requester_id, object_kind, object_id, action, scope_summary, request_payload, "
                " approvers_json, status, decision_by, decision_reason, remember_scope, created_at, expires_at, decided_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, NULL, ?, ?, NULL)",
                (
                    resolved_id,
                    req_id,
                    kind,
                    oid,
                    act,
                    summary,
                    payload_json,
                    json.dumps(approvers_list) if approvers_list is not None else None,
                    ts,
                    ts + ttl,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (resolved_id,)
            ).fetchone()
            return self._format_row(row)

    def resolve_external(
        self,
        approval_id: str,
        status: str,
        *,
        decision_by: str | None = None,
        decision_reason: str = "",
        remember_scope: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Atomically resolve a still-pending approval decided or cancelled in an external store
        (such as legacy `Life.approvals` or an IM channel reply). Returns the updated row only if
        this call transitioned it from `pending`, else `None`."""
        raw_status = str(status or "").strip().lower()
        mapped = {
            "approved": "approved",
            "approve": "approved",
            "denied": "denied",
            "deny": "denied",
            "rejected": "denied",
            "reject": "denied",
            "expired": "expired",
            "cancelled": "expired",
            "canceled": "expired",
        }.get(raw_status)
        if mapped is None:
            raise ValueError(f"unsupported approval status {status!r}")
        scope_val = str(remember_scope).strip().lower() if remember_scope is not None else None
        if scope_val == "" or scope_val not in REMEMBER_SCOPES:
            scope_val = None
        ts = self._now(now)
        clean_reason = str(decision_reason or "").strip()[:300]
        clean_by = str(decision_by).strip()[:160] if decision_by else None
        with self._lock:
            cur = self._conn.execute(
                "UPDATE approvals SET status = ?, decision_by = ?, decision_reason = ?, "
                "remember_scope = ?, decided_at = ? "
                "WHERE approval_id = ? AND status = 'pending'",
                (mapped, clean_by, clean_reason, scope_val, ts, str(approval_id)),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                return None
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (str(approval_id),)
            ).fetchone()
            return self._format_row(row) if row is not None else None

    def get(self, approval_id: str, *, now: float | None = None) -> dict[str, Any] | None:
        ts = self._now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if row is None:
                return None
            if str(row["status"]) == "pending" and ts >= float(row["expires_at"]):
                self._conn.execute(
                    "UPDATE approvals SET status = 'expired', decided_at = ? "
                    "WHERE approval_id = ? AND status = 'pending'",
                    (ts, approval_id),
                )
                self._conn.commit()
                row = self._conn.execute(
                    "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
                ).fetchone()
            return self._format_row(row)

    def can_decide(self, row: dict[str, Any], principal: Principal) -> bool:
        """Pure permission-based decision check (zero hardcoded owner bypass):
        1. Approval specifies `approvers` list and principal is listed; OR
        2. Approval does not restrict approvers and principal holds `approval.decide`; OR
        3. Object ACL grants `(object_kind, object_id, principal, 'approve') == 'allow'`.
        """
        if principal.status != "active":
            return False
        approvers = row.get("approvers")
        if approvers:
            if principal.participant_id in approvers:
                return True
        elif principal.has_permission("approval.decide"):
            return True
        if self.acl_store is not None:
            decision = self.acl_store.evaluate(
                row["object_kind"],
                row["object_id"],
                principal.participant_id,
                "approve",
                default="deny",
            )
            if decision.effect == "allow":
                return True
        return False

    def list_for(
        self,
        principal: Principal,
        *,
        status: str = "pending",
        limit: int = 100,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        clean_status = str(status or "pending").strip().lower()
        if clean_status != "all" and clean_status not in APPROVAL_STATUSES:
            raise ValueError(f"status must be 'all' or one of {sorted(APPROVAL_STATUSES)}")
        lim = max(1, min(int(limit or 100), 500))
        ts = self._now(now)
        with self._lock:
            self._sweep_expired_unlocked(ts)
            if clean_status == "all":
                rows = self._conn.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (lim * 4,)
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (clean_status, lim * 4),
                ).fetchall()
            formatted = [self._format_row(r) for r in rows]

        visible = [
            item
            for item in formatted
            if item["requester_id"] == principal.participant_id or self.can_decide(item, principal)
        ]
        return visible[:lim]

    def decide(
        self,
        approval_id: str,
        decider: Principal,
        decision: str,
        *,
        reason: str = "",
        remember_scope: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        clean_decision = str(decision or "").strip().lower()
        if clean_decision not in ("approve", "deny"):
            raise ValueError("decision must be 'approve' or 'deny'")
        scope_val = str(remember_scope).strip().lower() if remember_scope is not None else None
        if scope_val == "":
            scope_val = None
        if scope_val is not None and scope_val not in REMEMBER_SCOPES:
            raise ValueError(f"remember_scope must be one of {sorted(REMEMBER_SCOPES)}")

        ts = self._now(now)
        clean_reason = str(reason or "").strip()[:300]
        new_status = "approved" if clean_decision == "approve" else "denied"

        with self._lock:
            row_raw = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if row_raw is None:
                raise NotFoundError(f"approval {approval_id!r} not found", target=f"approval:{approval_id}")
            row = self._format_row(row_raw)
            if not self.can_decide(row, decider):
                raise PermissionDeniedError(
                    f"participant {decider.participant_id!r} is not authorized to decide approval {approval_id!r}",
                    permission="approval.decide",
                    target=f"approval:{approval_id}",
                    next_action=f"grant approval.decide via PATCH /api/participants/{decider.participant_id}/permissions",
                )
            if row["status"] == "pending" and ts >= row["expires_at"]:
                self._conn.execute(
                    "UPDATE approvals SET status = 'expired', decided_at = ? "
                    "WHERE approval_id = ? AND status = 'pending'",
                    (ts, approval_id),
                )
                self._conn.commit()
                raise GoneError(
                    f"approval {approval_id!r} has expired",
                    target=f"approval:{approval_id}",
                )
            if row["status"] != "pending":
                raise GoneError(
                    f"approval {approval_id!r} is already {row['status']}",
                    target=f"approval:{approval_id}",
                )

            cur = self._conn.execute(
                "UPDATE approvals SET status = ?, decision_by = ?, decision_reason = ?, "
                "remember_scope = ?, decided_at = ? "
                "WHERE approval_id = ? AND status = 'pending'",
                (new_status, decider.participant_id, clean_reason, scope_val, ts, approval_id),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                raise GoneError(
                    f"approval {approval_id!r} was already handled",
                    target=f"approval:{approval_id}",
                )
            updated_raw = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            updated = self._format_row(updated_raw)

        if (
            clean_decision == "approve"
            and scope_val == "always"
            and self.acl_store is not None
            and self.acl_store.can_manage_object(updated["object_kind"], updated["object_id"], decider)
        ):
            self.acl_store.set_rule(
                updated["object_kind"],
                updated["object_id"],
                updated["requester_id"],
                updated["action"],
                "allow",
                updated_by=decider.participant_id,
            )
        self._notify_decision_listeners(updated)
        return updated

    def consume_approved(
        self,
        approval_id: str,
        *,
        requester_id: str,
        object_kind: str,
        object_id: str,
        action: str,
        expected_payload: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Atomically consume a single-use approved `approval_id` matching the request parameters.

        Returns the formatted approval row if this call transitioned `consumed_at` from NULL,
        else None (unapproved, expired, mismatched, or already consumed).
        """
        aid = str(approval_id or "").strip()
        if not aid:
            return None
        ts = self._now(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (aid,)
            ).fetchone()
            if row is None:
                return None
            if str(row["status"]) != "approved":
                return None
            if "consumed_at" in row.keys() and row["consumed_at"] is not None:
                return None
            if (
                str(row["requester_id"]) != str(requester_id)
                or str(row["object_kind"]) != str(object_kind)
                or str(row["object_id"]) != str(object_id)
                or str(row["action"]) != str(action)
            ):
                return None
            if expected_payload:
                stored_payload = json.loads(row["request_payload"]) if row["request_payload"] else {}
                for k, v in expected_payload.items():
                    if stored_payload.get(k) != v:
                        return None
            cur = self._conn.execute(
                "UPDATE approvals SET consumed_at = ? "
                "WHERE approval_id = ? AND status = 'approved' AND consumed_at IS NULL",
                (ts, aid),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                return None
            updated = self._conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (aid,)
            ).fetchone()
            return self._format_row(updated) if updated is not None else None


__all__ = [
    "ACL_EFFECTS",
    "APPROVAL_STATUSES",
    "AclDecision",
    "AclStore",
    "ApprovalStore",
    "REMEMBER_SCOPES",
]

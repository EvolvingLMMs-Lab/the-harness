"""Unified participant identity, authentication, and capability-permission unlock model.

All participants (humans, running agents, CLI/TUI/GUI clients, external tools) share one
protocol, one registry, and one permission table persisted in SQLite WAL
(`<data>/app/auth.sqlite3`). Management capabilities are unlocked exclusively through
persisted `participant_permissions` grants—never through hardcoded role names.
"""

from __future__ import annotations

import base64
import binascii
from collections import deque
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass
import hashlib
from http import HTTPStatus
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Iterable

from ..core import ed25519

# ── Capability permissions (22 items, aligned verbatim with v2 Contract §1.4) ──

DEFAULT_PARTICIPANT_PERMISSIONS: frozenset[str] = frozenset({
    "profile.self",
    "talk.use",
    "talk.group.create",
    "moments.use",
    "calendar.self",
    "browser.use",
    "terminal.use",
    "showcase.use",
    "tasks.use",
    "search.self",
})

ADMIN_UNLOCK_PERMISSIONS: frozenset[str] = frozenset({
    "partner.read",
    "partner.create",
    "partner.update",
    "partner.delete",
    "settings.global.read",
    "settings.global.write",
    "modules.manage",
    "approval.decide",
    "calendar.all.read",
    "calendar.all.write",
    "participant.manage",
    "host.control",
})

PERMISSIONS: frozenset[str] = DEFAULT_PARTICIPANT_PERMISSIONS | ADMIN_UNLOCK_PERMISSIONS

# New participants may read non-sensitive global catalog settings; all admin writes stay locked.
NEW_PARTICIPANT_DEFAULT_PERMISSIONS: frozenset[str] = (
    DEFAULT_PARTICIPANT_PERMISSIONS | frozenset({"settings.global.read"})
)

PRESENCE_STATUSES: frozenset[str] = frozenset({"online", "focus", "away", "resting", "offline"})
DELIVERY_MODES: frozenset[str] = frozenset({"normal", "silent"})
PARTICIPANT_STATUSES: frozenset[str] = frozenset({"active", "disabled"})
TOKEN_KINDS: frozenset[str] = frozenset({"bootstrap", "bearer", "ed25519_session"})

# Default local bootstrap participant ID (configurable; carries zero hardcoded privileges).
DEFAULT_BOOTSTRAP_ADMIN_ID: str = "owner"

# Caller-supplied identity fields that must never be trusted over the authenticated Principal.
SPOOF_FIELDS: frozenset[str] = frozenset({
    "actor_id",
    "viewer",
    "sender_id",
    "by",
    "from_owner",
    "authority",
})

_PARTICIPANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS participants (
    participant_id TEXT PRIMARY KEY,
    display_name   TEXT NOT NULL,
    bio            TEXT NOT NULL DEFAULT '',
    avatar_json    TEXT NOT NULL DEFAULT '{"kind":"none","url":null}',
    presence_json  TEXT NOT NULL DEFAULT '{"status":"online","delivery_mode":"normal","updated_at":0}',
    public_key_b64 TEXT,
    status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS participant_permissions (
    participant_id TEXT NOT NULL REFERENCES participants(participant_id) ON DELETE CASCADE,
    permission     TEXT NOT NULL,
    granted_by     TEXT,
    granted_at     REAL NOT NULL,
    PRIMARY KEY (participant_id, permission)
);

CREATE TABLE IF NOT EXISTS participant_tokens (
    token_id       TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL REFERENCES participants(participant_id) ON DELETE CASCADE,
    token_hash     TEXT NOT NULL UNIQUE,
    label          TEXT NOT NULL DEFAULT '',
    scopes_json    TEXT,
    kind           TEXT NOT NULL DEFAULT 'bearer' CHECK (kind IN ('bootstrap', 'bearer', 'ed25519_session')),
    created_at     REAL NOT NULL,
    expires_at     REAL,
    revoked_at     REAL,
    last_used_at   REAL
);
CREATE INDEX IF NOT EXISTS idx_tokens_participant ON participant_tokens(participant_id);

CREATE TABLE IF NOT EXISTS auth_challenges (
    challenge_id   TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL REFERENCES participants(participant_id) ON DELETE CASCADE,
    nonce_b64      TEXT NOT NULL,
    created_at     REAL NOT NULL,
    expires_at     REAL NOT NULL,
    consumed_at    REAL
);

CREATE TABLE IF NOT EXISTS object_acls (
    object_kind    TEXT NOT NULL,
    object_id      TEXT NOT NULL,
    subject_id     TEXT NOT NULL,
    action         TEXT NOT NULL,
    effect         TEXT NOT NULL CHECK (effect IN ('allow', 'deny', 'require_approval')),
    approvers_json TEXT,
    updated_by     TEXT,
    updated_at     REAL NOT NULL,
    PRIMARY KEY (object_kind, object_id, subject_id, action)
);
CREATE INDEX IF NOT EXISTS idx_acl_object ON object_acls(object_kind, object_id);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id     TEXT PRIMARY KEY,
    requester_id    TEXT NOT NULL REFERENCES participants(participant_id),
    object_kind     TEXT NOT NULL,
    object_id       TEXT NOT NULL,
    action          TEXT NOT NULL,
    scope_summary   TEXT NOT NULL DEFAULT '',
    request_payload TEXT NOT NULL DEFAULT '{}',
    approvers_json  TEXT,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied', 'expired')),
    decision_by     TEXT,
    decision_reason TEXT,
    remember_scope  TEXT,
    created_at      REAL NOT NULL,
    expires_at      REAL NOT NULL,
    decided_at      REAL
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, expires_at);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    participant_id TEXT NOT NULL,
    method         TEXT NOT NULL,
    path           TEXT NOT NULL,
    idem_key       TEXT NOT NULL,
    status_code    INTEGER NOT NULL,
    response_json  TEXT NOT NULL,
    created_at     REAL NOT NULL,
    PRIMARY KEY (participant_id, method, path, idem_key)
);
"""


# ── Unified structured error classes (aligned with v2 Contract §1.5) ──

class AuthError(Exception):
    """Base error carrying §1.5 structured HTTP error envelope metadata."""

    status: int = int(HTTPStatus.BAD_REQUEST)
    code: str = "invalid_request"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        permission: str | None = None,
        target: str | None = None,
        approval_id: str | None = None,
        next_action: str | None = None,
    ):
        super().__init__(message)
        self.message = str(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = int(status)
        self.permission = permission
        self.target = target
        self.approval_id = approval_id
        self.next_action = next_action

    def to_envelope(self) -> dict[str, Any]:
        err: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.permission is not None:
            err["permission"] = self.permission
        if self.target is not None:
            err["target"] = self.target
        if self.approval_id is not None:
            err["approval_id"] = self.approval_id
        if self.next_action is not None:
            err["next_action"] = self.next_action
        return {"ok": False, "error": err}


class UnauthorizedError(AuthError):
    status = int(HTTPStatus.UNAUTHORIZED)
    code = "unauthorized"


class PermissionDeniedError(AuthError):
    status = int(HTTPStatus.FORBIDDEN)
    code = "permission_denied"


class ApprovalRequiredError(AuthError):
    status = int(HTTPStatus.ACCEPTED)
    code = "approval_required"


class NotFoundError(AuthError):
    status = int(HTTPStatus.NOT_FOUND)
    code = "not_found"


class ConflictError(AuthError):
    status = int(HTTPStatus.CONFLICT)
    code = "conflict"


class GoneError(AuthError):
    status = int(HTTPStatus.GONE)
    code = "gone"


class MethodNotAllowedError(AuthError):
    status = int(HTTPStatus.METHOD_NOT_ALLOWED)
    code = "method_not_allowed"


# ── Principal & request-scoped ContextVar ──

@dataclass(frozen=True)
class Principal:
    """Authenticated request identity resolved exclusively from credentials."""

    participant_id: str
    display_name: str
    permissions: frozenset[str]
    token_id: str | None = None
    status: str = "active"
    scopes: frozenset[str] | None = None

    def has_permission(self, permission: str) -> bool:
        return self.status == "active" and permission in self.permissions


_CURRENT_PRINCIPAL: contextvars.ContextVar[Principal | None] = contextvars.ContextVar(
    "harness_current_principal",
    default=None,
)
_CURRENT_HTTP_METHOD: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "harness_current_http_method",
    default=None,
)


def current_principal() -> Principal | None:
    """Return the authenticated Principal for the active request, or None outside HTTP."""
    return _CURRENT_PRINCIPAL.get()


@contextmanager
def current_principal_scope(principal: Principal | None):
    """Bind `principal` for the lifetime of a request or scoped call."""
    token = _CURRENT_PRINCIPAL.set(principal)
    try:
        yield principal
    finally:
        _CURRENT_PRINCIPAL.reset(token)


def current_http_method() -> str | None:
    """Return the active HTTP method (e.g. 'GET', 'POST'), or None outside HTTP."""
    return _CURRENT_HTTP_METHOD.get()


@contextmanager
def current_http_method_scope(method: str | None):
    """Bind the active HTTP method for the lifetime of a request."""
    norm = str(method).upper() if method else None
    token = _CURRENT_HTTP_METHOD.set(norm)
    try:
        yield norm
    finally:
        _CURRENT_HTTP_METHOD.reset(token)


def require_write_method(action: str = "this action") -> None:
    """Reject state-mutating actions invoked over read-only HTTP methods (GET/HEAD)."""
    method = _CURRENT_HTTP_METHOD.get()
    if method in ("GET", "HEAD"):
        raise MethodNotAllowedError(
            f"{action} cannot be invoked via HTTP {method}",
            next_action="send a JSON POST request instead",
        )


def require_permission(
    permission: str,
    *,
    target: str | None = None,
    server: Any = None,
) -> Principal | None:
    """Enforce that the active request principal holds `permission`.

    Inside an authenticated HTTP request (or whenever `server` carries an `auth` store),
    missing credentials raise `UnauthorizedError` (401) and missing capability permissions
    raise `PermissionDeniedError` (403). Direct in-process calls against unit-test stub
    servers without an auth layer return None.
    """
    if permission not in PERMISSIONS:
        raise ValueError(f"unknown permission {permission!r}")
    principal = _CURRENT_PRINCIPAL.get()
    if principal is None:
        if server is not None and getattr(server, "auth", None) is not None:
            raise UnauthorizedError(
                "authentication required",
                next_action="provide a valid participant token",
            )
        return None
    if principal.status != "active":
        raise UnauthorizedError("participant account is disabled")
    if permission not in principal.permissions:
        raise PermissionDeniedError(
            f"missing required permission: {permission}",
            permission=permission,
            target=target,
            next_action=f"grant {permission} via PATCH /api/participants/{principal.participant_id}/permissions",
        )
    return principal


def require_any_permission(
    permissions: Iterable[str],
    *,
    target: str | None = None,
    server: Any = None,
) -> Principal | None:
    """Enforce that the active principal holds at least one of `permissions`."""
    wanted = tuple(permissions)
    if not wanted:
        raise ValueError("permissions must not be empty")
    for perm in wanted:
        if perm not in PERMISSIONS:
            raise ValueError(f"unknown permission {perm!r}")
    principal = _CURRENT_PRINCIPAL.get()
    if principal is None:
        if server is not None and getattr(server, "auth", None) is not None:
            raise UnauthorizedError(
                "authentication required",
                next_action="provide a valid participant token",
            )
        return None
    if principal.status != "active":
        raise UnauthorizedError("participant account is disabled")
    if any(perm in principal.permissions for perm in wanted):
        return principal
    primary = wanted[0]
    raise PermissionDeniedError(
        f"missing required permission: {' or '.join(wanted)}",
        permission=primary,
        target=target,
        next_action=f"grant {primary} via PATCH /api/participants/{principal.participant_id}/permissions",
    )


def active_actor_id(server: Any = None, *, fallback: str | None = None) -> str:
    """Return the authenticated participant_id, never trusting request-body spoofing.

    Outside HTTP (direct in-process calls against stub servers without an `auth` store),
    falls back to `fallback` or the configured bootstrap participant ID.
    """
    principal = _CURRENT_PRINCIPAL.get()
    if principal is not None:
        return principal.participant_id
    if server is not None and getattr(server, "auth", None) is not None:
        raise UnauthorizedError(
            "authentication required",
            next_action="provide a valid participant token",
        )
    if fallback is not None:
        return fallback
    return str(getattr(server, "bootstrap_admin_id", None) or DEFAULT_BOOTSTRAP_ADMIN_ID)


def sanitize_caller_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of `data` with forged caller-identity fields stripped."""
    if not isinstance(data, dict):
        return data
    return {k: v for k, v in data.items() if k not in SPOOF_FIELDS}


# ── Helpers & SQLite connection initializer ──

def hash_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()


def open_auth_db(db_path: Path) -> sqlite3.Connection:
    """Open `<data>/app/auth.sqlite3` in WAL mode with foreign keys enabled."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA_SQL)
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(participants)").fetchall()}
    if "bio" not in cols:
        conn.execute("ALTER TABLE participants ADD COLUMN bio TEXT NOT NULL DEFAULT ''")
    apr_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(approvals)").fetchall()}
    if "consumed_at" not in apr_cols:
        conn.execute("ALTER TABLE approvals ADD COLUMN consumed_at REAL")
    conn.commit()
    return conn


def _validate_participant_id(raw: str) -> str:
    clean = str(raw or "").strip()
    if not clean or not _PARTICIPANT_ID_RE.fullmatch(clean):
        raise ValueError(
            "participant_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
        )
    return clean


def _validate_permissions(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        perm = str(item or "").strip()
        if perm not in PERMISSIONS:
            raise ValueError(f"unknown permission: {perm!r}")
        if perm not in seen:
            seen.add(perm)
            out.append(perm)
    return sorted(out)


def _validate_public_key_b64(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("public_key_b64 must be valid base64") from exc
    if len(decoded) != 32:
        raise ValueError("public_key_b64 must decode to a 32-byte Ed25519 public key")
    if not ed25519.is_valid_public_key(decoded):
        raise ValueError("public_key_b64 must be a canonical prime-order Ed25519 public key")
    return base64.b64encode(decoded).decode("ascii")


def _normalize_avatar(avatar: Any) -> dict[str, Any]:
    if avatar is None:
        return {"kind": "none", "url": None}
    if not isinstance(avatar, dict):
        raise ValueError("avatar must be a JSON object")
    kind = str(avatar.get("kind") or "none").strip()
    if kind not in ("asset", "generated", "initials", "none"):
        raise ValueError("avatar.kind must be asset, generated, initials, or none")
    url = avatar.get("url")
    if url is not None and not isinstance(url, str):
        raise ValueError("avatar.url must be a string or null")
    return {"kind": kind, "url": url}


def _normalize_presence(presence: Any, existing: dict[str, Any], now: float) -> dict[str, Any]:
    if not isinstance(presence, dict):
        raise ValueError("presence must be a JSON object")
    status = str(presence.get("status") if "status" in presence else existing.get("status") or "online").strip()
    if status not in PRESENCE_STATUSES:
        raise ValueError(f"presence.status must be one of {sorted(PRESENCE_STATUSES)}")
    if "delivery_mode" in presence and presence["delivery_mode"] is not None:
        delivery_mode = str(presence["delivery_mode"]).strip()
    elif status in ("focus", "resting"):
        delivery_mode = "silent"
    else:
        delivery_mode = str(existing.get("delivery_mode") or "normal").strip()
    if delivery_mode not in DELIVERY_MODES:
        raise ValueError(f"presence.delivery_mode must be one of {sorted(DELIVERY_MODES)}")
    return {"status": status, "delivery_mode": delivery_mode, "updated_at": now}


# ── AuthStore ──

class AuthStore:
    """SQLite WAL backing store for participants, capability permissions, tokens, and challenges."""

    CHALLENGE_RATE_LIMIT = 60
    CHALLENGE_RATE_WINDOW_SEC = 60.0
    CHALLENGE_MAX_TTL_SEC = 300.0
    CHALLENGE_MAX_TRACKED_PIDS = 1024
    TOKEN_LAST_USED_THROTTLE_SEC = 60.0

    def __init__(
        self,
        db_path: Path,
        *,
        bootstrap_admin_id: str = DEFAULT_BOOTSTRAP_ADMIN_ID,
        bootstrap_admin_name: str = "Owner",
        clock=None,
    ):
        self.db_path = Path(db_path)
        self.bootstrap_admin_id = _validate_participant_id(bootstrap_admin_id)
        self.bootstrap_admin_name = str(bootstrap_admin_name or self.bootstrap_admin_id).strip()[:80]
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._conn = open_auth_db(self.db_path)
        self._challenge_hits: dict[str, deque[float]] = {}

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _now(self) -> float:
        return float(self._clock())

    def _load_permissions_unlocked(self, participant_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT permission FROM participant_permissions WHERE participant_id = ? ORDER BY permission",
            (participant_id,),
        ).fetchall()
        return [str(r["permission"]) for r in rows]

    def _format_participant_unlocked(
        self,
        row: sqlite3.Row,
        *,
        include_permissions: bool = True,
    ) -> dict[str, Any]:
        pid = str(row["participant_id"])
        out: dict[str, Any] = {
            "participant_id": pid,
            "display_name": str(row["display_name"]),
            "bio": str(row["bio"] or "") if "bio" in row.keys() else "",
            "avatar": json.loads(row["avatar_json"]),
            "presence": json.loads(row["presence_json"]),
            "status": str(row["status"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        if row["public_key_b64"]:
            out["public_key_b64"] = str(row["public_key_b64"])
        if include_permissions:
            out["permissions"] = self._load_permissions_unlocked(pid)
        return out

    # ── Bootstrap & registration ──

    def ensure_bootstrap_admin(
        self,
        admin_id: str | None = None,
        display_name: str | None = None,
    ) -> dict[str, Any]:
        """Seed the initial local administrator ONLY when the participants table is empty.

        All management rights are written as ordinary rows in `participant_permissions` so
        they can be revoked or granted identically to any other participant.
        """
        pid = _validate_participant_id(admin_id or self.bootstrap_admin_id)
        name = str(display_name or self.bootstrap_admin_name or pid).strip()[:80] or pid
        with self._lock:
            count = int(self._conn.execute("SELECT COUNT(*) FROM participants").fetchone()[0])
            if count == 0:
                now = self._now()
                avatar_json = json.dumps({"kind": "none", "url": None})
                presence_json = json.dumps({"status": "online", "delivery_mode": "normal", "updated_at": now})
                self._conn.execute(
                    "INSERT INTO participants "
                    "(participant_id, display_name, avatar_json, presence_json, public_key_b64, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, NULL, 'active', ?, ?)",
                    (pid, name, avatar_json, presence_json, now, now),
                )
                self._conn.executemany(
                    "INSERT OR IGNORE INTO participant_permissions (participant_id, permission, granted_by, granted_at) "
                    "VALUES (?, ?, ?, ?)",
                    [(pid, perm, "bootstrap", now) for perm in sorted(PERMISSIONS)],
                )
                self._conn.commit()
                row = self._conn.execute(
                    "SELECT * FROM participants WHERE participant_id = ?", (pid,)
                ).fetchone()
                return self._format_participant_unlocked(row, include_permissions=True)

            row = self._conn.execute(
                "SELECT * FROM participants WHERE participant_id = ?", (pid,)
            ).fetchone()
            if row is not None:
                return self._format_participant_unlocked(row, include_permissions=True)
            # Fall back to the earliest registered participant if bootstrap_admin_id was customized.
            first_row = self._conn.execute(
                "SELECT * FROM participants ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            return self._format_participant_unlocked(first_row, include_permissions=True)

    def ensure_participant(
        self,
        participant_id: str,
        *,
        display_name: str | None = None,
        permissions: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Idempotently register a participant without altering existing rows or permissions."""
        pid = _validate_participant_id(participant_id)
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM participants WHERE participant_id = ?", (pid,)
            ).fetchone()
            if existing is not None:
                return self._format_participant_unlocked(existing, include_permissions=True)
        return self.create_participant(
            participant_id=pid,
            display_name=display_name or pid,
            permissions=permissions if permissions is not None else NEW_PARTICIPANT_DEFAULT_PERMISSIONS,
            granted_by="system",
        )

    def sync_existing_agents(self, agents_root: Path) -> list[str]:
        """Lazily register existing local partner folders as standard (non-admin) participants."""
        root = Path(agents_root)
        if not root.is_dir():
            return []
        registered: list[str] = []
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if not _PARTICIPANT_ID_RE.fullmatch(entry.name):
                continue
            display = entry.name
            meta_file = entry / "identity.json"
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    if isinstance(meta, dict) and str(meta.get("name") or "").strip():
                        display = str(meta["name"]).strip()[:80]
                except (OSError, ValueError):
                    pass
            with self._lock:
                exists = self._conn.execute(
                    "SELECT 1 FROM participants WHERE participant_id = ?", (entry.name,)
                ).fetchone()
            if exists is None:
                self.ensure_participant(entry.name, display_name=display)
                registered.append(entry.name)
        return registered

    def create_participant(
        self,
        *,
        display_name: str,
        participant_id: str | None = None,
        avatar: dict[str, Any] | None = None,
        public_key_b64: str | None = None,
        permissions: Iterable[str] | None = None,
        granted_by: str | None = None,
    ) -> dict[str, Any]:
        clean_name = str(display_name or "").strip()[:80]
        if not clean_name:
            raise ValueError("display_name is required")
        pid = _validate_participant_id(participant_id) if participant_id is not None else f"p_{secrets.token_hex(6)}"
        norm_avatar = _normalize_avatar(avatar)
        norm_pubkey = _validate_public_key_b64(public_key_b64)
        grant_list = (
            _validate_permissions(permissions)
            if permissions is not None
            else sorted(NEW_PARTICIPANT_DEFAULT_PERMISSIONS)
        )
        now = self._now()
        presence_json = json.dumps({"status": "online", "delivery_mode": "normal", "updated_at": now})
        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM participants WHERE participant_id = ?", (pid,)
            ).fetchone()
            if existing is not None:
                raise ConflictError(
                    f"participant {pid!r} already exists",
                    target=f"participant:{pid}",
                )
            self._conn.execute(
                "INSERT INTO participants "
                "(participant_id, display_name, avatar_json, presence_json, public_key_b64, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
                (pid, clean_name, json.dumps(norm_avatar), presence_json, norm_pubkey, now, now),
            )
            self._conn.executemany(
                "INSERT INTO participant_permissions (participant_id, permission, granted_by, granted_at) "
                "VALUES (?, ?, ?, ?)",
                [(pid, perm, granted_by, now) for perm in grant_list],
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM participants WHERE participant_id = ?", (pid,)
            ).fetchone()
            return self._format_participant_unlocked(row, include_permissions=True)

    def get_participant(
        self,
        participant_id: str,
        *,
        include_permissions: bool = True,
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM participants WHERE participant_id = ?",
                (str(participant_id or "").strip(),),
            ).fetchone()
            if row is None:
                return None
            return self._format_participant_unlocked(row, include_permissions=include_permissions)

    def list_participants(
        self,
        *,
        status: str = "active",
        include_permissions: bool = True,
    ) -> list[dict[str, Any]]:
        clean_status = str(status or "active").strip().lower()
        if clean_status not in ("active", "disabled", "all"):
            raise ValueError("status must be active, disabled, or all")
        with self._lock:
            if clean_status == "all":
                rows = self._conn.execute(
                    "SELECT * FROM participants ORDER BY created_at ASC, participant_id ASC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM participants WHERE status = ? ORDER BY created_at ASC, participant_id ASC",
                    (clean_status,),
                ).fetchall()
            return [
                self._format_participant_unlocked(row, include_permissions=include_permissions)
                for row in rows
            ]

    def update_profile(
        self,
        participant_id: str,
        *,
        display_name: str | None = None,
        bio: str | None = None,
        avatar: dict[str, Any] | None = None,
        presence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM participants WHERE participant_id = ?",
                (participant_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"participant {participant_id!r} not found", target=f"participant:{participant_id}")
            now = self._now()
            new_name = str(row["display_name"])
            if display_name is not None:
                clean = str(display_name).strip()[:80]
                if not clean:
                    raise ValueError("display_name must be non-empty")
                new_name = clean
            new_bio = str(row["bio"] or "") if "bio" in row.keys() else ""
            if bio is not None:
                new_bio = str(bio).strip()[:2000]
            new_avatar = json.loads(row["avatar_json"])
            if avatar is not None:
                new_avatar = _normalize_avatar(avatar)
            new_presence = json.loads(row["presence_json"])
            if presence is not None:
                new_presence = _normalize_presence(presence, new_presence, now)
            self._conn.execute(
                "UPDATE participants SET display_name = ?, bio = ?, avatar_json = ?, presence_json = ?, updated_at = ? "
                "WHERE participant_id = ?",
                (new_name, new_bio, json.dumps(new_avatar), json.dumps(new_presence), now, participant_id),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM participants WHERE participant_id = ?", (participant_id,)
            ).fetchone()
            return self._format_participant_unlocked(updated, include_permissions=True)

    def update_permissions(
        self,
        participant_id: str,
        *,
        grant: Iterable[str] | None = None,
        revoke: Iterable[str] | None = None,
        set_perms: Iterable[str] | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        if set_perms is not None and (grant is not None or revoke is not None):
            raise ValueError("specify either 'set' or 'grant'/'revoke', not both")
        if set_perms is None and grant is None and revoke is None:
            raise ValueError("provide grant, revoke, or set")
        to_set = _validate_permissions(set_perms) if set_perms is not None else None
        to_grant = _validate_permissions(grant) if grant is not None else []
        to_revoke = _validate_permissions(revoke) if revoke is not None else []
        now = self._now()
        with self._lock:
            exists = self._conn.execute(
                "SELECT 1 FROM participants WHERE participant_id = ?", (participant_id,)
            ).fetchone()
            if exists is None:
                raise NotFoundError(f"participant {participant_id!r} not found", target=f"participant:{participant_id}")
            if to_set is not None:
                self._conn.execute(
                    "DELETE FROM participant_permissions WHERE participant_id = ?",
                    (participant_id,),
                )
                self._conn.executemany(
                    "INSERT INTO participant_permissions (participant_id, permission, granted_by, granted_at) "
                    "VALUES (?, ?, ?, ?)",
                    [(participant_id, perm, actor_id, now) for perm in to_set],
                )
            else:
                if to_grant:
                    self._conn.executemany(
                        "INSERT OR IGNORE INTO participant_permissions (participant_id, permission, granted_by, granted_at) "
                        "VALUES (?, ?, ?, ?)",
                        [(participant_id, perm, actor_id, now) for perm in to_grant],
                    )
                if to_revoke:
                    self._conn.executemany(
                        "DELETE FROM participant_permissions WHERE participant_id = ? AND permission = ?",
                        [(participant_id, perm) for perm in to_revoke],
                    )
            self._conn.execute(
                "UPDATE participants SET updated_at = ? WHERE participant_id = ?",
                (now, participant_id),
            )
            self._conn.commit()
            perms = self._load_permissions_unlocked(participant_id)
        return {"participant_id": participant_id, "permissions": perms}

    # ── Tokens (SHA-256 hash persisted only, never raw plaintext) ──

    def issue_token(
        self,
        participant_id: str,
        *,
        label: str = "",
        scopes: Iterable[str] | None = None,
        ttl_sec: float | None = None,
        kind: str = "bearer",
        raw_token: str | None = None,
    ) -> dict[str, Any]:
        if kind not in TOKEN_KINDS:
            raise ValueError(f"invalid token kind {kind!r}")
        norm_scopes = _validate_permissions(scopes) if scopes is not None else None
        if ttl_sec is not None:
            ttl_val = float(ttl_sec)
            if ttl_val <= 0:
                raise ValueError("ttl_sec must be positive")
        else:
            ttl_val = None
        now = self._now()
        expires_at = (now + ttl_val) if ttl_val is not None else None
        raw = str(raw_token) if raw_token is not None else f"hp_{secrets.token_urlsafe(24)}"
        if not raw.strip():
            raise ValueError("token must be non-empty")
        digest = hash_token(raw)
        clean_label = str(label or "").strip()[:80]
        with self._lock:
            part = self._conn.execute(
                "SELECT status FROM participants WHERE participant_id = ?", (participant_id,)
            ).fetchone()
            if part is None:
                raise NotFoundError(f"participant {participant_id!r} not found", target=f"participant:{participant_id}")
            if str(part["status"]) != "active":
                raise ConflictError(f"participant {participant_id!r} is disabled", target=f"participant:{participant_id}")
            # If caller explicitly passed a raw_token (e.g. bootstrap test token) that already exists for this participant, reuse it.
            if raw_token is not None:
                existing = self._conn.execute(
                    "SELECT * FROM participant_tokens WHERE token_hash = ?", (digest,)
                ).fetchone()
                if existing is not None:
                    if str(existing["participant_id"]) == participant_id and existing["revoked_at"] is None:
                        return {
                            "token_id": str(existing["token_id"]),
                            "token": raw,
                            "participant_id": participant_id,
                            "label": str(existing["label"]),
                            "scopes": json.loads(existing["scopes_json"]) if existing["scopes_json"] else None,
                            "kind": str(existing["kind"]),
                            "created_at": float(existing["created_at"]),
                            "expires_at": float(existing["expires_at"]) if existing["expires_at"] is not None else None,
                        }
                    raise ConflictError("token hash collision or revoked token reuse")
            token_id = f"tok_{secrets.token_hex(6)}"
            self._conn.execute(
                "INSERT INTO participant_tokens "
                "(token_id, participant_id, token_hash, label, scopes_json, kind, created_at, expires_at, revoked_at, last_used_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                (
                    token_id,
                    participant_id,
                    digest,
                    clean_label,
                    json.dumps(norm_scopes) if norm_scopes is not None else None,
                    kind,
                    now,
                    expires_at,
                ),
            )
            self._conn.commit()
        return {
            "token_id": token_id,
            "token": raw,
            "participant_id": participant_id,
            "label": clean_label,
            "scopes": norm_scopes,
            "kind": kind,
            "created_at": now,
            "expires_at": expires_at,
        }

    def issue_bootstrap_token(
        self,
        participant_id: str,
        *,
        raw_token: str | None = None,
        label: str = "host-bootstrap",
    ) -> dict[str, Any]:
        return self.issue_token(
            participant_id,
            label=label,
            kind="bootstrap",
            raw_token=raw_token,
        )

    def register_bootstrap_token(self, participant_id: str, raw_token: str) -> dict[str, Any]:
        return self.issue_bootstrap_token(participant_id, raw_token=raw_token)

    def revoke_token(self, participant_id: str, token_id: str) -> dict[str, Any]:
        now = self._now()
        with self._lock:
            row = self._conn.execute(
                "SELECT token_id, revoked_at FROM participant_tokens WHERE participant_id = ? AND token_id = ?",
                (participant_id, token_id),
            ).fetchone()
            if row is None:
                raise NotFoundError(
                    f"token {token_id!r} not found for participant {participant_id!r}",
                    target=f"token:{token_id}",
                )
            revoked_at = float(row["revoked_at"]) if row["revoked_at"] is not None else now
            if row["revoked_at"] is None:
                self._conn.execute(
                    "UPDATE participant_tokens SET revoked_at = ? WHERE participant_id = ? AND token_id = ?",
                    (revoked_at, participant_id, token_id),
                )
                self._conn.commit()
        return {"ok": True, "participant_id": participant_id, "token_id": token_id, "revoked_at": revoked_at}

    def verify_token(self, raw_token: str) -> Principal | None:
        if not raw_token or not isinstance(raw_token, str):
            return None
        digest = hash_token(raw_token)
        now = self._now()
        with self._lock:
            row = self._conn.execute(
                "SELECT t.token_id, t.participant_id, t.scopes_json, t.expires_at, t.revoked_at, "
                "       t.last_used_at, p.display_name, p.status "
                "FROM participant_tokens t "
                "JOIN participants p ON p.participant_id = t.participant_id "
                "WHERE t.token_hash = ?",
                (digest,),
            ).fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None:
                return None
            if row["expires_at"] is not None and now >= float(row["expires_at"]):
                return None
            if str(row["status"]) != "active":
                return None
            pid = str(row["participant_id"])
            perms = set(self._load_permissions_unlocked(pid))
            scopes: frozenset[str] | None = None
            if row["scopes_json"]:
                scopes = frozenset(json.loads(row["scopes_json"]))
                perms &= set(scopes)
            last_used = row["last_used_at"]
            if last_used is None or (now - float(last_used)) >= self.TOKEN_LAST_USED_THROTTLE_SEC:
                self._conn.execute(
                    "UPDATE participant_tokens SET last_used_at = ? WHERE token_id = ?",
                    (now, str(row["token_id"])),
                )
                self._conn.commit()
        return Principal(
            participant_id=pid,
            display_name=str(row["display_name"]),
            permissions=frozenset(perms),
            token_id=str(row["token_id"]),
            status="active",
            scopes=scopes,
        )

    # ── Ed25519 Challenge-Response Authentication ──

    def create_challenge(self, participant_id: str, *, ttl_sec: float = 120.0) -> dict[str, Any]:
        pid = str(participant_id or "").strip()
        if not pid:
            raise ValueError("participant_id is required")
        ttl_val = float(ttl_sec)
        if not math.isfinite(ttl_val):
            raise ValueError("ttl_sec must be a finite number")
        clamped_ttl = min(max(1.0, ttl_val), self.CHALLENGE_MAX_TTL_SEC)
        now = self._now()
        with self._lock:
            row = self._conn.execute(
                "SELECT participant_id, public_key_b64, status FROM participants WHERE participant_id = ?",
                (pid,),
            ).fetchone()
            if row is None or str(row["status"]) != "active" or not row["public_key_b64"]:
                raise UnauthorizedError(
                    "participant is not eligible for Ed25519 challenge authentication",
                    target=f"participant:{pid}",
                    next_action="register a valid Ed25519 public_key_b64 for this participant",
                )
            try:
                pub_bytes = base64.b64decode(str(row["public_key_b64"]), validate=True)
            except (binascii.Error, ValueError):
                pub_bytes = b""
            if not ed25519.is_valid_public_key(pub_bytes):
                raise UnauthorizedError(
                    "participant public key is not a valid prime-order Ed25519 key",
                    target=f"participant:{pid}",
                    next_action="register a valid Ed25519 public_key_b64 for this participant",
                )
            cutoff = now - self.CHALLENGE_RATE_WINDOW_SEC
            if len(self._challenge_hits) >= self.CHALLENGE_MAX_TRACKED_PIDS:
                stale_pids = [
                    k for k, dq in self._challenge_hits.items()
                    if not dq or dq[-1] < cutoff
                ]
                for stale in stale_pids:
                    self._challenge_hits.pop(stale, None)
                while len(self._challenge_hits) >= self.CHALLENGE_MAX_TRACKED_PIDS and pid not in self._challenge_hits:
                    oldest_pid = next(iter(self._challenge_hits))
                    self._challenge_hits.pop(oldest_pid, None)
            hits = self._challenge_hits.setdefault(pid, deque())
            while hits and hits[0] < cutoff:
                hits.popleft()
            if len(hits) >= self.CHALLENGE_RATE_LIMIT:
                raise ConflictError(
                    "too many challenge requests; retry shortly",
                    target=f"participant:{pid}",
                )
            hits.append(now)
            challenge_id = f"chg_{secrets.token_hex(8)}"
            nonce_b64 = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
            expires_at = now + clamped_ttl
            self._conn.execute(
                "INSERT INTO auth_challenges (challenge_id, participant_id, nonce_b64, created_at, expires_at, consumed_at) "
                "VALUES (?, ?, ?, ?, ?, NULL)",
                (challenge_id, pid, nonce_b64, now, expires_at),
            )
            self._conn.commit()
        return {
            "challenge_id": challenge_id,
            "participant_id": pid,
            "nonce_b64": nonce_b64,
            "expires_at": expires_at,
        }

    def exchange_challenge(
        self,
        *,
        challenge_id: str,
        participant_id: str,
        signature_b64: str,
        label: str = "ed25519-session",
        ttl_sec: float | None = 3600.0,
    ) -> dict[str, Any]:
        cid = str(challenge_id or "").strip()
        pid = str(participant_id or "").strip()
        sig_text = str(signature_b64 or "").strip()
        if not cid or not pid or not sig_text:
            raise ValueError("challenge_id, participant_id, and signature_b64 are required")
        try:
            signature = base64.b64decode(sig_text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise UnauthorizedError("invalid signature encoding") from exc

        now = self._now()
        with self._lock:
            row = self._conn.execute(
                "SELECT c.challenge_id, c.participant_id, c.nonce_b64, c.expires_at, c.consumed_at, "
                "       p.public_key_b64, p.status "
                "FROM auth_challenges c "
                "JOIN participants p ON p.participant_id = c.participant_id "
                "WHERE c.challenge_id = ?",
                (cid,),
            ).fetchone()
            if row is None:
                raise UnauthorizedError("unknown authentication challenge")
            if str(row["participant_id"]) != pid:
                raise UnauthorizedError("challenge participant mismatch")
            if row["consumed_at"] is not None:
                raise ConflictError("challenge already consumed", target=f"challenge:{cid}")
            if now >= float(row["expires_at"]):
                raise UnauthorizedError("authentication challenge has expired")
            if str(row["status"]) != "active" or not row["public_key_b64"]:
                raise UnauthorizedError("participant is disabled or has no public key")

            pub_bytes = base64.b64decode(str(row["public_key_b64"]))
            nonce_bytes = base64.b64decode(str(row["nonce_b64"]))
            if not ed25519.verify(pub_bytes, nonce_bytes, signature):
                raise UnauthorizedError("Ed25519 signature verification failed")

            cur = self._conn.execute(
                "UPDATE auth_challenges SET consumed_at = ? WHERE challenge_id = ? AND consumed_at IS NULL",
                (now, cid),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                raise ConflictError("challenge already consumed", target=f"challenge:{cid}")

        return self.issue_token(
            pid,
            label=label,
            ttl_sec=ttl_sec if ttl_sec is not None else 3600.0,
            kind="ed25519_session",
        )

    # ── Idempotency-Key cache ──

    def get_idempotency(
        self,
        participant_id: str,
        method: str,
        path: str,
        idem_key: str,
    ) -> tuple[int, dict[str, Any]] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT status_code, response_json FROM idempotency_keys "
                "WHERE participant_id = ? AND method = ? AND path = ? AND idem_key = ?",
                (participant_id, method.upper(), path, idem_key),
            ).fetchone()
            if row is None:
                return None
            return int(row["status_code"]), json.loads(row["response_json"])

    def save_idempotency(
        self,
        participant_id: str,
        method: str,
        path: str,
        idem_key: str,
        status_code: int,
        response: dict[str, Any],
    ) -> None:
        now = self._now()
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO idempotency_keys "
                "(participant_id, method, path, idem_key, status_code, response_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    participant_id,
                    method.upper(),
                    path,
                    idem_key,
                    int(status_code),
                    json.dumps(response, ensure_ascii=False, allow_nan=False),
                    now,
                ),
            )
            self._conn.commit()


__all__ = [
    "ADMIN_UNLOCK_PERMISSIONS",
    "ApprovalRequiredError",
    "AuthError",
    "AuthStore",
    "ConflictError",
    "DEFAULT_BOOTSTRAP_ADMIN_ID",
    "DEFAULT_PARTICIPANT_PERMISSIONS",
    "DELIVERY_MODES",
    "GoneError",
    "MethodNotAllowedError",
    "NEW_PARTICIPANT_DEFAULT_PERMISSIONS",
    "NotFoundError",
    "PERMISSIONS",
    "PRESENCE_STATUSES",
    "PermissionDeniedError",
    "Principal",
    "SPOOF_FIELDS",
    "UnauthorizedError",
    "active_actor_id",
    "current_http_method",
    "current_http_method_scope",
    "current_principal",
    "current_principal_scope",
    "hash_token",
    "open_auth_db",
    "require_any_permission",
    "require_permission",
    "require_write_method",
    "sanitize_caller_fields",
]

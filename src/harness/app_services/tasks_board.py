"""Capability 8: Tasks Bulletin Board Service (`/api/tasks/*`).

Implements v2 Contract §3.2(8) and `01-规范.md` §10.1–10.2:
- Generic structured fields (`title`, `description`, `target_ref`, `condition`,
  `prerequisites`, `reward_spec`, `result`, `metadata`) with zero hardcoded game rules.
- Atomic CAS claim (`UPDATE ... WHERE task_id=? AND status='open'`), returning
  HTTP 409 Conflict on concurrent or duplicate claim.
- Completely independent: deleting all tasks has zero effect on the other 7 capabilities.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from ..host.acl import AclStore
from ..host.auth import ConflictError, NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit, decode_cursor, encode_cursor
from .events import EventBus

TASK_STATUSES: frozenset[str] = frozenset({"open", "claimed", "completed", "cancelled"})


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _safe_json(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def _dumps_opt(val: Any) -> str | None:
    if val is None:
        return None
    return json.dumps(val, ensure_ascii=False)


class TasksBoardService:
    """Bulletin-board task service backed by `app_tasks` in `platform.sqlite3`."""

    def __init__(
        self,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
    ) -> None:
        self.db = db
        self.events = events
        self.acl = acl

    @staticmethod
    def _format_row(row) -> dict[str, Any]:
        return {
            "id": str(row["task_id"]),
            "task_id": str(row["task_id"]),
            "creator_id": str(row["creator_id"]),
            "assignee_id": str(row["assignee_id"]) if row["assignee_id"] else None,
            "title": str(row["title"]),
            "description": str(row["description"] or ""),
            "target_ref": _safe_json(row["target_ref_json"], None),
            "status": str(row["status"]),
            "condition": _safe_json(row["condition_json"], None),
            "prerequisites": _safe_json(row["prerequisites_json"], None),
            "reward_spec": _safe_json(row["reward_spec_json"], None),
            "result": _safe_json(row["result_json"], None),
            "metadata": _safe_json(row["metadata_json"], {}),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def _can_modify(self, principal: Principal, row) -> bool:
        pid = principal.participant_id
        if str(row["creator_id"]) == pid:
            return True
        if row["assignee_id"] and str(row["assignee_id"]) == pid:
            return True
        tid = str(row["task_id"])
        return self.acl.evaluate("task", tid, pid, "write", default="deny").effect == "allow"

    def list_tasks(
        self,
        principal: Principal,
        *,
        status: str | None = None,
        assignee_id: str | None = None,
        creator_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", "tasks")
        page_limit = clamp_limit(limit, default=50, maximum=200)
        offset = max(0, int((decode_cursor(cursor) or {}).get("offset") or 0))
        st = str(status or "").strip().lower() or None
        if st is not None and st not in TASK_STATUSES:
            raise ValueError(f"status must be one of {sorted(TASK_STATUSES)}")

        with self.db.lock() as conn:
            sql = "SELECT * FROM app_tasks WHERE 1=1 "
            params: list[Any] = []
            if st is not None:
                sql += "AND status = ? "
                params.append(st)
            if assignee_id:
                sql += "AND assignee_id = ? "
                params.append(str(assignee_id).strip())
            if creator_id:
                sql += "AND creator_id = ? "
                params.append(str(creator_id).strip())
            sql += "ORDER BY updated_at DESC, task_id DESC LIMIT ? OFFSET ?"
            params.extend([page_limit + 1, offset])
            rows = conn.execute(sql, params).fetchall()

        has_more = len(rows) > page_limit
        items = [self._format_row(r) for r in rows[:page_limit]]
        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"ok": True, "items": items, "tasks": items, "next_cursor": next_cursor, "has_more": has_more}

    def get_task(self, principal: Principal, task_id: str) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", f"task:{task_id}")
        tid = str(task_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
        if row is None:
            raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")
        return {"ok": True, "task": self._format_row(row)}

    def create(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", "tasks:create")
        title = " ".join(str(body.get("title") or "").split()).strip()[:200]
        if not title:
            raise ValueError("task title is required")
        description = str(body.get("description") or "")[:4000]
        assignee = str(body.get("assignee_id") or "").strip() or None
        status = "open"
        metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}

        now = self.db.now()
        task_id = f"tsk_{secrets.token_hex(10)}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_tasks "
                "(task_id, creator_id, assignee_id, title, description, target_ref_json, status, "
                "condition_json, prerequisites_json, reward_spec_json, result_json, metadata_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                (
                    task_id,
                    principal.participant_id,
                    assignee,
                    title,
                    description,
                    _dumps_opt(body.get("target_ref")),
                    status,
                    _dumps_opt(body.get("condition")),
                    _dumps_opt(body.get("prerequisites")),
                    _dumps_opt(body.get("reward_spec")),
                    json.dumps(metadata, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
            task = self._format_row(row)

        self.events.emit(
            "tasks",
            "tasks.task.created",
            principal.participant_id,
            "task",
            task_id,
            {"task_id": task_id, "title": title, "status": status, "target_ref": task["target_ref"]},
            audience=None,
        )
        return {"ok": True, "task": task}

    def claim(self, principal: Principal, task_id: str) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", f"task:{task_id}")
        tid = str(task_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE app_tasks SET assignee_id = ?, status = 'claimed', updated_at = ? "
                "WHERE task_id = ? AND status = 'open'",
                (principal.participant_id, now, tid),
            )
            if cur.rowcount == 0:
                existing = conn.execute("SELECT status, assignee_id FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
                if existing is None:
                    raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")
                raise ConflictError(
                    f"task {tid!r} is already {existing['status']} (assignee: {existing['assignee_id']})",
                    target=f"task:{tid}",
                )
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            task = self._format_row(row)

        self.events.emit(
            "tasks",
            "tasks.task.claimed",
            principal.participant_id,
            "task",
            tid,
            {"task_id": tid, "assignee_id": principal.participant_id},
            audience=None,
        )
        return {"ok": True, "task": task}

    def update(self, principal: Principal, task_id: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", f"task:{task_id}")
        tid = str(task_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            if row is None:
                raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")
            if not self._can_modify(principal, row):
                raise PermissionDeniedError(
                    "only the task creator, current assignee, or authorized writer can update this task",
                    permission="tasks.use",
                    target=f"task:{tid}",
                )
            new_status = str(body.get("status") or row["status"]).strip().lower()
            if new_status not in TASK_STATUSES:
                raise ValueError(f"status must be one of {sorted(TASK_STATUSES)}")
            new_assignee = row["assignee_id"]
            if new_status == "open":
                new_assignee = None
            elif "assignee_id" in body:
                new_assignee = str(body["assignee_id"]).strip() or None
            new_title = str(row["title"])
            if "title" in body:
                new_title = " ".join(str(body["title"] or "").split()).strip()[:200]
                if not new_title:
                    raise ValueError("task title cannot be empty")
            new_desc = str(body["description"])[:4000] if "description" in body else str(row["description"])
            new_target_ref = _dumps_opt(body["target_ref"]) if "target_ref" in body else row["target_ref_json"]
            new_cond = _dumps_opt(body["condition"]) if "condition" in body else row["condition_json"]
            new_prereq = _dumps_opt(body["prerequisites"]) if "prerequisites" in body else row["prerequisites_json"]
            new_reward = _dumps_opt(body["reward_spec"]) if "reward_spec" in body else row["reward_spec_json"]
            new_result = _dumps_opt(body["result"]) if "result" in body else row["result_json"]
            if "metadata" in body and isinstance(body["metadata"], dict):
                new_meta = json.dumps(body["metadata"], ensure_ascii=False)
            else:
                new_meta = str(row["metadata_json"])

            conn.execute(
                "UPDATE app_tasks SET title = ?, description = ?, target_ref_json = ?, status = ?, "
                "assignee_id = ?, condition_json = ?, prerequisites_json = ?, reward_spec_json = ?, "
                "result_json = ?, metadata_json = ?, updated_at = ? WHERE task_id = ?",
                (
                    new_title,
                    new_desc,
                    new_target_ref,
                    new_status,
                    new_assignee,
                    new_cond,
                    new_prereq,
                    new_reward,
                    new_result,
                    new_meta,
                    now,
                    tid,
                ),
            )
            updated = self._format_row(conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone())

        self.events.emit(
            "tasks",
            "tasks.task.updated",
            principal.participant_id,
            "task",
            tid,
            {"task_id": tid, "status": updated["status"], "assignee_id": updated["assignee_id"]},
            audience=None,
        )
        return {"ok": True, "task": updated}

    def delete(self, principal: Principal, task_id: str) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", f"task:{task_id}")
        tid = str(task_id or "").strip()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            if row is None:
                raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")
            if not self._can_modify(principal, row):
                raise PermissionDeniedError(
                    "only the task creator, current assignee, or authorized writer can delete this task",
                    permission="tasks.use",
                    target=f"task:{tid}",
                )
            conn.execute("DELETE FROM app_tasks WHERE task_id = ?", (tid,))

        self.events.emit(
            "tasks",
            "tasks.task.deleted",
            principal.participant_id,
            "task",
            tid,
            {"task_id": tid},
            audience=None,
        )
        return {"ok": True, "task_id": tid, "deleted": True}

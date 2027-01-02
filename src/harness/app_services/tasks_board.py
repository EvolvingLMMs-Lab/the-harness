"""Capability 8: Tasks Bulletin Board Service (`/api/tasks/*`).

Implements v2 Contract §3.2(8) and `01-规范.md` §6.2:
- Generic structured fields (`title`, `description`, `target_ref`, `condition`,
  `prerequisites`, `reward_spec`, `result`, `metadata`) with zero hardcoded game rules.
- Atomic CAS claim (`UPDATE ... WHERE task_id=? AND status='open' AND (assignee_id IS NULL OR assignee_id=?)`),
  with prerequisite verification and HTTP 409 Conflict on concurrent or unauthorized hijack.
- Visibility isolation (`metadata.visibility == "assignee_only"`) enforced consistently across
  reads and EventBus audiences, with zero participant-role hardcoding.
- Completely independent: deleting all tasks has zero effect on the other 7 capabilities.
"""

from __future__ import annotations

import json
import secrets
from typing import Any, Mapping

from ..host.acl import AclStore
from ..host.auth import ConflictError, NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit, decode_cursor, encode_cursor
from .events import EventBus

TASK_STATUSES: frozenset[str] = frozenset({"open", "claimed", "completed", "cancelled"})
VALID_TARGET_CAPABILITIES: frozenset[str] = frozenset(
    {"talk", "group", "moments", "calendar", "browser", "terminal", "showcase", "tasks"}
)
POLICY_ACTOR_ID: str = "app:task_policy"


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


def _visibility(meta: Any) -> str:
    if not isinstance(meta, Mapping):
        return "public"
    return str(meta.get("visibility") or "public").strip().lower()


def _validate_target_ref(target_ref: Any) -> Any:
    if target_ref is None:
        return None
    if isinstance(target_ref, Mapping):
        if "capability" in target_ref and target_ref["capability"] is not None:
            cap = str(target_ref["capability"]).strip()
            if cap not in VALID_TARGET_CAPABILITIES:
                raise ValueError(
                    f"target_ref.capability must be one of {sorted(VALID_TARGET_CAPABILITIES)}"
                )
        if "fallback_capability" in target_ref and target_ref["fallback_capability"] is not None:
            fcap = str(target_ref["fallback_capability"]).strip()
            if fcap and fcap not in VALID_TARGET_CAPABILITIES:
                raise ValueError(
                    f"target_ref.fallback_capability must be one of {sorted(VALID_TARGET_CAPABILITIES)}"
                )
        return dict(target_ref)
    return target_ref


def _extract_prerequisites(prereq: Any) -> tuple[list[str], str]:
    if isinstance(prereq, list):
        ids = [str(item).strip() for item in prereq if str(item or "").strip()]
        return ids, "all"
    if isinstance(prereq, Mapping):
        raw_ids = prereq.get("task_ids")
        ids = (
            [str(item).strip() for item in raw_ids if str(item or "").strip()]
            if isinstance(raw_ids, list)
            else []
        )
        mode = str(prereq.get("mode") or "all").strip().lower()
        if mode not in ("all", "any"):
            mode = "all"
        return ids, mode
    return [], "all"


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

    @staticmethod
    def _event_audience(task: Mapping[str, Any]) -> list[str] | None:
        meta = task.get("metadata")
        assignee_id = str(task.get("assignee_id") or "").strip()
        if _visibility(meta) == "assignee_only" and assignee_id:
            creator_id = str(task.get("creator_id") or "").strip()
            members = {assignee_id}
            if creator_id:
                members.add(creator_id)
            return sorted(members)
        return None

    def _is_visible_to(self, principal: Principal, row) -> bool:
        meta = _safe_json(row["metadata_json"], {})
        if _visibility(meta) != "assignee_only":
            return True
        pid = principal.participant_id
        if row["assignee_id"] and str(row["assignee_id"]) == pid:
            return True
        if str(row["creator_id"]) == pid:
            return True
        if principal.has_permission("participant.manage"):
            return True
        tid = str(row["task_id"])
        return self.acl.evaluate("task", tid, pid, "read", default="deny").effect == "allow"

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
            sql += "ORDER BY updated_at DESC, task_id DESC"
            rows = conn.execute(sql, params).fetchall()

        visible_rows = [r for r in rows if self._is_visible_to(principal, r)]
        window = visible_rows[offset : offset + page_limit + 1]
        has_more = len(window) > page_limit
        items = [self._format_row(r) for r in window[:page_limit]]
        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"ok": True, "items": items, "tasks": items, "next_cursor": next_cursor, "has_more": has_more}

    def get_task(self, principal: Principal, task_id: str) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", f"task:{task_id}")
        tid = str(task_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
        if row is None:
            raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")
        if not self._is_visible_to(principal, row):
            raise PermissionDeniedError(
                "not authorized to view this task",
                permission="tasks.use",
                target=f"task:{tid}",
            )
        return {"ok": True, "task": self._format_row(row)}

    def create(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", "tasks:create")
        task = self._insert_task(
            creator_id=principal.participant_id,
            title=str(body.get("title") or ""),
            description=str(body.get("description") or ""),
            assignee_id=str(body.get("assignee_id") or "").strip() or None,
            target_ref=body.get("target_ref"),
            condition=body.get("condition"),
            prerequisites=body.get("prerequisites"),
            reward_spec=body.get("reward_spec"),
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else {},
        )
        return {"ok": True, "task": task}

    def _insert_task(
        self,
        *,
        creator_id: str,
        title: str,
        description: str = "",
        assignee_id: str | None = None,
        target_ref: Any = None,
        condition: Any = None,
        prerequisites: Any = None,
        reward_spec: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_title = " ".join(str(title or "").split()).strip()[:200]
        if not clean_title:
            raise ValueError("task title is required")
        clean_desc = str(description or "")[:4000]
        clean_assignee = str(assignee_id or "").strip() or None
        validated_target_ref = _validate_target_ref(target_ref)
        clean_meta = dict(metadata) if isinstance(metadata, Mapping) else {}
        status = "open"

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
                    str(creator_id),
                    clean_assignee,
                    clean_title,
                    clean_desc,
                    _dumps_opt(validated_target_ref),
                    status,
                    _dumps_opt(condition),
                    _dumps_opt(prerequisites),
                    _dumps_opt(reward_spec),
                    json.dumps(clean_meta, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
            task = self._format_row(row)

        self.events.emit(
            "tasks",
            "tasks.task.created",
            str(creator_id),
            "task",
            task_id,
            {
                "task_id": task_id,
                "title": clean_title,
                "status": status,
                "assignee_id": task["assignee_id"],
                "target_ref": task["target_ref"],
                "metadata": task["metadata"],
            },
            audience=self._event_audience(task),
        )
        return task

    def claim(self, principal: Principal, task_id: str) -> dict[str, Any]:
        _require_cap(principal, "tasks.use", f"task:{task_id}")
        tid = str(task_id or "").strip()
        pid = principal.participant_id
        now = self.db.now()
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            if existing is None:
                raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")

            if existing["assignee_id"] and str(existing["assignee_id"]) != pid:
                raise ConflictError(
                    f"task {tid!r} is assigned to another participant ({existing['assignee_id']})",
                    target=f"task:{tid}",
                )

            prereq = _safe_json(existing["prerequisites_json"], None)
            prereq_ids, mode = _extract_prerequisites(prereq)
            if prereq_ids:
                placeholders = ",".join("?" for _ in prereq_ids)
                p_rows = conn.execute(
                    f"SELECT task_id, status FROM app_tasks WHERE task_id IN ({placeholders})",
                    prereq_ids,
                ).fetchall()
                status_map = {str(r["task_id"]): str(r["status"]) for r in p_rows}
                if mode == "any":
                    satisfied = any(status_map.get(req_id) == "completed" for req_id in prereq_ids)
                else:
                    satisfied = all(status_map.get(req_id) == "completed" for req_id in prereq_ids)
                if not satisfied:
                    raise ConflictError(
                        f"task {tid!r} cannot be claimed due to unmet prerequisites",
                        target=f"task:{tid}",
                    )

            cur = conn.execute(
                "UPDATE app_tasks SET assignee_id = ?, status = 'claimed', updated_at = ? "
                "WHERE task_id = ? AND status = 'open' AND (assignee_id IS NULL OR assignee_id = ?)",
                (pid, now, tid, pid),
            )
            if cur.rowcount == 0:
                latest = conn.execute("SELECT status, assignee_id FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
                if latest is None:
                    raise NotFoundError(f"task {tid!r} not found", target=f"task:{tid}")
                raise ConflictError(
                    f"task {tid!r} is already {latest['status']} (assignee: {latest['assignee_id']})",
                    target=f"task:{tid}",
                )
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            task = self._format_row(row)

        self.events.emit(
            "tasks",
            "tasks.task.claimed",
            pid,
            "task",
            tid,
            {
                "task_id": tid,
                "assignee_id": pid,
                "status": task["status"],
                "metadata": task["metadata"],
            },
            audience=self._event_audience(task),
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

            if "metadata" in body and isinstance(body["metadata"], dict):
                effective_meta = dict(body["metadata"])
                if isinstance(body.get("metadata_patch"), dict):
                    effective_meta.update(body["metadata_patch"])
                new_meta = json.dumps(effective_meta, ensure_ascii=False)
            elif isinstance(body.get("metadata_patch"), dict):
                effective_meta = _safe_json(row["metadata_json"], {})
                if not isinstance(effective_meta, dict):
                    effective_meta = {}
                effective_meta = {**effective_meta, **body["metadata_patch"]}
                new_meta = json.dumps(effective_meta, ensure_ascii=False)
            else:
                effective_meta = _safe_json(row["metadata_json"], {})
                new_meta = str(row["metadata_json"])

            new_assignee = row["assignee_id"]
            if new_status == "open":
                if "assignee_id" in body:
                    new_assignee = str(body["assignee_id"]).strip() or None
                elif _visibility(effective_meta) == "assignee_only":
                    new_assignee = row["assignee_id"]
                else:
                    new_assignee = None
            elif "assignee_id" in body:
                new_assignee = str(body["assignee_id"]).strip() or None

            new_title = str(row["title"])
            if "title" in body:
                new_title = " ".join(str(body["title"] or "").split()).strip()[:200]
                if not new_title:
                    raise ValueError("task title cannot be empty")
            new_desc = str(body["description"])[:4000] if "description" in body else str(row["description"])
            if "target_ref" in body:
                new_target_ref = _dumps_opt(_validate_target_ref(body["target_ref"]))
            else:
                new_target_ref = row["target_ref_json"]
            new_cond = _dumps_opt(body["condition"]) if "condition" in body else row["condition_json"]
            new_prereq = _dumps_opt(body["prerequisites"]) if "prerequisites" in body else row["prerequisites_json"]
            new_reward = _dumps_opt(body["reward_spec"]) if "reward_spec" in body else row["reward_spec_json"]
            new_result = _dumps_opt(body["result"]) if "result" in body else row["result_json"]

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
            {
                "task_id": tid,
                "status": updated["status"],
                "assignee_id": updated["assignee_id"],
                "result": updated["result"],
                "metadata": updated["metadata"],
            },
            audience=self._event_audience(updated),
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
            old_task = self._format_row(row)
            conn.execute("DELETE FROM app_tasks WHERE task_id = ?", (tid,))

        self.events.emit(
            "tasks",
            "tasks.task.deleted",
            principal.participant_id,
            "task",
            tid,
            {
                "task_id": tid,
                "assignee_id": old_task["assignee_id"],
                "metadata": old_task["metadata"],
            },
            audience=self._event_audience(old_task),
        )
        return {"ok": True, "task_id": tid, "deleted": True}

    # ── Internal App-side helpers for pluggable TaskPolicyContext ──

    def get_raw(self, task_id: str) -> dict[str, Any] | None:
        tid = str(task_id or "").strip()
        if not tid:
            return None
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
        return self._format_row(row) if row is not None else None

    def list_raw(
        self,
        *,
        status: str | None = None,
        assignee_id: str | None = None,
        creator_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        max_items = clamp_limit(limit, default=200, maximum=1000)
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
            sql += "ORDER BY updated_at DESC, task_id DESC LIMIT ?"
            params.append(max_items)
            rows = conn.execute(sql, params).fetchall()
        return [self._format_row(r) for r in rows]

    def create_from_policy(
        self,
        *,
        title: str,
        description: str = "",
        assignee_id: str | None = None,
        target_ref: dict[str, Any] | None = None,
        condition: Any = None,
        prerequisites: Any = None,
        reward_spec: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._insert_task(
            creator_id=POLICY_ACTOR_ID,
            title=title,
            description=description,
            assignee_id=assignee_id,
            target_ref=target_ref,
            condition=condition,
            prerequisites=prerequisites,
            reward_spec=reward_spec,
            metadata=metadata,
        )

    def complete_from_policy(
        self,
        task_id: str,
        *,
        result: dict[str, Any] | None = None,
        metadata_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        tid = str(task_id or "").strip()
        if not tid:
            return None
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            if row is None:
                return None
            if str(row["status"]) in ("completed", "cancelled"):
                return None
            meta = _safe_json(row["metadata_json"], {})
            if not isinstance(meta, dict):
                meta = {}
            if isinstance(metadata_patch, Mapping):
                meta.update(dict(metadata_patch))
            new_result_json = _dumps_opt(result) if result is not None else row["result_json"]
            conn.execute(
                "UPDATE app_tasks SET status = 'completed', result_json = ?, metadata_json = ?, updated_at = ? "
                "WHERE task_id = ?",
                (new_result_json, json.dumps(meta, ensure_ascii=False), now, tid),
            )
            updated = self._format_row(conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone())

        self.events.emit(
            "tasks",
            "tasks.task.updated",
            POLICY_ACTOR_ID,
            "task",
            tid,
            {
                "task_id": tid,
                "status": updated["status"],
                "assignee_id": updated["assignee_id"],
                "result": updated["result"],
                "metadata": updated["metadata"],
            },
            audience=self._event_audience(updated),
        )
        return updated

    def update_metadata_from_policy(
        self,
        task_id: str,
        metadata_patch: dict[str, Any],
    ) -> dict[str, Any] | None:
        tid = str(task_id or "").strip()
        if not tid or not isinstance(metadata_patch, Mapping):
            return None
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone()
            if row is None:
                return None
            meta = _safe_json(row["metadata_json"], {})
            if not isinstance(meta, dict):
                meta = {}
            meta.update(dict(metadata_patch))
            conn.execute(
                "UPDATE app_tasks SET metadata_json = ?, updated_at = ? WHERE task_id = ?",
                (json.dumps(meta, ensure_ascii=False), now, tid),
            )
            updated = self._format_row(conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (tid,)).fetchone())
        return updated

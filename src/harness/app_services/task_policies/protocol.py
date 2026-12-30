"""Pluggable App-side TaskPolicy protocol and isolated TaskPolicyContext (spec 6.2, 2.3).

All task generation, progression, and completion verification rules belong strictly
to replaceable App-side strategies. TaskPolicyContext exposes ONLY App-side task
board operations, read-only participant IDs, and policy-scoped persistence
(`app_task_policy_state`). It never exposes or imports any Agent internal state.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Protocol, runtime_checkable

from ...host.auth import AuthStore
from ..db import PlatformDB
from ..tasks_board import TasksBoardService

VALID_POLICY_STATE_STATUSES: frozenset[str] = frozenset({"issued", "completed", "dismissed"})


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


class TaskPolicyContext:
    """App-only facade passed to TaskPolicy implementations.

    Exposes ONLY App-side task board operations, read-only participant queries,
    and policy-scoped persistence (`app_task_policy_state`). Never exposes any Agent object.
    """

    def __init__(
        self,
        *,
        tasks: TasksBoardService,
        db: PlatformDB,
        auth: AuthStore,
    ) -> None:
        self._tasks = tasks
        self._db = db
        self._auth = auth

    def list_tasks(
        self,
        *,
        status: str | None = None,
        assignee_id: str | None = None,
        creator_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        return self._tasks.list_raw(
            status=status,
            assignee_id=assignee_id,
            creator_id=creator_id,
            limit=limit,
        )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return self._tasks.get_raw(task_id)

    def create_task(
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
        return self._tasks.create_from_policy(
            title=title,
            description=description,
            assignee_id=assignee_id,
            target_ref=target_ref,
            condition=condition,
            prerequisites=prerequisites,
            reward_spec=reward_spec,
            metadata=metadata,
        )

    def complete_task(
        self,
        task_id: str,
        *,
        result: dict[str, Any] | None = None,
        metadata_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        return self._tasks.complete_from_policy(
            task_id,
            result=result,
            metadata_patch=metadata_patch,
        )

    def update_task_metadata(
        self,
        task_id: str,
        metadata_patch: dict[str, Any],
    ) -> dict[str, Any] | None:
        return self._tasks.update_metadata_from_policy(task_id, metadata_patch)

    def list_participant_ids(self) -> list[str]:
        rows = self._auth.list_participants(status="active", include_permissions=False)
        return [str(r["participant_id"]) for r in rows if r.get("participant_id")]

    def get_policy_state(
        self,
        policy_id: str,
        participant_id: str,
        template_key: str,
    ) -> dict[str, Any] | None:
        with self._db.lock() as conn:
            row = conn.execute(
                "SELECT policy_id, participant_id, template_key, status, task_id, metadata_json, updated_at "
                "FROM app_task_policy_state "
                "WHERE policy_id = ? AND participant_id = ? AND template_key = ?",
                (str(policy_id), str(participant_id), str(template_key)),
            ).fetchone()
        if row is None:
            return None
        return {
            "policy_id": str(row["policy_id"]),
            "participant_id": str(row["participant_id"]),
            "template_key": str(row["template_key"]),
            "status": str(row["status"]),
            "task_id": str(row["task_id"]) if row["task_id"] else None,
            "metadata": _safe_json_dict(row["metadata_json"]),
            "updated_at": float(row["updated_at"]),
        }

    def set_policy_state(
        self,
        policy_id: str,
        participant_id: str,
        template_key: str,
        *,
        status: str,
        task_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        clean_status = str(status).strip().lower()
        if clean_status not in VALID_POLICY_STATE_STATUSES:
            raise ValueError(f"policy state status must be one of {sorted(VALID_POLICY_STATE_STATUSES)}")
        now = self._db.now()
        meta_json = json.dumps(dict(metadata) if isinstance(metadata, Mapping) else {}, ensure_ascii=False)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_task_policy_state "
                "(policy_id, participant_id, template_key, status, task_id, metadata_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(policy_id, participant_id, template_key) DO UPDATE SET "
                "status = excluded.status, task_id = excluded.task_id, "
                "metadata_json = excluded.metadata_json, updated_at = excluded.updated_at",
                (
                    str(policy_id),
                    str(participant_id),
                    str(template_key),
                    clean_status,
                    str(task_id) if task_id is not None else None,
                    meta_json,
                    now,
                ),
            )

    def list_policy_states(
        self,
        policy_id: str,
        participant_id: str,
    ) -> dict[str, dict[str, Any]]:
        with self._db.lock() as conn:
            rows = conn.execute(
                "SELECT policy_id, participant_id, template_key, status, task_id, metadata_json, updated_at "
                "FROM app_task_policy_state "
                "WHERE policy_id = ? AND participant_id = ?",
                (str(policy_id), str(participant_id)),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            tkey = str(row["template_key"])
            out[tkey] = {
                "policy_id": str(row["policy_id"]),
                "participant_id": str(row["participant_id"]),
                "template_key": tkey,
                "status": str(row["status"]),
                "task_id": str(row["task_id"]) if row["task_id"] else None,
                "metadata": _safe_json_dict(row["metadata_json"]),
                "updated_at": float(row["updated_at"]),
            }
        return out


@runtime_checkable
class TaskPolicy(Protocol):
    """Replaceable App-side task policy protocol (spec 6.2)."""

    @property
    def policy_id(self) -> str: ...

    def on_startup(self, ctx: TaskPolicyContext) -> None: ...

    def on_participant_ready(self, ctx: TaskPolicyContext, participant_id: str) -> None: ...

    def on_app_event(self, ctx: TaskPolicyContext, event: Mapping[str, Any]) -> None: ...

    def on_periodic_tick(self, ctx: TaskPolicyContext, now_ts: float) -> None: ...

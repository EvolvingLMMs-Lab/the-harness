"""Built-in replaceable App task policies: DeclarativePackTaskPolicy & BountyOnlyTaskPolicy.

Spec 6.2 replaceable strategy disclaimer:
Both policies in this module and the bundled JSON task packs are replaceable
App-side strategies outside the world kernel and Agent core. Neither policy
reads Agent internals or mutates any Agent state; they operate exclusively on
App EventBus observations and `TasksBoardService` via `TaskPolicyContext`.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import threading
from typing import Any, Mapping

from ..tasks_board import POLICY_ACTOR_ID, _extract_prerequisites
from .protocol import TaskPolicyContext
from .spec_eval import evaluate_condition, validate_condition

MAX_PACK_TIER: int = 2


def _prerequisites_satisfied(ctx: TaskPolicyContext, prereq: Any) -> bool:
    prereq_ids, mode = _extract_prerequisites(prereq)
    if not prereq_ids:
        return True
    statuses: list[str] = []
    for req_id in prereq_ids:
        task = ctx.get_task(req_id)
        statuses.append(str(task["status"]) if task is not None else "")
    if mode == "any":
        return any(st == "completed" for st in statuses)
    return all(st == "completed" for st in statuses)


class BountyOnlyTaskPolicy:
    """Bounty-only strategy: never injects onboarding tasks; auto-verifies manual bounties."""

    @property
    def policy_id(self) -> str:
        return "bounty"

    def on_startup(self, ctx: TaskPolicyContext) -> None:
        return None

    def on_participant_ready(self, ctx: TaskPolicyContext, participant_id: str) -> None:
        return None

    def on_app_event(self, ctx: TaskPolicyContext, event: Mapping[str, Any]) -> None:
        ev_type = str(event.get("type") or "").strip()
        if not ev_type or ev_type.startswith("tasks."):
            return
        candidates = list(ctx.list_tasks(status="claimed", limit=200))
        open_tasks = ctx.list_tasks(status="open", limit=200)
        for task in open_tasks:
            meta = task.get("metadata")
            if isinstance(meta, Mapping) and bool(meta.get("auto_verify_open")):
                candidates.append(task)

        for task in candidates:
            cond = task.get("condition")
            if not isinstance(cond, Mapping):
                continue
            ctype = str(cond.get("type") or cond.get("op") or "").strip().lower()
            if ctype in ("", "manual"):
                continue
            if not _prerequisites_satisfied(ctx, task.get("prerequisites")):
                continue
            meta = task.get("metadata") if isinstance(task.get("metadata"), Mapping) else {}
            progress = meta.get("condition_progress") if isinstance(meta.get("condition_progress"), Mapping) else {}
            satisfied, new_progress, changed = evaluate_condition(
                cond,
                event,
                assignee_id=task.get("assignee_id"),
                progress=progress,
            )
            if satisfied:
                ctx.complete_task(
                    str(task["task_id"]),
                    result={
                        "auto_verified": True,
                        "policy_id": self.policy_id,
                        "trigger_event_id": event.get("event_id"),
                        "trigger_event_type": ev_type,
                    },
                    metadata_patch={"condition_progress": new_progress},
                )
            elif changed:
                ctx.update_task_metadata(
                    str(task["task_id"]),
                    {"condition_progress": new_progress},
                )

    def on_periodic_tick(self, ctx: TaskPolicyContext, now_ts: float) -> None:
        return None


def _validate_pack(pack: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    if not isinstance(pack, Mapping):
        raise ValueError("task pack must be a JSON object")
    pack_id = str(pack.get("pack_id") or "").strip()
    if not pack_id:
        raise ValueError("task pack requires a non-empty 'pack_id'")
    raw_templates = pack.get("templates")
    if not isinstance(raw_templates, list):
        raise ValueError("task pack requires a 'templates' list")
    templates: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for item in raw_templates:
        if not isinstance(item, Mapping):
            raise ValueError("each task pack template must be an object")
        tkey = str(item.get("template_key") or "").strip()
        if not tkey:
            raise ValueError("task pack template requires 'template_key'")
        if tkey in seen_keys:
            raise ValueError(f"duplicate template_key {tkey!r} in pack {pack_id!r}")
        seen_keys.add(tkey)
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"template {tkey!r} requires a non-empty 'title'")
        tier = int(item.get("tier", 1))
        if tier < 1 or tier > MAX_PACK_TIER:
            raise ValueError(f"template {tkey!r} tier must be between 1 and {MAX_PACK_TIER}")
        cond = item.get("condition")
        if cond is not None:
            validate_condition(cond, depth=0)
        entry = copy.deepcopy(dict(item))
        entry["template_key"] = tkey
        entry["tier"] = tier
        entry["title"] = title
        templates.append(entry)
    return pack_id, templates


class DeclarativePackTaskPolicy:
    """Data-driven onboarding/progressive-disclosure policy loaded from pure JSON."""

    def __init__(self, pack_data: Mapping[str, Any]) -> None:
        pack_id, templates = _validate_pack(pack_data)
        self.pack_id: str = pack_id
        self.templates: tuple[dict[str, Any], ...] = tuple(templates)
        self._lock = threading.RLock()
        # In-memory accumulator for multi-count conditions progressed out-of-order before issuance.
        self._pre_issue_progress: dict[tuple[str, str], dict[str, Any]] = {}

    @classmethod
    def from_file(cls, path: Path | str) -> "DeclarativePackTaskPolicy":
        pack_path = Path(path)
        raw = json.loads(pack_path.read_text(encoding="utf-8"))
        return cls(raw)

    @property
    def policy_id(self) -> str:
        return f"pack:{self.pack_id}"

    def _is_template_unlocked(
        self,
        template: Mapping[str, Any],
        states: Mapping[str, Mapping[str, Any]],
    ) -> bool:
        def _is_done(key: str) -> bool:
            st = states.get(str(key))
            return bool(st and st.get("status") == "completed")

        unlock_when = template.get("unlock_when")
        if isinstance(unlock_when, Mapping):
            any_keys = unlock_when.get("any_completed")
            all_keys = unlock_when.get("all_completed")
            checks: list[bool] = []
            if isinstance(any_keys, list) and any_keys:
                checks.append(any(_is_done(k) for k in any_keys))
            if isinstance(all_keys, list) and all_keys:
                checks.append(all(_is_done(k) for k in all_keys))
            return bool(checks) and all(checks)

        prereq = template.get("prerequisites")
        if isinstance(prereq, Mapping):
            task_keys = prereq.get("task_keys")
            if isinstance(task_keys, list) and task_keys:
                mode = str(prereq.get("mode") or "all").strip().lower()
                if mode == "any":
                    return any(_is_done(k) for k in task_keys)
                return all(_is_done(k) for k in task_keys)

        tier = int(template.get("tier", 1))
        if tier <= 1:
            return True
        tier1_keys = [t["template_key"] for t in self.templates if int(t.get("tier", 1)) == 1]
        return any(_is_done(k) for k in tier1_keys)

    def _issue_eligible_templates(self, ctx: TaskPolicyContext, participant_id: str) -> None:
        pid = str(participant_id or "").strip()
        if not pid or pid == POLICY_ACTOR_ID:
            return
        with self._lock:
            states = ctx.list_policy_states(self.policy_id, pid)
            for template in self.templates:
                tkey = template["template_key"]
                if tkey in states:
                    # Already issued, completed (including out-of-order), or dismissed.
                    continue
                if not self._is_template_unlocked(template, states):
                    continue
                extra_meta = template.get("metadata")
                meta: dict[str, Any] = copy.deepcopy(dict(extra_meta)) if isinstance(extra_meta, Mapping) else {}
                meta.update(
                    {
                        "visibility": "assignee_only",
                        "pack_id": self.pack_id,
                        "policy_id": self.policy_id,
                        "template_key": tkey,
                        "tier": int(template.get("tier", 1)),
                    }
                )
                pre_prog = self._pre_issue_progress.pop((pid, tkey), None)
                if pre_prog:
                    meta["condition_progress"] = pre_prog

                created = ctx.create_task(
                    title=str(template["title"]),
                    description=str(template.get("description") or ""),
                    assignee_id=pid,
                    target_ref=copy.deepcopy(template.get("target_ref")),
                    condition=copy.deepcopy(template.get("condition")),
                    reward_spec=copy.deepcopy(template.get("reward_spec")),
                    metadata=meta,
                )
                ctx.set_policy_state(
                    self.policy_id,
                    pid,
                    tkey,
                    status="issued",
                    task_id=str(created["task_id"]),
                    metadata={"tier": int(template.get("tier", 1))},
                )
                states[tkey] = {
                    "policy_id": self.policy_id,
                    "participant_id": pid,
                    "template_key": tkey,
                    "status": "issued",
                    "task_id": str(created["task_id"]),
                    "metadata": {"tier": int(template.get("tier", 1))},
                }

    def on_startup(self, ctx: TaskPolicyContext) -> None:
        for pid in ctx.list_participant_ids():
            self._issue_eligible_templates(ctx, pid)

    def on_participant_ready(self, ctx: TaskPolicyContext, participant_id: str) -> None:
        self._issue_eligible_templates(ctx, participant_id)

    def _handle_task_lifecycle_event(self, ctx: TaskPolicyContext, event: Mapping[str, Any]) -> None:
        ev_type = str(event.get("type") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
        target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
        tid = str(payload.get("task_id") or target.get("id") or "").strip()
        meta = payload.get("metadata") if isinstance(payload.get("metadata"), Mapping) else {}
        assignee_id = str(payload.get("assignee_id") or "").strip()

        if (not meta or not assignee_id) and tid and ev_type != "tasks.task.deleted":
            task = ctx.get_task(tid)
            if task is not None:
                if not meta and isinstance(task.get("metadata"), Mapping):
                    meta = task["metadata"]
                if not assignee_id and task.get("assignee_id"):
                    assignee_id = str(task["assignee_id"]).strip()

        if str(meta.get("policy_id") or "") != self.policy_id:
            return
        tkey = str(meta.get("template_key") or "").strip()
        if not tkey or not assignee_id:
            return

        with self._lock:
            existing = ctx.get_policy_state(self.policy_id, assignee_id, tkey)
            if ev_type == "tasks.task.deleted":
                if existing is None or existing.get("status") != "completed":
                    ctx.set_policy_state(
                        self.policy_id,
                        assignee_id,
                        tkey,
                        status="dismissed",
                        task_id=tid or None,
                        metadata={"reason": "deleted"},
                    )
                return

            if ev_type == "tasks.task.updated":
                new_status = str(payload.get("status") or "").strip().lower()
                if new_status == "cancelled":
                    if existing is None or existing.get("status") != "completed":
                        ctx.set_policy_state(
                            self.policy_id,
                            assignee_id,
                            tkey,
                            status="dismissed",
                            task_id=tid or None,
                            metadata={"reason": "cancelled"},
                        )
                    return
                if new_status == "completed":
                    if existing is None or existing.get("status") != "completed":
                        ctx.set_policy_state(
                            self.policy_id,
                            assignee_id,
                            tkey,
                            status="completed",
                            task_id=tid or None,
                            metadata={"reason": "completed"},
                        )
                    self._issue_eligible_templates(ctx, assignee_id)

    def on_app_event(self, ctx: TaskPolicyContext, event: Mapping[str, Any]) -> None:
        ev_type = str(event.get("type") or "").strip()
        if not ev_type:
            return

        if ev_type == "partner.created":
            payload = event.get("payload") if isinstance(event.get("payload"), Mapping) else {}
            target = event.get("target") if isinstance(event.get("target"), Mapping) else {}
            pid = str(payload.get("partner_id") or target.get("id") or "").strip()
            if pid:
                self.on_participant_ready(ctx, pid)
            return

        if ev_type.startswith("tasks."):
            self._handle_task_lifecycle_event(ctx, event)
            return

        actor_id = str(event.get("actor_id") or "").strip()
        if not actor_id or actor_id == POLICY_ACTOR_ID:
            return

        progressed = False
        with self._lock:
            states = ctx.list_policy_states(self.policy_id, actor_id)
            for template in self.templates:
                tkey = template["template_key"]
                cond = template.get("condition")
                if not isinstance(cond, Mapping):
                    continue
                ctype = str(cond.get("type") or cond.get("op") or "").strip().lower()
                if ctype in ("", "manual"):
                    continue

                state = states.get(tkey)
                if state is not None and state.get("status") in ("completed", "dismissed"):
                    continue

                if state is not None and state.get("status") == "issued" and state.get("task_id"):
                    tid = str(state["task_id"])
                    task = ctx.get_task(tid)
                    if task is None:
                        continue
                    if task["status"] in ("completed", "cancelled"):
                        continue
                    meta = task.get("metadata") if isinstance(task.get("metadata"), Mapping) else {}
                    progress = (
                        meta.get("condition_progress")
                        if isinstance(meta.get("condition_progress"), Mapping)
                        else {}
                    )
                    satisfied, new_progress, changed = evaluate_condition(
                        cond,
                        event,
                        assignee_id=actor_id,
                        progress=progress,
                    )
                    if satisfied:
                        ctx.complete_task(
                            tid,
                            result={
                                "auto_verified": True,
                                "policy_id": self.policy_id,
                                "template_key": tkey,
                                "trigger_event_id": event.get("event_id"),
                                "trigger_event_type": ev_type,
                            },
                            metadata_patch={"condition_progress": new_progress},
                        )
                        ctx.set_policy_state(
                            self.policy_id,
                            actor_id,
                            tkey,
                            status="completed",
                            task_id=tid,
                            metadata={"condition_progress": new_progress},
                        )
                        states[tkey] = {"status": "completed", "task_id": tid}
                        progressed = True
                    elif changed:
                        ctx.update_task_metadata(tid, {"condition_progress": new_progress})
                else:
                    # Out-of-order completion: participant satisfied a not-yet-issued template.
                    progress = self._pre_issue_progress.get((actor_id, tkey), {})
                    satisfied, new_progress, changed = evaluate_condition(
                        cond,
                        event,
                        assignee_id=actor_id,
                        progress=progress,
                    )
                    if satisfied:
                        self._pre_issue_progress.pop((actor_id, tkey), None)
                        ctx.set_policy_state(
                            self.policy_id,
                            actor_id,
                            tkey,
                            status="completed",
                            task_id=None,
                            metadata={
                                "condition_progress": new_progress,
                                "out_of_order": True,
                                "trigger_event_id": event.get("event_id"),
                                "trigger_event_type": ev_type,
                            },
                        )
                        states[tkey] = {"status": "completed", "task_id": None}
                        progressed = True
                    elif changed:
                        self._pre_issue_progress[(actor_id, tkey)] = new_progress

        if progressed:
            self._issue_eligible_templates(ctx, actor_id)

    def on_periodic_tick(self, ctx: TaskPolicyContext, now_ts: float) -> None:
        return None

"""AppPlatform unified facade: owns `<data>/app/platform.sqlite3`, all 8 App capabilities,
EventBus, PartnerService, SearchService, and App-owned attachment storage.

Pure Python 3.11 standard library. Zero imports of `packages/agent`.
"""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path
import re
import secrets
from typing import Any, Callable

from ..host.acl import AclStore, ApprovalStore
from ..host.auth import AuthStore, NotFoundError, PermissionDeniedError, Principal
from .browser import BrowserService
from .calendar import CalendarService
from .db import PlatformDB
from .events import EventBus
from .legacy_chats import LegacyChatsDbAdapter
from .modules import ModulesWorkbenchService
from .moments import MomentsService
from .partners import PartnerService
from .search import SearchService
from .showcase import ShowcaseService
from .talk import TalkService
from .task_policies import (
    BountyOnlyTaskPolicy,
    DeclarativePackTaskPolicy,
    NullTaskPolicy,
    TaskPolicy,
    TaskPolicyContext,
    build_task_policy,
)
from .tasks_board import TasksBoardService
from .terminal import TerminalExecService

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
_SAFE_ATT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_SAFE_WORKSPACE_PID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class AppPlatform:
    """Unified platform facade mounted on `HostServer.platform`."""

    def __init__(
        self,
        root: Path,
        *,
        auth: AuthStore,
        acl: AclStore,
        approvals: ApprovalStore,
        bootstrap_admin_id: str = "owner",
        clock=None,
        task_policy: TaskPolicy | str | None = None,
        task_pack_path: Path | str | None = None,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents")
        self.auth = auth
        self.acl = acl
        self.approvals = approvals
        self.bootstrap_admin_id = str(bootstrap_admin_id)

        self.db_path = self.root / "app" / "platform.sqlite3"
        self.media_root = self.root / "app" / "media"
        self.attachments_dir = self.media_root / "attachments"
        self.db = PlatformDB(self.db_path, clock=clock)

        self.events = EventBus(self.db, auth=auth)
        self.legacy_chats = LegacyChatsDbAdapter(
            self.root,
            self.db,
            bootstrap_admin_id=self.bootstrap_admin_id,
            agents_root=self.agents_root,
        )
        self.talk = TalkService(
            self.db,
            self.events,
            acl=acl,
            auth=auth,
            legacy=self.legacy_chats,
        )
        self.moments = MomentsService(
            self.root,
            self.db,
            self.events,
            acl=acl,
            talk=self.talk,
            agents_root=self.agents_root,
        )
        self.calendar = CalendarService(
            self.root,
            self.db,
            self.events,
            acl=acl,
            agents_root=self.agents_root,
        )
        self.browser = BrowserService(
            self.db,
            self.events,
            acl=acl,
            approvals=approvals,
            moments=self.moments,
            talk=self.talk,
            workspace_resolver=self._resolve_participant_workspace,
            root=self.root,
            agents_root=self.agents_root,
        )
        self.terminal = TerminalExecService(
            self.root,
            self.db,
            self.events,
            acl=acl,
            approvals=approvals,
        )
        self.showcase = ShowcaseService(
            self.root,
            self.db,
            self.events,
            acl=acl,
            approvals=approvals,
            agents_root=self.agents_root,
        )
        self.tasks = TasksBoardService(
            self.db,
            self.events,
            acl=acl,
        )
        self.partners = PartnerService(
            self.root,
            self.db,
            self.events,
            auth=auth,
            agents_root=self.agents_root,
        )
        self.search = SearchService(
            self.db,
            talk=self.talk,
            moments=self.moments,
            calendar=self.calendar,
            showcase=self.showcase,
            tasks=self.tasks,
            partners=self.partners,
            browser=self.browser,
        )
        self.modules = ModulesWorkbenchService(self.db, self.events)
        self._task_policy_ctx = TaskPolicyContext(
            tasks=self.tasks,
            db=self.db,
            auth=self.auth,
        )
        self._task_policy: TaskPolicy = NullTaskPolicy()
        self._task_policy_unsub: Callable[[], None] | None = None
        initial_policy = task_policy if task_policy is not None else os.environ.get("HARNESS_TASK_POLICY")
        self.set_task_policy(
            initial_policy if initial_policy is not None else NullTaskPolicy(),
            task_pack_path=task_pack_path,
            run_startup=True,
        )

    def _resolve_participant_workspace(self, participant_id: str) -> Path | None:
        """Resolve a participant's own workspace directory safely for BrowserService workspace:// preview."""
        pid = str(participant_id or "").strip()
        if not pid or "/" in pid or "\\" in pid or ".." in pid or not _SAFE_WORKSPACE_PID_RE.fullmatch(pid):
            return None
        try:
            with self.db.lock() as conn:
                row = conn.execute(
                    "SELECT workspace_dir FROM partners WHERE partner_id = ? AND status != 'deleted'",
                    (pid,),
                ).fetchone()
            if row is not None and row["workspace_dir"]:
                ws_path = Path(str(row["workspace_dir"])).expanduser()
                if not ws_path.is_symlink() and ws_path.is_dir():
                    return ws_path
        except Exception:
            pass
        fallback = self.agents_root / pid / "workspace"
        if not fallback.is_symlink() and fallback.is_dir():
            return fallback
        return None

    @property
    def task_policy(self) -> TaskPolicy:
        return self._task_policy

    def set_task_policy(
        self,
        policy: TaskPolicy | str,
        *,
        task_pack_path: Path | str | None = None,
        run_startup: bool = True,
    ) -> TaskPolicy:
        """Hot-swap the App task policy at runtime without restart or Agent coupling."""
        if self._task_policy_unsub is not None:
            self._task_policy_unsub()
            self._task_policy_unsub = None

        resolved = build_task_policy(policy, task_pack_path=task_pack_path)
        self._task_policy = resolved

        def _observer(event: dict[str, Any]) -> None:
            if event.get("type") == "partner.created":
                payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
                target = event.get("target") if isinstance(event.get("target"), dict) else {}
                pid = str(payload.get("partner_id") or target.get("id") or "").strip()
                if pid:
                    resolved.on_participant_ready(self._task_policy_ctx, pid)
                    return
            resolved.on_app_event(self._task_policy_ctx, event)

        self._task_policy_unsub = self.events.subscribe(_observer)
        self.db.meta_set("task_policy_id", resolved.policy_id)
        if run_startup:
            resolved.on_startup(self._task_policy_ctx)
        return resolved

    def notify_participant_ready(self, participant_id: str) -> None:
        pid = str(participant_id or "").strip()
        if pid:
            self._task_policy.on_participant_ready(self._task_policy_ctx, pid)

    def tick_task_policy(self, now_ts: float | None = None) -> None:
        ts = float(now_ts) if now_ts is not None else self.db.now()
        self._task_policy.on_periodic_tick(self._task_policy_ctx, ts)

    def save_attachment(
        self,
        principal: Principal,
        data: bytes,
        *,
        filename: str = "attachment.bin",
        mime: str | None = None,
        scope_kind: str = "general",
        scope_id: str = "",
    ) -> dict[str, Any]:
        if not data:
            raise ValueError("attachment body is empty")
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"attachment exceeds {MAX_ATTACHMENT_BYTES} bytes limit")
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(str(filename or "attachment.bin")).name)[:120] or "attachment.bin"
        ext = Path(safe_name).suffix.lower()
        att_id = f"att_{secrets.token_hex(10)}"
        stored_name = f"{att_id}{ext}" if re.fullmatch(r"\.[a-z0-9]{1,10}", ext) else att_id
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        dest = self.attachments_dir / stored_name
        dest.write_bytes(data)

        raw_mime = str(mime or "").split(";", 1)[0].strip().lower()
        if raw_mime and re.fullmatch(r"[a-z0-9][a-z0-9.+-]{0,63}/[a-z0-9][a-z0-9.+-]{0,63}", raw_mime):
            detected_mime = raw_mime
        else:
            guessed = (mimetypes.guess_type(safe_name)[0] or "").split(";", 1)[0].strip().lower()
            detected_mime = guessed if re.fullmatch(r"[a-z0-9][a-z0-9.+-]{0,63}/[a-z0-9][a-z0-9.+-]{0,63}", guessed) else "application/octet-stream"

        now = self.db.now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_attachments "
                "(attachment_id, owner_id, scope_kind, scope_id, filename, stored_path, mime, size_bytes, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (att_id, principal.participant_id, str(scope_kind), str(scope_id), safe_name, stored_name, detected_mime, len(data), now),
            )
        return {
            "ok": True,
            "attachment_id": att_id,
            "id": att_id,
            "url": f"/api/app/attachments/{att_id}",
            "filename": safe_name,
            "mime": detected_mime,
            "size_bytes": len(data),
        }

    def resolve_attachment_path(self, principal: Principal, attachment_id: str) -> tuple[Path, str, str] | None:
        aid = str(attachment_id or "").strip()
        if not _SAFE_ATT_ID_RE.fullmatch(aid):
            return None
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM app_attachments WHERE attachment_id = ?", (aid,)).fetchone()
        if row is None:
            return None
        scope_kind = str(row["scope_kind"] or "general")
        scope_id = str(row["scope_id"] or "")
        owner_id = str(row["owner_id"])
        # Object visibility check for scoped attachments (e.g. thread attachments).
        if scope_kind == "thread" and scope_id:
            with self.db.lock() as conn:
                mem = conn.execute(
                    "SELECT 1 FROM talk_members WHERE thread_id = ? AND participant_id = ? AND left_at IS NULL",
                    (scope_id, principal.participant_id),
                ).fetchone()
            if mem is None:
                raise PermissionDeniedError(
                    "not authorized to access attachment for this thread",
                    permission="talk.use",
                    target=f"attachment:{aid}",
                )
        elif scope_kind == "private" and owner_id != principal.participant_id:
            raise PermissionDeniedError(
                "not authorized to access this private attachment",
                target=f"attachment:{aid}",
            )
        path = self.attachments_dir / str(row["stored_path"])
        if not path.is_file() or path.is_symlink():
            raise NotFoundError(f"attachment {aid!r} file missing", target=f"attachment:{aid}")
        resolved = path.resolve()
        if self.attachments_dir.resolve() not in resolved.parents:
            raise PermissionDeniedError("invalid attachment path", target=f"attachment:{aid}")
        return resolved, str(row["mime"]), str(row["filename"])

    def read_attachment(self, principal: Principal, attachment_id: str) -> tuple[bytes, str, str] | None:
        found = self.resolve_attachment_path(principal, attachment_id)
        if found is None:
            return None
        resolved, mime, filename = found
        return resolved.read_bytes(), mime, filename

    def close(self) -> None:
        if self._task_policy_unsub is not None:
            self._task_policy_unsub()
            self._task_policy_unsub = None
        self.events.close()
        self.terminal.close()
        self.db.close()


__all__ = [
    "AppPlatform",
    "BountyOnlyTaskPolicy",
    "BrowserService",
    "CalendarService",
    "DeclarativePackTaskPolicy",
    "EventBus",
    "LegacyChatsDbAdapter",
    "ModulesWorkbenchService",
    "MomentsService",
    "NullTaskPolicy",
    "PartnerService",
    "PlatformDB",
    "SearchService",
    "ShowcaseService",
    "TalkService",
    "TaskPolicy",
    "TaskPolicyContext",
    "TasksBoardService",
    "TerminalExecService",
    "build_task_policy",
]

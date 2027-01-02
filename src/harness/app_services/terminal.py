"""Capability 6: Terminal Execution Service (`/api/terminal/*`).

Implements v2 Contract §3.2(6):
- Enforces `terminal.use` capability + object-level ACL `("terminal", workspace_id or "local", "exec")`.
- `require_approval` creates a persisted `apr_<hex>` approval via `ApprovalStore`, emits
  `approval.requested`, and raises `ApprovalRequiredError` (HTTP 202 Accepted).
- Executes native commands via `ProcessTree` + `hidden_window_kwargs` (no hidden sandbox,
  clean process-tree cancellation and timeout teardown).
- Always persists complete execution records (`status`, `exit_code`, `stdout`, `stderr`)
  to `terminal_execs` in `platform.sqlite3`—even on failure—for self-inspection.
"""

from __future__ import annotations

import os
from pathlib import Path
import secrets
import subprocess
import threading
from typing import Any

from ..core.procs import ProcessTree, hidden_window_kwargs
from ..host.acl import AclStore, ApprovalStore
from ..host.auth import ApprovalRequiredError, NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB
from .events import EventBus

MAX_OUTPUT_CHARS = 200_000
DEFAULT_TIMEOUT_SEC = 30.0
MAX_TIMEOUT_SEC = 300.0


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _decode_stream(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        text = data.decode("utf-8", errors="replace")
    else:
        text = str(data)
    return text[:MAX_OUTPUT_CHARS]


class TerminalExecService:
    """App Terminal command execution service with ACL/approval gating and ProcessTree cleanup."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
        approvals: ApprovalStore,
    ) -> None:
        self.root = Path(root)
        self.db = db
        self.events = events
        self.acl = acl
        self.approvals = approvals
        self._active_lock = threading.Lock()
        self._active: dict[str, dict[str, Any]] = {}

    def close(self) -> None:
        with self._active_lock:
            entries = list(self._active.values())
            self._active.clear()
        for entry in entries:
            tree = entry.get("tree")
            if tree is not None:
                try:
                    tree.terminate(force=True)
                    tree.close()
                except Exception:
                    pass

    @staticmethod
    def _format_row(row) -> dict[str, Any]:
        return {
            "id": str(row["exec_id"]),
            "exec_id": str(row["exec_id"]),
            "actor_id": str(row["actor_id"]),
            "workspace_id": str(row["workspace_id"]) if row["workspace_id"] else None,
            "cwd": str(row["cwd"] or ""),
            "command": str(row["command"]),
            "status": str(row["status"]),
            "exit_code": int(row["exit_code"]) if row["exit_code"] is not None else None,
            "stdout": str(row["stdout"] or ""),
            "stderr": str(row["stderr"] or ""),
            "approval_id": str(row["approval_id"]) if row["approval_id"] else None,
            "started_at": float(row["started_at"]),
            "finished_at": float(row["finished_at"]) if row["finished_at"] is not None else None,
        }

    def _finish_record(
        self,
        exec_id: str,
        actor_id: str,
        *,
        status: str,
        exit_code: int | None,
        stdout: str,
        stderr: str,
    ) -> dict[str, Any]:
        finished_at = self.db.now()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE terminal_execs SET status = ?, exit_code = ?, stdout = ?, stderr = ?, finished_at = ? "
                "WHERE exec_id = ?",
                (status, exit_code, stdout[:MAX_OUTPUT_CHARS], stderr[:MAX_OUTPUT_CHARS], finished_at, exec_id),
            )
            row = conn.execute("SELECT * FROM terminal_execs WHERE exec_id = ?", (exec_id,)).fetchone()
            record = self._format_row(row)
        self.events.emit(
            "terminal",
            "terminal.exec.finished",
            actor_id,
            "terminal_exec",
            exec_id,
            {
                "exec_id": exec_id,
                "status": status,
                "exit_code": exit_code,
            },
            audience=[actor_id],
        )
        return record

    def _run_process(
        self,
        exec_id: str,
        actor_id: str,
        proc: subprocess.Popen,
        tree: ProcessTree,
        timeout_sec: float,
    ) -> dict[str, Any]:
        status = "finished"
        exit_code: int | None = None
        stdout = ""
        stderr = ""
        try:
            out_raw, err_raw = proc.communicate(timeout=timeout_sec)
            stdout = _decode_stream(out_raw)
            stderr = _decode_stream(err_raw)
            exit_code = int(proc.returncode) if proc.returncode is not None else None
            with self._active_lock:
                cancelled = bool((self._active.get(exec_id) or {}).get("cancelled"))
            if cancelled:
                status = "cancelled"
            else:
                status = "finished" if exit_code == 0 else "failed"
        except subprocess.TimeoutExpired as exc:
            tree.terminate(force=True)
            try:
                out_raw, err_raw = proc.communicate(timeout=2.0)
            except Exception:
                out_raw, err_raw = exc.stdout, exc.stderr
            stdout = _decode_stream(out_raw)
            stderr = _decode_stream(err_raw) or f"command timed out after {timeout_sec:g}s"
            exit_code = int(proc.returncode) if proc.returncode is not None else -1
            with self._active_lock:
                cancelled = bool((self._active.get(exec_id) or {}).get("cancelled"))
            status = "cancelled" if cancelled else "timed_out"
        except Exception as exc:
            tree.terminate(force=True)
            with self._active_lock:
                cancelled = bool((self._active.get(exec_id) or {}).get("cancelled"))
            status = "cancelled" if cancelled else "failed"
            stderr = str(exc)
            exit_code = -1
        finally:
            with self._active_lock:
                self._active.pop(exec_id, None)
            try:
                tree.close()
            except Exception:
                pass
        return self._finish_record(
            exec_id,
            actor_id,
            status=status,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
        )

    def exec_command(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "terminal.use", "terminal:exec")
        raw_cmd = body.get("command")
        if isinstance(raw_cmd, list):
            if not raw_cmd:
                raise ValueError("command is required")
            cmd_display = " ".join(str(x) for x in raw_cmd)
            use_shell = False
            popen_cmd: Any = [str(x) for x in raw_cmd]
        else:
            cmd_display = str(raw_cmd or "").strip()
            if not cmd_display:
                raise ValueError("command is required")
            use_shell = True
            popen_cmd = cmd_display

        workspace_id = str(body.get("workspace_id") or "local").strip() or "local"
        cwd_raw = str(body.get("cwd") or "").strip()
        if cwd_raw:
            cwd_path = Path(cwd_raw).expanduser().resolve()
            if not cwd_path.is_dir():
                raise ValueError(f"cwd directory does not exist: {cwd_raw}")
        else:
            cwd_path = self.root
            cwd_path.mkdir(parents=True, exist_ok=True)

        timeout_raw = body.get("timeout_sec")
        timeout_sec = DEFAULT_TIMEOUT_SEC
        if timeout_raw is not None:
            timeout_sec = max(0.2, min(float(timeout_raw), MAX_TIMEOUT_SEC))

        wait = body.get("wait", True) is not False
        supplied_approval_id = str(body.get("approval_id") or "").strip() or None
        used_approval_id: str | None = None

        if supplied_approval_id:
            consumed = self.approvals.consume_approved(
                supplied_approval_id,
                requester_id=principal.participant_id,
                object_kind="terminal",
                object_id=workspace_id,
                action="exec",
                expected_payload={
                    "command": cmd_display,
                    "cwd": str(cwd_path),
                    "workspace_id": workspace_id,
                },
            )
            if consumed is None:
                raise PermissionDeniedError(
                    f"approval {supplied_approval_id!r} is invalid, mismatched, or already consumed",
                    target=f"terminal:{workspace_id}",
                    next_action="request a fresh approval for this command",
                )
            used_approval_id = consumed["approval_id"]
        else:
            # Only the canonical "local" workspace defaults to allow when no rule matches;
            # arbitrary/unregistered workspace_id values fail closed so callers cannot invent
            # fresh IDs to bypass object ACLs on "local" or "*".
            default_effect = "allow" if workspace_id == "local" else "deny"
            try:
                self.acl.enforce(
                    "terminal",
                    workspace_id,
                    principal,
                    "exec",
                    default=default_effect,
                    approval_store=self.approvals,
                    scope_summary=f"exec ({workspace_id}): {cmd_display[:120]}",
                    request_payload={
                        "command": cmd_display,
                        "cwd": str(cwd_path),
                        "workspace_id": workspace_id,
                    },
                )
            except ApprovalRequiredError as exc:
                self.events.emit(
                    "approval",
                    "approval.requested",
                    principal.participant_id,
                    "approval",
                    str(exc.approval_id or ""),
                    {
                        "approval_id": exc.approval_id,
                        "object_kind": "terminal",
                        "object_id": workspace_id,
                        "action": "exec",
                    },
                    audience={"participants": [principal.participant_id], "perm": "approval.decide"},
                )
                raise

        env = dict(os.environ)
        extra_env = body.get("env")
        if isinstance(extra_env, dict):
            for k, v in extra_env.items():
                if k and v is not None:
                    env[str(k)] = str(v)

        exec_id = f"exec_{secrets.token_hex(10)}"
        started_at = self.db.now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO terminal_execs "
                "(exec_id, actor_id, workspace_id, cwd, command, status, approval_id, started_at) "
                "VALUES (?, ?, ?, ?, ?, 'running', ?, ?)",
                (exec_id, principal.participant_id, workspace_id, str(cwd_path), cmd_display, used_approval_id, started_at),
            )

        spawn_kwargs: dict[str, Any] = {
            "cwd": str(cwd_path),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "shell": use_shell,
        }
        if os.name == "nt":
            spawn_kwargs.update(hidden_window_kwargs(new_process_group=True))
        else:
            spawn_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(popen_cmd, **spawn_kwargs)
        except Exception as exc:
            rec = self._finish_record(
                exec_id,
                principal.participant_id,
                status="failed",
                exit_code=-1,
                stdout="",
                stderr=str(exc),
            )
            return {"ok": True, **rec, "execution": rec}

        tree = ProcessTree(proc, own_process_group=True)
        with self._active_lock:
            self._active[exec_id] = {
                "actor_id": principal.participant_id,
                "proc": proc,
                "tree": tree,
                "cancelled": False,
            }

        if not wait:
            t = threading.Thread(
                target=self._run_process,
                args=(exec_id, principal.participant_id, proc, tree, timeout_sec),
                name=f"term-{exec_id}",
                daemon=True,
            )
            t.start()
            with self.db.lock() as conn:
                row = conn.execute("SELECT * FROM terminal_execs WHERE exec_id = ?", (exec_id,)).fetchone()
                rec = self._format_row(row)
            return {"ok": True, **rec, "execution": rec}

        rec = self._run_process(exec_id, principal.participant_id, proc, tree, timeout_sec)
        return {"ok": True, **rec, "execution": rec}

    def get_exec(self, principal: Principal, exec_id: str) -> dict[str, Any]:
        _require_cap(principal, "terminal.use", f"terminal_exec:{exec_id}")
        eid = str(exec_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM terminal_execs WHERE exec_id = ?", (eid,)).fetchone()
        if row is None:
            raise NotFoundError(f"terminal execution {eid!r} not found", target=f"terminal_exec:{eid}")
        if str(row["actor_id"]) != principal.participant_id and not principal.has_permission("host.control"):
            raise PermissionDeniedError(
                "not authorized to inspect another participant's terminal execution",
                permission="terminal.use",
                target=f"terminal_exec:{eid}",
            )
        rec = self._format_row(row)
        return {"ok": True, **rec, "execution": rec}

    def cancel_exec(self, principal: Principal, exec_id: str) -> dict[str, Any]:
        _require_cap(principal, "terminal.use", f"terminal_exec:{exec_id}")
        eid = str(exec_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM terminal_execs WHERE exec_id = ?", (eid,)).fetchone()
        if row is None:
            raise NotFoundError(f"terminal execution {eid!r} not found", target=f"terminal_exec:{eid}")
        if str(row["actor_id"]) != principal.participant_id and not principal.has_permission("host.control"):
            raise PermissionDeniedError(
                "not authorized to cancel another participant's terminal execution",
                permission="terminal.use",
                target=f"terminal_exec:{eid}",
            )

        tree = None
        with self._active_lock:
            entry = self._active.get(eid)
            if entry is not None:
                entry["cancelled"] = True
                tree = entry.get("tree")
        if tree is not None:
            tree.terminate(force=True)
            rec = self._finish_record(
                eid,
                str(row["actor_id"]),
                status="cancelled",
                exit_code=-1,
                stdout=str(row["stdout"] or ""),
                stderr=str(row["stderr"] or ""),
            )
            return {"ok": True, "cancelled": True, **rec, "execution": rec}

        rec = self._format_row(row)
        return {"ok": True, "cancelled": rec["status"] == "cancelled", **rec, "execution": rec}

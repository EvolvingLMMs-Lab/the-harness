"""Project skills on shared execution, event and interruption semantics."""
from fnmatch import fnmatchcase

from harness.sdk import EpisodeCore, ProgramFinished


class ProcessReceipt:
    def __init__(self, session, receipt):
        self.session, self.receipt = session, receipt
        self.identifier = receipt["result"]["process_id"]

    def ready(self):
        self.receipt["result"] = self.session.env.call(
            "process", episode_id=self.session.episode_id, process_id=self.identifier)
        if self.receipt["result"]["ready"]:
            if reference := self.receipt["result"].get("evidence"):
                self.receipt["evidence"] = reference
            return True
        return False

    def finish(self, episode, step):
        if episode != self.session.episode_id:
            raise RuntimeError("process receipt belongs to another episode")
        self.receipt["state"] = dict(self.session.state)
        return self.receipt

    def cancel(self, reason):
        self.session.env.call("cancel", episode_id=self.session.episode_id,
                              process_id=self.identifier, reason=reason)


def _line(command) -> str:
    return " ".join(command) if isinstance(command, (list, tuple)) else str(command)


class WorkspaceSession(EpisodeCore):
    """A project folder. Commands its space declares as sending ([sending] of
    spaces/workspace.toml: pushing, publishing) are refused here, nothing run, unless the
    conversation was granted that exact command (the owner approved it: runtime `granted`)."""

    embodiment = "workspace"

    def __init__(self, options, *, environment=None):
        super().__init__(options, environment=environment)
        self.sending = [str(pattern).lower() for pattern in options.get("sending") or ()]
        self.granted = {" ".join(str(line).split()).lower() for line in options.get("granted") or ()}

    def _matches_sending(self, command) -> bool:
        line = " ".join(_line(command).split()).lower()
        return any(fnmatchcase(line, pattern) for pattern in self.sending)

    def _sends(self, command) -> bool:
        if "*" in self.granted:
            return False
        line = " ".join(_line(command).split()).lower()
        return any(fnmatchcase(line, pattern) for pattern in self.sending) and line not in self.granted

    def _tick(self, command, cameras=None, action_id=None):
        cmd_type = command.get("type")
        has_host_approval = getattr(self, "_host_approval", False) and callable(getattr(self, "_approve_action", None))
        if cmd_type in ("run", "start") and (has_host_approval or self._sends(command.get("command"))):
            cmd_line = _line(command.get("command"))
            is_sending = self._matches_sending(command.get("command"))
            msg = (f"{cmd_line!r} sends to other people (pushing, publishing): it runs "
                   "only with the owner's approval, for this exact command. Stop before it and say which "
                   "command waits for approval.")
            if has_host_approval:
                req = {
                    "kind": "execute",
                    "title": "Run shell command",
                    "input": {"command": cmd_line, "cwd": command.get("cwd") or "."},
                }
                if is_sending:
                    req["effect"] = "send"
                accepted, reason = self._approve_action(req)
                if not accepted:
                    refusal = reason or msg
                    return {
                        "executed": False,
                        **({"action_id": action_id} if action_id is not None else {}),
                        "state": dict(self.state),
                        "shield": {"verdict": "REFUSE", "command": command, "reasons": [{"check": "sending" if is_sending else "safety", "reason": refusal}]},
                        "result": {"status": "refused", "exit_code": None, "error": "approval_required", "message": refusal},
                    }
            else:
                return {
                    "executed": False,
                    **({"action_id": action_id} if action_id is not None else {}),
                    "state": dict(self.state),
                    "shield": {"verdict": "REFUSE", "command": command, "reasons": [{"check": "sending", "reason": msg}]},
                    "result": {"status": "refused", "exit_code": None, "error": "approval_required", "message": msg},
                }
        elif cmd_type == "write" and has_host_approval:
            accepted, reason = self._approve_action({
                "kind": "edit",
                "title": f"Write {command.get('path') or 'file'}",
                "input": {"path": command.get("path") or ""},
            })
            if not accepted:
                refusal = reason or f"write to {command.get('path')!r} was refused"
                return {
                    "executed": False,
                    **({"action_id": action_id} if action_id is not None else {}),
                    "state": dict(self.state),
                    "shield": {"verdict": "REFUSE", "command": command, "reasons": [{"check": "safety", "reason": refusal}]},
                    "result": {"status": "refused", "exit_code": None, "error": "approval_required", "message": refusal},
                }
        receipt = self.env.call("tick", episode_id=self.episode_id, step=self.state["step"],
                                command=command, action_id=action_id)
        self.state = receipt["state"]
        return receipt

    def _dispatch_action(self, action_id, command, cameras=None):
        receipt = self._tick(command, action_id=action_id)
        if command["type"] == "run" and receipt["result"].get("status") == "running":
            return ProcessReceipt(self, receipt)
        return receipt

    def _base_command(self, state):
        return None

    def _reactive_view(self, state, tick):
        return dict(state)

    def _sample(self, state):
        return {"step": state["step"]}

    def _outside(self, region, state):
        return False

    def close(self):
        try:
            super().close()
        finally:
            if "release" not in self.env.host_controls:
                self.env.call("release", episode_id=self.episode_id)


READ_OPERATIONS = frozenset({"read", "status", "output"})


class WorkspaceSkills:
    def _operation(self, command):
        trace = self._execute(command["type"], command,
                              lambda state, step: command if step == 0 else None,
                              max_seconds=command.get("timeout", self.default_max_seconds),
                              region=None, until=None,
                              reads=command["type"] in READ_OPERATIONS)
        return trace.result

    def read_file(self, path, offset=0, limit=48000, start_line=None, end_line=None):
        """Read a UTF-8 window (by byte offset or 1-based inclusive line range) with sha256."""
        command = dict(type="read", path=path, offset=offset, limit=limit)
        if start_line is not None:
            command["start_line"] = start_line
        if end_line is not None:
            command["end_line"] = end_line
        return self._operation(command)

    def write_file(self, path, text, expected=None):
        """Replace a UTF-8 file atomically, requiring its last-read hash (None creates)."""
        return self._operation(dict(type="write", path=path, text=text, expected=expected))

    def run_command(self, command, cwd=".", timeout=120, env=None):
        """Run argv or shell text in the target. Nonzero exit is data. Fresh cwd/env.

        This execution owns the process; interruption cancels it. Read complete output
        using read_output(process_id). Project interpreters belong to the target.
        """
        return self._operation(dict(type="run", command=command, cwd=cwd, timeout=timeout, env=env))

    def start_process(self, command, cwd=".", timeout=120, env=None):
        """Start an explicit task-owned service. Survives this program, not task release."""
        return self._operation(dict(type="start", command=command, cwd=cwd, timeout=timeout, env=env))

    def process_status(self, process_id):
        return self._operation(dict(type="status", process_id=process_id))

    def read_output(self, process_id, offset=0, limit=32000):
        return self._operation(dict(type="output", process_id=process_id, offset=offset, limit=limit))

    def cancel_process(self, process_id):
        """Request stop and report what the worker actually confirmed."""
        return self._operation(dict(type="cancel", process_id=process_id))

    def get_state(self):
        self._observe()
        return dict(self.state)

    def get_observation(self):
        return {"state": self.get_state(), "images": {}}

    def finish(self, summary=""):
        raise ProgramFinished(summary)

    def _wrap_up(self):
        return []

    __wrap_up__ = _wrap_up

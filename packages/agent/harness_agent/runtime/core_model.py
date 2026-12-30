"""The model of an identity on the new core: `model(system_text, body_text, actions_text) -> str`,
called with the `system`, `description` and `actions` of a `model_front.ModelInput`.

`ClaudeCommand` asks the Claude command line of this computer, under the login it has. One call is one
process: the system text replaces the tool's own, the body goes in on standard input, the tool has no
tools, no memory, no settings of the user and an empty working directory. It returns the text the model
wrote. Everything else raises: no login, a refusal of the service, a timeout, an answer that came from
another model. Nothing is made up and no other model is asked.

The tool still tells the model a little by itself (seen with version 2.1.354): the account's e-mail
address, the working directory, the operating system, the model's name and the date.

Every call is a line in `calls.jsonl` under the directory it is given.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from harness.sdk import ProcessTree, atomic_write, file_lock, hidden_window_kwargs

# Seconds before a call is given up. A bound on a process that hangs, chosen, not measured: the calls seen
# so far took about 5 s.
TIMEOUT_S = 600.0
LOG_FILENAME = "calls.jsonl"
# What a process started from inside another Claude Code session, or with an API key around, would pass
# on: the call is to be made under the tool's own login and as a session of its own.
_NOT_PASSED_ON = ("CLAUDE", "ANTHROPIC", "AI_AGENT")


class ModelCallError(RuntimeError):
    """The model gave no answer."""


def body_with_actions(body_text: str, actions_text: str) -> str:
    """What the model reads: the body, then the list of actions, both as `model_front.ModelInput` has them.

    The form of that list is the front's, which also reads the answer (`read_answer`); no other is made here.
    """
    return f"{body_text}\n\n{actions_text}"


def claude_executable() -> str:
    """The Claude command line. npm puts a batch file in front of it on Windows; the program behind it
    is started directly, so that no argument passes through `cmd.exe`."""
    found = shutil.which("claude")
    if found is None:
        raise ModelCallError("the Claude command line is not installed (no `claude` on PATH)")
    if os.name == "nt" and Path(found).suffix.lower() in (".cmd", ".bat"):
        behind = Path(found).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if behind.is_file():
            return str(behind)
    return found


class ClaudeCommand:
    """See the module. `before()` raises when no call may be made now; `after(reported, error)` is told of
    every call that was made, `reported` being what the command printed (empty when it printed nothing)."""

    def __init__(self, directory: Path | str, *, agent_id: str, model: str, before: Callable[[], None],
                 after: Callable[[Mapping[str, Any], float, BaseException | None], None],
                 command: Sequence[str] | None = None, timeout_s: float = TIMEOUT_S,
                 clock: Callable[[], float] = time.time) -> None:
        self._directory = Path(directory)
        self._agent_id, self._model = agent_id, model
        self._before, self._after = before, after
        self._command = list(command) if command is not None else None
        self._timeout_s, self._clock = timeout_s, clock
        self._lock = threading.Lock()
        self._running: ProcessTree | None = None
        self._closed = False

    def __call__(self, system_text: str, body_text: str, actions_text: str) -> str:
        self._before()
        body = body_with_actions(body_text, actions_text).encode("utf-8")
        argv = self._argv(system_text)
        at, started = self._clock(), time.monotonic()
        reported: dict[str, Any] = {}
        error: BaseException | None = None
        try:
            self._ask(argv, body, reported)
            return self._answer(reported)
        except BaseException as exc:
            error = exc
            raise
        finally:
            seconds = time.monotonic() - started
            self._log(at, seconds, reported, error)
            self._after(reported, seconds, error)

    def close(self) -> None:
        """End the call in progress, which then raises, and refuse any further one."""
        with self._lock:
            self._closed = True
            running = self._running
        if running is not None:
            running.terminate(force=True)

    def _argv(self, system_text: str) -> list[str]:
        # A file: the text may be longer than a Windows command line, and the texts used stay on record.
        prompt = self._directory / "system" / f"{hashlib.sha256(system_text.encode('utf-8')).hexdigest()[:16]}.txt"
        if not prompt.exists():
            prompt.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(prompt, system_text)
        return [*(self._command or [claude_executable()]), "-p", "--model", self._model, "--tools", "",
                "--output-format", "json", "--system-prompt-file", str(prompt), "--safe-mode",
                "--strict-mcp-config", "--no-session-persistence"]

    def _ask(self, argv: list[str], body: bytes, reported: dict[str, Any]) -> None:
        empty = self._directory / "empty"
        empty.mkdir(parents=True, exist_ok=True)
        if any(empty.iterdir()):
            raise ModelCallError(f"the model's working directory is not empty: {empty}")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(_NOT_PASSED_ON)}
        proc = subprocess.Popen(argv, cwd=empty, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=os.name != "nt", **hidden_window_kwargs())
        tree = ProcessTree(proc)
        with self._lock:
            self._running, closed = tree, self._closed
        if closed:
            tree.terminate(force=True)
        try:
            out, err = proc.communicate(body, timeout=self._timeout_s)
        except subprocess.TimeoutExpired:
            tree.terminate(force=True)
            proc.communicate()
            raise ModelCallError(f"no answer after {self._timeout_s:g} s") from None
        finally:
            with self._lock:
                self._running, closed = None, self._closed
        if closed:
            raise ModelCallError("the call was ended because the identity stopped")
        try:
            printed = json.loads(out.decode("utf-8"))
        except ValueError:
            printed = None
        if not isinstance(printed, dict):
            said = (err or out).decode("utf-8", errors="replace").strip()
            raise ModelCallError(f"the Claude command line printed no result (exit code {proc.returncode}): {said[-500:]}")
        reported.update(printed)
        if proc.returncode != 0:
            raise ModelCallError(f"exit code {proc.returncode}: {str(printed.get('result') or '')[:500]}")

    def _answer(self, reported: Mapping[str, Any]) -> str:
        answer = reported.get("result")
        if reported.get("is_error") or reported.get("subtype") != "success" or not isinstance(answer, str):
            raise ModelCallError(f"{reported.get('subtype')}: {str(answer or '')[:500]}")
        models = _models(reported)
        if models != [self._model]:
            raise ModelCallError(f"asked {self._model}, answered by {models or 'nobody named'}")
        return answer

    def _log(self, at: float, seconds: float, reported: Mapping[str, Any], error: BaseException | None) -> None:
        row = {"time": at, "agent": self._agent_id, "asked": self._model, "model": _models(reported),
               "usage": reported.get("usage"), "cost_usd": reported.get("total_cost_usd"), "seconds": round(seconds, 3),
               "ok": error is None, "error": None if error is None else str(error) or type(error).__name__,
               "stop_reason": reported.get("stop_reason"), "session": reported.get("session_id")}
        path = self._directory / LOG_FILENAME
        with file_lock(path.with_name(f".{LOG_FILENAME}.lock")), path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def _models(reported: Mapping[str, Any]) -> list[str]:
    """The models the command says it used."""
    used = reported.get("modelUsage")
    if not isinstance(used, Mapping):
        return []
    return sorted(str((row or {}).get("canonicalModel") or name) for name, row in used.items())

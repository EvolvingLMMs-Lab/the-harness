"""The Terminal as an equal world object (Ghost Bot v2 Wave 2C, wave2_contracts.md Frozen v1.5 section 4).

`TerminalWorldObject` is the agent's workbench in its personal space and authorized mounted
workspaces. It implements the `WorldObject` protocol of `world_substrate.py`, is mounted in a
`SharedSubstrate`, and the world kernel never imports it.

* Every `cwd` and file path goes through `SharedSubstrate.resolve_uri()`; anything outside the
  personal root and mounted roots raises `BoundaryViolationError` before anything runs.
* Agent actions (`run_command`, `start_background`, `poll_background`, `stop_background`,
  `write_file`, `read_file`, `list_files`) go through `SharedSubstrate.invoke_object`. Each
  mutable one diffs the authorized root it touched before and after and reports
  `file_diff = {created, modified, deleted}` as canonical `file://` URIs (exactly
  `resolve_uri(path).as_uri()`, the string the browser reports for the same file). The diff never
  lists the substrate's record files and this object's state file.
  The created and modified files that only this action can have written become event `uris` and
  `target_ids`, and the receipt declares them as what the action left (`data["wrote"]`). A diff
  cannot say who wrote a file: when another command or background process ran at any time during the
  action, in this terminal or another one of the same substrate, none of the changed files is
  attributed to it, and neither is a file `write_file` wrote meanwhile. `file_diff` still lists every
  change seen. `write_file` declares its file unless that content was already there. `read_file`
  declares the file as used (`data["used"]`) and no other action declares a use: what a command read
  by itself its receipt cannot know, and the references a caller passes along were not read here.
  Those (a page, a thought) travel in `invoke_object(..., target_ids=...)`, which `act()` fills from
  `args["target_ids"]`, so they become `target_ids` (reference edges) without posing as files the
  terminal touched.
* What an actor does here is its own: the record of its action, the record of the end of a process it
  started, and that process in `view()` are visible to it alone.
* Receipts carry `command`, `cwd`, `exit_code`, `ts`, `stdout_excerpt`, `stderr_excerpt`,
  `file_diff`, and an `action_key` naming the actual choice, the granularity the broadcast field
  measures control at: the whole command (`"run_command:<program>:<hash of the command>"`), as
  the browser keys on the whole address, so different commands count as different choices.
* The end of a background process is a record of its own, with `actor_id=""` and `action=""`. Its
  cause is the event that recorded the start, `{"kind": "event", "ref_id": <that event's id>}`, so
  what the process left, which this record declares the way an action does, belongs to whoever
  started it, however it ended; it has no cause when the start was never recorded. It is marked
  failed (`payload["ok"]`) when it ended on its own with an exit code other than zero, like a command.
  - A process that ends on its own is a change nobody acted for: `kind="object.exogenous"`,
    `payload.exogenous_kind="bg_exit"`. One waiting thread per live process reports it (no polling,
    no timer); with no background process nothing exogenous is ever emitted, so an idle terminal's
    `H_exo` stays 0.
  - The end of a stopped process is `kind="object.stopped"`, without an `outcome_key`: the change is
    the outcome of `stop_background`, which declares nothing itself, and is recorded just before it.

Subprocesses never open a console window on Windows (`hidden_window_kwargs`) and are tracked as
process trees (`ProcessTree`) so a stop or a timeout kills every descendant.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shlex
import subprocess
import threading
import time
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from harness.sdk import ProcessTree, atomic_write, hidden_window_kwargs
from harness_agent.places.world_substrate import (
    USED,
    WROTE,
    BoundaryViolationError,
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
)

SCHEMA = "terminal-world-object-v1"
EXCERPT_CHARS = 4000
READ_CHARS = 20000
DEFAULT_TIMEOUT_S = 120.0
MAX_TIMEOUT_S = 600.0
MAX_SNAPSHOT_FILES = 20000
MAX_LIST_ENTRIES = 500
MAX_DIFF_URIS = 200
# Bookkeeping directories that churn on their own; a file diff of them says nothing the agent made.
SKIP_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"})
_ON_WINDOWS = os.name == "nt"

_CWD = {"type": "string", "description": "Directory to work in; the personal root when absent."}
_PATH = {"type": "string", "description": "Path or file:// address of the file; a relative path starts at cwd."}
_COMMAND = {
    "command": {"type": "string", "description": "Command line, run by the system shell."},
    "argv": {"type": "array", "items": {"type": "string"},
             "description": "Program and its arguments, run without a shell; taken instead of command when both are given."},
    "cwd": _CWD,
}
_PROC = {"proc_id": {"type": "string", "description": "Id of the background process."}}


def _parameters(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


# Every action `invoke` takes: what it leaves or reads, and its arguments.
_ACTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "run_command": (
        "Runs the program given by command or argv, waits for it to end, and returns its exit code, its output "
        "and the files it created, modified or deleted.",
        _parameters({**_COMMAND, "timeout_s": {
            "type": "number", "description": f"Seconds after which the program is ended: above 0, up to {MAX_TIMEOUT_S:g}; "
                                             f"{DEFAULT_TIMEOUT_S:g} when absent."}})),
    "start_background": (
        "Starts the program given by command or argv, returns the id of its process without waiting for it to end, "
        "and leaves a record when it has ended.",
        _parameters({**_COMMAND, "target_ids": {
            "type": "array", "items": {"type": "string"},
            "description": "Ids or addresses the record of its end refers to."}})),
    "poll_background": (
        "Reads whether a background process is running, and its exit code.", _parameters(_PROC, "proc_id")),
    "stop_background": (
        "Ends a running background process with everything it started, and returns the files changed while it ran.",
        _parameters(_PROC, "proc_id")),
    "write_file": (
        "Leaves a file holding the given content, in place of what the file held before.",
        _parameters({"path": _PATH, "content": {"type": "string", "description": "The whole text of the file."},
                     "cwd": _CWD}, "path", "content")),
    "read_file": (
        f"Reads the text of a file, up to {READ_CHARS} characters.",
        _parameters({"path": _PATH, "cwd": _CWD}, "path")),
    "list_files": (
        f"Reads the names, kinds and sizes of up to {MAX_LIST_ENTRIES} entries of a directory.",
        _parameters({"path": {"type": "string", "description": "The directory; a relative path starts at the personal "
                                                               "root, which is the one listed when absent."}})),
}
ACTIONS = tuple(_ACTIONS)


def anchor_violation(text: str, *, windows: bool | None = None) -> str | None:
    """Why `text` cannot be a path on this platform, or `None`. Decided from the string alone, never
    from the host's `Path` semantics: on POSIX `Path("\\\\server\\share")` is a relative name, so a
    cwd-joined UNC, device, or drive path would otherwise land inside the roots as an ordinary file."""
    windows = _ON_WINDOWS if windows is None else windows
    if text.startswith(("\\\\", "//")):
        return "UNC and device paths are forbidden"
    win = PureWindowsPath(text)
    if win.drive and not win.root:
        return "drive-relative path is forbidden"
    if not windows and (win.drive or text.startswith("\\")):
        return "a Windows drive or root path is not a path on this platform"
    if windows and win.root and not win.drive:
        return "drive-root-anchored path without drive letter is forbidden"
    return None


def file_candidate(text: str, cwd: Path, *, windows: bool | None = None) -> str:
    """What `resolve_uri` receives: a file URI or absolute path as given, anything else under `cwd`."""
    if text.lower().startswith("file:"):
        return text
    windows = _ON_WINDOWS if windows is None else windows
    absolute = PureWindowsPath(text).is_absolute() if windows else PurePosixPath(text).is_absolute()
    return text if absolute else f"{cwd}{os.sep}{text}"


def _sha(text: str, n: int = 8) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:n]


def _excerpt(raw: bytes | str | None, limit: int = EXCERPT_CHARS) -> str:
    if raw is None:
        return ""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    return text if len(text) <= limit else text[:limit] + f"\n...[{len(text) - limit} more characters]"


class _Writers:
    """What can write files through the terminals of one substrate, and when.

    A window is the time during which one command or background process may write. Closing it tells
    whether that process was the only one that ran in it and which files `write_file` wrote meanwhile.
    """

    _of: weakref.WeakKeyDictionary[SharedSubstrate, _Writers] = weakref.WeakKeyDictionary()
    _of_lock = threading.Lock()

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = 0
        self._started = 0  # how many windows were ever opened
        self._written: list[str] = []  # by `write_file`, while any window was open

    @classmethod
    def of(cls, substrate: SharedSubstrate) -> _Writers:
        with cls._of_lock:
            return cls._of.setdefault(substrate, cls())

    def open(self) -> tuple[bool, int, int]:
        """Begin a window; call before the snapshot it starts with."""
        with self._lock:
            alone = self._running == 0
            self._running += 1
            self._started += 1
            return alone, self._started, len(self._written)

    def close(self, window: tuple[bool, int, int]) -> tuple[bool, frozenset[str]]:
        """End a window; call after the snapshot it ends with."""
        alone, started, written_from = window
        with self._lock:
            result = alone and self._started == started, frozenset(self._written[written_from:])
            self._running -= 1
            if not self._running:
                self._written.clear()
            return result

    def write(self, path: Path, content: str) -> bool:
        """Write `content` to `path`. Returns whether that left anything that was not already there."""
        with self._lock:  # no window opens between noting the file and writing it
            if self._running:
                self._written.append(path.as_uri())
            changed = not path.exists() or path.read_bytes() != content.encode("utf-8")
            atomic_write(path, content)
            return changed


class TerminalWorldObject:
    """A workbench terminal mounted in a `SharedSubstrate` (kappa_ext=0, kappa_write=1)."""

    def __init__(
        self,
        substrate: SharedSubstrate,
        *,
        object_id: str = "terminal",
        vis: Sequence[str] = ("*",),
        state_path: str | Path | None = None,
        clock: Callable[[], float] | None = None,
        env: Mapping[str, str] | None = None,
        space_of: str = "",
    ) -> None:
        """``space_of``: the actor whose personal space this terminal opens in (``SharedSubstrate.give_space``)."""
        self._space_of = space_of
        self._substrate = substrate
        self._spec = WorldObjectSpec(id=object_id, kind="terminal", declared_action_count=len(ACTIONS),
                                     kappa_ext=0, kappa_write=1, vis=tuple(vis),
                                     cap=frozenset({"read", "reversible", "irreversible"}))
        self._state_path = Path(state_path) if state_path is not None else None
        self._clock = clock or substrate.now
        self._env = dict(env) if env is not None else None
        self._lock = threading.RLock()
        self._procs: dict[str, dict[str, Any]] = {}
        self._live: dict[str, tuple[subprocess.Popen, ProcessTree, threading.Thread]] = {}
        self._ended: dict[str, threading.Event] = {}  # set once what a process left is known
        self._unreported: dict[str, WorldEvent] = {}  # ends not recorded yet, without their cause
        self._waiters: dict[str, threading.Thread] = {}  # kept after exit, so a join sees the report through
        self._foreground: set[ProcessTree] = set()  # commands being waited for
        self._closed = False
        self._commands_run = 0
        self._next_proc = 1
        self._writers = _Writers.of(substrate)
        if self._state_path is not None and self._state_path.is_file():
            self._load()
        self._unsubscribe = substrate.subscribe(self._on_event)

    # -- WorldObject protocol ------------------------------------------------

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        with self._lock:
            return {
                "personal_root": self._substrate.space_of(self._space_of).as_uri(),
                "mounted_roots": [r.as_uri() for r in self._substrate.mounted_roots],
                "commands_run": self._commands_run,
                "background": {pid: {**{k: p[k] for k in ("status", "exit_code", "command")}, "vis": [actor_id]}
                               for pid, p in sorted(self._procs.items()) if actor_id and p.get("actor_id") == actor_id},
            }

    def declared_actions(self, actor_id: str) -> list[dict[str, Any]]:
        del actor_id  # the same for everyone
        return [{"action": name, "description": text, "parameters": copy.deepcopy(parameters)}
                for name, (text, parameters) in _ACTIONS.items()]

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        receipt = self._perform(actor_id, action, args)
        return replace(receipt, vis=(actor_id,)) if actor_id else receipt

    def _perform(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        if action not in ACTIONS:
            return self._receipt(action, ok=False, outcome="err:action",
                                 error=f"unknown terminal action {action!r}; expected one of {list(ACTIONS)}")
        args = dict(args or {})
        # Boundary first: an unauthorized cwd or path raises before anything runs or is written.
        cwd = self._resolve_dir(args.get("cwd", "."))
        handler = getattr(self, f"_do_{action}")
        try:
            receipt = handler(actor_id, args, cwd)
        except (ValueError, TypeError) as exc:  # a malformed request is recorded as a failed action, nothing ran
            return self._receipt(action, ok=False, outcome="err:invalid", error=str(exc),
                                 data={"action_key": f"{action}:invalid"})
        self._save()
        return receipt

    # -- actions ---------------------------------------------------------------

    def _do_run_command(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        del actor_id
        argv, shell, label = self._command(args)
        timeout = self._timeout(args.get("timeout_s"))
        root = self._root_of(cwd)
        window = self._writers.open()
        try:
            before = self._snapshot(root)
            started = time.monotonic()
            proc = subprocess.Popen(argv, cwd=cwd, shell=shell, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=self._env, start_new_session=os.name != "nt",
                                    **hidden_window_kwargs())
            tree = ProcessTree(proc)
            with self._lock:
                self._foreground.add(tree)
                closed = self._closed
            if closed:  # closed between the check in `_command` and the start
                tree.terminate(force=True)
            timed_out = False
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                tree.terminate(force=True)
                out, err = proc.communicate()
            finally:
                with self._lock:
                    self._foreground.discard(tree)
            exit_code = proc.returncode
            diff = self._diff(before, self._snapshot(root))
        finally:
            alone, by_write_file = self._writers.close(window)
        produced = self._written_by_it(diff, alone, by_write_file)
        with self._lock:
            self._commands_run += 1
        data = {
            "command": label, "cwd": cwd.as_uri(), "exit_code": exit_code, "timed_out": timed_out,
            "duration_s": round(time.monotonic() - started, 3), "stdout_excerpt": _excerpt(out),
            "stderr_excerpt": _excerpt(err), "file_diff": diff, "action_key": self._command_key("run_command", argv, shell, label),
        }
        outcome = "timeout" if timed_out else f"exit:{exit_code}:{_sha(_excerpt(out))}"
        return self._receipt("run_command", ok=exit_code == 0 and not timed_out, outcome=outcome, data=data,
                             artifacts=produced, wrote=produced,
                             changed=True, error="" if exit_code == 0 and not timed_out else
                             ("timed out" if timed_out else f"exit code {exit_code}"))

    def _do_start_background(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        argv, shell, label = self._command(args)
        root, refs = self._root_of(cwd), self._passthrough(args)
        with self._lock:
            proc_id = f"proc-{self._next_proc}"
            self._next_proc += 1
        window = self._writers.open()  # closed when the process has ended
        try:
            before = self._snapshot(root)
            proc = subprocess.Popen(argv, cwd=cwd, shell=shell, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=self._env, start_new_session=os.name != "nt",
                                    **hidden_window_kwargs())
        except BaseException:
            self._writers.close(window)
            raise
        tree = ProcessTree(proc)
        record = {"status": "running", "exit_code": None, "command": label, "cwd": cwd.as_uri(),
                  "program": self._program(argv, shell), "started_at": self._clock(), "stopped_by_agent": False,
                  "target_ids": list(refs), "actor_id": actor_id}
        waiter = threading.Thread(target=self._await_exit, args=(proc_id, proc, root, before, window),
                                  name=f"terminal-{proc_id}", daemon=True)
        with self._lock:
            self._procs[proc_id] = record
            self._live[proc_id] = (proc, tree, waiter)
            self._waiters[proc_id] = waiter
            self._ended[proc_id] = threading.Event()
            record["stopped_by_agent"] = self._closed  # closed between the check in `_command` and the start
        waiter.start()
        if record["stopped_by_agent"]:
            tree.terminate(force=True)
        data = {"command": label, "cwd": cwd.as_uri(), "proc_id": proc_id, "pid": proc.pid,
                "action_key": self._command_key("start_background", argv, shell, label)}
        return self._receipt("start_background", ok=True, outcome="started", data=data, changed=True)

    def _do_poll_background(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        del actor_id, cwd
        proc_id, record = self._proc(args)
        return self._receipt("poll_background", ok=True, outcome=f"{record['status']}:{record['exit_code']}",
                             data={"proc_id": proc_id, **{k: record[k] for k in ("status", "exit_code", "command")},
                                   "action_key": "poll_background"})

    def _do_stop_background(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        del actor_id, cwd
        proc_id, record = self._proc(args)
        with self._lock:
            live = self._live.get(proc_id)
            running = live is not None and record["status"] == "running"
            if running:
                record["stopped_by_agent"] = True
        if not running:
            return self._receipt("stop_background", ok=False, outcome=f"not_running:{record['status']}",
                                 error=f"{proc_id} is {record['status']}",
                                 data={"proc_id": proc_id, "status": record["status"], "action_key": "stop_background"})
        _, tree, _ = live
        tree.terminate(force=True)
        self._ended[proc_id].wait(timeout=10)
        self._report_end(proc_id)  # here, so that no other record comes between the stop and what was left
        return self._receipt("stop_background", ok=True, outcome="stopped", changed=True,
                             data={"proc_id": proc_id, "status": record["status"], "exit_code": record["exit_code"],
                                   "command": record["command"], "file_diff": record.get("file_diff", {}),
                                   "action_key": "stop_background"})

    def _do_write_file(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        del actor_id
        path = self._resolve_file(args.get("path"), cwd)
        content = args.get("content")
        if not isinstance(content, str):
            raise TypeError("write_file requires string content")
        existed = path.exists()
        if existed and not path.is_file():
            raise ValueError(f"not a file: {path.name}")
        changed = self._writers.write(path, content)
        uri = path.as_uri()
        diff = {"created": [] if existed else [uri], "modified": [uri] if existed else [], "deleted": []}
        return self._receipt("write_file", ok=True, outcome="modified" if existed else "created", changed=True,
                             data={"path": uri, "bytes": len(content.encode("utf-8")), "file_diff": diff,
                                   "action_key": f"write_file:{uri}"},
                             artifacts=(uri,), wrote=(uri,) if changed else ())  # the same content leaves nothing new

    def _do_read_file(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        del actor_id
        path = self._resolve_file(args.get("path"), cwd)
        if not path.is_file():
            raise ValueError(f"not a file: {path.name}")
        text = path.read_bytes()[: READ_CHARS * 4].decode("utf-8", errors="replace")
        uri = path.as_uri()
        return self._receipt("read_file", ok=True, outcome=f"content:{_sha(text)}",
                             data={"path": uri, "text": _excerpt(text, READ_CHARS), "action_key": f"read_file:{uri}",
                                   USED: [uri]},
                             artifacts=(uri,))

    def _do_list_files(self, actor_id: str, args: dict[str, Any], cwd: Path) -> WorldReceipt:
        del actor_id
        target = self._resolve_dir(args["path"]) if "path" in args else cwd
        entries = []
        with os.scandir(target) as it:
            for entry in sorted(it, key=lambda e: e.name)[:MAX_LIST_ENTRIES]:
                kind = "dir" if entry.is_dir(follow_symlinks=False) else "file"
                entries.append({"name": entry.name, "kind": kind,
                                "size": entry.stat(follow_symlinks=False).st_size if kind == "file" else None})
        uri = target.as_uri()
        return self._receipt("list_files", ok=True, outcome=f"entries:{_sha(json.dumps(entries))}",
                             data={"path": uri, "entries": entries, "action_key": f"list_files:{uri}"})

    # -- convenience: invoke through the substrate with a required cause --------

    def act(self, actor_id: str, action: str, args: Mapping[str, Any] | None = None, *,
            caused_by: Mapping[str, Any], target_ids: Sequence[str] = ()) -> WorldReceipt:
        """`SharedSubstrate.invoke_object` for this terminal; an action must name its cause."""
        if not isinstance(caused_by, Mapping) or not caused_by:
            raise ValueError("a terminal action requires a structured caused_by pointer")
        call = dict(args or {})
        refs = tuple(dict.fromkeys((*target_ids, *self._passthrough(call))))
        call.pop("target_ids", None)
        if action == "start_background" and refs:
            call["target_ids"] = list(refs)  # for the record of the end of the process
        return self._substrate.invoke_object(actor_id, self._spec.id, action, call,
                                             caused_by=dict(caused_by), target_ids=refs)

    def join_background(self, proc_id: str, timeout: float | None = None) -> dict[str, Any]:
        """Block until a background process has been reported (for hosts and tests; never a timer)."""
        waiter = self._waiters.get(proc_id)
        if waiter is not None:
            waiter.join(timeout=timeout)
        with self._lock:
            return dict(self._procs.get(proc_id) or {})

    def close(self) -> None:
        """Stop the command being waited for and every live background process (process trees included),
        and start none from now on. What they left is recorded as when they end by themselves."""
        with self._lock:
            self._closed = True
            foreground = list(self._foreground)
        for tree in foreground:
            tree.terminate(force=True)
        for proc_id in list(self._live):
            _, tree, waiter = self._live[proc_id]
            with self._lock:
                if self._procs.get(proc_id, {}).get("status") == "running":
                    self._procs[proc_id]["stopped_by_agent"] = True
            tree.terminate(force=True)
            waiter.join(timeout=10)
        self._unsubscribe()

    # -- exogenous exits ---------------------------------------------------------

    def _await_exit(self, proc_id: str, proc: subprocess.Popen, root: Path, before: dict[str, tuple[int, int]],
                    window: tuple[bool, int, int]) -> None:
        try:
            out, err = proc.communicate()
            diff = self._diff(before, self._snapshot(root))
        finally:
            alone, by_write_file = self._writers.close(window)
        produced = self._written_by_it(diff, alone, by_write_file)
        with self._lock:
            record = self._procs[proc_id]
            if record["status"] == "lost":  # closed while waiting
                return
            stopped = record["stopped_by_agent"]
            record.update(status="stopped" if stopped else "exited", exit_code=proc.returncode,
                          ended_at=self._clock(), file_diff=diff,
                          stdout_excerpt=_excerpt(out), stderr_excerpt=_excerpt(err))
            self._live.pop(proc_id, None)
            self._save()
            payload = {**({} if stopped else {"exogenous_kind": "bg_exit"}), "ok": stopped or proc.returncode == 0,
                       "proc_id": proc_id, "command": record["command"],
                       "cwd": record["cwd"], "exit_code": proc.returncode, "file_diff": diff,
                       "stdout_excerpt": record["stdout_excerpt"], "stderr_excerpt": record["stderr_excerpt"],
                       "started_at": record["started_at"], "ts": record["ended_at"]}
            data = {**payload, **({WROTE: list(produced)} if produced else {})}
            self._unreported[proc_id] = WorldEvent(
                seq=0, ts=record["ended_at"], kind="object.stopped" if stopped else "object.exogenous", actor_id="",
                action="", source_id=self._spec.id, uris=produced,
                target_ids=tuple(dict.fromkeys((*produced, *record.get("target_ids", ())))),
                prev_state_key=f"proc:{record['program']}", outcome_key="" if stopped else f"exit:{proc.returncode}",
                vis=(record["actor_id"],) if record["actor_id"] else self._spec.vis, payload={**payload, "data": data})
            self._ended[proc_id].set()
        # Only once the invocation that started or stopped the process is over: that thread holds the
        # substrate while it records, its start is this record's cause, and a stop reports the end itself.
        self._substrate.get_object(self._spec.id)
        self._report_end(proc_id)

    def _report_end(self, proc_id: str) -> None:
        """Record the end of a process, once, caused by the record of its start when there is one."""
        with self._lock:
            ended = self._unreported.pop(proc_id, None)
            started_by = self._procs[proc_id].get("start_event_id")
        if ended is not None:
            cause = {"kind": "event", "ref_id": started_by} if started_by else None
            self._substrate.emit_event(replace(ended, caused_by=cause))

    def _on_event(self, ev: WorldEvent) -> None:
        """Keep the id of the event that recorded the start of a background process."""
        if ev.source_id != self._spec.id or ev.action != "start_background":
            return
        data = ev.payload.get("data")
        proc_id = data.get("proc_id") if isinstance(data, Mapping) else None
        with self._lock:
            record = self._procs.get(proc_id) if isinstance(proc_id, str) else None
            if record is not None and "start_event_id" not in record:
                record["start_event_id"] = ev.event_id

    @staticmethod
    def _written_by_it(diff: Mapping[str, Sequence[str]], alone: bool, by_write_file: frozenset[str]) -> tuple[str, ...]:
        """The files of `diff` that only the process whose window it is can have created or modified."""
        if not alone:
            return ()
        return tuple(dict.fromkeys(u for u in (*diff["created"], *diff["modified"]) if u not in by_write_file))

    # -- internals ---------------------------------------------------------------

    def _resolve_dir(self, raw: Any) -> Path:
        if not isinstance(raw, (str, Path)) or not str(raw).strip():
            raise BoundaryViolationError("cwd must be a non-empty path inside the authorized roots")
        self._check_anchor(str(raw))
        path = self._substrate.resolve_uri(raw, self._space_of)
        if not path.is_dir():
            raise ValueError(f"not a directory: {path.name}")
        return path

    def _resolve_file(self, raw: Any, cwd: Path) -> Path:
        if not isinstance(raw, (str, Path)) or not str(raw).strip():
            raise BoundaryViolationError("path must be a non-empty path inside the authorized roots")
        text = str(raw)
        self._check_anchor(text)
        return self._substrate.resolve_uri(file_candidate(text, cwd), self._space_of)

    @staticmethod
    def _check_anchor(text: str) -> None:
        if text.lower().startswith("file:"):
            return  # resolve_uri owns file URIs: scheme, authority, query, fragment
        reason = anchor_violation(text)
        if reason:
            raise BoundaryViolationError(f"{reason}: {text!r}")

    def _root_of(self, path: Path) -> Path:
        for root in self._substrate.roots_of(self._space_of):
            if path == root or path.is_relative_to(root):
                return root
        raise BoundaryViolationError(f"{path} is outside the authorized roots")

    def _command(self, args: Mapping[str, Any]) -> tuple[list[str] | str, bool, str]:
        if self._closed:
            raise ValueError("the terminal is closed")
        argv = args.get("argv")
        if argv is not None:
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
                raise ValueError("argv must be a non-empty list of strings")
            return list(argv), False, subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("a command string or an argv list is required")
        return command, True, command

    @classmethod
    def _command_key(cls, op: str, argv: list[str] | str, shell: bool, label: str) -> str:
        return f"{op}:{cls._program(argv, shell)}:{_sha(label)}"

    @staticmethod
    def _program(argv: list[str] | str, shell: bool) -> str:
        first = (shlex.split(argv, posix=os.name != "nt")[:1] or [""])[0] if shell else argv[0]
        return Path(first.strip("\"'")).name.lower() or "?"

    @staticmethod
    def _timeout(raw: Any) -> float:
        if raw is None:
            return DEFAULT_TIMEOUT_S
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not 0 < raw <= MAX_TIMEOUT_S:
            raise ValueError(f"timeout_s must be in (0, {MAX_TIMEOUT_S}]")
        return float(raw)

    def _proc(self, args: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        proc_id = args.get("proc_id")
        if proc_id not in self._procs:
            raise ValueError(f"unknown background process {proc_id!r}")
        return proc_id, self._procs[proc_id]

    def _kept_files(self) -> dict[Path, tuple[str, ...]]:
        """The files the substrate and this object keep for themselves, by directory."""
        sub = self._substrate
        kept: dict[Path, tuple[str, ...]] = {}
        for path in (sub.events_log_path, sub.kernel.state_path, sub.kernel.trajectory_path,
                     sub.open_objects.state_path, self._state_path):
            if path is not None:
                real = Path(os.path.realpath(path))
                kept[real.parent] = (*kept.get(real.parent, ()), real.name)
        return kept

    def _snapshot(self, root: Path) -> dict[str, tuple[int, int]]:
        """(mtime_ns, size) per file under `root`, not following links, skipping bookkeeping directories
        and what the substrate and this object keep for themselves."""
        kept = self._kept_files()
        files: dict[str, tuple[int, int]] = {}
        stack = [root]
        while stack and len(files) < MAX_SNAPSHOT_FILES:
            current = stack.pop()
            kept_here = kept.get(current, ())
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in SKIP_DIRS:
                                stack.append(Path(entry.path))
                        elif any(entry.name in (name, f"{name}.lock") or entry.name.startswith(f".{name}.")
                                 for name in kept_here):
                            continue  # a kept file, its lock, or the temporary file it is written through
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            files[Path(entry.path).as_uri()] = (st.st_mtime_ns, st.st_size)
            except OSError:
                continue
        return files

    @staticmethod
    def _diff(before: Mapping[str, tuple[int, int]], after: Mapping[str, tuple[int, int]]) -> dict[str, list[str]]:
        created = sorted(set(after) - set(before))
        deleted = sorted(set(before) - set(after))
        modified = sorted(u for u in set(after) & set(before) if after[u] != before[u])
        return {"created": created[:MAX_DIFF_URIS], "modified": modified[:MAX_DIFF_URIS], "deleted": deleted[:MAX_DIFF_URIS]}

    @staticmethod
    def _passthrough(args: Mapping[str, Any]) -> tuple[str, ...]:
        raw = args.get("target_ids") or ()
        if isinstance(raw, str):
            raw = (raw,)
        refs = tuple(str(t).strip() for t in raw if str(t).strip())
        if any("\x00" in t for t in refs):
            raise ValueError("target_ids must not contain NUL bytes")
        return refs

    def _receipt(self, action: str, *, ok: bool, outcome: str, error: str = "", data: Mapping[str, Any] | None = None,
                 artifacts: Sequence[str] = (), changed: bool = False, wrote: Sequence[str] = ()) -> WorldReceipt:
        payload = dict(data or {})
        payload.setdefault("ts", self._clock())
        if wrote:  # the files this action created or modified
            payload[WROTE] = list(dict.fromkeys(wrote))
        return WorldReceipt(ok=ok, object_id=self._spec.id, action=action, outcome_key=outcome,
                            delta_hash=self._state_hash() if changed else "", ts=payload["ts"],
                            artifacts=tuple(dict.fromkeys(artifacts)), error=error, data=payload)

    def _state(self) -> dict[str, Any]:
        procs = {pid: {k: v for k, v in p.items()} for pid, p in self._procs.items()}
        return {"schema": SCHEMA, "procs": procs, "commands_run": self._commands_run, "next_proc": self._next_proc}

    def _state_hash(self) -> str:
        return hashlib.sha256(json.dumps(self._state(), sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def _save(self) -> None:
        if self._state_path is not None:
            with self._lock:
                atomic_write(self._state_path, json.dumps(self._state(), ensure_ascii=False, sort_keys=True, indent=1))

    def _load(self) -> None:
        assert self._state_path is not None
        raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        if raw.get("schema") != SCHEMA:
            raise ValueError(f"terminal state must have schema {SCHEMA!r}")
        self._procs = {str(k): dict(v) for k, v in raw.get("procs", {}).items()}
        for record in self._procs.values():
            if record.get("status") == "running":  # its process did not survive the restart
                record["status"] = "lost"
        self._commands_run = int(raw.get("commands_run", 0))
        self._next_proc = int(raw.get("next_proc", len(self._procs) + 1))

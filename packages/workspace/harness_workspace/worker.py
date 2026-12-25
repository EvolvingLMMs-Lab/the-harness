"""Files and bounded processes in an explicitly bound, trusted-local target."""
import difflib
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from harness.sdk import (
    BenchWorker, EpisodeCursor, Evidence, Observation, ProcessTree, Utf8Output, WORKER_METHODS,
    hidden_window_kwargs, noninteractive_environment, other_encoding, ssh as harness_ssh,
)

ENVIRONMENT = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "WINDIR", "COMSPEC",
               "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR")
# Env policy aligned with Codex shell_environment.rs: inherit the user's real toolchain/network
# environment (SSH_AUTH_SOCK, GIT_SSH, HTTP_PROXY, VIRTUAL_ENV, etc.) while scrubbing secrets
# and controller-launch isolation variables.
#
# What holds a secret is told by its name alone (`names_a_secret`): what is in it, and what it ends with. "PASS" is in PASSWORD, PASSWD
# and PASSPHRASE as well.
_ENV_SECRET_TOKENS = ("KEY", "SECRET", "TOKEN", "PASS", "CREDENTIAL", "PRIVATE", "AUTH", "COOKIE", "SESSION")
_ENV_SECRET_ENDINGS = ("_PWD", "_PAT")
# These have such a word in their name and say something else: who writes a commit, where the agent of SSH, the display and the bus of the
# desktop are, which kind of session it is.
_ENV_NO_SECRET = frozenset({
    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "SSH_AUTH_SOCK", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
    "DESKTOP_SESSION", "SESSIONNAME", "XDG_SESSION_CLASS", "XDG_SESSION_DESKTOP", "XDG_SESSION_ID", "XDG_SESSION_TYPE",
})
_ENV_CONTROLLER_EXACT = frozenset({"PYTHONPATH", "PYTHONHOME"})
_ENV_CONTROLLER_PREFIXES = ("HARNESS_",)
_GIT_SNAPSHOT_TIMEOUT = 2.0
_GIT_DIRTY_PREVIEW = 8


def names_a_secret(name: str) -> bool:
    """Whether a variable of this name is kept from the commands."""
    name = name.upper()
    return name not in _ENV_NO_SECRET and (any(token in name for token in _ENV_SECRET_TOKENS) or name.endswith(_ENV_SECRET_ENDINGS))


def target_environment(source=None, overrides=None) -> dict[str, str]:
    """Build the default child-process environment for a trusted-local workspace.

    Inherits the user's environment so developer tools (SSH, Git, proxies, virtualenvs)
    work as in their terminal, while stripping secret-bearing variables (`names_a_secret`)
    and controller Python/Harness launch variables.
    """
    raw = os.environ if source is None else source
    env = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        up = k.upper()
        if up in _ENV_CONTROLLER_EXACT or up.startswith(_ENV_CONTROLLER_PREFIXES):
            continue
        if names_a_secret(up):
            continue
        env[k] = v
    if os.name == "nt" and not any(k.upper() == "PATHEXT" for k in env):
        env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD"
    return noninteractive_environment(env, overrides=overrides)


def _local_shell() -> str:
    return "powershell" if os.name == "nt" else "/bin/sh"


def _git_snapshot(root: Path, env: dict[str, str]) -> dict | None:
    """Bounded single-call git status snapshot for the workspace root, or None outside a repo."""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v2", "--branch", "-z"],
            cwd=str(root), env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=_GIT_SNAPSHOT_TIMEOUT, **hidden_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    branch, head, ab = None, None, None
    dirty_paths = []
    # --porcelain=v2 -z: NUL-terminated records, paths verbatim (no quoting, so a path may
    # contain spaces). The path is the last space-delimited field of its record; a rename
    # (type 2) is followed by its original path as a separate NUL field, which is skipped.
    records = proc.stdout.split("\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record or record.startswith("#"):
            if record.startswith("# branch.head "):
                branch = record[14:].strip()
            elif record.startswith("# branch.oid "):
                oid = record[13:].strip()
                head = None if oid == "(initial)" else oid[:7]
            elif record.startswith("# branch.ab "):
                ab = record[12:].strip()
            continue
        if record[:2] in ("? ", "! "):
            path = record[2:]
        elif record.startswith("1 "):
            path = record.split(" ", 8)[-1]
        elif record.startswith("2 "):  # rename/copy: the original path follows as its own field
            path = record.split(" ", 9)[-1]
            index += 1
        elif record.startswith("u "):  # unmerged
            path = record.split(" ", 10)[-1]
        else:
            path = ""
        if path:
            dirty_paths.append(path)
    info = {}
    if branch:
        info["branch"] = branch
    if head:
        info["head"] = head
    if ab and ab != "+0 -0":
        info["ab"] = ab
    info["dirty"] = len(dirty_paths)
    if dirty_paths:
        info["changed"] = dirty_paths[:_GIT_DIRTY_PREVIEW]
    return info or None
OUTPUT_LIMIT = 16 * 1024 * 1024
# A new file gets the mode any program of the user's would give it (0666 less the umask), not
# the temporary file's 0600. Read once, while the worker starts: os.umask can only be read by
# setting it.
UMASK = os.umask(0o022)
os.umask(UMASK)
PROCESS_LIMIT = 64
DIFF_MAX_CHARS = 8000
DIFF_MAX_LINES = 200
DIFF_MAX_FILE_BYTES = 2 * 1024 * 1024
LINE_COUNT_MAX_BYTES = 20 * 1024 * 1024
DEFAULT_READ_LIMIT = 48000
DEFAULT_OUTPUT_LIMIT = 32000
MAX_READ_LIMIT = 256000


def create_environment(**options):
    return WorkspaceEnvironment(**options)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _count_newlines(stream, start, length):
    """Count newline bytes in stream[start:start+length] and return (count, last_byte)."""
    if length <= 0:
        return 0, b""
    stream.seek(start)
    remaining = length
    total = 0
    last = b""
    while remaining > 0:
        chunk = stream.read(min(65536, remaining))
        if not chunk:
            break
        total += chunk.count(b"\n")
        last = chunk[-1:]
        remaining -= len(chunk)
    return total, last


def _write_diff(rel_path, old_text, new_text, created):
    """Compute bounded unified diff metadata for a workspace file write."""
    new_bytes = new_text.encode("utf-8")
    new_lines = new_text.splitlines()
    rel = str(rel_path or "").replace("\\", "/")
    diff_truncated = False
    added = None
    removed = None
    raw_diff = []
    if created:
        added = len(new_lines)
        removed = 0
        if len(new_bytes) <= DIFF_MAX_FILE_BYTES:
            if new_lines:
                raw_diff = list(difflib.unified_diff(
                    [], new_lines, fromfile="/dev/null", tofile=f"b/{rel}", lineterm="", n=3))
        else:
            diff_truncated = True
    elif old_text is not None and len(new_bytes) <= DIFF_MAX_FILE_BYTES:
        old_lines = old_text.splitlines()
        raw_diff = list(difflib.unified_diff(
            old_lines, new_lines, fromfile=f"a/{rel}", tofile=f"b/{rel}", lineterm="", n=3))
        added = sum(1 for ln in raw_diff if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in raw_diff if ln.startswith("-") and not ln.startswith("---"))
    else:
        diff_truncated = True
    kept = []
    chars = 0
    for ln in raw_diff:
        if len(kept) >= DIFF_MAX_LINES or (chars + len(ln) + 1 > DIFF_MAX_CHARS and kept):
            diff_truncated = True
            break
        kept.append(ln)
        chars += len(ln) + 1
    diff_text = "\n".join(kept)
    if len(diff_text) > DIFF_MAX_CHARS:
        diff_text = diff_text[:DIFF_MAX_CHARS]
        diff_truncated = True
    meta = {
        "created": created,
        "lines": len(new_lines),
        "bytes": len(new_bytes),
        "diff": diff_text,
        "diff_truncated": diff_truncated,
    }
    if added is not None:
        meta["added"] = added
    if removed is not None:
        meta["removed"] = removed
    return meta


def _trim_utf8(raw):
    # Do not split a UTF-8 character between successive windows. Invalid bytes are
    # explicitly replaced; arbitrary binary work should use target commands.
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as error:
        if error.reason == "unexpected end of data" and error.start > 0:
            raw = raw[:error.start]
    return raw


def window(path, offset=0, limit=DEFAULT_READ_LIMIT, *, start_line=None, end_line=None, include_lines=False):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_READ_LIMIT:
        raise ValueError(f"offset must be nonnegative and limit between 1 and {MAX_READ_LIMIT} bytes")
    if start_line is not None and (type(start_line) is not int or start_line < 1):
        raise ValueError("start_line must be a positive integer")
    if end_line is not None and (type(end_line) is not int or end_line < 1):
        raise ValueError("end_line must be a positive integer")
    if start_line is not None and end_line is not None and end_line < start_line:
        raise ValueError("end_line must be greater than or equal to start_line")
    if (start_line is not None or end_line is not None) and offset != 0:
        raise ValueError("cannot combine offset with start_line or end_line")

    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if start_line is not None or end_line is not None:
            req_start = 1 if start_line is None else start_line
            if size == 0:
                line_meta = {"start_line": None, "end_line": None, "total_lines": 0} if include_lines else {}
                return {"text": "", "offset": 0, "next_offset": 0, "bytes": 0, "truncated": False, **line_meta}
            start_offset = 0
            found_start = True
            newlines_seen = 0
            last_byte = b""
            if req_start > 1:
                found_start = False
                target_nl = req_start - 1
                pos = 0
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    last_byte = chunk[-1:]
                    cnt = chunk.count(b"\n")
                    if newlines_seen + cnt >= target_nl:
                        idx = -1
                        for _ in range(target_nl - newlines_seen):
                            idx = chunk.find(b"\n", idx + 1)
                        start_offset = pos + idx + 1
                        found_start = True
                        break
                    newlines_seen += cnt
                    pos += len(chunk)
            if not found_start or start_offset >= size:
                line_meta = {}
                if include_lines:
                    total_lines = (req_start - 1) if found_start else (
                        newlines_seen + (0 if last_byte == b"\n" else 1)
                    )
                    line_meta = {"start_line": None, "end_line": None, "total_lines": total_lines}
                return {"text": "", "offset": size, "next_offset": size, "bytes": size,
                        "truncated": False, **line_meta}
            stream.seek(start_offset)
            raw = stream.read(limit)
            if end_line is not None:
                wanted_lines = end_line - req_start + 1
                nl_in_raw = raw.count(b"\n")
                if nl_in_raw >= wanted_lines:
                    idx = -1
                    for _ in range(wanted_lines):
                        idx = raw.find(b"\n", idx + 1)
                    raw = raw[:idx + 1]
                    hit_limit = False
                elif start_offset + len(raw) < size:
                    raw = _trim_utf8(raw)
                    hit_limit = True
                else:
                    hit_limit = False
            else:
                if start_offset + len(raw) < size:
                    raw = _trim_utf8(raw)
                    hit_limit = True
                else:
                    hit_limit = False
            end = start_offset + len(raw)
            line_meta = {}
            if include_lines:
                before_nl = req_start - 1
                in_nl = raw.count(b"\n")
                actual_end = req_start + max(0, in_nl - (1 if raw.endswith(b"\n") else 0))
                line_meta = {"start_line": req_start, "end_line": actual_end}
                if size <= LINE_COUNT_MAX_BYTES:
                    after_nl, after_last = _count_newlines(stream, end, max(0, size - end))
                    tail_byte = after_last if end < size else raw[-1:]
                    line_meta["total_lines"] = (before_nl + in_nl + after_nl) + (0 if tail_byte == b"\n" else 1)
            return {"text": raw.decode("utf-8", errors="replace"), "offset": start_offset,
                    "next_offset": end, "bytes": size, "truncated": hit_limit, **line_meta}

        stream.seek(offset)
        raw = stream.read(limit)
        if offset + len(raw) < size:
            raw = _trim_utf8(raw)
        end = offset + len(raw)
        line_meta = {}
        if include_lines:
            if size == 0:
                line_meta = {"start_line": None, "end_line": None, "total_lines": 0}
            elif size <= LINE_COUNT_MAX_BYTES:
                before_nl, before_last = _count_newlines(stream, 0, min(offset, size))
                in_nl = raw.count(b"\n")
                after_nl, after_last = _count_newlines(stream, end, max(0, size - end))
                last_byte = after_last if end < size else (raw[-1:] if raw else before_last)
                total_lines = (before_nl + in_nl + after_nl) + (0 if last_byte == b"\n" else 1)
                if raw:
                    actual_start = before_nl + 1
                    actual_end = actual_start + max(0, in_nl - (1 if raw.endswith(b"\n") else 0))
                else:
                    actual_start, actual_end = None, None
                line_meta = {"start_line": actual_start, "end_line": actual_end, "total_lines": total_lines}
    return {"text": raw.decode("utf-8", errors="replace"), "offset": offset,
            "next_offset": end, "bytes": size, "truncated": end < size, **line_meta}


class Process:
    """Worker-owned resource. Stop requests and observed termination are separate facts."""
    def __init__(self, command, cwd, environment, timeout, directory, evidence, identity, scope):
        self.id, self.scope = uuid.uuid4().hex, scope
        self.command, self.cwd = command, str(cwd)
        self.output = directory / (self.id + ".log")
        self.output.touch()
        self.started, self.ended = time.monotonic(), None
        self.timeout, self.reason, self.cleanup_error = timeout, None, None
        self.evidence, self.identity, self.reference = evidence, identity, None
        self.lock, self.done = threading.RLock(), threading.Event()
        if isinstance(command, str) and command:
            argv = (["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
                    if os.name == "nt" else ["/bin/sh", "-c", command])
        elif isinstance(command, list) and command and all(isinstance(x, str) for x in command):
            argv = command
        else:
            raise ValueError("command must be a nonempty argv list or shell string")
        if os.name == "nt":
            if shutil.which(argv[0], path=next((v for k, v in environment.items() if k.upper() == "PATH"), None)) is None \
                    and not Path(cwd, argv[0]).is_file():
                raise FileNotFoundError(f"there is no program {argv[0]!r}")
            argv = [sys.executable, "-I", "-S", str(Path(__file__).with_name("utf8_console.py")), *argv]
            # Python asks the system for the encoding of a pipe, not the console.
            environment = {"PYTHONIOENCODING": "utf-8", **environment}
        self._text = Utf8Output(other_encoding(environment))
        options = (hidden_window_kwargs(new_process_group=True)
                   if os.name == "nt" else {"start_new_session": True})
        self.process = subprocess.Popen(argv, cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options)
        self._process_tree = ProcessTree(self.process)
        self.reader = threading.Thread(target=self._read, name="target-output", daemon=True)
        self.reader.start()
        threading.Thread(target=self._watch, name="target-lifetime", daemon=True).start()

    def _read(self):
        try:
            with self.output.open("ab", buffering=0) as output:
                total = 0
                over = False
                while not over:
                    chunk = self.process.stdout.read1(8192)
                    over = not chunk
                    chunk = self._text.write(chunk, last=over)
                    remaining = max(0, OUTPUT_LIMIT - total)
                    self.evidence.reserve(min(len(chunk), remaining))
                    output.write(chunk[:remaining])
                    total += len(chunk)
                    if total > OUTPUT_LIMIT:
                        self.stop("output_limit")
                        break
        except OSError as error:
            self.cleanup_error = str(error)
            self.stop("output_error")
        finally:
            self.process.stdout.close()

    def _kill_group(self):
        with self.lock:
            tree, self._process_tree = self._process_tree, None
        if tree is None:
            return
        try:
            try:
                tree.terminate(force=True)
            finally:
                tree.close()
            if self.process.poll() is None:
                with self.lock:
                    self.cleanup_error = "process tree did not confirm termination"
        except (OSError, subprocess.TimeoutExpired) as error:
            with self.lock:
                self.cleanup_error = str(error)

    def stop(self, reason="cancelled"):
        with self.lock:
            if self.ended is None:
                self.reason = self.reason or reason
                self._kill_group()

    def _watch(self):
        try:
            try:
                self.process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self.stop("timeout")
                self.process.wait(timeout=5)
            self._kill_group()
            self.reader.join(5)
            if self.reader.is_alive():
                self.cleanup_error = "output pipe still open; descendant termination unconfirmed"
        except (OSError, subprocess.TimeoutExpired) as error:
            self.cleanup_error = str(error)
        finally:
            self.ended = time.monotonic()
            try:
                self.reference = self.evidence.record("process_end", self.result(), **self.identity, process_id=self.id)
            except OSError as error:
                self.cleanup_error = f"evidence incomplete: {error}"
            self.done.set()

    def result(self):
        size = self.output.stat().st_size
        return {"process_id": self.id, "scope": self.scope,
                "status": "running" if self.ended is None else "unknown" if self.process.poll() is None else self.reason or "exited",
                "exit_code": self.process.poll(), "stop_requested": self.reason,
                "cwd": self.cwd, "command": self.command, "timeout": self.timeout,
                "seconds": round((self.ended or time.monotonic()) - self.started, 3),
                "output": window(self.output, max(0, size - 6000), 6000), "output_file": str(self.output),
                "cleanup": {"scope": "process_group" if os.name != "nt" else "best_effort_tree",
                            "error": self.cleanup_error}, "evidence": self.reference}


class WorkspaceEnvironment(BenchWorker):
    name = "project-workspace"
    methods = (*WORKER_METHODS, "process", "cancel", "release", "rebind")
    managed_control_calls = frozenset({"tick", "cancel", "release", "rebind"})
    program_control_calls = frozenset({"tick", "cancel"})
    VIEWS = ()

    def __init__(self, folder=None, artifacts=None, environment=None, ssh=None, ssh_client=None, project=True):
        """`project` false: the folder is only where commands are executed. Then no state of a repository is told, and the
        records may be in it, as they are when it is the home folder or a whole disk."""
        self.project = project
        self.ssh_spec = dict(ssh) if isinstance(ssh, dict) else None
        self.ssh_client = None
        self._owns_ssh_client = ssh_client is None
        self.remote_root = None
        self._remote_os = platform.system()
        self._remote_procs = set()
        if self.ssh_spec is not None:
            self.backend = "remote-ssh"
            self.root = None
            self.remote_root = str(self.ssh_spec.get("folder") or "~")
            self.ssh_client = (ssh_client if ssh_client is not None
                               else harness_ssh.SshClient(self.ssh_spec["target"], self.ssh_spec.get("port")))
            if ssh_client is not None and self.ssh_spec.get("os") and self.ssh_spec.get("folder"):
                self._remote_os = str(self.ssh_spec["os"])
            else:
                info = self.ssh_client.call("probe", {"path": self.remote_root}, retry_on_disconnect=False)
                if not info.get("path_exists") or not info.get("path_is_dir"):
                    if self._owns_ssh_client:
                        self.ssh_client.close()
                    raise ValueError(f"remote directory does not exist: {self.remote_root}")
                self.remote_root = str(info.get("path") or self.remote_root)
                self._remote_os = str(info.get("os") or "Linux")
            self.artifacts = Path(artifacts or tempfile.mkdtemp(prefix="harness-artifacts-")).resolve()
            self.artifacts.mkdir(parents=True, exist_ok=True)
            self.evidence = Evidence(self.artifacts / "evidence")
            self.environment = dict(environment or {})
        else:
            if not folder:
                raise ValueError("folder must be an existing directory")
            self.backend = "trusted-local"
            self.root = Path(folder).expanduser().resolve(strict=True)
            if not self.root.is_dir():
                raise ValueError("folder must be an existing directory")
            self.artifacts = Path(artifacts or tempfile.mkdtemp(prefix="harness-artifacts-")).resolve()
            if project and self.artifacts.is_relative_to(self.root):
                raise ValueError("run evidence must be outside the target project")
            self.artifacts.mkdir(parents=True, exist_ok=True)
            self.evidence = Evidence(self.artifacts / "evidence")
            self.environment = target_environment(os.environ, environment)
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in self.environment.items()):
            raise ValueError("target environment keys and values must be strings")
        self.processes, self.lock = {}, threading.RLock()
        self._cursor = EpisodeCursor()
        self._git_info = None

    def reset(self, task, seed):
        if task != "free":
            raise ValueError("project tasks use free")
        self._release_processes()
        self.processes = {}
        self._remote_procs = set()
        self._cursor = EpisodeCursor()
        self._cursor.start(uuid.uuid4().hex)
        self.new_outcome()
        self._git_info = None if self.ssh_spec or not self.project else _git_snapshot(self.root, self.environment)
        msg = (f"Work in the remote SSH target {self.ssh_spec['target']}:{self.remote_root}."
               if self.ssh_spec else "Work in the bound target.")
        return Observation(self._cursor.episode_id, 0, msg, self._state(), {})

    def _state(self):
        if self.ssh_spec is not None:
            return {"step": self._cursor.step, "ended": False, "root": self.remote_root,
                    "platform": self._remote_os, "shell": "/bin/sh", "backend": "remote-ssh",
                    "ssh_target": self.ssh_spec["target"],
                    "processes": {pid: "running" for pid in list(self._remote_procs)}}
        state = {"step": self._cursor.step, "ended": False, "root": str(self.root),
                 "platform": platform.system(), "shell": _local_shell(), "backend": "trusted-local",
                 "processes": {k: p.result()["status"] for k, p in self.processes.items() if not p.done.is_set()}}
        if self._git_info:
            state["git"] = self._git_info
        return state

    def _call_profile(self):
        return {"name": self.name, "kind": "workspace", "step_seconds": None,
                "episode_id": self._cursor.episode_id,
                "root": self.remote_root if self.ssh_spec else str(self.root),
                "backend": self.backend,
                **({"ssh_target": self.ssh_spec["target"]} if self.ssh_spec else {}),
                "action_ids": True, "environment_keys": sorted(self.environment), "artifacts": str(self.artifacts),
                "limits": {"processes": PROCESS_LIMIT, "output_bytes_per_process": OUTPUT_LIMIT,
                           "evidence_bytes": self.evidence.limit},
                "toolchain": "remote target login PATH over SSH; no controller PYTHONPATH" if self.ssh_spec
                             else "target PATH and explicit per-command env; no controller PYTHONPATH"}

    def _ended(self):
        return False

    def _evaluate(self):
        return {"success": None, "reward": None, "process_score": None, "steps": self._cursor.step,
                "reason": "Task acceptance is independent of process termination."}

    def _screenshot(self):
        return {}

    def path(self, value):
        path = (self.root / value).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("file path leaves the bound target")
        return path

    def _call_tick(self, episode_id, step, command, cameras=None, action_id=None, execution_id=None):
        with self.lock:
            self.tick_begins(episode_id, step)
            identity = {"episode_id": episode_id, "step": step, "action_id": action_id}
            self.evidence.record("request", command, **identity)
            try:
                result = self._operate(command, identity)
            except (OSError, ValueError, KeyError, TypeError) as error:
                result = {"status": "error", "error": type(error).__name__, "message": str(error)}
            self._cursor.advance()
            try:
                reference = self.evidence.record("result", result, **identity)
            except OSError:
                # The action may have happened. Invalidate, do not retry from the old cursor.
                self._cursor.invalidate()
                raise
            return {"executed": True, "action_id": action_id, "state": self._state(),
                    "result": result, "evidence": reference,
                    "shield": {"verdict": "PASS", "command": command, "reasons": []}}

    def _operate_ssh(self, command, identity):
        op = command["type"]
        if op == "read":
            params = {
                "root": self.remote_root, "path": command["path"],
                "offset": command.get("offset", 0), "limit": command.get("limit", DEFAULT_READ_LIMIT),
            }
            if command.get("start_line") is not None:
                params["start_line"] = command["start_line"]
            if command.get("end_line") is not None:
                params["end_line"] = command["end_line"]
            return self.ssh_client.call("read", params)
        if op == "write":
            return self.ssh_client.call("write", {
                "root": self.remote_root, "path": command["path"],
                "text": command["text"], "expected": command.get("expected"),
            })
        if op in ("run", "start"):
            seconds = float(command.get("timeout", 120))
            if not math.isfinite(seconds) or not 0 < seconds <= 3600:
                raise ValueError("timeout must be between 0 and 3600 seconds")
            res = self.ssh_client.call("proc_start", {
                "root": self.remote_root,
                "command": command["command"],
                "cwd": command.get("cwd", "."),
                "timeout": seconds,
                "env": {**self.environment, **(command.get("env") or {})},
                "scope": "task" if op == "start" else "execution",
            }, timeout=max(30.0, min(seconds + 15.0, 120.0)), retry_on_disconnect=False)
            pid = res.get("process_id")
            if pid and not res.get("ready"):
                self._remote_procs.add(pid)
            return res
        pid = command["process_id"]
        if op == "output":
            return self.ssh_client.call("proc_output", {
                "process_id": pid, "offset": command.get("offset", 0),
                "limit": command.get("limit", DEFAULT_OUTPUT_LIMIT),
            })
        if op == "cancel":
            res = self.ssh_client.call("proc_cancel", {"process_id": pid, "reason": "cancelled"})
            self._remote_procs.discard(pid)
            return res
        if op == "status":
            res = self.ssh_client.call("proc_poll", {"process_id": pid})
            if res.get("ready"):
                self._remote_procs.discard(pid)
            return res
        raise ValueError(f"unknown operation {op}")

    def _operate(self, command, identity):
        if self.ssh_client is not None:
            return self._operate_ssh(command, identity)
        op = command["type"]
        if op == "read":
            path = self.path(command["path"])
            return {**window(path, command.get("offset", 0), command.get("limit", DEFAULT_READ_LIMIT),
                             start_line=command.get("start_line"), end_line=command.get("end_line"),
                             include_lines=True),
                    "sha256": digest(path)}
        if op == "write":
            path = self.path(command["path"])
            existed = path.exists()
            actual = digest(path) if existed else None
            if actual != command.get("expected"):
                return {"status": "error", "error": "conflict", "conflict": True,
                        "message": "file changed; read before replacing", "sha256": actual}
            old_text = None
            if existed:
                try:
                    if path.stat().st_size <= DIFF_MAX_FILE_BYTES:
                        old_text = path.read_bytes().decode("utf-8", errors="replace")
                except OSError:
                    old_text = None
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(command["text"].encode("utf-8"))
            try:
                os.chmod(temporary, path.stat().st_mode if existed else 0o666 & ~UMASK)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            meta = _write_diff(command.get("path"), old_text, command["text"], created=not existed)
            return {"path": str(path), "sha256": digest(path), **meta}
        if op in ("run", "start"):
            seconds = float(command.get("timeout", 120))
            if not math.isfinite(seconds) or not 0 < seconds <= 3600:
                raise ValueError("timeout must be between 0 and 3600 seconds")
            if sum(not p.done.is_set() for p in self.processes.values()) >= PROCESS_LIMIT:
                raise ValueError("task process limit reached")
            process = Process(command["command"], self.path(command.get("cwd", ".")),
                              {**self.environment, **(command.get("env") or {})}, seconds,
                              self.artifacts, self.evidence, identity, "task" if op == "start" else "execution")
            self.processes[process.id] = process
            return process.result()
        process = self.processes[command["process_id"]]
        if op == "output":
            return window(process.output, command.get("offset", 0), command.get("limit", DEFAULT_OUTPUT_LIMIT))
        if op == "cancel":
            process.stop()
            process.done.wait(5)
        elif op != "status":
            raise ValueError(f"unknown operation {op}")
        return process.result()

    def _call_process(self, episode_id, process_id):
        self._check_episode(episode_id)
        if self.ssh_client is not None:
            res = self.ssh_client.call("proc_poll", {"process_id": process_id})
            if res.get("ready"):
                self._remote_procs.discard(process_id)
                ref = self.evidence.record("process_end", res, episode_id=episode_id, process_id=process_id)
                res["evidence"] = ref
            return res
        process = self.processes[process_id]
        return {**process.result(), "ready": process.done.is_set()}

    def _call_cancel(self, episode_id, process_id, reason="cancelled"):
        self._check_episode(episode_id)
        self.evidence.record("stop_requested", {"process_id": process_id, "reason": reason}, episode_id=episode_id)
        if self.ssh_client is not None:
            res = self.ssh_client.call("proc_cancel", {"process_id": process_id, "reason": reason})
            self._remote_procs.discard(process_id)
            return res
        process = self.processes[process_id]
        process.stop("cancelled")
        process.done.wait(5)
        return process.result()

    def _release_processes(self):
        if self.ssh_client is not None:
            if self._remote_procs:
                try:
                    res = self.ssh_client.call("proc_release", {"ids": list(self._remote_procs)}, timeout=12.0,
                                               retry_on_disconnect=False)
                    self._remote_procs.clear()
                    return res.get("processes") or {}
                except Exception:
                    self._remote_procs.clear()
            return {}
        for process in self.processes.values():
            process.stop("session_closed")
        deadline = time.monotonic() + 10
        for process in self.processes.values():
            process.done.wait(max(0, deadline - time.monotonic()))
        return {k: p.result() for k, p in self.processes.items()}

    def _call_rebind(self, artifacts):
        """Rebind a warm worker to a new run's artifacts directory without dropping its
        persistent SSH bridge; releases any remaining processes and resets the episode cursor."""
        with self.lock:
            self._release_processes()
            self.processes = {}
            self._remote_procs = set()
            self._cursor = EpisodeCursor()
            new_artifacts = Path(artifacts).resolve()
            if self.root is not None and new_artifacts.is_relative_to(self.root):
                raise ValueError("run evidence must be outside the target project")
            new_artifacts.mkdir(parents=True, exist_ok=True)
            self.artifacts = new_artifacts
            self.evidence = Evidence(self.artifacts / "evidence")
            return {"artifacts": str(self.artifacts), "backend": self.backend,
                    "root": self.remote_root if self.ssh_spec else str(self.root)}

    def _call_release(self, episode_id):
        self._check_episode(episode_id)
        procs = self._release_processes()
        return {"processes": procs}

    def close(self):
        self._release_processes()
        if self.ssh_client is not None and self._owns_ssh_client:
            self.ssh_client.close()

"""What a program does on the machine it runs on, under the user's approvals.

A program of the model runs on the user's machine: it reads what the user can read. Three
kinds of step beyond its own folder go by the user's settings (approvals.programs and
approvals.rules; runtime/safety/approval.py holds the levels and the asking):

  command   it starts a process (the key of a rule and of "once": the program's name)
  network   it connects to a host that is not one of the environment's own services (the host)
  write     it creates, changes or moves a file outside its folder and the temporary
            directory (the folder written in)

Two are sensitive steps (approval.SENSITIVE), which always wait for the user and are refused
where nobody can answer: opening a file that holds credentials, and deleting outside its
folder, by itself or with a command it runs (one that names such a file, or a delete command
given a path outside its folder).

In the kernel an audit hook sees each such step before it happens and asks the conversation
(install); there Programs decides: never refuses, allow lets it through, ask_each asks
every time, ask_once_session once per conversation and key. Where nobody can be asked (a
run without a user) and the level asks, the step is refused with the reason: it never
waits and is never allowed silently. A user who skips confirmations (their physical-input
level is allow) is not asked; never still refuses. Every decision is a record of the
trace (program_permission).

Isolation (runtime/safety/isolation.py) is the stricter setting of evaluations: there
programs reach only the installation, the source and the services, and nothing is asked.
"""

from fnmatch import fnmatchcase
import os
from pathlib import Path, PureWindowsPath
import sys
import threading

from harness.paths import data
from harness.runtime.safety.approval import LEVELS

ACTIONS = ("command", "network", "write")
DEFAULT_LEVEL = "allow"
# Folders and files that hold credentials, by name.
_CREDENTIAL_FOLDERS = frozenset((".ssh", ".aws", ".gnupg", ".kube", ".azure"))
_CREDENTIAL_FILES = frozenset((".env", ".netrc", ".git-credentials", ".harness_env", ".pypirc", ".npmrc", "id_rsa",
                               "id_ed25519", "id_ecdsa", ".credentials.json"))
# Files that hold credentials by the folder they are in: (folder, file), tools' sign-ins.
_CREDENTIAL_PLACES = frozenset(((".codex", "auth.json"), ("gh", "hosts.yml"), (".docker", "config.json")))
_PROCESS_EVENTS = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile",
                   "pty.spawn")
_DELETES = ("os.remove", "os.rmdir", "shutil.rmtree")
# Commands that delete the paths they are given.
_DELETERS = frozenset(("rm", "rmdir", "unlink", "shred", "del", "erase", "rd", "remove-item"))


def _strip_win_extended(path: str) -> str:
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def credentials(path: str) -> bool:
    """Whether `path` is a file that holds credentials, by the names such files have, or
    the harness's own config.toml (its [keys]). Both separators part it on every system:
    PowerShell takes a backslash on Linux and macOS too."""
    clean = _strip_win_extended(str(path))
    parts = PureWindowsPath(clean).parts
    name = parts[-1].lower() if parts else ""
    return (name in _CREDENTIAL_FILES or name.startswith(".env.")
            or any(part.lower() in _CREDENTIAL_FOLDERS for part in parts)
            or len(parts) > 1 and (parts[-2].lower(), name) in _CREDENTIAL_PLACES
            or (name == "config.toml"
                and os.path.normcase(_strip_win_extended(os.path.realpath(clean)))
                == os.path.normcase(_strip_win_extended(os.path.realpath(data() / "config.toml")))))


def level_of(policy: dict, action: str, key: str) -> str:
    """The level of approval.LEVELS for a step: the first rule of `policy` ({"programs":
    level, "rules": [{level, action, match}]}) whose action is this one and whose match
    (a glob, without case) fits `key`; else the policy's level, else DEFAULT_LEVEL."""
    for rule in policy.get("rules") or ():
        if rule.get("action") == action and fnmatchcase(key.lower(), str(rule.get("match") or "*").lower()):
            return rule["level"]
    return policy.get("programs") or DEFAULT_LEVEL


def rules(value) -> list:
    """approvals.rules as kept: each {"level": one of LEVELS, "action": one of ACTIONS,
    "match": a glob on the program's name, the host or the folder}."""
    kept = []
    for row in value:
        if not isinstance(row, dict) or set(row) != {"level", "action", "match"}:
            raise ValueError("a rule is {level, action, match}")
        if row["level"] not in LEVELS:
            raise ValueError(f"a rule's level is one of {', '.join(LEVELS)}")
        if row["action"] not in ACTIONS:
            raise ValueError(f"a rule's action is one of {', '.join(ACTIONS)}")
        match = str(row["match"]).strip()
        if not match or len(match) > 200:
            raise ValueError("a rule's match is a glob of 1 to 200 characters: a program's name, a host or a folder")
        kept.append({"level": row["level"], "action": row["action"], "match": match})
    return kept


class Programs:
    """The steps of one conversation's programs on the machine (TaskRun.programs)."""

    def __init__(self, conversation):
        self.conversation = conversation
        self.granted = set()
        self._lock = threading.Lock()

    def handle(self, request: dict) -> dict:
        """Answer the kernel's question about one step: {"value": "session" (it need not
        ask again for this action and key) or "once"} or {"error": why it may not}."""
        conversation, trace = self.conversation, self.conversation.trace
        action, key, what = str(request.get("action")), str(request.get("key") or ""), str(request.get("what") or "")
        sensitive = request.get("sensitive")
        runtime = conversation.config.runtime
        policy = runtime.get("approvals") or {}
        level = "ask_each" if sensitive else level_of(policy, action, key)
        skips = (runtime.get("physical") or {}).get("level") == "allow" and not sensitive
        target = {"command": f"run the command {what}", "network": f"connect to {what}",
                  "write": f"write {what}"}.get(action, what) if not sensitive else what

        def decided(allowed, why="", asked=False):
            trace.emit("program_permission", action=action, key=key, what=what[:300], level=level, allowed=allowed,
                       asked=asked, **({"sensitive": sensitive} if sensitive else {}), **({"reason": why} if why else {}))
            if not allowed:
                return {"error": why}
            return {"value": "session" if level in ("allow", "ask_once_session") and not sensitive else "once"}

        if level == "never":
            return decided(False, f"the user's settings never allow a program to {target} (approvals). Go on "
                                  "without it and say what you could not do.")
        if callable(getattr(conversation, "approval_handler", None)) and (action in ("command", "write") or sensitive):
            # Resident / host-mediated conversations route every process execution, file write,
            # deletion, and credential read through the host's canonical safety & mode pipeline
            # (Life._mediate_approval -> safety.check + safety.in_mode), returning "once" so
            # live `/mode` switches take effect immediately without restarting the kernel.
            with self._lock:
                granted = (action, key) in self.granted
            host_req: dict = {"target": what}
            if action == "command":
                host_req.update(kind="execute", command=what)
                if sensitive:
                    host_req["sensitive"] = sensitive
            elif action == "write" and sensitive == "deleting":
                host_req.update(kind="delete", path=key, sensitive="deleting")
            elif action == "write":
                host_req.update(kind="edit", path=what)
                if sensitive:
                    host_req["sensitive"] = sensitive
            elif sensitive == "credentials":
                host_req.update(kind="read", path=key, sensitive="credentials")
            else:
                host_req.update(kind=str(sensitive or action or "program"), sensitive=sensitive or "program")
            if not host_req.get("sensitive") and level in ("ask_each", "ask_once_session") and not granted:
                host_req["sensitive"] = "program"
            with conversation._condition:
                kernel_now, rev = conversation.kernel, conversation._revision
            still_current = lambda: (
                conversation.kernel is kernel_now
                and conversation._revision == rev
                and not conversation._pause
                and not conversation._closing
            )
            accepted, reason = conversation._await_host_decision(host_req, still_current)
            if not accepted:
                why = reason or f"the program is not allowed to {target}"
                trace.emit("program_permission", action=action, key=key, what=what[:300], level=level,
                           allowed=False, asked=True, **({"sensitive": sensitive} if sensitive else {}),
                           reason=why)
                return {"error": why}
            if level == "ask_once_session" and not sensitive:
                with self._lock:
                    self.granted.add((action, key))
            trace.emit("program_permission", action=action, key=key, what=what[:300], level=level,
                       allowed=True, asked=True, **({"sensitive": sensitive} if sensitive else {}))
            return {"value": "once"}
        with self._lock:
            granted = (action, key) in self.granted
        if skips or level == "allow" or level == "ask_once_session" and granted:
            return decided(True)
        if not conversation.interactive:
            return decided(False, f"the user's settings ask before a program may {target} (approvals), and nobody "
                                  "can be asked in this run. Go on without it and say what you could not do.")
        accepted, reason = conversation._ask_user(sensitive or "program", target, action=action)
        if not accepted:
            return decided(False, f"the user did not allow the program to {target}" + (f": {reason}" if reason else "")
                           + ". Go on without it and say what you could not do.", asked=True)
        if level == "ask_once_session":
            with self._lock:
                self.granted.add((action, key))
        return decided(True, asked=True)


def install(allowed: set, writable: list, ask, sending=(), *, check_local_writes: bool = False,
            internal_writable=None) -> None:
    """In the kernel: before a program starts a process, connects to a host outside
    `allowed` ((host, port) of the environment's services), changes a file outside
    `writable` (or any file when `check_local_writes` is True, except `internal_writable`),
    or opens a file of credentials, ask the conversation: `ask(action=, key=,
    what=, sensitive=)` gives "session" or "once", None when the question was interrupted,
    and raises ValueError with the reason when the step may not be. The harness's own
    threads (those alive now: they serve the answers) are not asked. `sending`: globs of
    command lines the environment declares as sending (git push, publishing): such a
    command is the sensitive step "sending", which always waits for the user."""
    sending = tuple(str(pattern).lower() for pattern in sending or ())
    import socket

    own = frozenset(thread.ident for thread in threading.enumerate())
    asking = threading.local()
    granted, names = set(), {}
    addresses = {}

    def real(path) -> str:
        return os.path.normcase(_strip_win_extended(os.path.realpath(os.fsdecode(path))))

    roots = () if check_local_writes else tuple(dict.fromkeys(real(path) for path in writable))

    def resolve():
        for host, port in allowed:
            try:
                infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except OSError:
                continue
            for info in infos:
                addresses.setdefault(info[4][0], set()).add(port)

    asking.busy = True
    try:
        resolve()
    finally:
        asking.busy = False

    def decide(action, key, what, sensitive=None):
        if getattr(asking, "busy", False) or threading.get_ident() in own:
            return
        if sensitive is None and (action, key) in granted:
            return
        asking.busy = True
        try:
            answer = ask(action=action, key=key, what=what, **({"sensitive": sensitive} if sensitive else {}))
        except (ValueError, RuntimeError) as error:
            raise PermissionError(str(error)) from None
        finally:
            asking.busy = False
        if answer is None:
            raise PermissionError("the question whether this step is allowed was interrupted")
        if answer == "session":
            granted.add((action, key))

    def outside(path) -> str | None:
        if isinstance(path, int) or path is None:
            return None
        resolved = real(path)
        if "__pycache__" in resolved.split(os.sep):
            return None   # the interpreter's own compiled modules
        extra_roots = ()
        if callable(internal_writable):
            try:
                extra_roots = tuple(real(p) for p in (internal_writable() or ()) if p)
            except Exception:
                extra_roots = ()
        all_roots = roots + extra_roots
        return None if any(resolved == root or resolved.startswith(root.rstrip(os.sep) + os.sep)
                           for root in all_roots) else resolved

    def touches(line, cwd) -> str | None:
        """The sensitive step a command line is: "credentials" when it names a file of
        credentials, "deleting" when a delete command in it is given a path outside the
        folder; else None."""
        deleting = False
        for word in line.replace("=", " ").split():
            word = os.path.expanduser(word.strip("\"'"))
            if credentials(word):
                return "credentials"
            if word in (";", "&&", "||", "|", "&"):
                deleting = False
            elif os.path.basename(word).lower().removesuffix(".exe") in _DELETERS:
                deleting = True
            elif deleting and not word.startswith("-") and outside(os.path.join(cwd, word)):
                return "deleting"
        return None

    def command(event, args):
        if event == "os.system":
            line = os.fsdecode(args[0])
        elif event == "subprocess.Popen":
            line = args[1] if isinstance(args[1], (str, bytes)) else " ".join(map(os.fsdecode, args[1] or [args[0]]))
            line = os.fsdecode(line)
        else:
            # (os.exec: path, args; os.spawn: mode, path, args; os.posix_spawn: path, argv; os.startfile: path)
            exe = os.fsdecode(next((part for part in args if isinstance(part, (str, bytes, os.PathLike))), ""))
            argv = next(
                (part for part in args
                 if isinstance(part, (list, tuple)) and part
                 and all(isinstance(x, (str, bytes, os.PathLike)) for x in part)),
                None,
            )
            if argv is not None:
                decoded = [os.fsdecode(x) for x in argv]
                line = " ".join([exe, *decoded[1:]] if exe else decoded)
            else:
                line = exe
        first = line.split()[0] if line.split() else ""
        name = os.path.basename(first.strip("\"'")).lower()
        words = " ".join([name.removesuffix(".exe"), *line.split()[1:]]).lower()
        if any(fnmatchcase(words, pattern) for pattern in sending):
            decide("command", name.removesuffix(".exe"), line[:300], "sending")
            return
        cwd = os.fsdecode(args[2]) if event == "subprocess.Popen" and args[2] else os.getcwd()
        decide("command", name.removesuffix(".exe"), line[:300], touches(line, cwd))

    def hook(event, args):
        if event == "socket.getaddrinfo":
            if isinstance(args[0], str):
                asking.name = args[0]   # the name the next addresses of this thread stand for
        elif event == "socket.connect":
            address = args[1]
            if not (isinstance(address, tuple) and len(address) >= 2):
                return   # a local socket
            host, port = str(address[0]), address[1]
            if port in addresses.get(host, ()):
                return
            name = names.setdefault(host, getattr(asking, "name", None) or host)
            decide("network", name, f"{name}:{port}")
        elif event.startswith(_PROCESS_EVENTS):
            command(event, args)
        elif event in ("tempfile.mkdtemp", "tempfile.mkstemp"):
            # Intercept before tempfile's `try: os.mkdir/os.open except PermissionError:` loop:
            # on Windows, Python's stdlib treats PermissionError on an existing writable parent dir
            # as a name collision and retries TMP_MAX (10,000) times. Failing here aborts on try #1;
            # approving stores a one-shot exact-path token so the immediate os.mkdir/os.open does not
            # double-ask.
            path = args[0] if args else None
            beyond = outside(path) if isinstance(path, (str, bytes, os.PathLike)) else None
            asking.temp_allowed = None
            if beyond is not None and not getattr(asking, "busy", False) and threading.get_ident() not in own:
                decide("write", os.path.dirname(beyond), beyond)
                asking.temp_allowed = beyond
        elif event == "open":
            path, mode, flags = args
            if isinstance(path, int) or path is None:
                return
            writes = ((isinstance(mode, str) and any(c in mode for c in "wax+"))
                      or (isinstance(flags, int) and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT
                                                                   | os.O_APPEND | os.O_TRUNC))))
            raw_path = os.fsdecode(path)
            resolved_path = real(path)
            if credentials(raw_path) or credentials(resolved_path):
                decide("read", resolved_path, f"open {raw_path}, which holds credentials", "credentials")
            elif writes:
                beyond = outside(path)
                if beyond is not None:
                    if getattr(asking, "temp_allowed", None) == beyond:
                        asking.temp_allowed = None
                    else:
                        decide("write", os.path.dirname(beyond), beyond)
        elif event in _DELETES:
            beyond = outside(args[0])
            if beyond is not None:
                decide("write", beyond, f"delete {beyond}", "deleting")
        elif event in ("os.mkdir", "os.rename", "os.link", "os.symlink", "os.truncate", "os.chmod", "os.chown"):
            for path in args[:2] if event in ("os.rename", "os.link", "os.symlink") else args[:1]:
                beyond = outside(path) if isinstance(path, (str, bytes, os.PathLike)) else None
                if beyond is not None:
                    if event == "os.mkdir" and getattr(asking, "temp_allowed", None) == beyond:
                        asking.temp_allowed = None
                    else:
                        decide("write", os.path.dirname(beyond), beyond)

    sys.addaudithook(hook)

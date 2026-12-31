"""The session host: one local process per user that runs the conversations of every
frontend, so a session outlives the window or terminal that started it.

The terminal chat (`harness`, its /sessions and /host), `harness run`, the app and the
Python API are its clients: they find it through DATA/host/host.json (its port, process and
session key; readable by the user only), start it when it does not run (`python -m
harness.host.server`, in a process of its own that no terminal owns) and drive its
sessions with its HTTP API (host/http.py) through RemoteConversation (host/client.py). The
host is the assistant's server (host/tasks.py) with the sessions as a tree
(host/sessions.py) and these routes:

  GET  /api/host                         its process, version, how long it has been idle
  POST /api/host/stop                    {force}: exit (force: end the open sessions first)
  GET  /api/sessions?all=1&limit=N       the open sessions; all: also those that ended

It listens on 127.0.0.1 only, with a new session key each time it starts, and exits
once no session is open and no client has asked for anything for HARNESS_HOST_IDLE
seconds (30 minutes). Every session it starts is appended to DATA/host/sessions.jsonl,
so the sessions that ended are listed after it exits.

    from harness.host import Host
    host = Host.connect()
    for session in host.sessions():
        print(session.id, session.status, [agent["id"] for agent in session.agents()])
    host.sessions()[0].overlay()        # its timeline on top of the screen
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time
from urllib.error import URLError
from urllib.parse import quote

from ..core.procs import file_lock, responsible_process_path, start_detached
from ..core.wait import wait_until
from ..interpreter import python_launch
from ..paths import PACKAGE, data, python_path
from .. import channel
from ..problems import Problem, from_log, read_tail
from .client import RemoteConversation, RemoteError, _call, _fetch, _get, _request

IDLE_ENV = "HARNESS_HOST_IDLE"
PORT_ENV = "HARNESS_HOST_PORT"
PARTICIPANT_TOKEN_ENV = "HARNESS_PARTICIPANT_TOKEN"
HOST_URL_ENV = "HARNESS_HOST_URL"
# Seconds without an open session or a client's request before the host exits.
IDLE_SECONDS = 30 * 60
# The port it takes when it is free (the app's; each channel has its own), else any free one.
PORT = channel.port(8780)
# Seconds a client waits for a host it started.
START_SECONDS = 60.0
# The layout of DATA this code reads and writes (DATA/version.json): raised when a change
# makes an older harness misread the folder, which then says so instead of going on.
DATA_FORMAT = 1


def folder(base: Path | None = None) -> Path:
    """DATA/host: the host's address file, its index of sessions and the start lock."""
    return Path(base or data()) / "host"


def address_file(base: Path | None = None) -> Path:
    return folder(base) / "host.json"


def index_file(base: Path | None = None) -> Path:
    return folder(base) / "sessions.jsonl"


def failure_file(base: Path | None = None) -> Path:
    """DATA/host/failed.json: why the host's process last ended while starting (server.main)."""
    return folder(base) / "failed.json"


def stamp_file(base: Path | None = None) -> Path:
    return Path(base or data()) / "version.json"


def check_data(base: Path | None = None) -> None:
    """Refuse a data folder that a newer harness wrote in a layout this one does not know:
    going on would misread it, or stop the newer one's host to start this one."""
    from .. import __version__

    path = stamp_file(base)
    try:
        stamp = json.loads(path.read_text(encoding="utf-8"))
        newer = int(stamp.get("format") or 0) > DATA_FORMAT
    except (OSError, ValueError, TypeError, AttributeError):
        return
    if newer:
        raise Problem(f"the data folder {path.parent} was last used by a newer The Harness "
                      f"({stamp.get('version') or 'unknown version'}); this one is {__version__} and cannot read it",
                      "use the newer one (its the-harness command, or the desktop app), or update this one: the-harness update",
                      code="data_newer")


def mark_data(base: Path | None = None) -> None:
    """Say in DATA that this harness uses it (check_data of an older one reads it)."""
    from .. import __version__
    from ..core import atomic_write

    path = stamp_file(base)
    row = {"format": DATA_FORMAT, "version": __version__}
    try:
        if json.loads(path.read_text(encoding="utf-8")) == row:
            return
    except (OSError, ValueError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(row))


def idle_seconds() -> float:
    return float(os.environ.get(IDLE_ENV) or IDLE_SECONDS)


def identity() -> dict:
    """What tells this harness's code from another's: a host started by other code (another
    version, another checkout) is replaced when nothing runs in it."""
    from .. import __version__

    return {"version": __version__, "source": str(PACKAGE)}


def installed_packages(directory: Path | None = None) -> list[str]:
    """The user's enabled packages as a host starting now loads them ("name version folder",
    in name order). A host reports the ones it loaded (`packages` of GET /api/host), so a
    client finds a host that predates an install, a removal or an update (_same_packages). A
    trusted project's packages are left out: they follow a client's working directory."""
    from ..packages import Packages

    listed = Packages(directory).user().packages
    return [f"{name} {record.version} {record.path}" for name, record in sorted(listed.items()) if record.enabled]


def read_address(base: Path | None = None) -> dict | None:
    try:
        return json.loads(address_file(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def explicit_connection_configured(*, url: str | None = None, token: str | None = None) -> bool:
    """True when an explicit participant token or custom host URL was passed or configured in env."""
    return bool(
        (url is not None and str(url).strip())
        or (token is not None and str(token).strip())
        or (os.environ.get(HOST_URL_ENV) or "").strip()
        or (os.environ.get(PARTICIPANT_TOKEN_ENV) or "").strip()
    )


class Session:
    """A session as the host listed it: its row's fields as attributes (id, title,
    frontend, status, waiting, live, directory) and the calls on it."""

    def __init__(self, host: "Host", row: dict):
        self.host = host
        self.row = row
        for key in ("id", "title", "frontend", "status", "waiting", "live", "directory", "created", "kind",
                    "project", "metadata", "capabilities"):
            setattr(self, key, row.get(key))

    def agents(self) -> list[dict]:
        """Its agents in tree order: id, parent, depth, run, status, waiting, directory."""
        return list(self.row.get("agents") or [])

    def conversation(self, agent: str = "main") -> RemoteConversation:
        """One of its agents, to drive and follow (host/client.py)."""
        return self.host.conversation(self.id if agent == "main" else f"{self.id}/{agent}")

    def stop(self, agent: str | None = None) -> None:
        self.host.stop_session(self.id, agent)

    def diff(self) -> dict:
        """Read the project's current diff through the main agent."""
        return self.conversation().diff()

    def merge(self) -> dict:
        """Fast-forward the original branch to the closed managed worktree."""
        return self.conversation().merge()

    def handoff(self, agent: str, context: str, **options) -> RemoteConversation:
        """Start the next agent with the context selected by the caller."""
        return self.conversation().handoff(agent, context, **options)

    def overlay(self, agent: str | None = None, **options):
        """Its timeline (or one agent's) in a window on top of the screen (the app package's overlay;
        options: corner, width, height, seconds, alpha, click_through, hide, hotkey);
        returns the window's process."""
        return self.host.overlay(self.id if agent in (None, "main") else f"{self.id}/{agent}", **options)

    def approve(self, accept: bool = True, reason: str = "", agent: str | None = None,
                remember: str | None = None, *, request_id: str | None = None) -> str:
        return self.host.approve(self.id, accept, reason, agent, remember, request_id=request_id)

    def __repr__(self):
        return f"Session({self.id!r}, {self.status!r}, {self.title!r})"


class Host:
    """A client of the session host at `url` with its session key `token`."""

    def __init__(self, url: str, token: str, timeout: float = 60.0, pid: int | None = None):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.pid = pid
        # Its answer to GET /api/host when it was found.
        self.state = None

    @classmethod
    def connect(
        cls,
        start: bool = True,
        *,
        port: int | None = None,
        log=None,
        app_owner: str | None = None,
        url: str | None = None,
        token: str | None = None,
    ) -> "Host | None":
        """The host of this user, started first when none runs (with `start`; else None).
        When `url`/`token` or `HARNESS_HOST_URL`/`HARNESS_PARTICIPANT_TOKEN` are provided,
        connects directly to that target with the explicit participant credential without
        reading local `host.json` admin tokens, replacing, or spawning a local host, and
        propagates 401/403 authentication errors instead of swallowing them."""
        log = log or (lambda message: None)
        explicit_url = (url if url is not None else os.environ.get(HOST_URL_ENV) or "").strip()
        explicit_token = (token if token is not None else os.environ.get(PARTICIPANT_TOKEN_ENV) or "").strip()
        if explicit_url or explicit_token or url is not None or token is not None:
            target_url = explicit_url
            if not target_url:
                addr = read_address()
                target_url = str((addr or {}).get("url") or "").strip()
            if not target_url:
                if not start:
                    return None
                raise Problem(
                    "HARNESS_PARTICIPANT_TOKEN is set without HARNESS_HOST_URL and no local host is running",
                    "set HARNESS_HOST_URL or start the session host",
                    code="host_unreachable",
                )
            if not explicit_token:
                err = RemoteError(
                    "missing participant token for explicit host URL",
                    "set HARNESS_PARTICIPANT_TOKEN or pass token=",
                    code="unauthorized",
                )
                err.status = 401
                raise err
            host = _reachable({"url": target_url, "token": explicit_token}, strict_auth=True)
            if host is None and start:
                raise Problem(
                    f"the host at {target_url} did not answer",
                    "check HARNESS_HOST_URL and ensure the target host is running",
                    code="host_unreachable",
                )
            return host

        if not start:
            return _reachable(read_address())
        check_data()
        if not app_owner:
            host = _reachable(read_address())
            if host is not None:
                host = _same_code(host, log)
                if host is not None:
                    return host
        with _start_lock():
            host = _reachable(read_address())
            if host is not None:
                host = _same_code(host, log, app_owner=app_owner)
                if host is not None:
                    return host
            return _spawn(port, log)

    def page(self) -> str:
        """The app's address, with the session key."""
        return f"{self.url}/?token={self.token}"

    def get(self, path: str, timeout: float | None = None, *, headers: dict | None = None) -> dict:
        """GET one of the host's routes (host/http.py, host/tasks.py): its JSON answer.
        `timeout`: seconds for a route that takes long (a source asked what it offers)."""
        return _get(self.url, self.token, path, timeout or self.timeout, extra_headers=headers)

    def post(self, path: str, body: dict, timeout: float | None = None, *, headers: dict | None = None) -> dict:
        """POST `body` to one of the host's routes: its JSON answer."""
        return _call(self.url, self.token, path, body, timeout or self.timeout, extra_headers=headers)

    def patch(self, path: str, body: dict | None = None, timeout: float | None = None, *, headers: dict | None = None) -> dict:
        """PATCH `body` to one of the host's routes: its JSON answer."""
        return _request(
            self.url,
            self.token,
            "PATCH",
            path,
            body if body is not None else {},
            timeout or self.timeout,
            extra_headers=headers,
        )

    def put(self, path: str, body: dict | None = None, timeout: float | None = None, *, headers: dict | None = None) -> dict:
        """PUT `body` to one of the host's routes: its JSON answer."""
        return _request(
            self.url,
            self.token,
            "PUT",
            path,
            body if body is not None else {},
            timeout or self.timeout,
            extra_headers=headers,
        )

    def delete(self, path: str, body: dict | None = None, timeout: float | None = None, *, headers: dict | None = None) -> dict:
        """DELETE one of the host's routes (with optional JSON `body`): its JSON answer."""
        return _request(
            self.url,
            self.token,
            "DELETE",
            path,
            body,
            timeout or self.timeout,
            extra_headers=headers,
        )

    def app_client(self):
        """Return a unified AppClient bound to this Host."""
        from .app_client import AppClient

        return AppClient(self)

    def me(self, timeout: float | None = None) -> dict:
        """Return the authenticated participant's profile and active permissions."""
        return self.get("/api/me", timeout=timeout)

    def fetch(self, path: str) -> bytes:
        """GET one of the host's routes that answers with bytes (a session's screen, a file)."""
        return _fetch(self.url, self.token, path, self.timeout)


    def info(self) -> dict:
        """Its process, version, idle time and whether a session is open."""
        return self.get("/api/host")

    def sessions(self, all: bool = False, limit: int = 50) -> list[Session]:
        """The open sessions, newest first; with `all`, those that ended too (at most `limit`)."""
        answer = self.get(f"/api/sessions?all={int(bool(all))}&limit={int(limit)}")
        return [Session(self, row) for row in answer["sessions"]]

    def session(self, identifier: str, lines: int = 40) -> Session:
        """One session by its id (or the unique start of it), with the last `lines` lines
        of each agent's trace (row["agents"][i]["lines"])."""
        return Session(self, self.get(f"/api/sessions/show?id={quote(str(identifier))}&lines={int(lines)}"))

    def start(self, **request) -> RemoteConversation:
        """Start a session: an interactive conversation of an experiment (experiment, task,
        seed, model, endpoint, instruction, confirmation, sets, deploy; directory: where it
        is written; title; frontend)."""
        request.setdefault("frontend", "python")
        return RemoteConversation.start(self.url, self.token, **request)

    def task(self, text: str, workspace: str | None = "auto", confirmation: str | None = None,
                         runtime: dict | None = None, timeout: float = 600, files=(), *, learn=None,
                         agent: str | None = None, folder=None, isolation: str | None = None,
                         mcp_tools=(), model_entry=None, reasoning_effort=None, model_options=None, library=None, budget=None,
                         space: str | None = None, ssh: dict | None = None) -> RemoteConversation:
        """Start a conversation of the app's agent with the first message `text`. `workspace`:
        where it works: "none" (no environment: the conversation, the model and the connected
        tools only) or a kind the installed packages give (one that works in a folder: with `folder`); with
        "auto" (and no `folder`) the setting session.environment decides, and its default
        `ask` raises ChoiceRequired here, where nobody can be asked: name the workspace.
        `confirmation`: else approvals.ask;
        `files`: paths the message attaches; `learn`: True for the default minutes, or a number);
        `space`: the address of a space to work in (workspace "space": any Agent Space Protocol
        space, acted in through its vocabulary); `ssh`: remote SSH project spec (workspace "ssh")."""
        if learn is not None:
            runtime = {**(runtime or {}), "learn": learn}
        given = {"confirmation": confirmation, "workspace": workspace, "runtime": runtime,
                 "files": [str(path) for path in files], "agent": agent, "folder": str(folder) if folder else None,
                 "library": library, "budget": budget, "isolation": isolation, "frontend": "python" if agent else None, "mcp_tools": list(mcp_tools),
                 "space": space, "ssh": ssh}
        answer = self.post("/api/tasks", {"text": text, "model_entry": model_entry,
                           "reasoning_effort": reasoning_effort,
                           **({"model_options": model_options} if model_options else {}),
                           **{key: value for key, value in given.items() if value}},
                           timeout=timeout)
        return RemoteConversation(self.url, self.token, answer["run"])

    def learning(self, run: str) -> dict:
        """Where a conversation that learns its environment (task(..., runtime=
        {"learn": minutes})) stands: live time, tested entries, open situations
        (runtime/learning/active.py progress()); {"active": False} for any other."""
        from urllib.parse import quote

        return self.get(f"/api/app/learning?run={quote(run)}")

    def agents(self) -> list[dict]:
        """The external agent adapters this host can discover or start."""
        return self.get("/api/app/agents")["agents"]

    def import_providers(self) -> list[dict]:
        """The transcript-import providers supported by the host."""
        return self.get("/api/sessions/import")["providers"]

    def import_session(self, file, provider: str, *, follow: bool = False) -> RemoteConversation:
        """Observe one user-selected native JSONL transcript."""
        result = self.post("/api/sessions/import", {"file": str(file), "provider": provider, "follow": follow})
        return RemoteConversation(self.url, self.token, result["run"], session=result["id"])

    def discover_sessions(self, agent: str, folder=None, cursor: str | None = None) -> dict:
        """List sessions the selected ACP agent exposes for the project directory."""
        return self.post("/api/sessions/discover", {"agent": agent, "folder": str(folder) if folder else None,
                                                    "cursor": cursor})

    def observe_cloud(self, agent: str, external_id: str) -> RemoteConversation:
        """Follow a cloud session created outside the host in read-only mode."""
        return self.observe_external(agent, external_id)

    def observe_external(self, agent: str, external_id: str, *, folder=None) -> RemoteConversation:
        """Index a discovered ACP session or follow an existing cloud session in read-only mode."""
        result = self.post("/api/sessions/observe", {"agent": agent, "external_id": external_id, "frontend": "python",
                                                      "folder": str(folder) if folder else None})
        return RemoteConversation(self.url, self.token, result["run"])

    def reconnect_session(self, identifier: str, *, released: bool, agent: str | None = None) -> RemoteConversation:
        """Recover the original native ID after the user has released its old controller."""
        result = self.post("/api/conversations/reconnect", {"run": identifier, "released": released, "agent": agent})
        return RemoteConversation(self.url, self.token, result["run"], session=result["id"])

    def resume_session(self, identifier: str | None = None) -> RemoteConversation:
        """Continue a session of the Harness agent in its own id (None: the most recent one).
        One that ended (the host stopped, it was closed or parked) starts again with its
        messages and facts and a new kernel; one that runs is given as it is."""
        result = self.post("/api/sessions/resume", {"id": identifier}, timeout=600)
        return RemoteConversation(self.url, self.token, result["run"], session=result["id"])

    def conversation(self, identifier: str) -> RemoteConversation:
        """A session's main agent ("<session>") or one of its agents ("<session>/<agent>")."""
        conversation = RemoteConversation(self.url, self.token, str(identifier), self.timeout)
        conversation.describe()
        return conversation

    def stop_session(self, identifier: str, agent: str | None = None) -> list[str]:
        """End a session's agents (or one of them); returns the agents told to end."""
        return self.post("/api/sessions/stop", {"id": identifier, "agent": agent})["stopped"]

    def approve(self, identifier: str, accept: bool = True, reason: str = "", agent: str | None = None,
                remember: str | None = None, *, request_id: str | None = None) -> str:
        """Approve (or reject) what an agent of the session waits for; returns that agent. For
        physical input `remember` keeps the answer: once, app, session or always."""
        return self.post("/api/sessions/approve", {"id": identifier, "agent": agent, "accept": bool(accept),
                                                    "reason": reason, "remember": remember,
                                                    **({"request_id": request_id} if request_id else {})})["agent"]

    def overlay(self, session: str | None = None, **options):
        """The timeline overlay following `session` (None: the newest session that runs, and
        the next one that starts); returns the window's process (the app package's overlay,
        installed first when no package gives it)."""
        from ..extensions import overlay

        window = overlay()
        return window.for_session(session, window.Options(**options), host=self)

    def stop(self, force: bool = False) -> None:
        """Make the host exit; with `force` it ends the open sessions first."""
        self.post("/api/host/stop", {"force": bool(force)})


def connect(start: bool = True, **options) -> Host | None:
    return Host.connect(start, **options)


def _reachable(address: dict | None, *, strict_auth: bool = False) -> Host | None:
    """The host at `address` when it answers (which counts as a client's activity, so it
    does not exit right after); its answer is kept as `state`.

    When `strict_auth=True`, HTTP 401/403 authentication or permission failures are re-raised
    rather than treated as an unreachable host."""
    if not address or not address.get("url"):
        return None
    if not strict_auth and not address.get("token"):
        return None
    host = Host(address["url"], str(address.get("token") or ""), pid=address.get("pid"))
    try:
        host.timeout = 5.0
        try:
            host.state = host.info()
        except RemoteError as err:
            if strict_auth and getattr(err, "status", None) == 404:
                host.state = host.me()
            else:
                raise
    except RemoteError as err:
        if strict_auth and getattr(err, "status", None) in (401, 403):
            raise
        return None
    except (URLError, OSError, ValueError):
        return None
    host.timeout = 60.0
    return host


def _same_code(host: Host, log, *, app_owner: str | None = None) -> Host | None:
    info = host.state
    mine = identity()
    if all(info.get(key) == value for key, value in mine.items()):
        if app_owner and info.get("running") is False:
            owner = responsible_process_path(info.get("pid"))
            if owner and owner != app_owner:
                log(f"harness: replacing the idle session host whose macOS permissions belong to {owner}")
                return _replace(host, reuse_if_busy=True)
        return _same_packages(host, log)
    if info.get("running"):
        raise Problem(f"the session host runs different code ({info.get('version')} from {info.get('source')}) "
                      "and still has open sessions, so nothing new was started",
                      "end its sessions (the-harness sessions ls, then the-harness sessions stop SESSION) and try again: "
                      "an idle host is replaced by itself", code="host_other_code")
    log(f"harness: replacing the session host of other code ({info.get('version')} from {info.get('source')})")
    return _replace(host)


def _same_packages(host: Host, log) -> Host | None:
    """A host of this code that loaded other packages than are installed now (harness
    install, remove or update ran in another process since it started) is replaced once
    idle: its process keeps the modules it imported, so only a new one loads the packages
    as they are. While its sessions run it is kept, and they go on with what they started with."""
    loaded = host.state.get("packages")
    try:
        same = loaded is None or loaded == installed_packages()
    except (OSError, ValueError):  # the list cannot be read here: nothing to compare with
        same = True
    if same:
        return host
    if host.state.get("running"):
        log("harness: the session host keeps the packages it started with until its sessions end")
        return host
    log("harness: restarting the session host for the packages installed, removed or updated since it started")
    return _replace(host)


def _replace(host: Host, *, reuse_if_busy: bool = False) -> Host | None:
    """Stop an idle host so that a new one starts; refused when it does not go away."""
    try:
        host.stop()
    except RemoteError:
        if reuse_if_busy:
            # A session may have opened between GET /api/host and the non-forced stop.
            current = _reachable(read_address())
            if current is not None and current.token == host.token and current.state.get("running"):
                return current
    except (URLError, OSError):
        pass
    if not wait_until(lambda: _reachable(read_address()) is None, 15, 0.2):
        raise Problem("the previous session host did not stop, so no new one was started",
                      "try again once it has exited (the-harness host stop ends it)", code="host_not_replaced")
    return None


@contextmanager
def _start_lock(seconds: float = 90.0):
    """One client at a time starts the host (a file lock, which a client that died no longer
    holds); a Problem after `seconds`."""
    path = folder() / "start.lock"
    lock = file_lock(path, timeout=seconds)
    try:
        lock.__enter__()
    except TimeoutError:
        raise Problem(f"another program has been starting the session host for {seconds:.0f} s",
                      "wait a moment and try again; the-harness host shows whether it runs", code="host_starting",
                      log=data() / "logs" / "host.log") from None
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _spawn(port: int | None, log) -> Host:
    """Start the host in a process of its own: no terminal owns it (a new session on
    POSIX; a new process group with a console of its own and no window on Windows, so
    the processes it starts open no windows either) and it logs to DATA/logs/host.log."""
    logs = data() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "harness.host.server"]
    if port is not None:
        command += ["--port", str(port)]
    command, env = python_launch(command, {
        **os.environ, "PYTHONPATH": python_path(), "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"})
    log(f"harness: starting the session host (log: {logs / 'host.log'})")
    began = time.time()
    try:
        written = (logs / "host.log").stat().st_size
    except OSError:
        written = 0
    process = start_detached(command, log=logs / "host.log", env=env)

    def answers():
        address = read_address()
        # Its address, written after it began (a venv's python.exe on Windows may be a
        # launcher: the host's process id is then not the one started here).
        if address and (address.get("started") or 0) >= began - 1 and (host := _reachable(address)):
            return host
        if process.poll() is not None:
            raise _start_failure(began, logs / "host.log", written, process.returncode)

    if host := wait_until(answers, START_SECONDS):
        return host
    raise Problem(f"the session host did not answer within {START_SECONDS:.0f} s",
                  "it may still be preparing what it needs: try again in a moment (the-harness host shows whether it runs)",
                  code="host_timeout", log=logs / "host.log")


def _start_failure(began: float, log: Path, written: int, code) -> Problem:
    """Why the host's process ended before it answered: what it recorded itself
    (failure_file), else what its log says since it was started."""
    try:
        recorded = json.loads(failure_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        recorded = None
    if isinstance(recorded, dict) and (recorded.get("time") or 0) >= began - 1 and recorded.get("error"):
        problem = Problem.of(recorded)
        problem.log = str(log)
        return problem
    return from_log(read_tail(log, written), log, what=f"the session host exited ({code}) while starting")


def resolve_run(name, sessions: bool = True) -> Path:
    """The episode directory `name` names: an episode's directory, a conversation of the app
    (its folder or name), or with `sessions` SESSION or SESSION/AGENT of this computer's host."""
    from ..paths import data

    name = str(name or "").strip()
    if not name:
        raise ValueError("give a run: an episode directory, a conversation or a session")
    for path in (Path(name), data() / "conversations" / name):
        if (path / "events.jsonl").is_file():
            return path
    if not sessions:
        raise ValueError(f"no run {name}: give an episode directory or a conversation")
    host, (session, _, agent) = Host.connect(start=False), name.partition("/")
    try:
        agents = host.session(session, lines=0).row.get("agents") or []
    except Exception as error:  # no host runs (None), or it has no such session
        raise ValueError(f"no run {name}: no episode, conversation or session by that name "
                         f"({error if host else 'no session host runs'})") from None
    for each in agents:
        if (each["id"] == agent if agent else not each["depth"]) and each.get("directory"):
            return Path(each["directory"])
    raise ValueError(f"Session {session} has no agent {agent or 'main'} with a trace")

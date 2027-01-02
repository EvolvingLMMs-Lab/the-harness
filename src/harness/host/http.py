"""The session host's HTTP server: the API every frontend drives conversations and follows
episodes through, over a runs directory, and the app package's pages when it is installed.

Standard library only (http.server). Every API call needs the session key: the
`token` query parameter of the URL harness app prints (the page then keeps it in a
cookie), or the X-Session-API-Key header. Records are followed with server-sent
events: a client that reconnects sends Last-Event-ID (the last `seq` it has) and gets
what came after it. Every record they send carries `view`, its items (transcript.py).

  GET  /api/runs                         the episodes, newest first
  GET  /api/meta?run=R                   an episode's manifest, summary, ending and usage
  GET  /api/events?run=R&after=N         its trace records after seq N
  GET  /api/lanes?run=R                  its timeline's lanes, spans and markers (core/lanes.py
                                         Lanes.snapshot), what every web view draws
  GET  /api/stream?run=R                 the same, then new ones as they are written
  GET  /api/file?run=R&name=F            one of its files (videos, logs), or a range of it

The page at / (the app's), the runs page at /dev, and at
/overlay?run=R the timeline overlay's (the app package's overlay: one run's timeline, or
without run the newest session that runs). Another package's pages are at the paths its host
module declares (pages(), harness/extensions.py), their files at /static/<package>/<file>;
its API (`api`) at /api/<package>/<name>, GET and POST alike, with the session key as every
other route.

Conversations the server runs itself (runtime/conversation.py, interactive), written
under <runs>/ui/; a POST takes a JSON body and the session key:

  GET  /api/options                      experiments, model files and the deploy to start from
  GET  /api/libraries                    what the agent learned: the libraries under $HARNESS_HOME
  GET  /api/library?name=N | run=R       a library's entries, or a run's memory beside its library's
                                         (runtime/task/context.py rows: one format, columns and cells)
  POST /api/conversations                start one: experiment, task, seed, model, endpoint,
                                         instruction, confirmation, sets, deploy, title,
                                         frontend, workspace (a kind: the app's server
                                         takes one from its pool for the session);
                                         {run, session}
  POST /api/conversations/message        {run, text, files}: a message for the model's next call (files:
                                         paths on this computer it attaches)
  POST /api/conversations/pause          {run}: stop at the next execution step
  POST /api/conversations/resume         {run}
  POST /api/conversations/model          {run, model, reasoning_effort}: the main model (another id of
                                         its provider) and its effort (none, low, medium, high; "" the
                                         provider's default) from its next call on
  POST /api/conversations/confirm        {run, accept, reason, remember}: the verdict on a waiting program, or
                                         on a step waiting for physical input (remember: once, app,
                                         session, always)
  POST /api/conversations/close          {run}: end the episode

A conversation's programs may start sub-agents (runtime/task/delegation.py); this server gives
them no workspaces (it has no pool: delegate says so), the app's does (app.py).

A run is the path of an episode under the runs directory or, for a conversation the
server runs, also its session's id ("<session>/<agent>" for an agent of it). The sessions
it runs, each a tree of agents (host/sessions.py):

  GET  /api/sessions                     the sessions, newest first
  GET  /api/sessions/show?id=S&lines=N   one session, its agents and the last lines of each
  POST /api/sessions/stop                {id, agent}: end its agents (or that one)
  POST /api/sessions/approve             {id, agent, accept, reason}: the verdict on what waits
"""

import base64
from contextlib import suppress
from email.parser import BytesParser
from email.policy import default as _EMAIL_POLICY
from functools import partial
from html import escape
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import sys
import threading
import time
import traceback
from typing import Callable
from urllib.parse import parse_qs, unquote, urlparse

from .. import __version__, settings as settings_mod
from ..app_services import AppPlatform
from ..problems import Problem, explain
from ..settings import ChoiceRequired, IdentitySettings, Settings
from .acl import AclStore, ApprovalStore
from .auth import (
    AuthError,
    AuthStore,
    NotFoundError,
    PermissionDeniedError,
    Principal,
    UnauthorizedError,
    current_http_method_scope,
    current_principal_scope,
    require_any_permission,
    require_permission,
    sanitize_caller_fields,
)
from .sessions import ENDED, LIVE, Sessions, live
from ..paths import find
from harness.runtime.safety import approval
from harness.core import episodes as runs
from ..core.ports import OwnPort
from ..transcript import TextTranscript, items


def statics() -> dict:
    """{package: its ui/static/ folder} of the packages this process uses that have one."""
    from ..paths import packages

    return {package.name: (package.path / "ui" / "static").resolve() for package in packages()
            if (package.path / "ui" / "static").is_dir()}


def static() -> Path | None:
    """The folder of the page at / and of the files at /static/<file>: the app package's
    ui/static/; without it, that of the first package whose host module gives a page at /,
    else of the first package that has pages. None when no package this process uses has them."""
    from ..extensions import hosts

    folders = statics()
    if "app" in folders or not folders:
        return folders.get("app")
    for package, module in hosts():
        if "/" in (getattr(module, "pages", None) or {}) and package.name in folders:
            return folders[package.name]
    return next(iter(folders.values()))


def pages() -> dict:
    """{path: (folder, file)}: the pages this server has. The legacy ones (PAGES) are files
    of static()'s folder; a package's host module adds its own (`pages`, harness/extensions.py),
    files of its ui/static/. The page at / stays the app's; "/": None is the server's own
    (Server.page)."""
    from ..extensions import hosts

    folders = statics()
    default = static()
    found = {path: (default, page) for path, page in PAGES.items()
             if page is None or default is not None and (default / page).is_file()}
    for package, module in hosts():
        folder = folders.get(package.name)
        for path, page in (getattr(module, "pages", None) or {}).items():
            if folder is None or (path == "/" and folder != default) or path in found and path != "/":
                continue
            found[path] = (folder, page)
    return found


def package_api(path: str):
    """The handler a package's host module gives for /api/<package>/<name> (or any declared
    `api_aliases` prefix such as /api/ghost/* -> agent), or None."""
    from ..extensions import hosts

    package, _, name = path.removeprefix("/api/").partition("/")
    if not path.startswith("/api/") or not name:
        return None
    for found, module in hosts():
        aliases = getattr(module, "api_aliases", None) or ()
        if found.name == package or package in aliases:
            return (getattr(module, "api", None) or {}).get(name)
    return None


MISSING = (b"<!doctype html><meta charset=utf-8><title>The Harness</title><p>No web frontend is installed. Use the terminal CLI or install a frontend package. "
           b"")


def missing_frontend() -> bytes:
    from ..packages import Packages, load
    from ..packages.registry import harness_fits
    from ..update import bundled

    try:
        installed = Packages().records().get("app")
        if installed is None or not installed[0].enabled:
            return MISSING
        app = load(installed[0].path)
        if app.name != "app" or harness_fits({"harness": app.harness}, __version__):
            return MISSING
    except (OSError, ValueError):
        return MISSING
    recovery = ('<a href="https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest">'
                'Download a compatible desktop release</a> and reopen The Harness.'
                if bundled() else
                'Run <code>the-harness update</code> and restart the session host. '
                '<a href="https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest">Desktop releases</a>')
    return ('<!doctype html><meta charset="utf-8"><title>Frontend version mismatch</title>'
            '<h1>Frontend version mismatch</h1>'
            f'<p>app {escape(app.version)} requires The Harness {escape(app.harness)}. '
            f'The session host is running {escape(__version__)}.</p><p>{recovery}</p>').encode()


STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".mjs": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
                ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
                ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
                ".json": "application/json; charset=utf-8", ".ttf": "font/ttf", ".woff2": "font/woff2",
                ".woff": "font/woff"}
COOKIE = "harness_ui"
# The pages of the package at / besides that one (the server's own: Server.page); other
# packages' pages are their host modules' (pages()).
PAGES = {"/": None, "/dev": "index.html", "/overlay": "overlay.html", "/replay": "app.html"}
# Seconds between looks at a followed trace, and between keep-alive comments.
POLL_SECONDS = 0.25
KEEPALIVE_SECONDS = 15.0


# A run's lanes as last computed: {directory: ((size, mtime) of its trace, snapshot)}.
_LANES = {}
_LANES_LOCK = threading.Lock()


def lanes_of(directory: Path) -> dict:
    """The lanes of the run in `directory` (core/lanes.py: the one computation of them), as
    a snapshot every web view draws; computed again only when its trace changed."""
    from ..core.lanes import Lanes

    trace = Path(directory) / "events.jsonl"
    try:
        stat = trace.stat()
        mark = (stat.st_size, stat.st_mtime_ns)
    except OSError:
        mark = None
    with _LANES_LOCK:
        cached = _LANES.get(str(directory))
        if cached and cached[0] == mark:
            return cached[1]
    lanes = Lanes()
    for record in runs.read_records(Path(directory)):
        lanes.add(record)
    snapshot = lanes.snapshot()
    with _LANES_LOCK:
        _LANES[str(directory)] = (mark, snapshot)
    return snapshot


_CLIENT_DISCONNECT = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


_ATT_FORCE_TEXT_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
    "application/javascript",
    "text/javascript",
})
_ATT_FORCE_ATTACHMENT_TYPES = frozenset({"image/svg+xml"})
_ATT_PDF_MIME = "application/pdf"
_ATT_PDF_CSP = "default-src 'none'; object-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"
_ATT_SANDBOX_CSP = "default-src 'none'; sandbox"


def _reject_non_finite_json(constant: str):
    raise ValueError(f"non-finite JSON constant not allowed: {constant}")


def _parse_json_object(raw: bytes) -> dict:
    data = json.loads(raw or b"{}", parse_constant=_reject_non_finite_json)
    if not isinstance(data, dict):
        raise ValueError("send a JSON object")
    return data


def _safe_attachment_response(mime: str, filename: str) -> tuple[str, list[tuple[str, str]]]:
    """Downgrade active HTML/JS to text/plain and force attachment download on HTML/JS/SVG."""
    base_mime = str(mime or "").split(";", 1)[0].strip().lower() or "application/octet-stream"
    guessed, _ = mimetypes.guess_type(str(filename or ""))
    guessed_mime = (guessed or "").lower()
    if (
        guessed_mime in _ATT_FORCE_TEXT_TYPES
        or guessed_mime in _ATT_FORCE_ATTACHMENT_TYPES
        or guessed_mime == _ATT_PDF_MIME
    ):
        eff_mime = guessed_mime
    else:
        eff_mime = base_mime
    download = eff_mime in _ATT_FORCE_TEXT_TYPES or eff_mime in _ATT_FORCE_ATTACHMENT_TYPES
    serve_mime = "text/plain; charset=utf-8" if eff_mime in _ATT_FORCE_TEXT_TYPES else eff_mime
    headers = [
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", _ATT_PDF_CSP if serve_mime == _ATT_PDF_MIME and not download else _ATT_SANDBOX_CSP),
        ("Referrer-Policy", "no-referrer"),
    ]
    if download:
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", str(filename or ""))[:80] or "attachment"
        headers.append(("Content-Disposition", f'attachment; filename="{safe_name}"'))
    return serve_mime, headers


class Server(OwnPort, ThreadingHTTPServer):
    """The GUI's HTTP server over the runs directory `root`, with the session key
    `token` (a new random one by default)."""

    daemon_threads = True
    # A page asks for its scripts and data at once; the default of 5 waiting connections refuses some.
    request_queue_size = 128
    # The page at /, and the request handler (the app's server adds routes).
    page = "index.html"
    handler_class = None

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], _CLIENT_DISCONNECT):
            return
        super().handle_error(request, client_address)

    def __init__(
        self,
        address,
        root: Path,
        token: str | None = None,
        deploy: str | None = None,
        *,
        bootstrap_admin_id: str = "owner",
        bootstrap_admin_name: str = "Owner",
        task_policy=None,
        task_pack_path: Path | str | None = None,
    ):
        self.root = Path(root).resolve()
        auth_db = self.root / "app" / "auth.sqlite3"
        self.auth = AuthStore(
            auth_db,
            bootstrap_admin_id=bootstrap_admin_id,
            bootstrap_admin_name=bootstrap_admin_name,
        )
        self.acl = AclStore(auth_db)
        self.approvals = ApprovalStore(auth_db, acl_store=self.acl)
        admin = self.auth.ensure_bootstrap_admin()
        self.bootstrap_admin_id = admin["participant_id"]
        from ..paths import data as configured_data, home as configured_home

        agents_dir = (
            configured_home() / "agents"
            if self.root.resolve() == configured_data().resolve()
            else self.root / "agents"
        )
        self.agents_root = agents_dir
        if agents_dir.is_dir():
            self.auth.sync_existing_agents(agents_dir)
        boot = self.auth.issue_bootstrap_token(self.bootstrap_admin_id, raw_token=token)
        self._bootstrap_token = boot["token"]
        self._bootstrap_token_id = boot["token_id"]
        self._idem_guard = threading.Lock()
        self._idem_locks: dict[tuple[str, str, str, str], threading.Lock] = {}
        # Optional read-only telemetry providers voluntarily registered by runtime packages.
        self.telemetry_providers: dict[str, Callable] = {}
        # Unified App platform capabilities & event bus (<data>/app/platform.sqlite3).
        self.platform = AppPlatform(
            self.root,
            auth=self.auth,
            acl=self.acl,
            approvals=self.approvals,
            bootstrap_admin_id=self.bootstrap_admin_id,
            task_policy=task_policy,
            task_pack_path=task_pack_path,
            agents_root=agents_dir,
        )
        # The deploy experiments are resolved against (default $HARNESS_DEPLOY).
        self.deploy = deploy
        # The conversations this server runs, by run, as sessions (host/sessions.py).
        self.conversations = Sessions()
        self._starting = threading.Lock()
        super().__init__(address, self.handler_class or Handler)

    def register_telemetry_provider(self, name: str, provider: Callable) -> None:
        """Register an optional read-only telemetry provider without creating reverse imports."""
        self.telemetry_providers[str(name)] = provider

    def unregister_telemetry_provider(self, name: str) -> None:
        self.telemetry_providers.pop(str(name), None)

    def register_partner_provisioner(self, provisioner: Callable) -> None:
        """Register an optional runtime identity provisioner without reverse package imports."""
        self.platform.partners.set_provisioner(provisioner)

    def unregister_partner_provisioner(self) -> None:
        self.platform.partners.set_provisioner(None)

    @property
    def token(self) -> str:
        """Initial bootstrap token issued at startup (kept for launch compatibility;
        never compared directly during request authentication)."""
        return self._bootstrap_token

    def idempotency_lock(self, key: tuple[str, str, str, str]) -> threading.Lock:
        with self._idem_guard:
            lock = self._idem_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._idem_locks[key] = lock
            return lock

    def server_close(self) -> None:
        try:
            if getattr(self, "platform", None) is not None:
                with suppress(Exception):
                    self.platform.close()
            super().server_close()
        finally:
            for store in (getattr(self, "approvals", None), getattr(self, "acl", None), getattr(self, "auth", None)):
                if store is not None:
                    with suppress(Exception):
                        store.close()

    def url(self) -> str:
        """The address to open, with the session key."""
        host, port = self.server_address[:2]
        host = "127.0.0.1" if host in ("0.0.0.0", "") else host
        return f"http://{host}:{port}/?token={self.token}"

    def info(self) -> dict:
        """What the page is told about the server, the statuses of a conversation and the words of an approval."""
        return {"version": __version__, "root": str(self.root), "live": True, "statuses": {"live": LIVE, "ended": ENDED},
                "words": approval.WORDS}

    def touch(self) -> None:
        """A client asked for something (the session host counts this as activity)."""

    def model_changed(self, run: str, changed: dict) -> None:
        """A conversation's model or reasoning effort changed (POST /api/conversations/model)."""

    def session_directory(self, request: dict, config, seed: int) -> tuple[Path, str | None]:
        """Where a conversation started here is written, and its run (None: its session's id)."""
        directory = self.root / "ui" / runs.new_name(config.task) / f"seed-{seed}"
        return directory, directory.relative_to(self.root).as_posix()

    def directory(self, run: str) -> Path:
        """The episode directory of `run`: a conversation's this server runs, else an episode
        under the root (ValueError when there is none)."""
        found = self.conversations.resolve(run)
        if found is not None:
            return Path(self.conversations[found].directory).resolve()
        return runs.episode_dir(self.root, run)

    def workspace_kind(self, bench: str, worker: dict | None = None) -> str | None:
        """The workspace kind an experiment's worker serves, as the installed packages'
        providers say (host/workspaces.py kind_of); None here, where no pool starts one."""
        return None

    def sub_agents(self, kind: str | None):
        """The sub-agents of a session started here whose workspace is of `kind` (None: a
        bench no workspace pool serves)."""
        from harness.runtime.task.delegation import Agents

        return Agents(sessions=self.conversations)

    def start_conversation(self, request: dict) -> str:
        """Start an interactive conversation (see the module docstring) and return its run."""
        from ..config.agent import REPO, package_lock
        from ..core import sha256
        from ..bench import bench_spec
        from ..extensions import require
        from harness.runtime.task.run import TaskRun
        from harness.runtime.safety.approval import confirmation_policy

        # An experiment's worker: the eval package's (installed first when it is not).
        load_experiment = require("load_experiment", "commands", "program")
        preflight = require("preflight", "commands", "program")
        experiment = request.get("experiment") or "dev"
        path = Path(experiment)
        if not path.suffix:
            path = (find(f"configs/experiments/{experiment}.toml")
                    or [REPO / "configs" / "experiments" / f"{experiment}.toml"])[0]
        if not path.is_file():
            raise ValueError(f"no experiment {experiment}")
        seed = int(request.get("seed", 0))
        sets = [str(item) for item in request.get("sets") or []]
        task = request.get("task") or None
        experiment = load_experiment(path, deploy=request.get("deploy") or self.deploy, sets=sets,
                                     tasks=[task] if task else None,
                                     seeds=[seed], model=request.get("model") or None)
        confirmation = confirmation_policy(request.get("confirmation") or None)
        workspace = self.workspace(request, experiment)
        try:
            config = experiment.task_config(task, [seed], endpoint=(workspace or {}).get("endpoint")
                                            or request.get("endpoint") or None)
            if config.lock is not None and config.lock.get("schema") == 3:
                packages = {**config.lock["packages"], **package_lock([bench_spec(experiment.bench).path])}
                config.lock = {**config.lock, "packages": packages}
                config.agent_id = sha256(config.lock)[:16]
            if (workspace or {}).get("python"):
                config.runtime = {**config.runtime, "python": workspace["python"]}
            if not config.environment.get("endpoint"):
                raise ValueError("no worker endpoint: give one, or set endpoint in the experiment")
            # As harness program: the agent's services must answer (on-demand ones get the broker).
            preflight(experiment, log=lambda message: print(message, flush=True))
            with self._starting:
                directory, run = self.session_directory(request, config, seed)
                kind = (workspace or {}).get("kind") or self.workspace_kind(experiment.bench, experiment.worker)
                conversation = TaskRun(config, seed, directory, interactive=True, confirmation=confirmation,
                                            environment=(workspace or {}).get("environment"),
                                            instruction=(request.get("instruction") or "").strip() or None,
                                            agents=self.sub_agents(kind),
                                            )
                conversation.workspace_kind = kind
                session = self.conversations.add(run, conversation, title=request.get("title") or None,
                                                 frontend=request.get("frontend") or None)
            thread = conversation.start()
        except BaseException:
            if workspace is not None:
                workspace["release"]()
            raise
        if workspace is not None:
            # The workspace goes back to the pool when the episode ends.
            threading.Thread(target=lambda: (thread.join(), workspace["release"]()), name="workspace-release",
                             daemon=True).start()
        return run or session

    def workspace(self, request: dict, experiment):
        """The workspace a conversation asked for ({endpoint, python, release}), or None.
        This server keeps none: the app's server takes one from its pool."""
        if request.get("workspace"):
            raise ValueError("this server keeps no workspaces: give the worker's endpoint")
        return None


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    # Answers.

    def send_response(self, code, message=None):
        self.answered = True  # this request's answer has begun (see _failed)
        super().send_response(code, message)

    def _send(self, status, body: bytes, content_type: str, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if not any(name.lower() == "cache-control" for name, _ in headers):
            self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, headers=()):
        """Send raw bytes with HTTP Range support (206 Partial Content; 416 outside range) so media can seek."""
        extra = list(headers or ())
        has_accept = any(str(k).lower() == "accept-ranges" for k, _ in extra)
        if not has_accept:
            extra.append(("Accept-Ranges", "bytes"))
        raw_range = (self.headers.get("Range") or "").strip()
        first, last = "", ""
        if raw_range.startswith("bytes="):
            spec = raw_range[6:]
            if spec.count("-") == 1:
                lhs, rhs = spec.split("-", 1)
                if (not lhs or (lhs.isascii() and lhs.isdigit())) and (not rhs or (rhs.isascii() and rhs.isdigit())):
                    first, last = lhs, rhs
        size = len(data)
        if not first and not last:
            return self._send(HTTPStatus.OK, data, content_type, extra)
        if size == 0:
            return self._send(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, b"", content_type,
                              [("Content-Range", "bytes */0")])
        start, end = (int(first), min(int(last or size - 1), size - 1)) if first else (max(size - int(last), 0), size - 1)
        if start > end or start >= size:
            return self._send(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, b"", content_type,
                              [("Content-Range", f"bytes */{size}")])
        self._send(HTTPStatus.PARTIAL_CONTENT, data[start:end + 1], content_type,
                   [*extra, ("Content-Range", f"bytes {start}-{end}/{size}")])

    def _file(self, path: Path, content_type: str):
        """A file, or the one byte range a Range header asks for (206; 416 outside it), so a video can seek."""
        return self._send_bytes(path.read_bytes(), content_type)

    def _json(self, data, status=HTTPStatus.OK):
        idem_ctx = getattr(self, "_idem_capture", None)
        if idem_ctx is not None and 200 <= int(status) < 300 and isinstance(data, dict):
            self.server.auth.save_idempotency(*idem_ctx, int(status), data)
            self._idem_capture = None
        self._send(status, json.dumps(data, ensure_ascii=False, allow_nan=False).encode(),
                   "application/json; charset=utf-8")

    def _error_envelope(
        self,
        status,
        code: str,
        message: str,
        *,
        permission: str | None = None,
        target: str | None = None,
        approval_id: str | None = None,
        next_action: str | None = None,
    ):
        err: dict = {"code": code, "message": message}
        if permission is not None:
            err["permission"] = permission
        if target is not None:
            err["target"] = target
        if approval_id is not None:
            err["approval_id"] = approval_id
        if next_action is not None:
            err["next_action"] = next_action
        self._json({"ok": False, "error": err}, status)

    def _auth_error(self, error: AuthError):
        self._json(error.to_envelope(), error.status)

    def _error(self, status, message):
        self._json({"error": message}, status)

    # The session key.

    # Routes that take more than 1 MB (the app's skill upload).
    body_limits = {}

    def _limit(self, path: str) -> int:
        """Bytes a request to `path` may send: 1 MB, more for a route that names its own (a
        core route in body_limits; a package's in its host module, api_limits = {"name": bytes})."""
        if path in self.body_limits:
            return self.body_limits[path]
        from ..extensions import hosts

        package, _, name = path.removeprefix("/api/").partition("/")
        for found, module in hosts():
            aliases = getattr(module, "api_aliases", None) or ()
            if found.name == package or package in aliases:
                return int((getattr(module, "api_limits", None) or {}).get(name) or 1024 * 1024)
        return 1024 * 1024

    def _discard_body(self) -> None:
        """Take a request's body off the connection without using it. An answer sent while the
        body is still unread leaves it there, and on a connection that is kept it is read as
        the start of the next request. A body too large to be worth reading closes the
        connection instead."""
        if getattr(self, "_body_read", False):
            return
        self._body_read = True
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if size < 0 or size > 64 * 1024 * 1024:
            self.close_connection = True
            return
        while size > 0:
            piece = self.rfile.read(min(size, 1 << 16))
            if not piece:
                break
            size -= len(piece)

    def _body(self) -> dict:
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        limit = self._limit(urlparse(self.path).path)
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            self._discard_body()
            raise ValueError("send JSON")
        if not 0 <= size <= limit:
            self._discard_body()
            raise Problem(f"the request is larger than the {limit / 1024 / 1024:g} MB this route takes",
                          "send something smaller", code="too_large")
        self._body_read = True
        return _parse_json_object(self.rfile.read(size))

    def _optional_body(self) -> dict:
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if size == 0 and not (self.headers.get("Content-Type") or "").strip():
            self._body_read = True
            return {}
        return self._body()

    def _allowed_origins(self) -> set[str]:
        allowed = {
            "tauri://localhost",
            "https://tauri.localhost",
            "http://tauri.localhost",
        }
        addr = getattr(self.server, "server_address", None)
        port = int(addr[1]) if isinstance(addr, tuple) and len(addr) >= 2 and addr[1] else None
        if port:
            for host in ("127.0.0.1", "localhost", "[::1]"):
                allowed.add(f"http://{host}:{port}")
                allowed.add(f"https://{host}:{port}")
        host_hdr = (self.headers.get("Host") or "").strip().lower()
        if host_hdr and "/" not in host_hdr and " " not in host_hdr:
            allowed.add(f"http://{host_hdr}")
            allowed.add(f"https://{host_hdr}")
        return allowed

    def _check_csrf(self, *, write: bool = True) -> None:
        allowed = self._allowed_origins()
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        origin = (self.headers.get("Origin") or "").strip()
        if write:
            if fetch_site == "cross-site":
                raise PermissionDeniedError(
                    "cross-site write request blocked by CSRF policy",
                    target="csrf",
                    next_action="send write requests from the local Harness UI or with an explicit API token",
                )
            if origin:
                norm_origin = origin.lower().rstrip("/")
                if norm_origin == "null" or norm_origin not in allowed:
                    raise PermissionDeniedError(
                        f"cross-origin write request from {origin!r} blocked by CSRF policy",
                        target="csrf",
                        next_action="send write requests from the local Harness UI origin",
                    )
        if getattr(self, "_authenticated_via", None) == "cookie":
            if fetch_site and fetch_site not in ("same-origin", "none"):
                raise PermissionDeniedError(
                    "cross-origin cookie request blocked",
                    target="csrf",
                    next_action="authenticate with an explicit Bearer token",
                )
            if origin:
                norm_origin = origin.lower().rstrip("/")
                if norm_origin == "null" or norm_origin not in allowed:
                    raise PermissionDeniedError(
                        "cross-origin cookie request blocked",
                        target="csrf",
                        next_action="authenticate with an explicit Bearer token",
                    )
            if write:
                referer = (self.headers.get("Referer") or "").strip()
                if referer:
                    parsed_ref = urlparse(referer)
                    ref_origin = f"{parsed_ref.scheme.lower()}://{parsed_ref.netloc.lower()}" if parsed_ref.scheme and parsed_ref.netloc else ""
                    if ref_origin not in allowed:
                        raise PermissionDeniedError(
                            "cross-origin cookie write blocked by Referer check",
                            target="csrf",
                            next_action="send write requests from the local Harness UI origin",
                        )

    def _extract_token(self, query) -> str | None:
        self._authenticated_via = None
        auth_header = (self.headers.get("Authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            tok = auth_header[7:].strip()
            if tok:
                self._authenticated_via = "header"
                return tok
        part_tok = (self.headers.get("X-Participant-Token") or "").strip()
        if part_tok:
            self._authenticated_via = "header"
            return part_tok
        session_key = (self.headers.get("X-Session-API-Key") or "").strip()
        if session_key:
            self._authenticated_via = "header"
            return session_key
        query_tok = (query.get("token") or [None])[0]
        if query_tok:
            self._authenticated_via = "query"
            return str(query_tok)
        cookie = SimpleCookie(self.headers.get("Cookie") or "")
        if COOKIE in cookie and cookie[COOKIE].value:
            self._authenticated_via = "cookie"
            return str(cookie[COOKIE].value)
        return None

    def _authenticate(self, query) -> Principal | None:
        self.server.touch()
        self.principal = None
        self._authenticated_token = None
        raw = self._extract_token(query)
        if not raw:
            return None
        principal = self.server.auth.verify_token(raw)
        if principal is None:
            return None
        self.principal = principal
        self._authenticated_token = raw
        return principal

    # ── Unified participant / ACL / approval REST handlers ──

    _ACL_CAPABILITY_BY_KIND = {
        "terminal": "terminal.use",
        "workspace": "terminal.use",
        "browser": "browser.use",
        "thread": "talk.use",
        "group": "talk.use",
        "moment": "moments.use",
        "calendar": "calendar.self",
        "showcase": "showcase.use",
        "task": "tasks.use",
    }

    def post_auth_challenge(self, body):
        participant_id = str(body.get("participant_id") or "").strip()
        if not participant_id:
            raise ValueError("participant_id is required")
        ttl_sec = float(body.get("ttl_sec") or 120.0)
        self._json(self.server.auth.create_challenge(participant_id, ttl_sec=ttl_sec))

    def post_auth_token(self, body):
        result = self.server.auth.exchange_challenge(
            challenge_id=str(body.get("challenge_id") or ""),
            participant_id=str(body.get("participant_id") or ""),
            signature_b64=str(body.get("signature_b64") or ""),
            label=str(body.get("label") or "ed25519-session"),
            ttl_sec=float(body["ttl_sec"]) if body.get("ttl_sec") is not None else 3600.0,
        )
        self._json(result)

    def _sync_global_owner_file(self, profile: dict) -> None:
        """Mirror global owner display_name & bio into `<agents_root>/.owner.json` so all agents read it."""
        agents_dir = getattr(self.server, "agents_root", None)
        if agents_dir is None:
            agents_dir = self.server.root / "agents"
        owner_file = Path(agents_dir) / ".owner.json"
        existing: dict = {}
        if owner_file.is_file():
            try:
                raw = json.loads(owner_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    existing = raw
            except (OSError, ValueError):
                pass
        name = str(profile.get("display_name") or "").strip()[:80]
        bio = str(profile.get("bio") or "").strip()[:2000]
        if name:
            existing["owner_name"] = name
        existing["bio"] = bio
        try:
            from ..core import atomic_write

            owner_file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(owner_file, json.dumps(existing, ensure_ascii=False, indent=2) + "\n", private=True)
        except OSError:
            pass

    def _me_avatar_dir(self) -> Path:
        return Path(self.server.root) / "app" / "media" / "avatars"

    def _find_me_avatar(self, participant_id: str) -> Path | None:
        av_dir = self._me_avatar_dir()
        for ext in ("png", "jpg", "jpeg", "webp", "gif"):
            cand = av_dir / f"me_{participant_id}.{ext}"
            if cand.is_file() and not cand.is_symlink():
                return cand
        return None

    def get_me(self, query):
        principal = require_permission("profile.self", target="me", server=self.server)
        profile = self.server.auth.get_participant(principal.participant_id, include_permissions=True)
        if profile is None:
            raise UnauthorizedError("participant record not found")
        if getattr(self.server, "platform", None) is not None:
            profile["presence"] = self.server.platform.events.effective_presence(
                principal.participant_id, profile.get("presence")
            )
        profile["permissions"] = sorted(principal.permissions)
        self._json(profile)

    def patch_me(self, body):
        principal = require_permission("profile.self", target="me", server=self.server)
        bio_val = body.get("bio") if "bio" in body else body.get("about")
        updated = self.server.auth.update_profile(
            principal.participant_id,
            display_name=body.get("display_name"),
            bio=bio_val,
            avatar=body.get("avatar"),
            presence=body.get("presence"),
        )
        if principal.participant_id == getattr(self.server, "bootstrap_admin_id", "owner") and (
            "display_name" in body or "bio" in body or "about" in body
        ):
            self._sync_global_owner_file(updated)
        if getattr(self.server, "platform", None) is not None:
            if body.get("presence") is not None:
                self.server.platform.events.emit(
                    "presence",
                    "presence.updated",
                    principal.participant_id,
                    "participant",
                    principal.participant_id,
                    {"presence": updated.get("presence")},
                    audience=None,
                )
            if any(k in body for k in ("display_name", "bio", "about", "avatar")):
                self.server.platform.events.emit(
                    "profile",
                    "profile.updated",
                    principal.participant_id,
                    "participant",
                    principal.participant_id,
                    {
                        "display_name": updated.get("display_name"),
                        "bio": updated.get("bio", ""),
                        "avatar": updated.get("avatar"),
                    },
                    audience=None,
                )
        updated["permissions"] = sorted(principal.permissions)
        self._json(updated)

    def get_me_avatar(self, query):
        principal = require_permission("profile.self", target="me", server=self.server)
        from ..app_services.moments import detect_image_format

        path = self._find_me_avatar(principal.participant_id)
        if path is None:
            return self._error_envelope(HTTPStatus.NOT_FOUND, "not_found", "avatar not set")
        blob = path.read_bytes()
        fmt = detect_image_format(blob)
        mime = fmt[1] if fmt else "image/png"
        self._send_bytes(blob, mime, [("X-Content-Type-Options", "nosniff"), ("Cache-Control", "no-store")])

    def put_me_avatar(self, body: dict):
        principal = require_permission("profile.self", target="me", server=self.server)
        from ..app_services.moments import detect_image_format

        raw = bytes(body.get("data") or b"")
        if not raw:
            raise ValueError("avatar image data is empty")
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("avatar image exceeds 8 MB limit")
        fmt = detect_image_format(raw)
        if fmt is None:
            raise ValueError("unsupported avatar image format; use PNG, JPEG, WebP, or GIF")
        ext, mime = fmt
        av_dir = self._me_avatar_dir()
        av_dir.mkdir(parents=True, exist_ok=True)
        for old_ext in ("png", "jpg", "jpeg", "webp", "gif"):
            old = av_dir / f"me_{principal.participant_id}.{old_ext}"
            if old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
        dest = av_dir / f"me_{principal.participant_id}.{ext}"
        dest.write_bytes(raw)
        url = f"/api/me/avatar?v={int(time.time() * 1000)}"
        updated = self.server.auth.update_profile(
            principal.participant_id,
            avatar={"kind": "asset", "url": url},
        )
        if getattr(self.server, "platform", None) is not None:
            self.server.platform.events.emit(
                "profile",
                "profile.updated",
                principal.participant_id,
                "participant",
                principal.participant_id,
                {"avatar": updated.get("avatar")},
                audience=None,
            )
        updated["permissions"] = sorted(principal.permissions)
        self._json({"ok": True, "url": url, "mime": mime, "size": len(raw), "profile": updated})

    def delete_me_avatar(self, body: dict):
        principal = require_permission("profile.self", target="me", server=self.server)
        av_dir = self._me_avatar_dir()
        for old_ext in ("png", "jpg", "jpeg", "webp", "gif"):
            old = av_dir / f"me_{principal.participant_id}.{old_ext}"
            if old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
        updated = self.server.auth.update_profile(
            principal.participant_id,
            avatar={"kind": "none", "url": None},
        )
        if getattr(self.server, "platform", None) is not None:
            self.server.platform.events.emit(
                "profile",
                "profile.updated",
                principal.participant_id,
                "participant",
                principal.participant_id,
                {"avatar": updated.get("avatar")},
                audience=None,
            )
        updated["permissions"] = sorted(principal.permissions)
        self._json({"ok": True, "profile": updated})

    def get_participants(self, query):
        principal = require_any_permission(("participant.manage", "partner.read"), target="participants", server=self.server)
        status = (query.get("status") or ["active"])[0]
        include_perms = principal.has_permission("participant.manage")
        rows = self.server.auth.list_participants(status=status, include_permissions=include_perms)
        self._json({"participants": rows})

    def post_participants(self, body):
        principal = require_permission("participant.manage", target="participants", server=self.server)
        created = self.server.auth.create_participant(
            participant_id=body.get("participant_id"),
            display_name=str(body.get("display_name") or ""),
            avatar=body.get("avatar"),
            public_key_b64=body.get("public_key_b64"),
            permissions=body.get("permissions"),
            granted_by=principal.participant_id,
        )
        pid = str(created.get("participant_id") or "").strip()
        if pid:
            self.server.platform.notify_participant_ready(pid)
        self._json(created, HTTPStatus.CREATED)

    def patch_participant_permissions(self, participant_id: str, body: dict):
        principal = require_permission(
            "participant.manage",
            target=f"participant:{participant_id}",
            server=self.server,
        )
        updated = self.server.auth.update_permissions(
            participant_id,
            grant=body.get("grant"),
            revoke=body.get("revoke"),
            set_perms=body.get("set"),
            actor_id=principal.participant_id,
        )
        self._json(updated)

    def post_participant_tokens(self, participant_id: str, body: dict):
        principal = self.principal
        assert principal is not None
        scopes = body.get("scopes")
        if principal.has_permission("participant.manage"):
            pass
        elif principal.participant_id == participant_id:
            if scopes is None:
                scopes = sorted(principal.permissions)
            else:
                requested = set(scopes)
                if not requested <= set(principal.permissions):
                    raise PermissionDeniedError(
                        "cannot mint self token with permissions outside current scope",
                        permission="participant.manage",
                        target=f"participant:{participant_id}",
                    )
        else:
            raise PermissionDeniedError(
                "missing required permission: participant.manage",
                permission="participant.manage",
                target=f"participant:{participant_id}",
                next_action=f"grant participant.manage via PATCH /api/participants/{principal.participant_id}/permissions",
            )
        issued = self.server.auth.issue_token(
            participant_id,
            label=str(body.get("label") or ""),
            scopes=scopes,
            ttl_sec=float(body["ttl_sec"]) if body.get("ttl_sec") is not None else None,
            kind="bearer",
        )
        self._json(issued, HTTPStatus.CREATED)

    def delete_participant_token(self, participant_id: str, token_id: str, body: dict):
        principal = self.principal
        assert principal is not None
        if not principal.has_permission("participant.manage") and principal.participant_id != participant_id:
            raise PermissionDeniedError(
                "missing required permission: participant.manage",
                permission="participant.manage",
                target=f"token:{token_id}",
            )
        self._json(self.server.auth.revoke_token(participant_id, token_id))

    def get_acl(self, query):
        object_kind = str((query.get("object_kind") or [""])[0]).strip()
        object_id = str((query.get("object_id") or [""])[0]).strip()
        if not object_kind or not object_id:
            raise ValueError("object_kind and object_id are required")
        if not self.server.acl.can_manage_object(object_kind, object_id, self.principal):
            raise PermissionDeniedError(
                f"not authorized to inspect ACL for {object_kind}:{object_id}",
                permission="participant.manage",
                target=f"{object_kind}:{object_id}",
            )
        self._json({
            "object_kind": object_kind,
            "object_id": object_id,
            "rules": self.server.acl.list_rules(object_kind, object_id),
        })

    def put_acl(self, body):
        object_kind = str(body.get("object_kind") or "").strip()
        object_id = str(body.get("object_id") or "").strip()
        subject_id = str(body.get("subject_id") or "").strip()
        action = str(body.get("action") or "").strip()
        effect = str(body.get("effect") or "").strip()
        if not (object_kind and object_id and subject_id and action and effect):
            raise ValueError("object_kind, object_id, subject_id, action, and effect are required")
        if not self.server.acl.can_manage_object(object_kind, object_id, self.principal):
            raise PermissionDeniedError(
                f"not authorized to manage ACL for {object_kind}:{object_id}",
                permission="participant.manage",
                target=f"{object_kind}:{object_id}",
            )
        rule = self.server.acl.set_rule(
            object_kind,
            object_id,
            subject_id,
            action,
            effect,
            approvers=body.get("approvers"),
            updated_by=self.principal.participant_id,
        )
        self._json({"ok": True, "rule": rule})

    def delete_acl(self, body):
        object_kind = str(body.get("object_kind") or "").strip()
        object_id = str(body.get("object_id") or "").strip()
        subject_id = str(body.get("subject_id") or "").strip()
        action = str(body.get("action") or "").strip()
        if not (object_kind and object_id and subject_id and action):
            raise ValueError("object_kind, object_id, subject_id, and action are required")
        if not self.server.acl.can_manage_object(object_kind, object_id, self.principal):
            raise PermissionDeniedError(
                f"not authorized to manage ACL for {object_kind}:{object_id}",
                permission="participant.manage",
                target=f"{object_kind}:{object_id}",
            )
        deleted = self.server.acl.delete_rule(object_kind, object_id, subject_id, action)
        self._json({"ok": True, "deleted": deleted})

    def post_acl_check(self, body):
        object_kind = str(body.get("object_kind") or "").strip()
        object_id = str(body.get("object_id") or "").strip()
        action = str(body.get("action") or "").strip()
        if not (object_kind and object_id and action):
            raise ValueError("object_kind, object_id, and action are required")
        cap = self._ACL_CAPABILITY_BY_KIND.get(object_kind)
        if cap is not None:
            require_permission(cap, target=f"{object_kind}:{object_id}", server=self.server)
        decision = self.server.acl.enforce(
            object_kind,
            object_id,
            self.principal,
            action,
            default=str(body.get("default") or "deny"),
            approval_store=self.server.approvals,
            scope_summary=str(body.get("scope_summary") or ""),
            request_payload=body.get("request_payload") if isinstance(body.get("request_payload"), dict) else None,
            ttl_sec=float(body["ttl_sec"]) if body.get("ttl_sec") is not None else 1800.0,
        )
        self._json({
            "ok": True,
            "effect": decision.effect,
            "object_kind": object_kind,
            "object_id": object_id,
            "action": action,
            "participant_id": self.principal.participant_id,
        })

    def get_approvals(self, query):
        status = (query.get("status") or ["pending"])[0]
        limit = int((query.get("limit") or ["100"])[0])
        rows = self.server.approvals.list_for(self.principal, status=status, limit=limit)
        self._json({"approvals": rows})

    def post_approval_decide(self, approval_id: str, body: dict):
        decision = str(body.get("decision") or "").strip()
        row = self.server.approvals.decide(
            approval_id,
            self.principal,
            decision,
            reason=str(body.get("reason") or ""),
            remember_scope=body.get("remember_scope"),
        )
        if getattr(self.server, "platform", None) is not None:
            self.server.platform.events.emit(
                "approval",
                "approval.decided",
                self.principal.participant_id,
                "approval",
                approval_id,
                {
                    "approval_id": approval_id,
                    "status": row.get("status"),
                    "decision": decision,
                    "object_kind": row.get("object_kind"),
                    "object_id": row.get("object_id"),
                    "action": row.get("action"),
                    "remember_scope": row.get("remember_scope"),
                },
                audience={"participants": [row.get("requester_id"), self.principal.participant_id], "perm": "approval.decide"},
            )
        self._json({"ok": True, "approval": row})

    # ── App Platform Capability Handlers (Capabilities 1-8, Partners, Search, Events) ──

    @staticmethod
    def _q1(query: dict, key: str, default=None):
        vals = query.get(key)
        return vals[0] if vals else default

    def _read_binary_upload(self, max_bytes: int) -> dict:
        """Parse raw binary, multipart/form-data, or JSON base64 upload within `max_bytes`."""
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        ct_full = self.headers.get("Content-Type") or ""
        ct = ct_full.split(";", 1)[0].strip().lower()
        if ct == "application/json":
            raw_json = self._body()
            b64 = raw_json.get("data_b64") or raw_json.get("data") or ""
            try:
                blob = base64.b64decode(str(b64), validate=True)
            except Exception as exc:
                raise ValueError("invalid base64 payload") from exc
            if len(blob) > max_bytes:
                raise Problem(f"upload exceeds {max_bytes / 1024 / 1024:g} MB limit", "send something smaller", code="too_large")
            return {
                "data": blob,
                "filename": str(raw_json.get("filename") or "upload.bin"),
                "mime": str(raw_json.get("mime") or ""),
                "scope_kind": str(raw_json.get("scope_kind") or "general"),
                "scope_id": str(raw_json.get("scope_id") or ""),
            }
        # Allow a modest framing cushion over max_bytes so service-level limit checks produce crisp 400s.
        transport_cap = max_bytes + 512 * 1024
        if not 0 <= size <= transport_cap:
            self._discard_body()
            raise Problem(
                f"the upload is larger than the {max_bytes / 1024 / 1024:g} MB this route takes",
                "send something smaller",
                code="too_large",
            )
        self._body_read = True
        raw_bytes = self.rfile.read(size) if size > 0 else b""
        if ct == "multipart/form-data":
            header_block = f"Content-Type: {ct_full}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", errors="ignore")
            msg = BytesParser(policy=_EMAIL_POLICY).parsebytes(header_block + raw_bytes)
            if msg.is_multipart():
                for part in msg.iter_parts():
                    filename = part.get_filename()
                    payload = part.get_payload(decode=True)
                    if payload is not None and (filename or part.get_content_disposition() == "form-data"):
                        return {
                            "data": payload,
                            "filename": filename or "upload.bin",
                            "mime": part.get_content_type() or "",
                            "scope_kind": "general",
                            "scope_id": "",
                        }
            raise ValueError("multipart body contained no file part")
        filename = (self.headers.get("X-Filename") or "upload.bin").strip()
        return {
            "data": raw_bytes,
            "filename": filename,
            "mime": ct,
            "scope_kind": (self.headers.get("X-Scope-Kind") or "general").strip(),
            "scope_id": (self.headers.get("X-Scope-Id") or "").strip(),
        }

    @staticmethod
    def _binary_upload_limit(method: str, path: str) -> int | None:
        if method == "POST" and path == "/api/moments/media":
            return 4 * 1024 * 1024
        if method == "POST" and path == "/api/app/attachments":
            return 20 * 1024 * 1024
        if method == "PUT" and (path == "/api/me/avatar" or re.fullmatch(r"/api/partners/[^/]+/avatar", path)):
            return 8 * 1024 * 1024
        return None

    # Talk (Capabilities 1 & 2)
    def get_talk_threads(self, query):
        res = self.server.platform.talk.list_threads(
            self.principal,
            thread_type=str(self._q1(query, "type", "all")),
            include_hidden=str(self._q1(query, "include_hidden", "")).lower() in ("1", "true", "yes"),
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def get_talk_thread_messages(self, thread_id: str, query: dict):
        res = self.server.platform.talk.get_messages(
            self.principal,
            thread_id,
            before=self._q1(query, "before"),
            after=self._q1(query, "after"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def get_talk_thread_files(self, thread_id: str, query: dict):
        path_arg = str(self._q1(query, "path", "") or "").strip()
        if path_arg:
            res = self.server.platform.talk.read_thread_file(self.principal, thread_id, path_arg)
        else:
            res = self.server.platform.talk.list_thread_files(
                self.principal,
                thread_id,
                prefix=str(self._q1(query, "prefix", "") or ""),
            )
        self._json(res)

    def get_talk_search(self, query):
        tid = str(self._q1(query, "thread_id", "") or "").strip()
        if not tid:
            raise ValueError("thread_id is required")
        res = self.server.platform.talk.search_messages(
            self.principal,
            tid,
            q=str(self._q1(query, "q", "") or ""),
            kind=str(self._q1(query, "kind", "all") or "all"),
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def post_talk_dm(self, body):
        res = self.server.platform.talk.get_or_create_dm(self.principal, str(body.get("peer_id") or ""))
        self._json(res)

    def post_talk_create_group(self, body):
        res = self.server.platform.talk.create_group(
            self.principal,
            str(body.get("title") or ""),
            body.get("members") if isinstance(body.get("members"), list) else [],
        )
        self._json(res, HTTPStatus.CREATED)

    def post_talk_send(self, body):
        res = self.server.platform.talk.send_message(self.principal, body)
        self._json(res, HTTPStatus.CREATED)

    def post_talk_msg_act(self, body):
        res = self.server.platform.talk.message_action(self.principal, body)
        self._json(res)

    def post_talk_thread_act(self, body):
        res = self.server.platform.talk.thread_action(self.principal, body)
        self._json(res)

    def post_talk_read(self, body):
        res = self.server.platform.talk.mark_read(self.principal, body)
        self._json(res)

    # Moments (Capability 3)
    def get_moments_feed(self, query):
        res = self.server.platform.moments.feed(
            self.principal,
            author_id=self._q1(query, "author_id"),
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def get_moments_media_item(self, media_id: str, query: dict):
        require_permission("moments.use", target=f"moment_media:{media_id}", server=self.server)
        found = self.server.platform.moments.read_media(media_id)
        if found is None:
            return self._error_envelope(HTTPStatus.NOT_FOUND, "not_found", f"media {media_id!r} not found")
        blob, mime = found
        self._send_bytes(
            blob,
            mime,
            [("X-Content-Type-Options", "nosniff"), ("Cache-Control", "private, max-age=31536000, immutable")],
        )

    def post_moments_publish(self, body):
        res = self.server.platform.moments.publish(self.principal, body)
        self._json(res, HTTPStatus.CREATED)

    def post_moments_delete(self, body):
        res = self.server.platform.moments.delete(self.principal, str(body.get("moment_id") or ""))
        self._json(res)

    def post_moments_like(self, body):
        explicit = body["liked"] if "liked" in body and isinstance(body["liked"], bool) else None
        res = self.server.platform.moments.toggle_like(self.principal, str(body.get("moment_id") or ""), explicit=explicit)
        self._json(res)

    def post_moments_comment(self, body):
        res = self.server.platform.moments.comment(
            self.principal,
            str(body.get("moment_id") or ""),
            str(body.get("text") or ""),
            reply_to=body.get("reply_to"),
        )
        self._json(res, HTTPStatus.CREATED)

    def post_moments_delete_comment(self, body):
        res = self.server.platform.moments.delete_comment(
            self.principal,
            str(body.get("moment_id") or ""),
            str(body.get("comment_id") or ""),
        )
        self._json(res)

    def post_moments_read(self, body):
        res = self.server.platform.moments.mark_read(self.principal, body)
        self._json(res)

    def post_moments_media(self, body):
        res = self.server.platform.moments.upload_media(
            self.principal,
            bytes(body.get("data") or b""),
            filename=str(body.get("filename") or ""),
        )
        self._json(res, HTTPStatus.CREATED)

    # Calendar (Capability 4)
    def get_calendar_events(self, query):
        res = self.server.platform.calendar.list_events(
            self.principal,
            scope=str(self._q1(query, "scope", "self") or "self"),
            from_raw=self._q1(query, "from"),
            to_raw=self._q1(query, "to"),
            tz=self._q1(query, "tz"),
            q=self._q1(query, "q"),
        )
        self._json(res)

    def post_calendar_events(self, body):
        res = self.server.platform.calendar.create_event(self.principal, body)
        self._json(res, HTTPStatus.CREATED)

    def patch_calendar_event(self, event_id: str, body: dict):
        res = self.server.platform.calendar.update_event(self.principal, event_id, body)
        self._json(res)

    def delete_calendar_event(self, event_id: str, body: dict):
        res = self.server.platform.calendar.delete_event(self.principal, event_id)
        self._json(res)

    def post_calendar_event_restore(self, event_id: str, body: dict):
        res = self.server.platform.calendar.restore_event(self.principal, event_id)
        self._json(res)

    # Browser (Capability 5)
    def get_browser_pages(self, query):
        res = self.server.platform.browser.list_pages(
            self.principal,
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def get_browser_page(self, page_id: str, query: dict):
        res = self.server.platform.browser.get_page(
            self.principal,
            page_id,
            offset=int(self._q1(query, "offset", "0")),
            limit=int(self._q1(query, "limit", "4000")),
            fmt=str(self._q1(query, "format", "text") or "text"),
        )
        self._json(res)

    def post_browser_open(self, body):
        res = self.server.platform.browser.open_url(self.principal, str(body.get("url") or ""))
        self._json(res, HTTPStatus.CREATED)

    def delete_browser_page(self, page_id: str, body: dict):
        res = self.server.platform.browser.close_page(self.principal, page_id)
        self._json(res)

    def post_browser_search(self, body):
        res = self.server.platform.browser.search(
            self.principal,
            str(body.get("query") or ""),
            limit=int(body.get("limit") or 10),
        )
        self._json(res)

    def get_browser_subscriptions(self, query):
        res = self.server.platform.browser.list_subscriptions(
            self.principal,
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def post_browser_subscriptions(self, body):
        res = self.server.platform.browser.add_subscription(
            self.principal,
            str(body.get("url") or ""),
            title=body.get("title"),
        )
        self._json(res, HTTPStatus.CREATED)

    def post_browser_subscription_poll(self, sub_id: str, body: dict):
        res = self.server.platform.browser.poll_subscription(self.principal, sub_id)
        self._json(res)

    def delete_browser_subscription(self, sub_id: str, body: dict):
        res = self.server.platform.browser.delete_subscription(self.principal, sub_id)
        self._json(res)

    # Terminal (Capability 6)
    def post_terminal_exec(self, body):
        res = self.server.platform.terminal.exec_command(self.principal, body)
        self._json(res)

    def get_terminal_exec_item(self, exec_id: str, query: dict):
        res = self.server.platform.terminal.get_exec(self.principal, exec_id)
        self._json(res)

    def post_terminal_exec_cancel(self, exec_id: str, body: dict):
        res = self.server.platform.terminal.cancel_exec(self.principal, exec_id)
        self._json(res)

    # Showcase (Capability 7)
    def get_showcase_items(self, query):
        res = self.server.platform.showcase.list_items(
            self.principal,
            kind=str(self._q1(query, "kind", "all") or "all"),
            author_id=self._q1(query, "author_id"),
            tag=self._q1(query, "tag"),
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def get_showcase_item(self, item_id: str, query: dict):
        res = self.server.platform.showcase.get_item(self.principal, item_id)
        self._json(res)

    def post_showcase_items(self, body):
        res = self.server.platform.showcase.publish_item(self.principal, body)
        self._json(res, HTTPStatus.CREATED)

    def delete_showcase_item(self, item_id: str, body: dict):
        res = self.server.platform.showcase.delete_item(self.principal, item_id)
        self._json(res)

    def post_showcase_item_comments(self, item_id: str, body: dict):
        res = self.server.platform.showcase.add_comment(
            self.principal,
            item_id,
            str(body.get("text") or ""),
            reply_to=body.get("reply_to"),
        )
        self._json(res, HTTPStatus.CREATED)

    def post_showcase_catalog_materialize(self, entry_id: str, body: dict):
        res = self.server.platform.showcase.materialize_catalog(
            self.principal,
            entry_id,
            action=str(body.get("action") or "open"),
        )
        self._json(res, HTTPStatus.CREATED)

    # Tasks Bulletin Board (Capability 8)
    def get_tasks(self, query):
        res = self.server.platform.tasks.list_tasks(
            self.principal,
            status=self._q1(query, "status"),
            assignee_id=self._q1(query, "assignee_id"),
            creator_id=self._q1(query, "creator_id"),
            cursor=self._q1(query, "cursor"),
            limit=int(self._q1(query, "limit", "50")),
        )
        self._json(res)

    def get_task_item(self, task_id: str, query: dict):
        res = self.server.platform.tasks.get_task(self.principal, task_id)
        self._json(res)

    def post_tasks(self, body):
        res = self.server.platform.tasks.create(self.principal, body)
        self._json(res, HTTPStatus.CREATED)

    def post_task_claim(self, task_id: str, body: dict):
        res = self.server.platform.tasks.claim(self.principal, task_id)
        self._json(res)

    def patch_task_item(self, task_id: str, body: dict):
        res = self.server.platform.tasks.update(self.principal, task_id, body)
        self._json(res)

    def delete_task_item(self, task_id: str, body: dict):
        res = self.server.platform.tasks.delete(self.principal, task_id)
        self._json(res)

    # Partners Directory
    def get_partners(self, query):
        res = self.server.platform.partners.list_partners(self.principal)
        self._json(res)

    def get_partner_item(self, partner_id: str, query: dict):
        res = self.server.platform.partners.get_partner(self.principal, partner_id)
        self._json(res)

    def post_partners(self, body):
        res = self.server.platform.partners.create_partner(self.principal, body)
        self._json(res, HTTPStatus.CREATED)

    def patch_partner_item(self, partner_id: str, body: dict):
        res = self.server.platform.partners.update_partner(self.principal, partner_id, body)
        self._json(res)

    def delete_partner_item(self, partner_id: str, body: dict):
        res = self.server.platform.partners.delete_partner(self.principal, partner_id)
        self._json(res)

    def get_partner_avatar(self, partner_id: str, query: dict):
        found = self.server.platform.partners.get_avatar(partner_id)
        if found is None:
            return self._error_envelope(HTTPStatus.NOT_FOUND, "not_found", f"avatar for {partner_id!r} not found")
        blob, mime = found
        self._send_bytes(blob, mime, [("X-Content-Type-Options", "nosniff")])

    def put_partner_avatar(self, partner_id: str, body: dict):
        res = self.server.platform.partners.put_avatar(self.principal, partner_id, bytes(body.get("data") or b""))
        self._json(res)

    def get_partner_appearance(self, partner_id: str, query: dict):
        res = self.server.platform.partners.get_appearance(self.principal, partner_id)
        self._json(res)

    def put_partner_appearance(self, partner_id: str, body: dict):
        appearance = body.get("appearance") if isinstance(body.get("appearance"), dict) else body
        res = self.server.platform.partners.put_appearance(self.principal, partner_id, appearance)
        self._json(res)

    # Unified Settings & Dual-Scope SSOT (Contract §3.3)
    def _settings_data_dir(self) -> Path:
        app_obj = getattr(self.server, "app", None)
        if app_obj is not None and getattr(app_obj, "directory", None) is not None:
            return Path(app_obj.directory)
        return Path(self.server.root)

    def _settings_store(self) -> Settings:
        app_obj = getattr(self.server, "app", None)
        if app_obj is not None and getattr(app_obj, "settings", None) is not None:
            return app_obj.settings
        return Settings(self._settings_data_dir())

    def _apply_global_settings(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ValueError("send a JSON object of settings")
        raw_reset = body.get("reset")
        reset_pairs: list[tuple[str, str]] = []
        if raw_reset is not None:
            if not isinstance(raw_reset, (list, tuple)):
                raise ValueError("reset must be a list of setting names")
            for raw_name in raw_reset:
                sec, key = settings_mod.split(str(raw_name))
                if settings_mod.SCHEMA[sec][key].system:
                    raise ValueError(f"{sec}.{key} is kept by the system and cannot be reset")
                reset_pairs.append((sec, key))
        if "key" in body and not isinstance(body["key"], dict) and "key" not in settings_mod.SCHEMA:
            entries = {str(body["key"]): body.get("value")}
        elif "values" in body and isinstance(body["values"], dict) and "values" not in settings_mod.SCHEMA:
            entries = body["values"]
        else:
            entries = {k: v for k, v in body.items() if k != "reset"}
        checked = settings_mod.validate_scope_entries("global", entries, allow_none=False) if entries else {}
        store = self._settings_store()
        if checked:
            store.update(checked)
        for sec, key in reset_pairs:
            store.reset(sec, key)
        values = store.get()
        changed_keys = sorted(
            {f"{sec}.{key}" for sec, kv in checked.items() for key in kv}
            | {f"{sec}.{key}" for sec, key in reset_pairs}
        )
        if changed_keys and getattr(self.server, "platform", None) is not None:
            self.server.platform.events.emit(
                "system",
                "settings.updated",
                self.principal.participant_id if self.principal is not None else "system",
                "settings",
                "global",
                {"scope": "global", "keys": changed_keys},
                audience=None,
            )
        return values

    def get_settings_schema(self, query):
        require_permission("settings.global.read", target="settings:schema", server=self.server)
        raw_surface = self._q1(query, "surface")
        surface = str(raw_surface).strip().lower() if raw_surface else None
        try:
            doc = settings_mod.schema_document(surface=surface)
        except ValueError as exc:
            return self._error_envelope(
                HTTPStatus.BAD_REQUEST,
                "invalid_request",
                str(exc),
                target="settings:schema",
            )
        self._json(doc)

    def get_settings_global(self, query):
        require_permission("settings.global.read", target="settings:global", server=self.server)
        raw_surface = self._q1(query, "surface")
        surface = str(raw_surface).strip().lower() if raw_surface else None
        try:
            doc = settings_mod.schema_document(surface=surface)
        except ValueError as exc:
            return self._error_envelope(
                HTTPStatus.BAD_REQUEST,
                "invalid_request",
                str(exc),
                target="settings:global",
            )
        self._json({
            "version": doc["version"],
            "values": self._settings_store().get(),
            "schema": doc["schema"],
            "catalog": {"pages": doc["pages"]},
        })

    def patch_settings_global(self, body):
        require_permission("settings.global.write", target="settings:global", server=self.server)
        try:
            values = self._apply_global_settings(body)
        except ValueError as exc:
            return self._error_envelope(
                HTTPStatus.BAD_REQUEST,
                "invalid_request",
                str(exc),
                target="settings:global",
            )
        self._json({"ok": True, "values": values})

    def get_settings_identity(self, partner_id: str, query: dict):
        if self.principal is None or (
            self.principal.participant_id != partner_id and not self.principal.has_permission("partner.read")
        ):
            require_permission("partner.read", target=f"partner:{partner_id}", server=self.server)
        raw_surface = self._q1(query, "surface")
        surface = str(raw_surface).strip().lower() if raw_surface else None
        try:
            doc = settings_mod.schema_document(surface=surface)
            id_schema = settings_mod.identity_schema(surface=surface)
            id_store = IdentitySettings(self._settings_data_dir(), partner_id)
            snap = id_store.get(global_values=self._settings_store().get())
        except ValueError as exc:
            return self._error_envelope(
                HTTPStatus.BAD_REQUEST,
                "invalid_request",
                str(exc),
                target=f"partner:{partner_id}",
            )
        self._json({
            "version": doc["version"],
            "partner_id": id_store.partner_id,
            "identity": id_store.partner_id,
            "values": snap["values"],
            "own": snap["own"],
            "schema": id_schema,
            "catalog": {"pages": doc["pages"]},
        })

    def patch_settings_identity(self, partner_id: str, body: dict):
        if self.principal is None or (
            self.principal.participant_id != partner_id and not self.principal.has_permission("partner.update")
        ):
            require_permission("partner.update", target=f"partner:{partner_id}", server=self.server)
        if not isinstance(body, dict):
            return self._error_envelope(
                HTTPStatus.BAD_REQUEST,
                "invalid_request",
                "send a JSON object of identity settings",
                target=f"partner:{partner_id}",
            )
        if "key" in body and not isinstance(body["key"], dict) and "key" not in settings_mod.SCHEMA:
            entries = {str(body["key"]): body.get("value")}
        elif "values" in body and isinstance(body["values"], dict) and "values" not in settings_mod.SCHEMA:
            entries = body["values"]
        else:
            entries = body
        try:
            id_store = IdentitySettings(self._settings_data_dir(), partner_id)
            checked = settings_mod.validate_scope_entries("identity", entries, allow_none=True)
            snap = id_store.update(entries, global_values=self._settings_store().get())
        except ValueError as exc:
            return self._error_envelope(
                HTTPStatus.BAD_REQUEST,
                "invalid_request",
                str(exc),
                target=f"partner:{partner_id}",
            )
        changed_keys = sorted(f"{sec}.{key}" for sec, kv in checked.items() for key in kv)
        if changed_keys and getattr(self.server, "platform", None) is not None:
            self.server.platform.events.emit(
                "system",
                "settings.updated",
                self.principal.participant_id,
                "partner",
                id_store.partner_id,
                {"scope": "identity", "partner_id": id_store.partner_id, "keys": changed_keys},
                audience={"participants": [id_store.partner_id, self.principal.participant_id], "perm": "partner.read"},
            )
        doc = settings_mod.schema_document()
        self._json({
            "ok": True,
            "version": doc["version"],
            "partner_id": id_store.partner_id,
            "identity": id_store.partner_id,
            "values": snap["values"],
            "own": snap["own"],
            "schema": settings_mod.identity_schema(),
            "catalog": {"pages": doc["pages"]},
        })

    # Global Search & Events Stream & App Attachments Upload
    def get_search(self, query):
        res = self.server.platform.search.search(
            self.principal,
            str(self._q1(query, "q", "") or ""),
            scopes=self._q1(query, "scopes"),
            limit=int(self._q1(query, "limit", "20")),
        )
        self._json(res)

    def get_events_stream(self, query):
        last_id = (self.headers.get("Last-Event-ID") or "").strip()
        if last_id:
            try:
                after = int(last_id)
            except ValueError:
                after = 0
        else:
            try:
                after = int(self._q1(query, "after", "0") or 0)
            except ValueError:
                after = 0
        topics = self._q1(query, "topics")
        self.server.platform.events.stream_sse(
            self,
            self.principal,
            after=after,
            topics=topics,
            heartbeat_sec=KEEPALIVE_SECONDS,
        )

    def post_app_attachments_upload(self, body):
        res = self.server.platform.save_attachment(
            self.principal,
            bytes(body.get("data") or b""),
            filename=str(body.get("filename") or "attachment.bin"),
            mime=str(body.get("mime") or "") or None,
            scope_kind=str(body.get("scope_kind") or "general"),
            scope_id=str(body.get("scope_id") or ""),
        )
        self._json(res, HTTPStatus.CREATED)

    # Modules Workbench (Contract §3.3 / A2.3)
    def _packages_manager(self):
        app = getattr(self.server, "app", None)
        if app is not None and getattr(app, "packages", None) is not None:
            return app.packages
        mgr = getattr(self.server, "_fallback_packages", None)
        if mgr is None:
            from ..packages.manager import Packages

            mgr = Packages(self.server.root)
            self.server._fallback_packages = mgr
        return mgr

    def _packages_state(self) -> dict:
        app = getattr(self.server, "app", None)
        if app is not None and hasattr(app, "packages_state"):
            base = app.packages_state()
            mgr = getattr(app, "packages", None)
        else:
            from ..packages.describe import describe

            mgr = self._packages_manager()
            rows = mgr.installed()
            base = {
                "packages": [{**row, "shown": describe(row)} for row in rows],
                "problems": dict(getattr(mgr, "problems", {}) or {}),
                "auto_install": mgr.auto_install(),
                "registry": mgr.registry.base,
            }
        platform = getattr(self.server, "platform", None)
        if platform is not None and getattr(platform, "modules", None) is not None:
            return platform.modules.enrich_packages(base, packages_mgr=mgr)
        return base

    def get_app_packages(self, query):
        self._json(self._packages_state())

    def get_app_packages_tags(self, query):
        user_tags = self.server.platform.modules.list_tags()
        self._json({"ok": True, "user_tags": user_tags, "tags": user_tags})

    def put_app_packages_tags(self, body):
        require_permission("modules.manage", target="modules:tags", server=self.server)
        pkg_name = body.get("package_name") or body.get("name")
        tags = body.get("tags")
        if tags is None:
            tags = []
        res = self.server.platform.modules.set_tags(
            pkg_name,
            tags,
            actor_id=self.principal.participant_id,
        )
        self._json(res)

    def get_app_packages_profiles(self, query):
        self._json({"ok": True, "profiles": self.server.platform.modules.list_profiles()})

    def post_app_packages_profiles(self, body):
        require_permission("modules.manage", target="modules:profiles", server=self.server)
        res = self.server.platform.modules.save_profile(
            body.get("name"),
            body.get("states") if body.get("states") is not None else {},
            actor_id=self.principal.participant_id,
        )
        self._json(res)

    def delete_app_packages_profile(self, name: str, body):
        require_permission("modules.manage", target=f"modules:profile:{name}", server=self.server)
        res = self.server.platform.modules.delete_profile(
            name,
            actor_id=self.principal.participant_id,
        )
        self._json(res)

    def patch_app_packages_config(self, name: str, body):
        require_permission("modules.manage", target=f"modules:config:{name}", server=self.server)
        mgr = self._packages_manager()
        records = mgr.records()
        if name not in records:
            raise NotFoundError(f"package {name!r} is not installed", target=f"module:{name}")
        if bool(body.get("reset")):
            existing = self.server.platform.modules.get_config(name)
            default_on = bool(existing.get("default_enabled", True))
            updated = self.server.platform.modules.update_config(
                name,
                actor_id=self.principal.participant_id,
                reset=True,
            )
            user_pkgs = mgr.user().packages
            if name in user_pkgs and bool(user_pkgs[name].enabled) != default_on:
                mgr.enable(name, default_on)
            self._json({"ok": True, "config": updated, **self._packages_state()})
            return

        from ..app_services.modules import derive_param_specs

        param_specs = derive_param_specs(records[name][0].path)
        updated = self.server.platform.modules.update_config(
            name,
            actor_id=self.principal.participant_id,
            scope_mode=body.get("scope_mode"),
            workspace_id=body.get("workspace_id"),
            params=body.get("params"),
            param_specs=param_specs,
        )
        self._json({"ok": True, "config": updated, **self._packages_state()})

    def post_app_packages_reset(self, body):
        require_permission("modules.manage", target="modules:reset", server=self.server)
        mgr = self._packages_manager()
        old_configs = self.server.platform.modules.list_configs()
        res = self.server.platform.modules.reset_all(actor_id=self.principal.participant_id)
        for pkg_name, record in list(mgr.user().packages.items()):
            default_on = bool(old_configs.get(pkg_name, {}).get("default_enabled", True))
            if bool(record.enabled) != default_on:
                mgr.enable(pkg_name, default_on)
        self._json({"ok": True, "cleared": res["cleared"], **self._packages_state()})

    def post_app_packages_enable_with_deps(self, name: str, body):
        require_permission("modules.manage", target=f"modules:enable:{name}", server=self.server)
        mgr = self._packages_manager()
        installed_rows = mgr.installed()
        plan = self.server.platform.modules.resolve_enable_plan(name, installed_rows)
        if plan["missing_dependencies"]:
            missing = plan["missing_dependencies"]
            return self._json(
                {
                    "error": {
                        "code": "missing_dependencies",
                        "message": f"missing required dependencies for {name}: {', '.join(missing)}",
                        "target": f"module:{name}",
                        "next_action": "install missing dependencies first",
                    },
                    "missing_dependencies": missing,
                    "target": name,
                },
                HTTPStatus.CONFLICT,
            )
        user_pkgs = mgr.user().packages
        enabled_now: list[str] = []
        for pkg_name in plan["to_enable"]:
            if pkg_name in user_pkgs:
                mgr.enable(pkg_name, True)
                enabled_now.append(pkg_name)
        self.server.platform.events.emit(
            "system",
            "modules.updated",
            self.principal.participant_id,
            "module",
            name,
            {"action": "enable_with_deps", "package_name": name, "enabled": enabled_now},
            audience=None,
        )
        self._json({
            "ok": True,
            "enabled": enabled_now,
            "order": plan["order"],
            **self._packages_state(),
        })

    def _match_get_route(self, path: str):
        """Resolve REST GET routes (including parameterized paths)."""
        if path == "/api/events/stream":
            return self.get_events_stream
        if path == "/api/settings/schema":
            return self.get_settings_schema
        if path == "/api/settings/global":
            return self.get_settings_global
        m = re.fullmatch(r"/api/settings/identity/([^/]+)", path)
        if m:
            pid = unquote(m.group(1))
            return lambda query: self.get_settings_identity(pid, query)
        m = re.fullmatch(r"/api/talk/threads/([^/]+)/messages", path)
        if m:
            tid = unquote(m.group(1))
            return lambda query: self.get_talk_thread_messages(tid, query)
        m = re.fullmatch(r"/api/talk/threads/([^/]+)/files", path)
        if m:
            tid = unquote(m.group(1))
            return lambda query: self.get_talk_thread_files(tid, query)
        m = re.fullmatch(r"/api/moments/media/([^/]+)", path)
        if m:
            mid = unquote(m.group(1))
            return lambda query: self.get_moments_media_item(mid, query)
        m = re.fullmatch(r"/api/browser/pages/([^/]+)", path)
        if m:
            pid = unquote(m.group(1))
            return lambda query: self.get_browser_page(pid, query)
        m = re.fullmatch(r"/api/terminal/exec/([^/]+)", path)
        if m:
            eid = unquote(m.group(1))
            return lambda query: self.get_terminal_exec_item(eid, query)
        m = re.fullmatch(r"/api/showcase/items/([^/]+)", path)
        if m:
            iid = unquote(m.group(1))
            return lambda query: self.get_showcase_item(iid, query)
        m = re.fullmatch(r"/api/tasks/([^/]+)", path)
        if m:
            tid = unquote(m.group(1))
            return lambda query: self.get_task_item(tid, query)
        m = re.fullmatch(r"/api/partners/([^/]+)/avatar", path)
        if m:
            pid = unquote(m.group(1))
            return lambda query: self.get_partner_avatar(pid, query)
        m = re.fullmatch(r"/api/partners/([^/]+)/appearance", path)
        if m:
            pid = unquote(m.group(1))
            return lambda query: self.get_partner_appearance(pid, query)
        m = re.fullmatch(r"/api/partners/([^/]+)", path)
        if m:
            pid = unquote(m.group(1))
            return lambda query: self.get_partner_item(pid, query)
        if path.startswith("/api/"):
            return getattr(self, "get_" + path.removeprefix("/api/").replace("/", "_"), None)
        return None

    def _match_write_route(self, method: str, path: str):
        """Resolve REST write routes (including parameterized paths) for POST/PATCH/PUT/DELETE."""
        if method == "PATCH":
            if path == "/api/me":
                return self.patch_me
            if path == "/api/settings/global":
                return self.patch_settings_global
            m = re.fullmatch(r"/api/settings/identity/([^/]+)", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.patch_settings_identity(pid, body)
            m = re.fullmatch(r"/api/participants/([^/]+)/permissions", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.patch_participant_permissions(pid, body)
            m = re.fullmatch(r"/api/calendar/events/([^/]+)", path)
            if m:
                eid = unquote(m.group(1))
                return lambda body: self.patch_calendar_event(eid, body)
            m = re.fullmatch(r"/api/tasks/([^/]+)", path)
            if m:
                tid = unquote(m.group(1))
                return lambda body: self.patch_task_item(tid, body)
            m = re.fullmatch(r"/api/partners/([^/]+)", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.patch_partner_item(pid, body)
            m = re.fullmatch(r"/api/app/packages/([^/]+)/config", path)
            if m:
                pkg = unquote(m.group(1))
                return lambda body: self.patch_app_packages_config(pkg, body)
            return None
        if method == "PUT":
            if path == "/api/me/avatar":
                return self.put_me_avatar
            if path == "/api/acl":
                return self.put_acl
            if path == "/api/app/packages/tags":
                return self.put_app_packages_tags
            m = re.fullmatch(r"/api/partners/([^/]+)/avatar", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.put_partner_avatar(pid, body)
            m = re.fullmatch(r"/api/partners/([^/]+)/appearance", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.put_partner_appearance(pid, body)
            return None
        if method == "DELETE":
            if path == "/api/me/avatar":
                return self.delete_me_avatar
            if path == "/api/acl":
                return self.delete_acl
            m = re.fullmatch(r"/api/app/packages/profiles/([^/]+)", path)
            if m:
                pname = unquote(m.group(1))
                return lambda body: self.delete_app_packages_profile(pname, body)
            m = re.fullmatch(r"/api/participants/([^/]+)/tokens/([^/]+)", path)
            if m:
                pid, tid = unquote(m.group(1)), unquote(m.group(2))
                return lambda body: self.delete_participant_token(pid, tid, body)
            m = re.fullmatch(r"/api/calendar/events/([^/]+)", path)
            if m:
                eid = unquote(m.group(1))
                return lambda body: self.delete_calendar_event(eid, body)
            m = re.fullmatch(r"/api/browser/pages/([^/]+)", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.delete_browser_page(pid, body)
            m = re.fullmatch(r"/api/browser/subscriptions/([^/]+)", path)
            if m:
                sid = unquote(m.group(1))
                return lambda body: self.delete_browser_subscription(sid, body)
            m = re.fullmatch(r"/api/showcase/items/([^/]+)", path)
            if m:
                iid = unquote(m.group(1))
                return lambda body: self.delete_showcase_item(iid, body)
            m = re.fullmatch(r"/api/tasks/([^/]+)", path)
            if m:
                tid = unquote(m.group(1))
                return lambda body: self.delete_task_item(tid, body)
            m = re.fullmatch(r"/api/partners/([^/]+)", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.delete_partner_item(pid, body)
            return None
        if method == "POST":
            if path == "/api/app/attachments":
                return self.post_app_attachments_upload
            if path == "/api/app/packages/reset":
                return self.post_app_packages_reset
            if path == "/api/app/packages/profiles":
                return self.post_app_packages_profiles
            m = re.fullmatch(r"/api/app/packages/([^/]+)/enable-with-deps", path)
            if m:
                pkg = unquote(m.group(1))
                return lambda body: self.post_app_packages_enable_with_deps(pkg, body)
            m = re.fullmatch(r"/api/participants/([^/]+)/tokens", path)
            if m:
                pid = unquote(m.group(1))
                return lambda body: self.post_participant_tokens(pid, body)
            m = re.fullmatch(r"/api/approvals/([^/]+)/decide", path)
            if m:
                aid = unquote(m.group(1))
                return lambda body: self.post_approval_decide(aid, body)
            m = re.fullmatch(r"/api/calendar/events/([^/]+)/restore", path)
            if m:
                eid = unquote(m.group(1))
                return lambda body: self.post_calendar_event_restore(eid, body)
            m = re.fullmatch(r"/api/browser/subscriptions/([^/]+)/poll", path)
            if m:
                sid = unquote(m.group(1))
                return lambda body: self.post_browser_subscription_poll(sid, body)
            m = re.fullmatch(r"/api/terminal/exec/([^/]+)/cancel", path)
            if m:
                eid = unquote(m.group(1))
                return lambda body: self.post_terminal_exec_cancel(eid, body)
            m = re.fullmatch(r"/api/showcase/items/([^/]+)/comments", path)
            if m:
                iid = unquote(m.group(1))
                return lambda body: self.post_showcase_item_comments(iid, body)
            m = re.fullmatch(r"/api/showcase/catalog/([^/]+)/materialize", path)
            if m:
                eid = unquote(m.group(1))
                return lambda body: self.post_showcase_catalog_materialize(eid, body)
            m = re.fullmatch(r"/api/tasks/([^/]+)/claim", path)
            if m:
                tid = unquote(m.group(1))
                return lambda body: self.post_task_claim(tid, body)
            if path == "/api/acl/check":
                return self.post_acl_check
            if path == "/api/participants":
                return self.post_participants
            if path == "/api/partners":
                return self.post_partners
            route = getattr(self, "post_" + path.removeprefix("/api/").replace("/", "_"), None)
            if path.startswith("/api/") and route is not None:
                return route
            handler = package_api(path)
            if handler is not None:
                return lambda body: self._answer(handler(self.server, body))
        return None

    # Requests.

    def do_GET(self):
        self.answered = False
        self._idem_capture = None
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if url.path.startswith("/static/"):
            return self._static(url.path[len("/static/"):])
        found = pages()
        if self._authenticate(query) is None:
            if url.path in found:
                return self._send(HTTPStatus.UNAUTHORIZED, b"Open the address the-harness app printed (it has the "
                                                           b"session key).\n", "text/plain; charset=utf-8")
            return self._error_envelope(
                HTTPStatus.UNAUTHORIZED,
                "unauthorized",
                "missing or invalid participant token",
                next_action="authenticate with a valid Bearer token or Ed25519 challenge",
            )
        clean_query = sanitize_caller_fields(query)
        try:
            self._check_csrf(write=False)
            with current_http_method_scope("GET"), current_principal_scope(self.principal):
                if url.path in found:
                    folder, page = found[url.path]
                    return self._page(query, page or self.server.page, folder, diagnose=url.path == "/")
                route = self._match_get_route(url.path)
                if not url.path.startswith("/api/") or route is None:
                    if url.path.startswith("/api/app/attachments/"):
                        raw_att_id = unquote(url.path[len("/api/app/attachments/"):])
                        if getattr(self.server, "platform", None) is not None:
                            found_att = self.server.platform.read_attachment(self.principal, raw_att_id)
                            if found_att is not None:
                                blob, mime, fname = found_att
                                serve_mime, att_headers = _safe_attachment_response(mime, fname)
                                return self._send_bytes(blob, serve_mime, att_headers)
                    handler = package_api(url.path)
                    extra = {}
                    if handler is None and url.path.startswith("/api/app/attachments/"):
                        handler = package_api("/api/app/attachments")
                        extra["_raw_id"] = url.path[len("/api/app/attachments/"):]
                    if handler is None:
                        return self._error(HTTPStatus.NOT_FOUND, "no such route")
                    data = {**{key: values[0] for key, values in clean_query.items() if key != "token"}, **extra}
                    return self._answer(handler(self.server, data))
                return route(clean_query)
        except AuthError as error:
            return self._auth_error(error)
        except (Problem, ValueError, KeyError) as error:
            return self._refused(error)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return None
        except Exception as error:
            return self._failed(error)

    def _failed(self, error):
        """Any other error of a route (a bug, or a package's code that does not fit): logged,
        and answered with what it was, so the client says why instead of losing the connection."""
        traceback.print_exc()
        if getattr(self, "answered", False):
            return None  # part of an answer was sent: nothing more can be said on it
        return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(error).__name__}: {error}")

    do_HEAD = do_GET

    def _dispatch_write(self, method: str):
        self.answered = False
        self._body_read = False
        self._idem_capture = None
        url = urlparse(self.path)

        # Public Ed25519 challenge-response auth endpoints (no bearer token required).
        if method == "POST" and url.path in ("/api/auth/challenge", "/api/auth/token"):
            self.server.touch()
            try:
                self._check_csrf(write=True)
                body = self._body()
                if url.path == "/api/auth/challenge":
                    return self.post_auth_challenge(body)
                return self.post_auth_token(body)
            except AuthError as error:
                self._discard_body()
                return self._auth_error(error)
            except (Problem, ValueError, KeyError) as error:
                return self._refused(error)
            except Exception as error:
                return self._failed(error)

        if self._authenticate({}) is None:
            self._discard_body()
            return self._error_envelope(
                HTTPStatus.UNAUTHORIZED,
                "unauthorized",
                "missing or invalid participant token",
                next_action="authenticate with a valid Bearer token or Ed25519 challenge",
            )
        try:
            self._check_csrf(write=True)
        except AuthError as error:
            self._discard_body()
            return self._auth_error(error)
        route = self._match_write_route(method, url.path)
        if route is None:
            self._discard_body()
            return self._error(HTTPStatus.NOT_FOUND, "no such route")

        idem_key = (self.headers.get("Idempotency-Key") or "").strip()
        try:
            upload_limit = self._binary_upload_limit(method, url.path)
            if upload_limit is not None:
                raw_body = self._read_binary_upload(upload_limit)
                clean_body = raw_body
            else:
                raw_body = self._optional_body() if method == "DELETE" else self._body()
                clean_body = sanitize_caller_fields(raw_body)
            with current_http_method_scope(method), current_principal_scope(self.principal):
                if idem_key:
                    idem_tuple = (self.principal.participant_id, method, url.path, idem_key)
                    with self.server.idempotency_lock(idem_tuple):
                        cached = self.server.auth.get_idempotency(*idem_tuple)
                        if cached is not None:
                            cached_status, cached_payload = cached
                            return self._json(cached_payload, cached_status)
                        self._idem_capture = idem_tuple
                        try:
                            return route(clean_body)
                        finally:
                            self._idem_capture = None
                return route(clean_body)
        except AuthError as error:
            return self._auth_error(error)
        except ChoiceRequired as error:
            return self._json({"error": str(error), "choice_required": error.choice}, HTTPStatus.CONFLICT)
        except (Problem, ValueError, KeyError, RuntimeError, OSError) as error:
            return self._refused(error)
        except Exception as error:
            return self._failed(error)

    def do_POST(self):
        return self._dispatch_write("POST")

    def do_PATCH(self):
        return self._dispatch_write("PATCH")

    def do_PUT(self):
        return self._dispatch_write("PUT")

    def do_DELETE(self):
        return self._dispatch_write("DELETE")

    def _refused(self, error):
        """A request that was refused (400): {"error", "code"} and its "fix" and "log" where
        there are any. The reason is what a person reads: the error's own words, never its
        Python class (that is the `code` of an error that names no kind of its own); a field
        the request lacks is said as that."""
        if isinstance(error, KeyError) and not isinstance(error, Problem):
            field = error.args[0] if error.args else ""
            error = Problem(f"the request needs {field!r}" if isinstance(field, str) and field.isidentifier()
                            else f"not found: {field}", "send it with the request" if isinstance(field, str)
                            and field.isidentifier() else "", code="missing")
        return self._json(explain(error).as_dict(), HTTPStatus.BAD_REQUEST)

    def _answer(self, answer):
        """A package handler's answer: JSON, a tuple (body, content type, headers), or a
        callable(handler) that writes a streaming response (SSE) directly."""
        if callable(answer):
            return answer(self)
        if isinstance(answer, tuple):
            body, content_type, headers = answer
            return self._send_bytes(body, content_type, headers)
        return self._json(answer)

    def _conversation(self, body):
        run = self.server.conversations.resolve(body.get("run"))
        if run is None:
            raise ValueError("this server does not run that conversation")
        return self.server.conversations[run]

    def get_options(self, query):
        from ..config.agent import MODELS_ROOT

        experiments = sorted({path.stem for folder in find("configs/experiments") for path in folder.glob("*.toml")})
        models = sorted(path.stem for path in MODELS_ROOT.glob("*.toml"))
        self._json({"experiments": experiments, "models": models, "deploy": self.server.deploy,
                    "confirmation": ["never", "always"]})

    def post_conversations(self, body):
        require_permission("host.control", target="conversation:start", server=self.server)
        run = self.server.start_conversation(body)
        found = self.server.conversations.session_of(run)
        self._json({"run": run, "session": found[0] if found else None})

    def post_conversations_message(self, body):
        require_permission("host.control", target="conversation:message", server=self.server)
        self._conversation(body).send_message(str(body.get("text") or ""), files=body.get("files") or ())
        self.server.conversations.interact(self.server.conversations.resolve(body.get("run")))
        self._json({"ok": True})

    def _control(self, body, capability, method, *args):
        conversation = self._conversation(body)
        if not (getattr(conversation, "capabilities", None) or {}).get(capability):
            raise ValueError(f"the conversation does not support {capability}")
        return getattr(conversation, method)(*args)

    def post_conversations_steer(self, body):
        require_permission("host.control", target="conversation:steer", server=self.server)
        self._control(body, "steer", "steer", str(body.get("text") or ""), body.get("files") or ())
        self.server.conversations.interact(self.server.conversations.resolve(body.get("run")))
        self._json({"ok": True})

    def post_conversations_cancel(self, body):
        require_permission("host.control", target="conversation:cancel", server=self.server)
        self._control(body, "cancel_turn", "cancel")
        self._json({"ok": True})

    def post_conversations_config(self, body):
        require_permission("host.control", target="conversation:config", server=self.server)
        self._json(self._control(body, "configure", "set_config", body.get("id"), body.get("value")))

    def post_conversations_answer(self, body):
        require_permission("host.control", target="conversation:answer", server=self.server)
        self._control(body, "answer", "answer", body.get("request_id"), body.get("content"))
        self._json({"ok": True})

    def post_conversations_diff(self, body):
        require_permission("host.control", target="conversation:diff", server=self.server)
        self._json(self._control(body, "diff", "diff"))

    def post_conversations_merge(self, body):
        require_permission("host.control", target="conversation:merge", server=self.server)
        self._json(self._control(body, "merge", "merge"))

    def post_conversations_discard(self, body):
        require_permission("host.control", target="conversation:discard", server=self.server)
        self._json(self._control(body, "discard", "discard"))

    def post_conversations_terminal(self, body):
        require_permission("terminal.use", target="conversation:terminal", server=self.server)
        require_permission("host.control", target="conversation:terminal", server=self.server)
        self._control(body, "terminal_input", "terminal_input", body.get("text"))
        self._json({"ok": True})

    def post_conversations_terminal_resize(self, body):
        require_permission("terminal.use", target="conversation:terminal", server=self.server)
        require_permission("host.control", target="conversation:terminal", server=self.server)
        self._control(body, "terminal_resize", "terminal_resize", body.get("columns"), body.get("rows"))
        self._json({"ok": True})

    def post_conversations_pause(self, body):
        require_permission("host.control", target="conversation:pause", server=self.server)
        self._conversation(body).pause()
        self._json({"ok": True})

    def post_conversations_resume(self, body):
        require_permission("host.control", target="conversation:resume", server=self.server)
        self._conversation(body).resume()
        self.server.conversations.interact(self.server.conversations.resolve(body.get("run")))
        self._json({"ok": True})

    def post_conversations_confirm(self, body):
        require_permission("approval.decide", target="conversation:confirm", server=self.server)
        if type(body.get("accept")) is not bool:
            raise ValueError("accept must be a boolean")
        self._conversation(body).confirm(body["accept"], str(body.get("reason") or ""),
                                         body.get("remember") or None,
                                         **({"request_id": body["request_id"]} if body.get("request_id") else {}))
        self._json({"ok": True})

    def post_conversations_model(self, body):
        require_permission("host.control", target="conversation:model", server=self.server)
        run = self.server.conversations.resolve(body.get("run"))
        changed = self._conversation(body).set_model(body.get("model") or None, body.get("reasoning_effort"))
        self.server.model_changed(run, changed)
        self._json({"ok": True, **changed})

    def post_conversations_close(self, body):
        require_permission("host.control", target="conversation:close", server=self.server)
        self._conversation(body).close()
        self._json({"ok": True})

    def _page(self, query, page="index.html", folder=None, *, diagnose=False):
        folder = folder or static()
        if folder is not None and (folder / page).is_file():
            body = (folder / page).read_bytes()
        else:
            body = missing_frontend() if diagnose else MISSING
        headers = []
        if query.get("token") and getattr(self, "_authenticated_token", None):
            headers.append(("Set-Cookie", f"{COOKIE}={self._authenticated_token}; HttpOnly; SameSite=Strict; Path=/"))
        self._send(HTTPStatus.OK, body, STATIC_TYPES[".html"], headers)

    def _static(self, name):
        # /static/<package>/<file>: a package's; /static/<file>: static()'s (the app's).
        package, _, rest = name.partition("/")
        folders = statics()
        folder = folders[package] if rest and package in folders else static()
        name = rest if rest and package in folders else name
        path = (folder / name).resolve() if folder is not None else None
        if path is None or folder not in path.parents or not path.is_file() or path.suffix not in STATIC_TYPES:
            return self._error(HTTPStatus.NOT_FOUND, "no such file")
        self._file(path, STATIC_TYPES[path.suffix])

    def _run(self, query) -> Path:
        run = (query.get("run") or [None])[0]
        if not run:
            raise ValueError("give run=")
        return self.server.directory(run)

    # The sessions.

    def _session(self, identifier) -> dict:
        run = self.server.conversations.resolve(identifier)
        found = self.server.conversations.session_of(run) if run else None
        row = self.server.conversations.describe(found[0]) if found else None
        if row is None:
            raise ValueError(f"this server runs no session {identifier}")
        return {**row, "selected_agent": found[1]}

    def get_sessions(self, query):
        require_permission("host.control", target="sessions:list", server=self.server)
        self._json({"sessions": self.server.conversations.sessions()})

    def get_sessions_show(self, query):
        require_permission("host.control", target="sessions:show", server=self.server)
        row = self._session((query.get("id") or [""])[0])
        lines = int((query.get("lines") or ["40"])[0])
        for agent in row["agents"]:
            agent["lines"] = []
            if lines <= 0:
                continue
            directory = Path(agent["directory"]) if agent["directory"] else None
            records = runs.read_records(directory) if directory and (directory / "events.jsonl").is_file() else []
            printer = TextTranscript()
            text = [line for record in records for line in printer.lines(record)]
            agent["lines"] = text[-lines:]
        self._json(row)

    def post_sessions_stop(self, body):
        require_permission("host.control", target="sessions:stop", server=self.server)
        row = self._session(body.get("id"))
        chosen = [agent for agent in row["agents"] if body.get("agent") in (None, agent["id"])]
        if not chosen:
            raise ValueError(f"session {row['id']} has no agent {body.get('agent')}")
        # Sub-agents first, the main agent last.
        for agent in sorted(chosen, key=lambda item: -item["depth"]):
            if live(agent["status"]):
                self.server.conversations[agent["run"]].close()
        self._json({"ok": True, "stopped": [agent["id"] for agent in chosen]})

    def post_sessions_approve(self, body):
        require_permission("approval.decide", target="session:approve", server=self.server)
        row = self._session(body.get("id"))
        waiting = [agent["id"] for agent in row["agents"] if agent["status"] == "WAITING_FOR_CONFIRMATION"]
        agent = body.get("agent")
        if agent is None:
            if len(waiting) != 1:
                raise ValueError(f"session {row['id']}: " + ("nothing waits for an approval" if not waiting else
                                                              f"several agents wait ({', '.join(waiting)}): name one"))
            agent = waiting[0]
        elif agent not in waiting:
            raise ValueError(f"agent {agent} of session {row['id']} waits for no approval")
        run = next(item["run"] for item in row["agents"] if item["id"] == agent)
        request_id = body.get("request_id")
        accept = body.get("accept", True if request_id is None else None)
        if type(accept) is not bool:
            raise ValueError("accept must be a boolean")
        self.server.conversations[run].confirm(accept, str(body.get("reason") or ""), body.get("remember") or None,
                                               **({"request_id": request_id} if request_id is not None else {}))
        self._json({"ok": True, "agent": agent})

    def get_info(self, query):
        self._json(self.server.info())

    def get_libraries(self, query):
        require_permission("host.control", target="libraries:list", server=self.server)
        from ..paths import home
        from harness.runtime.learning import learner

        self._json({"libraries": learner.libraries(), "root": str(home() / "libraries")})

    def get_library(self, query):
        require_permission("host.control", target="libraries:read", server=self.server)
        from ..paths import home
        from harness.core import memory as memory_view
        from harness.runtime.learning.library import Library

        if query.get("run"):
            self._json({"columns": list(memory_view.COLUMNS), "entries": memory_view.rows(run=self._run(query))})
            return
        name = (query.get("name") or [""])[0]
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise ValueError("a library's name under $HARNESS_HOME/libraries")
        directory = home() / "libraries" / name
        self._json({"name": name, "version": Library(directory).version(), "columns": list(memory_view.COLUMNS),
                    "entries": memory_view.rows(library=directory)})

    def get_runs(self, query):
        require_permission("host.control", target="runs:list", server=self.server)
        limit = int((query.get("limit") or ["500"])[0])
        episodes = runs.list_episodes(self.server.root, limit)
        for episode in episodes:
            conversation = self.server.conversations.get(episode["run"])
            episode["controllable"] = conversation is not None and live(conversation.status)
        self._json({"root": str(self.server.root), "episodes": episodes})

    def get_meta(self, query):
        require_permission("host.control", target="runs:meta", server=self.server)
        directory = self._run(query)
        summary = runs.summary(directory)
        self._json({"manifest": runs._read_json(directory / "manifest.json"),
                    "summary": summary or None, "ending": runs.ending(summary), "usage": runs.usage(directory),
                    "files": sorted(path.name for path in directory.iterdir()
                                    if path.is_file() and path.suffix in runs.MEDIA_TYPES)})

    def get_events(self, query):
        if query.get("run"):
            require_permission("host.control", target="runs:events", server=self.server)
            after = int((query.get("after") or ["-1"])[0])
            names = {}  # filled from the records before `after` too
            self._json([{**record, "view": view} for record in runs.read_records(self._run(query))
                        for view in [items(record, names, True)] if record.get("seq", -1) > after])
            return
        after = int((query.get("after") or ["0"])[0])
        limit = int((query.get("limit") or ["100"])[0])
        topics = (query.get("topics") or [None])[0]
        self._json(self.server.platform.events.poll(self.principal, after=after, limit=limit, topics=topics))

    def get_lanes(self, query):
        require_permission("host.control", target="runs:lanes", server=self.server)
        self._json(lanes_of(self._run(query)))

    def get_file(self, query):
        require_permission("host.control", target="runs:file", server=self.server)
        directory = self._run(query)
        name = (query.get("name") or [""])[0]
        path = (directory / name).resolve()
        if path.parent != directory or not path.is_file() or path.suffix not in runs.MEDIA_TYPES:
            return self._error(HTTPStatus.NOT_FOUND, "no such file")
        self._file(path, runs.MEDIA_TYPES[path.suffix])

    def get_stream(self, query):
        require_permission("host.control", target="runs:stream", server=self.server)
        run_id = (query.get("run") or [None])[0]
        directory = self._run(query)
        after = int(self.headers.get("Last-Event-ID") or (query.get("after") or ["-1"])[0])
        follow, names = runs.Follow(directory), {}  # from the start: the names of the spans before `after`
        conv_root = getattr(getattr(self.server, "app", None), "conversations_dir", None)
        is_host_conv = bool(conv_root and Path(conv_root).resolve() in directory.resolve().parents)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        quiet = time.monotonic()
        ended_at = None
        while True:
            self.server.touch()
            records = [{**record, "view": view} for record in follow.next()
                       for view in [items(record, names, True)] if record.get("seq", -1) > after]
            for record in records:
                data = json.dumps(record, ensure_ascii=False, allow_nan=False)
                self.wfile.write(f"id: {record['seq']}\nevent: record\ndata: {data}\n\n".encode())
            if records:
                self.wfile.flush()
                quiet = time.monotonic()
            conv_key = self.server.conversations.resolve(run_id) if is_host_conv else None
            conv = self.server.conversations.get(conv_key) if conv_key is not None else None
            orphaned = is_host_conv and conv is None
            terminal = bool(conv is not None and not live(getattr(conv, "status", None)))
            if follow.ended() or ((orphaned or terminal) and not records):
                # The summary is written just before the last records; an orphaned conversation
                # from a prior crash/reboot or a conversation that reached ERROR/FINISHED before
                # starting must not stream forever.
                if orphaned and not follow.ended():
                    self.wfile.write(b'event: end\ndata: {"orphaned":true}\n\n')
                    self.wfile.flush()
                    return
                ended_at = ended_at or time.monotonic()
                if time.monotonic() - ended_at > 1.0:
                    self.wfile.write(b"event: end\ndata: {}\n\n")
                    self.wfile.flush()
                    return
            elif time.monotonic() - quiet > KEEPALIVE_SECONDS:
                self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
                quiet = time.monotonic()
            time.sleep(POLL_SECONDS)


class FilesHandler(SimpleHTTPRequestHandler):
    """The files under a directory, read-only and without a key (serve_files), with ranges."""

    def send_head(self):  # a folder's index.html or listing, a redirect, a 404 as the standard handler's
        path = Path(self.translate_path(self.path))
        return self._file(path, self.guess_type(path)) if path.is_file() else super().send_head()

    def log_message(self, *args):
        pass

    _send, _send_bytes, _file = Handler._send, Handler._send_bytes, Handler._file


class _FilesServer(OwnPort, ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], _CLIENT_DISCONNECT):
            return
        super().handle_error(request, client_address)


def serve_files(root: Path, host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the files under `root` until interrupted (harness view); print where."""
    with _FilesServer((host, port), partial(FilesHandler, directory=str(root))) as server, suppress(KeyboardInterrupt):
        print(f"serving {Path(root).resolve()} on http://{host}:{server.server_address[1]}/", flush=True)
        server.serve_forever()

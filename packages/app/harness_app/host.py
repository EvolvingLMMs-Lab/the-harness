"""What the app package gives the session host (the core calls these by name,
harness/extensions.py, and imports nothing of this package):

    pages    the app at / (ui/static/)
    api      /api/app/<name> beside the core's own /api/app/... routes:
               elsewhere  GET: the OpenClaw and Hermes agents on this computer; POST {kind}:
                          bring one over as a new identity (the agent package's take.py)
               skill      a skill's own files (SKILL.md and its program) for What it learned
               place_...  the files of a workspace or of the work directory, and what changed there (git diff)
               about      the version, the identity's fingerprint and where its files are
               update     the desktop app's own update (update.py): what the page shows, and
                          the desktop shell's reports and the owner's Restart to update
    focus    bring the desktop shell's window to the front

The page reads and writes only the host's API; the agent's life runs in the host whether
or not a page is open."""
from pathlib import Path
import json
import mimetypes
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlencode, urlparse

from harness import sdk
from harness.sdk import git_command, hidden_window_kwargs

from .shell import focus  # noqa: F401  (extensions.focus)
from . import preview as _preview
from . import terminal as _terminal
from .attachments import PDF_MIME, attachment_path, file_response, serve_attachment as attachments
from .github_star import github_star
from .overview import overview
from .preview import is_storage
from .update import update

pages = {"/": "index.html"}

STATIC = Path(__file__).resolve().parents[1] / "ui" / "static"


# Bytes of a diff the Changes tab shows.
DIFF_LIMIT = 400_000


def _one(body, key, default=None):
    value = body.get(key, default)
    return value[0] if isinstance(value, list) else value


def _agent(name):
    """The agent package's API handler `name`, or None when that package is not here."""
    for package, module in sdk.hosts():
        if package.name == "agent":
            return (getattr(module, "api", None) or {}).get(name)
    return None


def _life(server, identity):
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is None:
        return None
    try:
        return service.life(identity)
    except Exception:
        return None


def _identity_row(server, identity):
    rows = (_agent("identities") or (lambda server, body: []))(server, {})
    chosen = identity or next((row["id"] for row in rows if row.get("current")), None)
    row = next((row for row in rows if row["id"] == chosen), None)
    if row is None:
        raise ValueError(f"no identity {chosen!r}")
    return row


def _elsewhere() -> list:
    try:
        from harness_agent.identity.take import found_elsewhere
    except ImportError:
        return []
    return found_elsewhere()


def elsewhere(server, body):
    """The OpenClaw and Hermes agents on this computer, that `/api/agent/take` {action: import, kind} brings over."""
    return {"found": _elsewhere()}


def avatar(server, body):
    """Proxy GET/POST /api/app/avatar to the agent package's avatar SSOT handler."""
    fn = _agent("avatar")
    if fn is None:
        raise ValueError("agent package is not available")
    return fn(server, body)


def moments(server, body):
    """Pass owner requests to the installed agent. GET supplies string parameters only."""
    request = dict(body)
    writing = request.pop("_write", None) is True
    if writing:
        if request.get("op") not in ("publish", "like", "comment", "delete", "delete_comment", "mark_read"):
            raise ValueError("unknown moments operation")
        request["actor_id"] = "owner"
    else:
        if set(request) - {"viewer", "identity", "author_id", "before", "limit"}:
            raise ValueError("use a JSON POST to change moments")
        request["viewer"] = "owner"
    fn = _agent("moments")
    if fn is None:
        if writing:
            raise ValueError("moments service is unavailable")
        return {"available": False}
    return _pictures_by_address(fn(server, request))


def _pictures_by_address(answer):
    """A timeline is read again at every change: its pictures travel once, from an address of their
    own (moment_media), instead of inside every answer."""
    if not isinstance(answer, dict):
        return answer

    def plain(post):
        media = post.get("media")
        if not isinstance(media, list):
            return post
        return {**post, "media": [
            {**row, "uri": "/api/app/moment_media?" + urlencode({"name": row["media_file"]})}
            if isinstance(row, dict) and row.get("media_file") else row for row in media]}

    changed = {key: [plain(post) for post in answer[key]] for key in ("moments", "posts") if answer.get(key) and isinstance(answer[key], list)}
    if isinstance(answer.get("moment"), dict):
        changed["moment"] = plain(answer["moment"])
    return {**answer, **changed} if changed else answer


def moment_media(server, body):
    fn = _agent("moment_media")
    if fn is None:
        raise ValueError("moments service is unavailable")
    return fn(server, body)


def artifact_preview(server, body):
    """Look up a share by its source ID only. Visibility and file authorization live in agent."""
    fields = set(body) - {"viewer"}
    if fields not in ({"moment_id"}, {"message_id"}):
        raise ValueError("expected one share source")
    key = fields.pop()
    ref = body[key]
    if (not isinstance(ref, str) or ref.startswith(("seq:", "pending:"))
            or not re.fullmatch(r"[\w-][\w.:-]{0,255}", ref)):
        raise ValueError("invalid share ID")

    lookup = _agent("artifact_preview")
    result = lookup(server, {"viewer": "owner", key: ref}) if lookup else None
    # Keep local URIs, raw HTML, file bodies and internal error details out of the desktop response.
    data = {"ok": False}
    if not isinstance(result, dict) or result.get("error") == "browser_object_unavailable":
        data["available"] = False
    elif (result.get("ok") is True and result.get("source_kind") == key.removesuffix("_id")
          and result.get("source_id") == ref):
        data = {k: result[k] for k in ("ok", "source_kind", "source_id", "title",
                                      "preview_event_id", "opened_by_agent", "mime", "captured_at")
                if k in result and isinstance(result[k], (str, bool, int, float, type(None)))}
        data["text_excerpt"] = str(result.get("text_excerpt") or "")[:2000]
    return (json.dumps(data, allow_nan=False).encode(), "application/json; charset=utf-8",
            [("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", "default-src 'none'")])


def _runtime_asset(filename):
    """Only trusted, installed renderer code. No request parameter selects a path."""
    def serve(server, body):
        # An installed package has a folder of its own version: ask where it is.
        runtime = next((Path(package.path).resolve() / "runtime" for package in sdk.packages()
                        if package.name == "avatar"), None)
        path = runtime / filename if runtime else None
        if path is None or not path.is_file() or path.resolve() != path:
            raise ValueError("avatar renderer is unavailable")
        return file_response(path.read_bytes(), "text/javascript; charset=utf-8", filename)
    return serve


def skill(server, body):
    """GET {name}: the files of a skill of this computer or of a package."""
    raw_name = str(_one(body, "name") or "").strip()
    if (
        not raw_name
        or raw_name in (".", "..")
        or "/" in raw_name
        or "\\" in raw_name
        or ":" in raw_name
        or "\x00" in raw_name
    ):
        raise ValueError(f"no skill {raw_name!r}")

    def _read_folder(folder: Path, allowed_root: Path | None = None):
        if folder.is_symlink():
            return None
        resolved = folder.resolve()
        if allowed_root is not None and allowed_root.resolve() not in resolved.parents:
            return None
        if not resolved.is_dir():
            return None
        out = []
        for path in sorted(resolved.iterdir()):
            if path.is_symlink():
                continue
            try:
                if path.is_file() and path.suffix in (".md", ".py", ".toml") and path.stat().st_size < 64_000:
                    out.append({"name": path.name, "text": path.read_text(encoding="utf-8", errors="replace")})
            except OSError:
                continue
        return out

    data_dir = Path(getattr(getattr(server, "app", None), "directory", None) or sdk.data())
    global_root = data_dir / "skills"
    files = _read_folder(global_root / raw_name, global_root)
    if files is None:
        app_obj = getattr(server, "app", None)
        if app_obj is not None and hasattr(app_obj, "skills"):
            for item in (app_obj.skills() or {}).get("skills") or ():
                if item.get("name") == raw_name:
                    files = _read_folder(Path(item["path"])) if item.get("path") else []  # one of the program itself
                    break
    if files is None:
        raise ValueError(f"no skill {raw_name!r}")
    return {"name": raw_name, "files": files}


def _workspace(server, identity, path) -> dict:
    """What is known of the workspace of the agent's world at a path (`LifeTerminal.rows`). Empty if there is none, or it is disconnected."""
    terminal = getattr(_life(server, identity), "world_terminal", None) if path else None
    return next((row for row in (terminal.rows() if terminal else ()) if row["workspace"] == path and row["state"] == "connected"), {})


def _workspace_folder(server, identity, chat, *, workspace=None):
    """The folder on this computer that a workspace stands for, or without one the work directory of the agent, for its main conversation."""
    if workspace:
        folder = _workspace(server, identity, workspace).get("place", {}).get("folder")
        return Path(folder) if folder and Path(folder).is_dir() else None
    if chat != "main" or (life := _life(server, identity)) is None:
        return None
    try:
        own = life.identity.world_directory
    except (OSError, ValueError):
        return None
    return own if own.is_dir() else None


def folders(server, body):
    """GET {path}: the folders inside `path` on this computer, to choose a workspace from as an
    editor's "Open Folder" lists them: {path, parent, folders: [{name, path, git}], roots}.
    Without `path`: the home folder. Hidden folders are left out; `git` says a repository
    starts there. `roots`: the home folder and, on Windows, the drives."""
    import os
    import string

    from harness.sdk import Problem

    given = str(_one(body, "path") or "").strip()
    here = Path(given).expanduser() if given else Path.home()
    if not here.is_dir():
        raise Problem(f"there is no folder {given}", "give the path of a folder that exists", code="no_folder",
                      zh=f"没有这个文件夹：{given}", fix_zh="换一个存在的文件夹")
    here = here.resolve()
    rows = []
    try:
        for item in sorted(here.iterdir(), key=lambda entry: entry.name.lower()):
            try:
                if item.name.startswith((".", "$")) or not item.is_dir():
                    continue
                rows.append({"name": item.name, "path": str(item), "git": (item / ".git").exists()})
            except OSError:
                continue
            if len(rows) >= 500:
                break
    except OSError as error:
        raise Problem(f"{here} cannot be read: {error.strerror or error}", "choose another folder",
                      code="folder_unreadable") from None
    roots = [str(Path.home())]
    if os.name == "nt":
        roots += [f"{letter}:\\" for letter in string.ascii_uppercase if Path(f"{letter}:\\").exists()]
    return {"path": str(here), "parent": str(here.parent) if here.parent != here else None, "folders": rows,
            "git": (here / ".git").exists(), "roots": roots}


# Which `harness` a new terminal runs (shell.command): asking another install for its
# version takes a second or two, so a request is answered with what was found last and the
# answer is found again in the background.
_COMMAND = {"found": None, "at": 0.0, "busy": False}
COMMAND_SECONDS = 60.0


def _command():
    """What shell.command() found last (None the first time, and where the desktop shell's
    part of this package is not there), found again behind the request when it is old."""
    import threading
    import time

    from . import shell

    find = getattr(shell, "command", None)
    if find is None:
        return None

    def refresh():
        try:
            _COMMAND["found"] = find()
        except Exception:  # noqa: BLE001 - the page shows the version without it
            pass
        finally:
            _COMMAND.update(at=time.time(), busy=False)

    if not _COMMAND["busy"] and time.time() - _COMMAND["at"] > COMMAND_SECONDS:
        _COMMAND["busy"] = True
        threading.Thread(target=refresh, name="which-harness", daemon=True).start()
    return _COMMAND["found"]


def about(server, body):
    version = sdk.version

    try:  # the build's own version on a channel that numbers its builds (0.87.0-dev.412)
        from harness.sdk import channel

        version = channel.version()
    except ImportError:  # a core from before channels
        pass
    row = _identity_row(server, _one(body, "identity"))
    downloads = Path.home() / "Downloads"
    fingerprint = None
    workspace = None
    persona = None
    try:
        from harness_agent.memory.state import Identity

        ident = Identity(row["id"], create=False)
        fingerprint = ident.to_dict(verbose=True).get("fingerprint")
        workspace = ident.workspace_snapshot()
        persona = ident.beginning()
    except Exception:
        fingerprint = None
        workspace = None
    return {"version": version, "identity": row["id"], "name": row.get("name"), "fingerprint": fingerprint,
            "folder": f"agents/{row['id']}/", "workspace": workspace,
            "persona": persona,  # the text its memory began with; null if it was given none
            "home_dir": str(Path.home()),
            "save_to": str(downloads if downloads.is_dir() else Path.home()),
            # The `harness` a new terminal runs ({path, mine, version, fix, ...}); null until it was found.
            "command": _command()}


_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", "target", ".mypy_cache"})
_FILE_LIMIT = 512 * 1024
_LANG_BY_EXT = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".jsx": "javascript", ".json": "json", ".toml": "ini", ".yaml": "yaml", ".yml": "yaml", ".md": "markdown",
    ".rs": "rust", ".go": "go", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".java": "java",
    ".sh": "bash", ".ps1": "powershell", ".css": "css", ".html": "xml", ".xml": "xml", ".sql": "sql",
}


def _safe_inside(root: Path, rel: str) -> Path:
    base = root.resolve()
    target = (base / str(rel or "").lstrip("/\\")).resolve()
    if target != base and base not in target.parents:
        raise ValueError("path must stay inside the folder")
    if is_storage(base, target):
        raise ValueError(f"no file {rel!r}")
    return target


def _git_run(folder: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(git_command(*args, folder=folder), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=15, stdin=subprocess.DEVNULL, env=env,
                          **hidden_window_kwargs())


def _git_gave(folder: Path, *args: str) -> bytes:
    """What a git command gives, as bytes. A ValueError with its reason if it fails."""
    done = subprocess.run(git_command(*args, folder=folder), capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                          **hidden_window_kwargs())
    if done.returncode != 0:
        raise ValueError(done.stderr.decode("utf-8", "replace").strip()[:300] or f"git {args[0]} failed")
    return done.stdout


_GIT_CONFLICT_CODES = frozenset({"UU", "AA", "DD", "AU", "UA", "DU", "UD", "U"})


def _dir_git_status(status: dict[str, str], prefix: str) -> str:
    """Propagate highest-priority git status from descendants to a directory (VS Code Explorer parity)."""
    codes = [v for k, v in status.items() if k.startswith(prefix)]
    if not codes:
        return ""
    if any(c in _GIT_CONFLICT_CODES for c in codes):
        return "UU"
    if any("M" in c or "D" in c or c.startswith("T") for c in codes):
        return "M"
    if any(c.startswith(("A", "R", "C")) for c in codes):
        return "A"
    if any(c == "??" for c in codes):
        return "??"
    return codes[0]


def _git_status_map(folder: Path) -> dict[str, str]:
    try:
        res = _git_run(folder, "status", "--porcelain", "-uall")
    except (OSError, subprocess.SubprocessError):
        return {}
    if res.returncode != 0:
        return {}
    out = {}
    for line in res.stdout.splitlines():
        if len(line) < 4:
            continue
        code = line[:2].strip() or "M"
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip().strip('"')
        norm = path.replace("\\", "/")
        if not norm or norm.endswith("/") or is_storage(folder, folder.resolve() / norm):
            continue
        out[norm] = code
    return out


def _workspace_ssh(server, identity, path) -> dict | None:
    """The machine and the folder there that a workspace stands for, with its title; None if it is on this computer."""
    row = _workspace(server, identity, path)
    return {**row["place"]["ssh"], "title": row["title"]} if "ssh" in row.get("place", {}) else None


def _ssh_client(ssh_row: dict):
    from harness.sdk import Problem, ssh as harness_ssh

    try:
        return harness_ssh.POOL.get(ssh_row)
    except harness_ssh.SshError as err:
        raise Problem(str(err), err.fix, code=err.code) from None


def _ssh_call(ssh_row: dict, method: str, params: dict | None = None, *, timeout: float = 15.0) -> dict:
    from harness.sdk import Problem, ssh as harness_ssh

    try:
        return harness_ssh.POOL.get(ssh_row).call(method, params or {}, timeout=timeout)
    except harness_ssh.SshError as err:
        raise Problem(str(err), err.fix, code=err.code) from None


def ssh_hosts(server, body):
    """GET: list SSH Host aliases parsed from ~/.ssh/config (including recursive Include)."""
    from harness.sdk import ssh as harness_ssh

    return {"hosts": harness_ssh.parse_ssh_config()}


def ssh_probe(server, body):
    """POST {host, user?, port?, path?, identity?}: verify SSH connectivity, remote $HOME, OS,
    and return previously opened folders on this host (Cursor Remote-SSH step 1)."""
    from harness.sdk import Problem, ssh as harness_ssh

    try:
        spec = harness_ssh.normalize_spec(
            _one(body, "host") or _one(body, "target") or "",
            user=_one(body, "user"),
            port=_one(body, "port"),
            folder=_one(body, "path") or _one(body, "folder") or "~",
            target=_one(body, "target"),
        )
    except ValueError as err:
        raise Problem(str(err), "enter a valid SSH host or ~/.ssh/config alias", code="bad_ssh_host") from None
    # Force a fresh probe if the user just finished authenticating in terminal
    if body.get("fresh"):
        harness_ssh.POOL.drop(spec)
    info = _ssh_call(spec, "probe", {"path": spec["folder"]}, timeout=18.0)
    recent: list[str] = []
    try:
        row = _identity_row(server, _one(body, "identity"))
        life = _life(server, row["id"])
        if life is not None:
            for known in life.world_terminal.rows():
                machine = known["place"].get("ssh")
                if machine and machine["target"] == spec["target"] and machine["folder"] not in recent:
                    recent.append(machine["folder"])
    except Exception:
        pass
    return {"ok": True, "spec": spec, "recent_folders": recent, **info}


def ssh_browse(server, body):
    """GET/POST {host, user?, port?, path?, hidden?}: browse remote directories (including
    arbitrary paths like /pfs/... and directory symlinks) for the Remote Folder Picker."""
    from harness.sdk import Problem, ssh as harness_ssh

    try:
        spec = harness_ssh.normalize_spec(
            _one(body, "host") or _one(body, "target") or "",
            user=_one(body, "user"),
            port=_one(body, "port"),
            folder=_one(body, "path") or "~",
            target=_one(body, "target"),
        )
    except ValueError as err:
        raise Problem(str(err), "enter a valid SSH host or ~/.ssh/config alias", code="bad_ssh_host") from None
    hidden = str(_one(body, "hidden") or "").lower() in ("1", "true", "yes")
    got = _ssh_call(spec, "browse", {"path": spec["folder"], "hidden": hidden}, timeout=15.0)
    return {"target": spec["target"], "host": spec["host"], "port": spec.get("port"), **got}


def place_tree(server, body):
    """GET {identity, chat?, workspace?, path?}: lazy directory listing inside a workspace, or the work directory."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    chat = _one(body, "chat") or None
    workspace = _one(body, "workspace") or None
    ssh_row = _workspace_ssh(server, identity, workspace)
    if ssh_row is not None:
        rel = str(_one(body, "path") or "").strip().replace("\\", "/").strip("/")
        got = _ssh_call(ssh_row, "tree", {"root": ssh_row.get("folder", "~"), "path": rel}, timeout=15.0)
        title = ssh_row.get("title") or f"{got.get('folder') or '~'} @ {ssh_row.get('target')}"
        return {"folder": title, "root": f"ssh://{ssh_row.get('target')}:{got.get('root') or ssh_row.get('folder')}",
                "path": got.get("path", rel), "entries": got.get("entries", []), "ssh": True}
    root = _workspace_folder(server, identity, chat, workspace=workspace)
    if root is None:
        return {"folder": None, "root": None, "path": "", "entries": []}
    rel = str(_one(body, "path") or "").strip().replace("\\", "/")
    target = _safe_inside(root, rel)
    if not target.is_dir():
        raise ValueError(f"not a directory: {rel!r}")
    status = _git_status_map(root)
    entries = []
    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if item.name in _SKIP_DIRS or is_storage(root, item):
            continue
        item_rel = item.relative_to(root.resolve()).as_posix()
        is_dir = item.is_dir()
        st = status.get(item_rel, "")
        if is_dir and not st:
            st = _dir_git_status(status, item_rel + "/")
        try:
            stat = item.stat()
            size = None if is_dir else stat.st_size
            mtime = stat.st_mtime
        except OSError:
            size, mtime = None, 0
        entries.append({"name": item.name, "path": item_rel, "dir": is_dir, "size": size,
                        "modified": mtime, **({"status": st} if st else {})})
        if len(entries) >= 500:
            break
    return {"folder": root.name, "root": str(root), "path": rel, "entries": entries}


_INLINE_IMAGE_MIMES = frozenset({
    "image/png", "image/jpeg", "image/gif", "image/webp",
    "image/bmp", "image/x-icon", "image/vnd.microsoft.icon", "image/avif",
})
_INLINE_VIDEO_MIMES = frozenset({
    "video/mp4", "video/webm", "video/ogg", "video/quicktime",
    "video/x-msvideo", "video/x-matroska",
})
_INLINE_AUDIO_MIMES = frozenset({
    "audio/mpeg", "audio/mp4", "audio/aac", "audio/wav", "audio/x-wav",
    "audio/ogg", "audio/webm", "audio/flac",
})
_INLINE_MEDIA_MIMES = _INLINE_IMAGE_MIMES | _INLINE_VIDEO_MIMES | _INLINE_AUDIO_MIMES
_MIME_BY_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".bmp": "image/bmp", ".ico": "image/x-icon", ".avif": "image/avif",
    ".mp4": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".mov": "video/quicktime",
    ".avi": "video/x-msvideo", ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav",
    ".oga": "audio/ogg", ".ogg": "audio/ogg", ".flac": "audio/flac",
}


_LINE_SUFFIX_RE = re.compile(r"(?:#L\d+(?:-L?\d+)?|#[^/\\]+|:\d+(?::\d+)?)$", re.IGNORECASE)
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:/")


def _strip_line_suffix(path_str: str) -> str:
    """Strip trailing `#L10`, `#L10-L20`, `#fragment`, or `:line[:col]` while keeping Windows drive colons."""
    cleaned = _LINE_SUFFIX_RE.sub("", path_str)
    if cleaned and cleaned != path_str:
        return cleaned
    return path_str


def _clean_local_ref(raw: str) -> tuple[str, bool]:
    """Normalize a local path or `file://` URI and return `(path_str, is_absolute)`.

    Rejects remote file URIs (`file://host/...`), UNC paths (`//host/...`), encoded UNC (`/%2f...`), and NUL bytes.
    """
    text = str(raw or "").strip()
    if not text or "\x00" in text:
        raise ValueError("invalid file path")
    if text.lower().startswith("file:"):
        uri = urlparse(text)
        if uri.netloc.lower() not in ("", "localhost"):
            raise ValueError("file URI must name a local path")
        path = unquote(uri.path or "")
        if "\x00" in path or not path.startswith("/") or path.replace("\\", "/").startswith("//"):
            raise ValueError("file URI must name an absolute local path")
        path = path.replace("\\", "/")
        if re.match(r"^/[A-Za-z]:/", path):
            path = path[1:]
        if uri.fragment:
            path = f"{path}#{uri.fragment}"
        return path, True
    if "%" in text:
        unquoted = unquote(text)
        if "\x00" in unquoted or unquoted.replace("\\", "/").startswith("//"):
            raise ValueError("invalid file path")
    norm = text.replace("\\", "/")
    if norm.startswith("//"):
        raise ValueError("UNC network paths are not supported")
    is_abs = bool(_WIN_DRIVE_RE.match(norm)) or norm.startswith("/")
    return norm, is_abs


def _authorized_local_roots(server, identity: str, chat: str | None, *, workspace: str | None = None):
    """Return `(primary_root, secondary_roots)` where `secondary_roots` are `(kind, Path)` tuples."""
    primary = _workspace_folder(server, identity, chat, workspace=workspace)
    life = _life(server, identity)
    seen = set()
    if primary is not None:
        try:
            seen.add(primary.resolve())
        except OSError:
            pass
    secondary: list[tuple[str, Path]] = []

    def _add(kind: str, folder: Path | None):
        if folder is None:
            return
        try:
            resolved = folder.resolve()
        except OSError:
            return
        if resolved in seen or not resolved.is_dir():
            return
        seen.add(resolved)
        secondary.append((kind, resolved))

    if life is not None and getattr(life, "identity", None) is not None:
        try:
            _add("own", life.identity.world_directory)
        except (OSError, ValueError):
            pass
    if life is not None:
        for row in life.world_terminal.rows() if hasattr(life, "world_terminal") else ():
            if row["state"] == "connected" and "folder" in row["place"]:
                _add("connected", Path(row["place"]["folder"]))
    return primary, secondary


_AMBIGUOUS_MATCH_LIMIT = 10


class _AmbiguousFile(ValueError):
    """A bare file reference matches several files inside the root."""

    def __init__(self, raw_path: str, matches: list[str], truncated: bool):
        super().__init__(f"{len(matches)}{'+' if truncated else ''} files match {raw_path!r}")
        self.matches = matches
        self.truncated = truncated


def _suffix_matches(root: Path, rel: str, *, max_entries: int = 4000, limit: int = 2) -> list[Path]:
    """Files inside `root` whose relative posix path ends with `rel` (bounded BFS, at most `limit`).

    Exact-case hits win; case-insensitive hits are returned only when there is no exact one.
    """
    clean = rel.strip("/")
    if not clean or ".." in clean.split("/"):
        return []
    base = root.resolve()
    suffix = "/" + clean
    low_clean = clean.lower()
    low_suffix = "/" + low_clean
    exact_hits: list[Path] = []
    ci_hits: list[Path] = []
    queue = [base]
    visited = 0
    while queue and visited < max_entries:
        cur = queue.pop(0)
        try:
            def _is_dir_safe(p: Path) -> bool:
                try:
                    return p.is_dir()
                except OSError:
                    return False

            children = sorted(cur.iterdir(), key=lambda p: (not _is_dir_safe(p), p.name.lower()))
        except OSError:
            continue
        for item in children:
            if item.name in _SKIP_DIRS or item.is_symlink():
                continue
            visited += 1
            if item.is_dir():
                if not item.name.startswith("."):
                    queue.append(item)
            elif item.is_file():
                item_rel = item.relative_to(base).as_posix()
                if item_rel == clean or item_rel.endswith(suffix):
                    exact_hits.append(item)
                    if len(exact_hits) >= limit:
                        return exact_hits
                elif item_rel.lower() == low_clean or item_rel.lower().endswith(low_suffix):
                    if len(ci_hits) < limit:
                        ci_hits.append(item)
            if visited >= max_entries:
                break
    return exact_hits or ci_hits


def _unique_suffix_match(root: Path, rel: str, *, max_entries: int = 4000) -> Path | None:
    """Find a unique file inside `root` whose relative posix path ends with `rel` (bounded BFS)."""
    hits = _suffix_matches(root, rel, max_entries=max_entries, limit=2)
    return hits[0] if len(hits) == 1 else None


def _try_file_in_root(root: Path, rel: str) -> tuple[Path, str] | None:
    try:
        target = _safe_inside(root, rel)
    except (OSError, ValueError):
        return None
    if target.is_file():
        return target, target.relative_to(root.resolve()).as_posix()
    return None


def _resolve_place_file(server, identity: str, chat: str | None, workspace: str | None,
                        raw_path: str, *, base_dir: str | None = None) -> tuple[Path, Path, str]:
    """Resolve a user-clicked file reference strictly within authorized local roots.

    Returns `(matched_root, target_path, canonical_rel_posix)`.
    """
    from harness.sdk import Problem

    norm, is_abs = _clean_local_ref(raw_path)
    stripped = _strip_line_suffix(norm)
    candidates = [norm] if stripped == norm else [norm, stripped]
    if "%" in norm:
        for base_cand in list(candidates):
            unq = unquote(base_cand)
            if unq != base_cand and "\x00" not in unq and not unq.replace("\\", "/").startswith("//"):
                candidates.append(unq)
    primary, secondary = _authorized_local_roots(server, identity, chat, workspace=workspace)

    if is_abs:
        for cand in candidates:
            try:
                resolved = Path(cand).expanduser().resolve()
            except OSError:
                continue
            if not resolved.is_file() or any(is_storage(root, resolved) for root in (*([primary] if primary is not None else []), *(root for _, root in secondary))):
                continue
            if primary is not None:
                p_base = primary.resolve()
                if resolved == p_base or p_base in resolved.parents:
                    return p_base, resolved, resolved.relative_to(p_base).as_posix()
            for kind, root in secondary:
                if resolved == root or root in resolved.parents:
                    rel_part = resolved.relative_to(root).as_posix()
                    if kind == "own":
                        return root, resolved, f"workspace/{rel_part}"
                    return root, resolved, f"{root.name}/{rel_part}"
            raise Problem(
                f"file is outside the connected folders: {raw_path}",
                "open with the system app",
                code="outside_workspace",
            )
        raise ValueError(f"no file {raw_path!r}")

    if primary is None and not secondary:
        raise ValueError("no folder is connected here")

    clean_base = str(base_dir or "").strip().replace("\\", "/").strip("/")
    had_traversal_attempt = False

    # 1. Doc-relative resolution (e.g. `./sub.md` or `../AGENTS.md` from a Markdown preview in `docs/TESTING.md`)
    if primary is not None and clean_base:
        for cand in candidates:
            joined = posixpath.normpath(posixpath.join(clean_base, cand))
            if joined == ".." or joined.startswith("../"):
                had_traversal_attempt = True
                continue
            hit = _try_file_in_root(primary, joined)
            if hit is not None:
                return primary, hit[0], hit[1]

    # 2. Direct root-relative resolution (enforces strict containment against `..` escape)
    if primary is not None:
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            try:
                target = _safe_inside(primary, rel_cand)
            except ValueError:
                had_traversal_attempt = True
                continue
            if target.is_file():
                return primary, target, target.relative_to(primary.resolve()).as_posix()
            # Strip redundant root folder prefix (e.g. `harness-policy/src/harness/cli.py`)
            root_prefix = primary.name + "/"
            if rel_cand.startswith(root_prefix):
                hit = _try_file_in_root(primary, rel_cand[len(root_prefix):])
                if hit is not None:
                    return primary, hit[0], hit[1]
            elif os.name == "nt" and rel_cand.lower().startswith(root_prefix.lower()):
                hit = _try_file_in_root(primary, rel_cand[len(root_prefix):])
                if hit is not None:
                    return primary, hit[0], hit[1]

    if had_traversal_attempt:
        raise ValueError("path must stay inside the folder")

    # 3. Explicit `workspace/`, as earlier versions named the work directory
    for kind, root in [*([("own", primary)] if primary is not None and not workspace else []), *secondary]:
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            if kind == "own":
                sub = rel_cand[len("workspace/"):] if rel_cand.startswith("workspace/") else rel_cand
                hit = _try_file_in_root(root, sub)
                if hit is not None:
                    return root, hit[0], hit[1] if root == primary else f"workspace/{hit[1]}"

    # 4. Bounded unique suffix match inside the primary root (several matches are listed if nothing else resolves)
    ambiguous: list[Path] = []
    if primary is not None:
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            hits = _suffix_matches(primary, rel_cand, limit=_AMBIGUOUS_MATCH_LIMIT + 1)
            if len(hits) == 1:
                return primary, hits[0], hits[0].relative_to(primary.resolve()).as_posix()
            if len(hits) > 1 and not ambiguous:
                ambiguous = hits

    # 5. The other connected folders (exact match first, then unique multi-segment suffix)
    other_roots = [root for kind, root in secondary if kind == "connected"]
    if other_roots:
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            direct_hits = []
            for root in other_roots:
                hit = _try_file_in_root(root, rel_cand)
                if hit is None:
                    root_prefix = root.name + "/"
                    if rel_cand.startswith(root_prefix) or (os.name == "nt" and rel_cand.lower().startswith(root_prefix.lower())):
                        hit = _try_file_in_root(root, rel_cand[len(root_prefix):])
                if hit is not None:
                    direct_hits.append((root, hit[0], f"{root.name}/{hit[1]}"))
            if len(direct_hits) == 1:
                return direct_hits[0]
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            if "/" not in rel_cand:
                continue
            suffix_hits = []
            for root in other_roots:
                matched = _unique_suffix_match(root, rel_cand)
                if matched is not None:
                    suffix_hits.append((root, matched, f"{root.name}/{matched.relative_to(root.resolve()).as_posix()}"))
            if len(suffix_hits) == 1:
                return suffix_hits[0]

    if ambiguous:
        base = primary.resolve()
        raise _AmbiguousFile(
            raw_path,
            [hit.relative_to(base).as_posix() for hit in ambiguous[:_AMBIGUOUS_MATCH_LIMIT]],
            len(ambiguous) > _AMBIGUOUS_MATCH_LIMIT,
        )
    raise ValueError(f"no file {raw_path!r}")


def place_file(server, body):
    """GET {identity, chat?, workspace?, path, base_dir?, raw?}: inspect a file, or get its bytes locally.

    A bare name that several files end with returns `{ambiguous, query, matches, truncated}` instead.
    """
    identity = _identity_row(server, _one(body, "identity"))["id"]
    chat = _one(body, "chat") or None
    workspace = _one(body, "workspace") or None
    raw_input = str(_one(body, "path") or "").strip()
    if not raw_input:
        raise ValueError("path is required")
    base_dir = _one(body, "base_dir") or None
    raw_requested = str(_one(body, "raw") or "").lower() in ("1", "true")
    ssh_row = _workspace_ssh(server, identity, workspace)
    if ssh_row is not None:
        if raw_requested:
            raise ValueError("raw files are only available on this computer")
        rel = _strip_line_suffix(raw_input).replace("\\", "/").strip("/")
        if base_dir and not rel.startswith("/"):
            clean_base = str(base_dir).strip().replace("\\", "/").strip("/")
            if clean_base and (rel.startswith("./") or rel.startswith("../")):
                joined = posixpath.normpath(posixpath.join(clean_base, rel))
                if joined != ".." and not joined.startswith("../"):
                    rel = joined
        got = _ssh_call(ssh_row, "read", {"root": ssh_row.get("folder", "~"), "path": rel, "mode": "viewer"}, timeout=15.0)
        mime = _file_mime(rel, str(got.get("name") or rel), str(got.get("text") or "").startswith("%PDF-"))
        if mime == PDF_MIME:
            got = {**got, "binary": True, "text": "", "lines": 0, "truncated": False, "language": ""}
        return {**got, "mime": mime, "full_path": f"ssh://{ssh_row.get('target')}:{got.get('full_path') or rel}", "ssh": True}
    try:
        _matched_root, target, rel = _resolve_place_file(server, identity, chat, workspace, raw_input, base_dir=base_dir)
    except _AmbiguousFile as err:
        if raw_requested:
            raise
        return {"ambiguous": True, "query": raw_input, "matches": err.matches, "truncated": err.truncated}
    size = target.stat().st_size
    with target.open("rb") as stream:
        raw = stream.read() if raw_requested else stream.read(_FILE_LIMIT)
    mime = _file_mime(rel, target.name, raw.startswith(b"%PDF-"))
    if raw_requested:
        inline_safe = mime == PDF_MIME or mime in _INLINE_MEDIA_MIMES
        return file_response(raw, mime, target.name, download=not inline_safe)
    if mime == PDF_MIME or mime in _INLINE_MEDIA_MIMES or b"\x00" in raw[:4096]:
        return {"path": rel, "name": target.name, "full_path": str(target), "binary": True,
                "mime": mime, "size": size, "text": "", "lines": 0, "truncated": False, "language": ""}
    text = raw.decode("utf-8", errors="replace")
    return {"path": rel, "name": target.name, "full_path": str(target), "binary": False,
            "mime": mime, "size": size, "text": text, "lines": text.count("\n") + (1 if text else 0),
            "truncated": size > _FILE_LIMIT, "language": _LANG_BY_EXT.get(target.suffix.lower(), "")}


def _file_mime(path: str, name: str, pdf_signature: bool) -> str:
    if pdf_signature or path.lower().endswith(".pdf") or name.lower().endswith(".pdf"):
        return PDF_MIME
    for candidate in (name, path):
        suffix = Path(candidate).suffix.lower()
        if suffix in _MIME_BY_EXT:
            return _MIME_BY_EXT[suffix]
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def place_search(server, body):
    """GET {identity, chat?, workspace?, q}: fuzzy path search inside a workspace (local or SSH) for @ mentions."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    chat = _one(body, "chat") or None
    workspace = _one(body, "workspace") or None
    query = str(_one(body, "q") or "").strip().lower()
    ssh_row = _workspace_ssh(server, identity, workspace)
    if ssh_row is not None:
        title = str(ssh_row.get("title") or "").removeprefix("ssh · ").strip() or (
            f"{ssh_row.get('target')}:{ssh_row.get('folder') or '~'}"
        )
        try:
            got = _ssh_call(ssh_row, "search", {"root": ssh_row.get("folder", "~"), "query": query, "limit": 40}, timeout=8.0)
        except Exception:
            return {"folder": title, "matches": [], "ssh": True}
        return {"folder": got.get("folder") or title, "matches": got.get("matches", []), "ssh": True}
    root = _workspace_folder(server, identity, chat, workspace=workspace)
    if root is None:
        return {"folder": None, "matches": []}
    base = root.resolve()
    matches, queue, visited = [], [base], 0
    while queue and visited < 2000 and len(matches) < 40:
        cur = queue.pop(0)
        try:
            def _is_dir_safe(p: Path) -> bool:
                try:
                    return p.is_dir()
                except OSError:
                    return False

            children = sorted(cur.iterdir(), key=lambda p: (not _is_dir_safe(p), p.name.lower()))
        except OSError:
            continue
        for item in children:
            if item.name in _SKIP_DIRS or item.name.startswith(".") or item.is_symlink():
                continue
            visited += 1
            rel = item.relative_to(base).as_posix()
            try:
                is_dir = item.is_dir()
            except OSError:
                continue
            if not query or query in rel.lower():
                matches.append({"path": rel, "name": item.name, "dir": is_dir})
                if len(matches) >= 40:
                    break
            if is_dir and visited < 1500:
                queue.append(item)
    return {"folder": root.name, "matches": matches}


def _committed(root: Path, rel: str) -> bytes | None:
    """What a file held in the last commit, as git would write it here; None if it was not there."""
    if _git_run(root, "rev-parse", "-q", "--verify", "HEAD").returncode != 0:  # there is no commit yet
        return None
    if not (entry := _git_gave(root, "--literal-pathspecs", "ls-tree", "-z", "HEAD", "--", rel)):
        return None
    mode = entry.split(b" ", 1)[0]
    if mode == b"160000" or mode == b"120000" and _git_run(root, "config", "--type=bool", "core.symlinks").stdout.strip() != "false":
        raise ValueError(f"{rel} is {'another repository' if mode == b'160000' else 'a link'}, and no file")
    return _git_gave(root, "cat-file", "--filters", f"HEAD:{rel}")


def _unstage(root: Path, paths: list[str], env: dict | None = None) -> None:
    """Have the index say of these files what the last commit does, and nothing of how large they are: with another size than the one it knows git
    takes a file for changed, whatever is in it."""
    for command in (("rm", "--cached", "-f", "-q", "--ignore-unmatch"), ("reset", "-q")):
        done = _git_run(root, "--literal-pathspecs", *command, "--", *paths, env=env)
        if done.returncode != 0:
            raise ValueError(done.stderr.strip()[:300] or f"git {command[0]} failed")


def _index_without(root: Path, index: Path, paths: list[str]) -> bytes:
    """What the index of a repository holds once nothing of these files is staged. That is found with a copy of it."""
    with tempfile.TemporaryDirectory(prefix="harness-index-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "index"
        shutil.copyfile(index, copy)
        _unstage(root, paths, os.environ | {"GIT_INDEX_FILE": str(copy)})
        return copy.read_bytes()


def _index_expects(root: Path, rel: str, size: int) -> bool:
    """Whether a file of this size can be the one that the index knows (`_unstage`)."""
    known = re.search(rb"\bsize: (\d+)", _git_gave(root, "--literal-pathspecs", "ls-files", "--debug", "--", rel))
    return known is None or int(known[1]) in (0, size)


def _revert_in_world(server, identity: str, root: Path, rel: str) -> None:
    """Take back what was changed in a file of the work directory since the last commit. The file is an object of the agent's world, and so is the
    index of a repository there: here it is only read what they are to hold, and the App has their own programs do it. CHOICE, REPLACEABLE: that a person can do this at all."""
    from harness_agent.runtime.world_exchange import USER

    root, changed = root.resolve(), _git_gave(root, "status", "--porcelain", "-z", "-uall").decode("utf-8", "surrogateescape").split("\0")
    codes, paths = set(), [rel]
    while changed:
        entry = changed.pop(0)
        origin = changed.pop(0) if entry[:1] in ("R", "C") else None
        if entry[3:].rstrip("/") == rel:
            codes.add(entry[:2])
            if origin is not None and entry[0] == "R":
                paths.append(origin)
    if not codes:
        return
    prefix, index = _git_gave(root, "rev-parse", "--show-prefix", "--git-path", "index").decode("utf-8", "surrogateescape").splitlines()
    if prefix:
        raise ValueError(f"the repository of {rel} is not the work directory, but around it")
    index = (root / index).resolve()
    files = {}
    for path in paths:
        target, data = _safe_inside(root, path), _committed(root, path)
        if data is None and target.exists() or data is not None and not (target.is_file() and target.read_bytes() == data):
            files[f"/{path}"] = data
    index_too = any(code[0] not in " ?" or code == " A" for code in codes) or any(
        data is not None and not _index_expects(root, path.removeprefix("/"), len(data)) for path, data in files.items())
    if index_too and root in index.parents:
        files[f"/{index.relative_to(root).as_posix()}"] = _index_without(root, index, paths)
    if files:
        occurred = server.background["agent"].exchange.event(
            USER, identity, "terminal", "revert", object=f"/{rel}", hold=False,
            content={"files": [{"object": path, "data": data} for path, data in files.items()]})
        if not occurred.entered:
            raise sdk.Problem(f"{rel} is as it was: {occurred.reason}", code="not_reverted")
    if index_too and root not in index.parents:  # it is no object, as that of a worktree whose repository is elsewhere
        _unstage(root, paths)


def place_changes(server, body):
    """GET {identity, chat?, workspace?}: structured per-file git diff (local or SSH).
    POST {action: revert, identity, chat?, workspace?, path}: revert one file. One of the work directory is reverted in the agent's
    world; while that is stopped it is not (a Problem)."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    chat = _one(body, "chat") or None
    workspace = _one(body, "workspace") or None
    ssh_row = _workspace_ssh(server, identity, workspace)
    if ssh_row is not None:
        action = _one(body, "action")
        if action == "revert":
            rel = str(_one(body, "path") or "").strip().replace("\\", "/")
            if not rel:
                raise ValueError("path is required")
            got = _ssh_call(ssh_row, "git_revert", {"root": ssh_row.get("folder", "~"), "path": rel}, timeout=15.0)
        else:
            got = _ssh_call(ssh_row, "git_changes", {"root": ssh_row.get("folder", "~")}, timeout=15.0)
        return {**got, "ssh": True}
    root = _workspace_folder(server, identity, chat, workspace=workspace)
    if root is None:
        return {"folder": None, "branch": "", "files": []}
    action = _one(body, "action")
    if action == "revert":
        rel = str(_one(body, "path") or "").strip().replace("\\", "/")
        if not rel:
            raise ValueError("path is required")
        target = _safe_inside(root, rel)
        if not workspace:
            _revert_in_world(server, identity, root, rel)
        elif _git_status_map(root).get(rel) == "??":
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        else:
            res = _git_run(root, "checkout", "HEAD", "--", rel)
            if res.returncode != 0:
                res2 = _git_run(root, "checkout", "--", rel)
                if res2.returncode != 0:
                    raise ValueError((res2.stderr or res.stderr or "git checkout failed").strip()[:300])
    branch = ""
    try:
        br = _git_run(root, "rev-parse", "--abbrev-ref", "HEAD")
        if br.returncode == 0:
            branch = br.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    status = _git_status_map(root)
    files = []
    for rel, code in sorted(status.items()):
        diff_text = ""
        added = removed = 0
        if code == "??":
            raw_target = root / rel
            if not raw_target.is_symlink():
                try:
                    target = _safe_inside(root, rel)
                except ValueError:
                    target = None
                if target is not None and target.is_file():
                    try:
                        with target.open("rb") as fh:
                            raw = fh.read(65536)
                        if b"\x00" not in raw[:2048]:
                            lines = raw.decode("utf-8", errors="replace").splitlines()
                            added = len(lines)
                            diff_text = f"diff --git a/{rel} b/{rel}\nnew file\n@@ -0,0 +1,{added} @@\n" + "\n".join("+" + l for l in lines)
                    except OSError:
                        pass
        else:
            try:
                d = _git_run(root, "diff", "HEAD", "--", rel)
                if d.returncode != 0:
                    d = _git_run(root, "diff", "--", rel)
                diff_text = (d.stdout or "")[:DIFF_LIMIT]
                for ln in diff_text.splitlines():
                    if ln.startswith("+") and not ln.startswith("+++"):
                        added += 1
                    elif ln.startswith("-") and not ln.startswith("---"):
                        removed += 1
            except (OSError, subprocess.SubprocessError):
                pass
        files.append({"path": rel, "status": code, "added": added, "removed": removed, "diff": diff_text})
    return {"folder": root.name, "root": str(root), "branch": branch, "files": files}


def terminal(server, body):
    """Interactive PTY terminal sessions: open, input, resize, close, list, read, stream."""
    action = str(_one(body, "action") or "list")
    if action == "list":
        return {"sessions": _terminal.list_sessions()}
    if action == "open":
        from harness.sdk import ssh as harness_ssh

        cwd = _one(body, "cwd")
        ssh_cmd = None
        label = ""
        ssh_auth = body.get("ssh_auth")
        if isinstance(ssh_auth, dict) and (ssh_auth.get("target") or ssh_auth.get("host")):
            spec = harness_ssh.normalize_spec(
                ssh_auth.get("host") or ssh_auth.get("target"),
                user=ssh_auth.get("user"),
                port=ssh_auth.get("port"),
                target=ssh_auth.get("target"),
            )
            ssh_cmd = harness_ssh.auth_terminal_cmd(spec["target"], spec.get("port"))
            label = f"ssh · {spec['target']}"
        elif not cwd:
            workspace = _one(body, "workspace") or None
            if workspace and not _workspace(server, _identity_row(server, _one(body, "identity"))["id"], workspace):
                raise sdk.Problem("the workspace is disconnected", "connect it again", code="disconnected")
            try:
                identity = _identity_row(server, _one(body, "identity"))["id"]
                chat = _one(body, "chat") or None
                ssh_row = _workspace_ssh(server, identity, workspace)
                if ssh_row is not None:
                    ssh_cmd = harness_ssh.interactive_terminal_cmd(ssh_row)
                    label = f"ssh · {ssh_row.get('target')}"
                else:
                    folder = _workspace_folder(server, identity, chat, workspace=workspace)
                    cwd = str(folder) if folder else None
            except Exception:
                cwd = None
        sess = _terminal.open_session(cwd, cols=int(_one(body, "cols") or 100), rows=int(_one(body, "rows") or 28),
                                      cmd=ssh_cmd, label=label)
        return sess.describe()
    sid = str(_one(body, "id") or "")
    if action == "input":
        _terminal.get_session(sid).write(str(body.get("data") or ""))
        return {"ok": True}
    if action == "resize":
        _terminal.get_session(sid).resize(int(body.get("cols") or 100), int(body.get("rows") or 28))
        return {"ok": True}
    if action == "close":
        _terminal.close_session(sid)
        return {"ok": True}
    if action == "read":
        sess = _terminal.get_session(sid)
        chunks, alive, code = sess.read_after(int(_one(body, "after") or 0))
        return {"id": sid, "chunks": chunks, "alive": alive, "exit_code": code}
    if action == "stream":
        sess = _terminal.get_session(sid)
        after = int(_one(body, "after") or 0)
        return lambda handler: sess.stream(handler, after=after)
    raise ValueError("terminal action is open, input, resize, close, list, read or stream")


def _reveal_path(target: Path) -> None:
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   **hidden_window_kwargs())
    if os.name == "nt":
        explorer = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe")
        select = "" if target.is_dir() else "/select,"
        # Explorer uses commas as separators and requires the path itself to be quoted.
        subprocess.Popen(f'"{explorer}" {select}"{target}"', executable=explorer, **options)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(target)], **options)
    else:
        try:
            subprocess.run([
                "gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                "--object-path", "/org/freedesktop/FileManager1", "--method",
                "org.freedesktop.FileManager1.ShowItems", f"['{target.as_uri()}']", "''",
            ], check=True, timeout=3, **options)
        except (OSError, subprocess.SubprocessError):
            folder = target if target.is_dir() else target.parent
            subprocess.Popen(["xdg-open", str(folder)], **options)


def open_path(server, body):
    """POST {path, reveal?, editor?, identity?, chat?, workspace?, base_dir?}: open or reveal a local path;
    or {attachment, identity, reveal: true}: reveal the file of an attachment, by its id."""
    if attachment := _one(body, "attachment"):
        if not _one(body, "reveal"):
            raise ValueError("an attachment is only revealed")
        _reveal_path(attachment_path(server, _one(body, "identity"), str(attachment)))
        return {"ok": True, "opened_with": "file_manager"}
    raw = str(_one(body, "path") or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("path is required")
    path = raw
    if raw.lower().startswith("file:"):
        uri = urlparse(raw)
        path = unquote(uri.path)
        if (uri.netloc.lower() not in ("", "localhost") or not path.startswith("/")
                or path.replace("\\", "/").startswith("//") or "\x00" in path):
            raise ValueError("file URI must name an absolute local path")
        if os.name == "nt" and re.match(r"^/[A-Za-z]:/", path):
            path = path[1:]
    else:
        if path.replace("\\", "/").startswith("//") or ("%" in path and unquote(path).replace("\\", "/").startswith("//")):
            raise ValueError("UNC network paths are not supported")
    reveal = bool(_one(body, "reveal"))
    identity = _one(body, "identity")
    chat = _one(body, "chat") or None
    workspace = _one(body, "workspace") or None
    base_dir = _one(body, "base_dir") or None
    target = Path(path).expanduser()
    # A relative link in a chat or preview belongs to that context, even if a name matches in cwd.
    scoped = reveal and identity and (chat or workspace or base_dir) and not target.is_absolute()
    if not scoped:
        target = target.resolve()
        if not target.exists():
            stripped = _strip_line_suffix(path)
            if stripped != path:
                alt = Path(stripped).expanduser().resolve()
                if alt.exists():
                    target = alt
    if identity and (scoped or (not target.exists() and not Path(path).is_absolute())):
        try:
            id_val = _identity_row(server, identity)["id"]
            _, target, _ = _resolve_place_file(server, id_val, chat, workspace, raw, base_dir=base_dir)
        except Exception:
            if scoped:
                raise
    if not target.exists():
        raise ValueError(f"not found: {raw}")
    if reveal:
        _reveal_path(target)
        return {"ok": True, "opened_with": "file_manager"}
    editor = str(_one(body, "editor") or "").strip().lower()
    flags = hidden_window_kwargs()
    if editor == "code":
        code_bin = shutil.which("code") or shutil.which("code.cmd")
        if code_bin:
            subprocess.Popen([code_bin, str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, **flags)
            return {"ok": True, "opened_with": "code"}
    if os.name == "nt":
        os.startfile(str(target))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **flags)
    else:
        subprocess.Popen(["xdg-open", str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **flags)
    return {"ok": True, "opened_with": "system"}


def pick_folder(server, body):
    """POST {initial?, title?}: invoke modern native OS folder dialog; returns {path, cancelled, supported}."""
    from . import dialogs

    initial = str(_one(body, "initial") or "").strip()
    title = str(_one(body, "title") or "Open folder").strip() or "Open folder"
    return dialogs.pick_folder(initial=initial, title=title)


def pick_file(server, body):
    """POST {initial?, title?, extensions?}: invoke native OS file dialog; returns {path, cancelled, supported}."""
    from . import dialogs

    initial = str(_one(body, "initial") or "").strip()
    title = str(_one(body, "title") or "Select file").strip() or "Select file"
    raw_ext = body.get("extensions") if isinstance(body, dict) else None
    extensions = tuple(str(e) for e in raw_ext if isinstance(e, str)) if isinstance(raw_ext, (list, tuple)) else ()
    return dialogs.pick_file(initial=initial, title=title, extensions=extensions)


def _resolve_preview_target(server, identity: str, chat: str | None, workspace: str | None,
                            raw_path: str, *, require_dir: bool = False) -> tuple[Path, Path, str]:
    """Resolve a static preview target or service cwd strictly within authorized local roots.

    Returns `(authorized_root, target_path, canonical_rel_posix)` with zero symlink traversal.
    """
    norm, is_abs = _clean_local_ref(raw_path)
    primary, secondary = _authorized_local_roots(server, identity, chat, workspace=workspace)
    roots: list[tuple[str, Path]] = []
    if primary is not None:
        roots.append(("primary", primary))
    roots.extend(secondary)
    if not roots:
        raise ValueError("no local folder is connected here")

    def _matches_kind(p: Path) -> bool:
        return p.is_dir() if require_dir else p.exists()

    if is_abs:
        cand = Path(norm).expanduser()
        for kind, root in roots:
            try:
                resolved = _preview._assert_inside_without_symlinks(root, cand, label="preview path")
            except PermissionError:
                continue
            if _matches_kind(resolved):
                rel_part = resolved.relative_to(root.resolve()).as_posix()
                if kind == "own":
                    canon = f"workspace/{rel_part}" if rel_part != "." else "workspace"
                elif kind == "primary":
                    canon = rel_part if rel_part != "." else "."
                else:
                    canon = f"{root.name}/{rel_part}" if rel_part != "." else root.name
                return root.resolve(), resolved, canon
        raise PermissionError(f"path is outside authorized local folders or uses symlinks: {raw_path}")

    rel_cand = norm.lstrip("/")
    if rel_cand.startswith("./"):
        rel_cand = rel_cand[2:]
    if not rel_cand:
        rel_cand = "."

    # 1. Explicit workspace/ prefix (whether the workspace is primary or secondary)
    life = _life(server, identity)
    ws_root: Path | None = None
    if life is not None and getattr(life, "identity", None) is not None:
        try:
            cand_ws = life.identity.world_directory.resolve()
            if cand_ws.is_dir():
                ws_root = cand_ws
        except (OSError, ValueError):
            ws_root = None

    if ws_root is not None and (rel_cand == "workspace" or rel_cand.startswith("workspace/")):
        sub = rel_cand[len("workspace/"):] if rel_cand.startswith("workspace/") else "."
        resolved = _preview._assert_inside_without_symlinks(ws_root, Path(sub or "."), label="preview path")
        if _matches_kind(resolved):
            rel_part = resolved.relative_to(ws_root).as_posix()
            return ws_root, resolved, f"workspace/{rel_part}" if rel_part != "." else "workspace"
        raise ValueError(f"preview path not found: {raw_path}")

    # 2. Primary folder (a workspace, or the work directory)
    if primary is not None:
        resolved = _preview._assert_inside_without_symlinks(primary, Path(rel_cand), label="preview path")
        if _matches_kind(resolved):
            rel_part = resolved.relative_to(primary.resolve()).as_posix()
            return primary.resolve(), resolved, rel_part

    # 3. Identity personal workspace fallback
    for kind, root in secondary:
        if kind == "own":
            resolved = _preview._assert_inside_without_symlinks(root, Path(rel_cand), label="preview path")
            if _matches_kind(resolved):
                rel_part = resolved.relative_to(root.resolve()).as_posix()
                return root.resolve(), resolved, f"workspace/{rel_part}" if rel_part != "." else "workspace"

    raise ValueError(f"preview path not found: {raw_path}")


def previews(server, body):
    """GET/POST /api/app/previews: manage host-owned persistent static mounts and local preview services."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    chat = _one(body, "chat") or "main"
    workspace = _one(body, "workspace") or None
    action = str(_one(body, "action") or "list").strip().lower()
    mgr = _preview.manager_for(server)

    try:
        if action == "list":
            chat_filter = _one(body, "chat") or None
            return mgr.list_previews(identity=identity, chat=chat_filter)

        if action == "logs":
            pid = str(_one(body, "id") or "").strip()
            lines = int(_one(body, "lines") or 80)
            return mgr.get_logs(pid, identity=identity, lines=lines)

        if action == "stop":
            pid = str(_one(body, "id") or "").strip()
            return mgr.stop_preview(pid, identity=identity)

        if action == "mount":
            raw_path = str(_one(body, "path") or "").strip()
            if not raw_path:
                raise ValueError("path is required to mount a static preview")
            auth_root, target, canon = _resolve_preview_target(server, identity, chat, workspace, raw_path)
            mount_root = None
            raw_root = str(_one(body, "root") or "").strip()
            if raw_root:
                r_auth, mount_root, _ = _resolve_preview_target(server, identity, chat, workspace, raw_root, require_dir=True)
                if r_auth != auth_root:
                    raise PermissionError("preview root and path must belong to the same authorized folder")
            row = mgr.mount_static(
                identity=identity,
                chat=chat,
                authorized_root=auth_root,
                target_path=target,
                mount_root=mount_root,
                source_path=canon,
                title=str(_one(body, "title") or "").strip(),
            )
            return {"ok": True, "preview": row}

        if action == "start":
            command = body.get("command")
            if not command:
                raise ValueError("command is required to start a managed preview service")
            raw_cwd = str(_one(body, "cwd") or ".").strip() or "."
            auth_root, cwd_dir, _ = _resolve_preview_target(server, identity, chat, workspace, raw_cwd, require_dir=True)
            port_raw = _one(body, "port")
            port_val = int(port_raw) if port_raw not in (None, "") else None
            timeout_raw = _one(body, "ready_timeout")
            timeout_val = float(timeout_raw) if timeout_raw not in (None, "") else _preview.DEFAULT_READY_TIMEOUT
            row = mgr.start_service(
                identity=identity,
                chat=chat,
                authorized_root=auth_root,
                cwd=cwd_dir,
                command=command,
                name=str(_one(body, "name") or "").strip(),
                port=port_val,
                url_path=str(_one(body, "url_path") or "/").strip() or "/",
                title=str(_one(body, "title") or "").strip(),
                ready_timeout=timeout_val,
            )
            return {"ok": True, "preview": row}
    except PermissionError as err:
        raise sdk.Problem(str(err), code="forbidden") from err

    raise ValueError(f"unknown preview action {action!r}")


class _AppBackgroundService:
    """Host-lifecycle service owning persistent preview mounts/services and terminal cleanup."""

    def __init__(self, server) -> None:
        addr = getattr(server, "server_address", None)
        host_port = int(addr[1]) if isinstance(addr, tuple) and len(addr) >= 2 and addr[1] else None
        self.previews = _preview.PreviewManager(host_port=host_port)

    def start(self) -> None:
        return None

    def keep_alive(self) -> bool:
        return False

    def close(self) -> None:
        self.previews.close()
        _terminal.close_all()


def background(server):
    return _AppBackgroundService(server)


RULES = ("AGENTS.md", "CLAUDE.md")


def rules(server, body):
    """GET {identity, workspace?}: the instruction files that the tasks started here read: the one of this computer and those of the connected folders,
    each `{scope, name, path, exists, text}`. POST {scope: "global" | "workspace", file, text, workspace}: write one."""
    row = _identity_row(server, _one(body, "identity"))
    home, chosen = sdk.home(), _one(body, "workspace") or None
    terminal = getattr(_life(server, row["id"]), "world_terminal", None)
    folders = {one["workspace"]: (one["title"], Path(one["place"]["folder"])) for one in (terminal.rows() if terminal else ())
               if one["state"] == "connected" and "folder" in one["place"] and Path(one["place"]["folder"]).is_dir()}
    if body.get("file") is not None and body.get("text") is not None:
        scope, name = str(body.get("scope") or ""), str(body["file"])
        if scope == "global" and name == "AGENTS.md":
            home.mkdir(parents=True, exist_ok=True)
            target = home / name
        elif scope == "workspace" and name in RULES:
            if chosen not in folders:
                raise ValueError(f"no connected folder {chosen!r}")
            target = folders[chosen][1] / name
            if target.is_symlink():
                raise ValueError(f"cannot write rule {name!r} outside the folder")
        else:
            raise ValueError(f"cannot write rule {name!r} in scope {scope!r}")
        target.write_text(str(body["text"]), encoding="utf-8")

    def entry(scope, folder, name, **more):
        path = folder / name
        return {"scope": scope, "name": name, "path": str(path), "exists": path.is_file(), **more,
                "text": path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""}

    return {"identity": row["id"], "files": [entry("global", home, "AGENTS.md")],
            "workspaces": [{"workspace": path, "title": title, "folder": str(folder), "active": path == chosen,
                            "files": [entry("workspace", folder, name, workspace=path) for name in RULES]}
                           for path, (title, folder) in sorted(folders.items(), key=lambda one: one[0] != chosen)]}


api = {"moments": moments, "moment_media": moment_media, "artifact-preview": artifact_preview,
       "iris_projection_runtime.mjs": _runtime_asset("iris_projection_runtime.mjs"),
       "embodiment_runtime.mjs": _runtime_asset("embodiment_runtime.mjs"),
       "elsewhere": elsewhere, "avatar": avatar, "rules": rules, "skill": skill,
       "place_tree": place_tree, "place_file": place_file, "place_search": place_search,
       "place_changes": place_changes, "terminal": terminal, "previews": previews,
       "open_path": open_path, "pick_folder": pick_folder,
       "pick_file": pick_file,
       "ssh_hosts": ssh_hosts, "ssh_probe": ssh_probe, "ssh_browse": ssh_browse,
       "attachments": attachments,
       "overview": overview, "folders": folders, "about": about, "update": update,
       "github_star": github_star}

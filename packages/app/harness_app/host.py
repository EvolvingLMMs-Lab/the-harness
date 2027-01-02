"""What the app package gives the session host (the core calls these by name,
harness/extensions.py, and imports nothing of this package):

    pages    the app at / (ui/static/)
    api      /api/app/<name> beside the core's own /api/app/... routes:
               elsewhere  GET: the OpenClaw and Hermes agents on this computer; POST {kind}:
                          bring one over as a new identity (the agent package's take.py)
               persona    an identity's persona files (IDENTITY.md, SOUL.md, USER.md, MEMORY.md);
                          POST {identity, file, text} writes one
               skill      a skill's own files (SKILL.md and its program) for What it learned
               place      what a place chat works in: its folder's changes (git diff) and files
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
from urllib.parse import unquote, urlencode, urlparse

from harness import sdk
from harness.sdk import git_command, hidden_window_kwargs

from .shell import focus  # noqa: F401  (extensions.focus)
from . import preview as _preview
from . import stickers as _stickers
from . import terminal as _terminal
from .attachments import PDF_MIME, file_response, serve_attachment as attachments
from .github_star import github_star
from .overview import overview
from .update import update

pages = {"/": "index.html"}

STATIC = Path(__file__).resolve().parents[1] / "ui" / "static"
PERSONA = ("IDENTITY.md", "SOUL.md", "USER.md", "MEMORY.md")
# Bytes of a diff the Changes tab shows.
DIFF_LIMIT = 400_000
# Hard cap on raw file / artifact reads to avoid unbounded RAM allocations.
MAX_RAW_FILE_BYTES = 50 * 1024 * 1024


def _require_identity_access(server, identity_id: str | None, *, write: bool = False) -> None:
    """Enforce capability permission and cross-identity ownership for `/api/app/*` routes."""
    target = f"identity:{identity_id or '*'}"
    if write:
        sdk.require_any_permission(("partner.update", "host.control"), target=target, server=server)
        return
    principal = sdk.current_principal()
    if principal is None:
        sdk.require_any_permission(("host.control", "partner.read"), target=target, server=server)
        return
    if principal.has_permission("host.control") or principal.has_permission("partner.update"):
        return
    if identity_id and principal.participant_id == str(identity_id) and (
        principal.has_permission("partner.read") or principal.has_permission("talk.use")
    ):
        return
    raise sdk.PermissionDeniedError(
        f"not authorized to access identity {identity_id!r}",
        permission="partner.read",
        target=target,
    )


def _one(body, key, default=None):
    value = body.get(key, default)
    return value[0] if isinstance(value, list) else value


def _platform(server):
    """Unified AppPlatform instance mounted on the session host, or None."""
    return getattr(server, "platform", None)


def _telemetry(server, name: str = "agent"):
    """Optional read-only runtime telemetry provider voluntarily registered on the host."""
    providers = getattr(server, "telemetry_providers", None)
    if isinstance(providers, dict):
        return providers.get(name)
    return None


def _effective_principal(server):
    principal = sdk.current_principal()
    if principal is not None:
        return principal
    actor_id = sdk.active_actor_id(server)
    return sdk.Principal(
        participant_id=actor_id,
        display_name=actor_id,
        permissions=frozenset(sdk.PERMISSIONS),
        token_id="local",
    )


def _agents_root(server) -> Path:
    plat = _platform(server)
    if plat is not None:
        return plat.partners.agents_dir()
    app_obj = getattr(server, "app", None)
    base = Path(getattr(app_obj, "directory", None) or getattr(server, "root", None) or sdk.data())
    return base / "agents"


def _identity_row(server, identity):
    plat = _platform(server)
    if plat is not None:
        try:
            return plat.partners.get_partner_row(identity)
        except ValueError:
            pass
    # Lightweight test stubs may expose `server.identities` directly.
    stub_rows = getattr(server, "identities", None)
    if isinstance(stub_rows, list) and stub_rows:
        chosen = identity or next((row["id"] for row in stub_rows if row.get("current")), stub_rows[0].get("id"))
        row = next((row for row in stub_rows if row.get("id") == chosen), None)
        if row is not None:
            return row
    # Pure stdlib disk fallback under `<root>/agents/<id>/`.
    agents_dir = _agents_root(server)
    if identity:
        clean = str(identity).strip()
        if clean and "/" not in clean and "\\" not in clean and ".." not in clean:
            folder = agents_dir / clean
            if folder.is_dir():
                ident_json = {}
                try:
                    raw = json.loads((folder / "identity.json").read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        ident_json = raw
                except (OSError, ValueError):
                    pass
                return {
                    "id": clean,
                    "partner_id": clean,
                    "name": str(ident_json.get("name") or clean),
                    "folder": str(folder),
                    "avatar_preset": str(ident_json.get("avatar_preset") or "ghost-cyan"),
                    "has_avatar": (folder / "avatar.png").is_file(),
                    "avatar_mtime": float((folder / "avatar.png").stat().st_mtime) if (folder / "avatar.png").is_file() else 0.0,
                }
        raise ValueError(f"no identity {identity!r}")
    if agents_dir.is_dir():
        for entry in sorted(agents_dir.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                return _identity_row(server, entry.name)
    raise ValueError(f"no identity {identity!r}")


def _places_map(server, identity: str) -> dict[str, dict]:
    """Read `<data>/agents/<identity>/places.json` (plus optional telemetry overlay)."""
    plat = _platform(server)
    out = plat.partners.read_places_map(identity) if plat is not None else {}
    if not out:
        try:
            folder = Path(_identity_row(server, identity)["folder"])
            pfile = folder / "places.json"
            if pfile.is_file() and not pfile.is_symlink():
                raw = json.loads(pfile.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    out = {str(e["id"]): dict(e) for e in raw if isinstance(e, dict) and e.get("id")}
                elif isinstance(raw, dict):
                    out = {str(k): {"id": str(k), **v} for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            out = {}
    provider = _telemetry(server, "agent")
    if callable(provider):
        try:
            snap = provider("places", identity=identity)
            if isinstance(snap, dict):
                for pid, prow in snap.items():
                    if isinstance(prow, dict):
                        out.setdefault(str(pid), dict(prow))
        except Exception:
            pass
    return out


def _chat_meta(server, identity: str, chat: str | None) -> dict:
    if not chat:
        return {}
    plat = _platform(server)
    if plat is not None:
        meta = plat.partners.read_chat_meta(identity, chat)
        if meta:
            return meta
    try:
        folder = Path(_identity_row(server, identity)["folder"])
        if "/" not in chat and "\\" not in chat and ".." not in chat:
            mfile = folder / "sessions" / str(chat) / "meta.json"
            if mfile.is_file() and not mfile.is_symlink():
                raw = json.loads(mfile.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
    except (OSError, ValueError):
        pass
    provider = _telemetry(server, "agent")
    if callable(provider):
        try:
            snap = provider("chat_meta", identity=identity, chat=chat)
            if isinstance(snap, dict):
                return snap
        except Exception:
            pass
    return {}


def _workspace_dir_for(server, identity: str) -> Path | None:
    plat = _platform(server)
    if plat is not None:
        ws = plat.partners.workspace_dir(identity)
        if ws is not None:
            return ws
    try:
        folder = Path(_identity_row(server, identity)["folder"])
        for cand in (folder / "workspace", folder.parent.parent / "workspaces" / str(identity)):
            if cand.is_dir():
                return cand
    except (OSError, ValueError):
        pass
    return None


def _elsewhere(server=None) -> list:
    """Pure local directory probe for external agent profiles (or optional telemetry provider)."""
    provider = _telemetry(server, "elsewhere") if server is not None else None
    if callable(provider):
        try:
            found = provider("list")
            if isinstance(found, list):
                return found
        except Exception:
            pass
    home = Path.home()
    found = []
    for kind, label, folder in (
        ("openclaw", "OpenClaw", home / ".openclaw"),
        ("hermes", "Hermes", home / ".hermes"),
    ):
        if folder.is_dir():
            found.append({"kind": kind, "name": label, "folder": str(folder)})
    return found


def elsewhere(server, body):
    """Detect external agent profiles on this computer; POST {kind}: import via optional provider."""
    kind = _one(body, "kind")
    if kind:
        sdk.require_write_method("elsewhere(import)")
        sdk.require_any_permission(("partner.create", "host.control"), target="app:elsewhere", server=server)
        provider = _telemetry(server, "elsewhere")
        if callable(provider):
            return provider("import", kind=str(kind))
        raise ValueError(f"import provider for {kind!r} is not installed")
    sdk.require_any_permission(("host.control", "partner.read"), target="app:elsewhere", server=server)
    return {"found": _elsewhere(server)}


def persona(server, body):
    row = _identity_row(server, _one(body, "identity"))
    folder = Path(row["folder"])
    if body.get("file") is not None and body.get("text") is not None:
        sdk.require_write_method("persona(save)")
        _require_identity_access(server, row["id"], write=True)
        name = str(body["file"])
        if name not in PERSONA:
            raise ValueError(f"a persona file is one of {', '.join(PERSONA)}")
        (folder / name).write_text(str(body["text"]), encoding="utf-8")
        plat = _platform(server)
        if plat is not None:
            plat.partners.sync_from_disk()
    else:
        _require_identity_access(server, row["id"], write=False)
    return {"identity": row["id"], "folder": f"agents/{row['id']}/",
            "avatar_preset": row.get("avatar_preset") or "ghost-cyan",
            "has_avatar": bool(row.get("has_avatar")),
            "avatar_mtime": float(row.get("avatar_mtime") or 0.0),
            **{key: row[key] for key in ("avatar_source", "iris_skin", "iris_mounts") if key in row},
            "files": [{"name": name, "text": (folder / name).read_text(encoding="utf-8")
                       if (folder / name).is_file() else ""} for name in PERSONA]}


def avatar(server, body):
    """Serve or update a partner's avatar via AppPlatform PartnerService."""
    plat = _platform(server)
    if plat is None:
        raise ValueError("partner service is not available")
    partner_id = str(_one(body, "identity") or _one(body, "partner_id") or "").strip()
    if not partner_id:
        partner_id = _identity_row(server, None)["id"]
    if body.get("data") is not None:
        sdk.require_write_method("avatar(upload)")
        sdk.require_any_permission(("partner.update", "host.control"), target=f"avatar:{partner_id}", server=server)
        principal = _effective_principal(server)
        raw = body["data"]
        if isinstance(raw, str):
            import base64

            raw = base64.b64decode(raw)
        return plat.partners.put_avatar(principal, partner_id, bytes(raw))
    sdk.require_any_permission(("partner.read", "talk.use", "moments.use", "host.control"), target=f"avatar:{partner_id}", server=server)
    found = plat.partners.get_avatar(partner_id)
    if found is None:
        raise ValueError(f"no avatar for {partner_id!r}")
    blob, mime = found
    return file_response(blob, mime, f"{partner_id}.png")


def moments(server, body):
    """Delegate authenticated participant requests to `server.platform.moments`."""
    sdk.require_permission("moments.use", target="moments", server=server)
    actor = sdk.active_actor_id(server)
    request = dict(body)
    writing = request.pop("_write", None) is True
    if writing:
        if request.get("op") not in ("publish", "like", "comment", "delete", "delete_comment", "mark_read", "open_dm"):
            raise ValueError("unknown moments operation")
        request["actor_id"] = actor
    else:
        if set(request) - {"viewer", "identity", "before", "limit", "author_id", "cursor"}:
            raise ValueError("use a JSON POST to change moments")
        request["viewer"] = actor
    plat = _platform(server)
    if plat is None:
        if writing:
            raise ValueError("moments service is unavailable")
        return {"available": False}
    principal = _effective_principal(server)
    return _pictures_by_address(plat.moments.legacy_dispatch(principal, request))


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
    sdk.require_permission("moments.use", target="moments:media", server=server)
    plat = _platform(server)
    if plat is None:
        raise ValueError("moments service is unavailable")
    found = plat.moments.read_media(str(_one(body, "name") or ""))
    if found is None:
        raise sdk.Problem("no such picture", "refresh Moments", code="no_moment_media")
    return (*found, [("X-Content-Type-Options", "nosniff"),
                     ("Cache-Control", "private, max-age=31536000, immutable")])


def stickers(server, body):
    """GET: list saved stickers or search local + online sticker providers.
    POST {action: save | upload | use | pin | delete}: manage user's local sticker library."""
    action = str(_one(body, "action") or "").strip().lower()
    if action:
        sdk.require_write_method(f"stickers({action})")
        sdk.require_any_permission(("talk.use", "host.control"), target=f"stickers:{action}", server=server)
        if action == "save":
            row = _stickers.save_remote(
                str(_one(body, "url") or ""),
                fallback_url=str(_one(body, "fallback_url") or ""),
                title=str(_one(body, "title") or ""),
                tags=body.get("tags") or (),
                source=str(_one(body, "source") or "remote"),
                mark_used=bool(body.get("mark_used", True)),
            )
            return {"ok": True, "sticker": row}
        if action == "upload":
            row = _stickers.save_base64(
                str(_one(body, "data") or ""),
                filename=str(_one(body, "filename") or ""),
                title=str(_one(body, "title") or ""),
                tags=body.get("tags") or (),
                source=str(_one(body, "source") or "upload"),
                mark_used=bool(body.get("mark_used", False)),
            )
            return {"ok": True, "sticker": row}
        if action == "use":
            sid = str(_one(body, "id") or "").strip()
            row = _stickers.mark_used(sid)
            if row is None:
                raise sdk.Problem("no such sticker", "refresh stickers", code="no_sticker")
            return {"ok": True, "sticker": row}
        if action == "pin":
            sid = str(_one(body, "id") or "").strip()
            pinned = body.get("pinned") if "pinned" in body and body.get("pinned") is not None else None
            row = _stickers.set_pinned(sid, pinned=bool(pinned) if pinned is not None else None)
            if row is None:
                raise sdk.Problem("no such sticker", "refresh stickers", code="no_sticker")
            return {"ok": True, "sticker": row}
        if action == "delete":
            sid = str(_one(body, "id") or "").strip()
            removed = _stickers.remove_favorite(sid)
            return {"ok": True, "removed": removed}
        raise ValueError(f"unknown sticker action {action!r}")

    sdk.require_any_permission(("talk.use", "moments.use", "host.control"), target="stickers:read", server=server)
    q = str(_one(body, "q") or "").strip()
    raw_limit = _one(body, "limit")
    limit = int(raw_limit) if raw_limit not in (None, "") else 24
    raw_online = str(_one(body, "online") if _one(body, "online") is not None else "1").strip().lower()
    online = raw_online not in ("0", "false", "no", "off")
    if q:
        return _stickers.search(q, limit=limit, online=online)
    providers = _stickers.search("", online=False)["providers"]
    return {"stickers": _stickers.list_saved(), "providers": providers}


def sticker_media(server, body):
    """GET {id} for local saved stickers, or {preview, fallback?} for allowlisted remote previews."""
    sdk.require_any_permission(("talk.use", "moments.use", "host.control"), target="stickers:media", server=server)
    sid = str(_one(body, "id") or "").strip()
    if sid:
        found = _stickers.read_local_media(sid)
        if found is None:
            raise sdk.Problem("no such sticker", "refresh stickers", code="no_sticker_media")
        return (*found, [("X-Content-Type-Options", "nosniff"),
                         ("Cache-Control", "private, max-age=31536000, immutable")])
    preview_url = str(_one(body, "preview") or "").strip()
    if preview_url:
        fallback_url = str(_one(body, "fallback") or "").strip()
        try:
            found = _stickers.read_remote_preview(preview_url, fallback_url=fallback_url)
        except ValueError as err:
            raise sdk.Problem(str(err), "try another sticker", code="bad_sticker_preview") from None
        return (*found, [("X-Content-Type-Options", "nosniff"),
                         ("Cache-Control", "private, max-age=86400")])
    raise ValueError("id or preview is required")


def artifact_preview(server, body):
    """Look up a share by its source ID only via `server.platform.browser.get_shared_preview`."""
    sdk.require_any_permission(("moments.use", "talk.use"), target="artifact_preview", server=server)
    fields = set(body) - {"viewer"}
    if fields not in ({"moment_id"}, {"message_id"}):
        raise ValueError("expected one share source")
    key = fields.pop()
    ref = body[key]
    if (not isinstance(ref, str) or ref.startswith(("seq:", "pending:"))
            or not re.fullmatch(r"[\w-][\w.:-]{0,255}", ref)):
        raise ValueError("invalid share ID")

    plat = _platform(server)
    principal = _effective_principal(server)
    result = plat.browser.get_shared_preview(principal, **{key: ref}) if plat is not None else None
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
    """GET {identity?, scope?, name}: the files of a bot-learned skill or a global/package skill."""
    raw_name = str(_one(body, "name") or "").strip()
    scope = str(_one(body, "scope") or "").strip().lower()
    if scope != "global" and _one(body, "identity"):
        _require_identity_access(server, str(_one(body, "identity")).strip(), write=False)
    else:
        sdk.require_any_permission(("partner.read", "settings.global.read", "host.control"), target="app:skill", server=server)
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

    files = None
    if scope != "global" and _one(body, "identity"):
        row = _identity_row(server, _one(body, "identity"))
        skills_root = Path(row["folder"]) / "skills"
        local_folder = skills_root / raw_name
        if local_folder.is_symlink():
            raise ValueError(f"no skill {raw_name!r}")
        files = _read_folder(local_folder, skills_root)
    if files is None:
        data_dir = Path(getattr(getattr(server, "app", None), "directory", None) or sdk.data())
        global_root = data_dir / "skills"
        files = _read_folder(global_root / raw_name, global_root)
    if files is None:
        app_obj = getattr(server, "app", None)
        if app_obj is not None and hasattr(app_obj, "skills"):
            for item in (app_obj.skills() or {}).get("skills") or ():
                if item.get("name") == raw_name and item.get("path"):
                    cand = Path(item["path"])
                    files = _read_folder(cand)
                    break
    if files is None:
        raise ValueError(f"no skill {raw_name!r}")
    return {"name": raw_name, "files": files}


def _place_folder(server, identity, chat, *, place_id=None):
    places = _places_map(server, identity)
    if chat:
        meta = _chat_meta(server, identity, chat)
        pid = meta.get("place")
        copy_folder = (meta.get("copy") or {}).get("folder") if isinstance(meta.get("copy"), dict) else None
    else:
        pid = place_id
        copy_folder = None
    row = places.get(str(pid)) if pid else None
    folder = row.get("folder") if isinstance(row, dict) and row.get("kind") == "folder" else None
    if folder and copy_folder:
        folder = copy_folder  # this chat works in an isolated copy of the project
    if folder and Path(str(folder)).is_dir():
        return Path(str(folder))
    if not pid and chat:
        ws = _workspace_dir_for(server, identity)
        if ws is not None and ws.is_dir():
            return ws
    return None


def folders(server, body):
    """GET {path}: the folders inside `path` on this computer, to choose a project from as an
    editor's "Open Folder" lists them: {path, parent, folders: [{name, path, git}], roots}.
    Without `path`: the home folder. Hidden folders are left out; `git` says a repository
    starts there. `roots`: the home folder and, on Windows, the drives."""
    sdk.require_permission("host.control", target="app:folders", server=server)
    import os
    import string

    from harness.sdk import Problem

    given = str(_one(body, "path") or "").strip()
    here = Path(given).expanduser() if given else Path.home()
    if not here.is_dir():
        raise Problem(f"there is no folder {given!r}", "give the path of a folder that exists", code="no_folder")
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


def place(server, body):
    """GET {identity, chat?, place?}: the folder the chat's or draft's place works in, its changes and its files."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    _require_identity_access(server, identity, write=False)
    folder = _place_folder(server, identity, _one(body, "chat") or None, place_id=_one(body, "place") or None)
    if folder is None:
        return {"folder": None, "diff": "", "files": []}
    diff = ""
    try:
        diff = _git_run(folder, "diff", "HEAD").stdout[:DIFF_LIMIT]
    except (OSError, subprocess.SubprocessError):
        diff = ""
    def _safe_is_dir(p: Path) -> bool:
        try:
            return p.is_dir()
        except OSError:
            return False

    files = []
    for path in sorted(folder.iterdir(), key=lambda item: (not _safe_is_dir(item), item.name.lower()))[:2000]:
        if path.name.startswith("."):
            continue
        try:
            is_dir = path.is_dir()
            st = path.stat()
        except OSError:
            continue
        files.append({"name": path.name, "dir": is_dir, "size": None if is_dir else st.st_size,
                      "modified": st.st_mtime})
    return {"folder": folder.name, "diff": diff, "files": files}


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
    row = _identity_row(server, _one(body, "identity"))
    _require_identity_access(server, row["id"], write=False)
    version = sdk.version

    try:  # the build's own version on a channel that numbers its builds (0.87.0-dev.412)
        from harness.sdk import channel

        version = channel.version()
    except ImportError:  # a core from before channels
        pass
    downloads = Path.home() / "Downloads"
    fingerprint = None
    workspace = None
    workspaces_root = None
    try:
        folder = Path(row["folder"])
        ident_file = folder / "identity.json"
        if ident_file.is_file():
            ident_data = json.loads(ident_file.read_text(encoding="utf-8"))
            if isinstance(ident_data, dict):
                fingerprint = ident_data.get("fingerprint")
                if not fingerprint and ident_data.get("public_key"):
                    import base64
                    import hashlib

                    raw_pk = str(ident_data["public_key"])
                    try:
                        raw_bytes = base64.b64decode(raw_pk)
                    except Exception:
                        raw_bytes = raw_pk.encode("utf-8")
                    fingerprint = hashlib.sha256(raw_bytes).hexdigest()[:16]
        ws = _workspace_dir_for(server, row["id"])
        if ws is not None:
            used_bytes = 0
            if ws.is_dir():
                for child in ws.rglob("*"):
                    if child.is_file() and not child.is_symlink():
                        try:
                            used_bytes += child.stat().st_size
                        except OSError:
                            pass
            quota_mb = 1024
            try:
                settings_file = folder / "settings.toml"
                if settings_file.is_file():
                    import tomllib

                    raw_cfg = tomllib.loads(settings_file.read_text(encoding="utf-8"))
                    agent_cfg = raw_cfg.get("agent") if isinstance(raw_cfg, dict) else None
                    if isinstance(agent_cfg, dict) and agent_cfg.get("workspace_quota_mb") is not None:
                        quota_mb = int(agent_cfg["workspace_quota_mb"])
            except Exception:
                pass
            workspace = {
                "path": str(ws.resolve()),
                "exists": ws.is_dir(),
                "used_mb": round(used_bytes / (1024 * 1024), 2),
                "quota_mb": quota_mb,
            }
        workspaces_root = str((folder.parent.parent / "workspaces").resolve())
    except Exception:
        fingerprint = None
        workspace = None
        workspaces_root = None
    return {"version": version, "identity": row["id"], "name": row.get("name"), "fingerprint": fingerprint,
            "folder": f"agents/{row['id']}/", "workspace": workspace,
            "workspaces_root": workspaces_root, "home_dir": str(Path.home()),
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
        raise ValueError("path must stay inside the project folder")
    return target


def _git_run(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(git_command(*args, folder=folder), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=15, stdin=subprocess.DEVNULL,
                          **hidden_window_kwargs())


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
        if not norm or norm.endswith("/"):
            continue
        out[norm] = code
    return out


def _place_ssh(server, identity, chat, *, place_id=None) -> dict | None:
    places = _places_map(server, identity)
    pid = _chat_meta(server, identity, chat).get("place") if chat else place_id
    row = places.get(str(pid)) if pid else None
    return dict(row) if isinstance(row, dict) and row.get("kind") == "ssh" else None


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
    sdk.require_permission("host.control", target="app:ssh", server=server)
    from harness.sdk import ssh as harness_ssh

    return {"hosts": harness_ssh.parse_ssh_config()}


def ssh_probe(server, body):
    """POST {host, user?, port?, path?, identity?}: verify SSH connectivity, remote $HOME, OS,
    and return previously opened folders on this host (Cursor Remote-SSH step 1)."""
    sdk.require_write_method("ssh_probe")
    sdk.require_permission("host.control", target="app:ssh", server=server)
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
        for pl in _places_map(server, row["id"]).values():
            if pl.get("kind") == "ssh" and pl.get("target") == spec["target"]:
                f = str(pl.get("folder") or "").strip()
                if f and f not in recent:
                    recent.append(f)
    except Exception:
        pass
    return {"ok": True, "spec": spec, "recent_folders": recent, **info}


def ssh_browse(server, body):
    """GET/POST {host, user?, port?, path?, hidden?}: browse remote directories (including
    arbitrary paths like /pfs/... and directory symlinks) for the Remote Folder Picker."""
    sdk.require_permission("host.control", target="app:ssh", server=server)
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
    """GET {identity, chat?, place?, path?}: lazy directory listing inside a project/worktree or SSH project."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    _require_identity_access(server, identity, write=False)
    chat = _one(body, "chat") or None
    place_id = _one(body, "place") or None
    ssh_row = _place_ssh(server, identity, chat, place_id=place_id)
    if ssh_row is not None:
        rel = str(_one(body, "path") or "").strip().replace("\\", "/").strip("/")
        got = _ssh_call(ssh_row, "tree", {"root": ssh_row.get("folder", "~"), "path": rel}, timeout=15.0)
        title = ssh_row.get("title") or f"{got.get('folder') or '~'} @ {ssh_row.get('target')}"
        return {"folder": title, "root": f"ssh://{ssh_row.get('target')}:{got.get('root') or ssh_row.get('folder')}",
                "path": got.get("path", rel), "entries": got.get("entries", []), "ssh": True}
    root = _place_folder(server, identity, chat, place_id=place_id)
    if root is None:
        return {"folder": None, "root": None, "path": "", "entries": []}
    rel = str(_one(body, "path") or "").strip().replace("\\", "/")
    target = _safe_inside(root, rel)
    if not target.is_dir():
        raise ValueError(f"not a directory: {rel!r}")
    status = _git_status_map(root)
    entries = []
    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if item.name in _SKIP_DIRS:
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


def _is_private_chat_for_files(server, identity: str, chat: str | None) -> bool:
    if not chat:
        return True
    meta = _chat_meta(server, identity, chat)
    if meta.get("kind") == "room":
        return False
    pid = meta.get("place")
    places = _places_map(server, identity)
    row = places.get(str(pid)) if pid else None
    if isinstance(row, dict) and row.get("kind") == "space":
        return False
    return True


def _authorized_local_roots(server, identity: str, chat: str | None, *, place_id: str | None = None):
    """Return `(primary_root, secondary_roots)` where `secondary_roots` are `(kind, Path)` tuples."""
    primary = _place_folder(server, identity, chat, place_id=place_id)
    if not _is_private_chat_for_files(server, identity, chat):
        return primary, []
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

    _add("workspace", _workspace_dir_for(server, identity))
    if chat:
        try:
            _add("artifacts", _artifacts_dir(server, identity, chat))
        except (OSError, ValueError):
            pass
    for pid, row in _places_map(server, identity).items():
        if row.get("kind") == "folder" and row.get("folder"):
            _add(f"place:{pid}", Path(str(row["folder"])))
    return primary, secondary


_AMBIGUOUS_MATCH_LIMIT = 10


class _AmbiguousFile(ValueError):
    """A bare file reference matches several files inside the project root."""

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


def _resolve_place_file(server, identity: str, chat: str | None, place_id: str | None,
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
    primary, secondary = _authorized_local_roots(server, identity, chat, place_id=place_id)

    if is_abs:
        for cand in candidates:
            try:
                resolved = Path(cand).expanduser().resolve()
            except OSError:
                continue
            if not resolved.is_file():
                continue
            if primary is not None:
                p_base = primary.resolve()
                if resolved == p_base or p_base in resolved.parents:
                    return p_base, resolved, resolved.relative_to(p_base).as_posix()
            for kind, root in secondary:
                if resolved == root or root in resolved.parents:
                    rel_part = resolved.relative_to(root).as_posix()
                    if kind == "workspace":
                        return root, resolved, f"workspace/{rel_part}"
                    if kind == "artifacts":
                        return root, resolved, f"artifacts/{rel_part}"
                    return root, resolved, f"{root.name}/{rel_part}"
            raise Problem(
                f"file is outside connected project folders: {raw_path}",
                "open with the system app",
                code="outside_project",
            )
        raise ValueError(f"no file {raw_path!r}")

    if primary is None and not secondary:
        raise ValueError("this chat has no project folder")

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

    # 2. Direct project-root relative resolution (enforces strict containment against `..` escape)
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
        raise ValueError("path must stay inside the project folder")

    # 3. Explicit `workspace/` -> identity workspace_dir & `artifacts/` -> chat artifacts dir
    for kind, root in secondary:
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            if kind == "workspace":
                sub = rel_cand[len("workspace/"):] if rel_cand.startswith("workspace/") else rel_cand
                hit = _try_file_in_root(root, sub)
                if hit is not None:
                    return root, hit[0], f"workspace/{hit[1]}"
            elif kind == "artifacts":
                sub = rel_cand[len("artifacts/"):] if rel_cand.startswith("artifacts/") else rel_cand
                if "/" not in sub:
                    hit = _try_file_in_root(root, sub)
                    if hit is not None:
                        return root, hit[0], f"artifacts/{hit[1]}"

    # 4. Bounded unique suffix match inside primary project root (several matches are listed if nothing else resolves)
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

    # 5. Connected sibling local folder places (private chats only; exact match first, then unique multi-segment suffix)
    place_roots = [root for kind, root in secondary if kind.startswith("place:")]
    if place_roots:
        for cand in candidates:
            rel_cand = cand.lstrip("/")
            if rel_cand.startswith("./"):
                rel_cand = rel_cand[2:]
            direct_hits = []
            for root in place_roots:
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
            for root in place_roots:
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
    """GET {identity, chat?, place?, path, base_dir?, raw?}: inspect a project file, or get its bytes locally.

    A bare name that several project files end with returns `{ambiguous, query, matches, truncated}` instead.
    """
    identity = _identity_row(server, _one(body, "identity"))["id"]
    _require_identity_access(server, identity, write=False)
    chat = _one(body, "chat") or None
    place_id = _one(body, "place") or None
    raw_input = str(_one(body, "path") or "").strip()
    if not raw_input:
        raise ValueError("path is required")
    base_dir = _one(body, "base_dir") or None
    raw_requested = str(_one(body, "raw") or "").lower() in ("1", "true")
    ssh_row = _place_ssh(server, identity, chat, place_id=place_id)
    if ssh_row is not None:
        if raw_requested:
            raise ValueError("raw files are only available in local projects")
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
        _matched_root, target, rel = _resolve_place_file(server, identity, chat, place_id, raw_input, base_dir=base_dir)
    except _AmbiguousFile as err:
        if raw_requested:
            raise
        return {"ambiguous": True, "query": raw_input, "matches": err.matches, "truncated": err.truncated}
    size = target.stat().st_size
    if raw_requested and size > MAX_RAW_FILE_BYTES:
        raise sdk.Problem(
            f"file exceeds the {MAX_RAW_FILE_BYTES // (1024 * 1024)} MB raw download limit",
            "open the file locally with the system app",
            code="too_large",
        )
    with target.open("rb") as stream:
        raw = stream.read(MAX_RAW_FILE_BYTES) if raw_requested else stream.read(_FILE_LIMIT)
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
    """GET {identity, chat?, place?, q}: fuzzy path search inside a project (local or SSH) for @ mentions."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    _require_identity_access(server, identity, write=False)
    chat = _one(body, "chat") or None
    place_id = _one(body, "place") or None
    query = str(_one(body, "q") or "").strip().lower()
    ssh_row = _place_ssh(server, identity, chat, place_id=place_id)
    if ssh_row is not None:
        title = str(ssh_row.get("title") or "").removeprefix("ssh · ").strip() or (
            f"{ssh_row.get('target')}:{ssh_row.get('folder') or '~'}"
        )
        try:
            got = _ssh_call(ssh_row, "search", {"root": ssh_row.get("folder", "~"), "query": query, "limit": 40}, timeout=8.0)
        except Exception:
            return {"folder": title, "matches": [], "ssh": True}
        return {"folder": got.get("folder") or title, "matches": got.get("matches", []), "ssh": True}
    root = _place_folder(server, identity, chat, place_id=place_id)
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


def place_changes(server, body):
    """GET {identity, chat?, place?}: structured per-file git diff + worktree status (local or SSH).
    POST {action: revert, identity, chat?, place?, path}: revert one file in the project/worktree/SSH repo."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    action = _one(body, "action")
    if action == "revert":
        sdk.require_write_method("place_changes(revert)")
        _require_identity_access(server, identity, write=True)
    else:
        _require_identity_access(server, identity, write=False)
    chat = _one(body, "chat") or None
    place_id = _one(body, "place") or None
    ssh_row = _place_ssh(server, identity, chat, place_id=place_id)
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
    root = _place_folder(server, identity, chat, place_id=place_id)
    if root is None:
        return {"folder": None, "branch": "", "files": [], "worktree": {"is_worktree": False}}
    action = _one(body, "action")
    if action == "revert":
        rel = str(_one(body, "path") or "").strip().replace("\\", "/")
        if not rel:
            raise ValueError("path is required")
        target = _safe_inside(root, rel)
        status = _git_status_map(root)
        if status.get(rel) == "??":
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
    worktree = {"is_worktree": False}
    if chat:
        meta = _chat_meta(server, identity, chat)
        copy = meta.get("copy") if isinstance(meta.get("copy"), dict) else None
        if copy and copy.get("folder"):
            worktree = {
                "is_worktree": True,
                "folder": str(copy.get("folder")),
                "branch": str(copy.get("branch") or ""),
            }
    return {"folder": root.name, "root": str(root), "branch": branch, "files": files, "worktree": worktree}


def terminal(server, body):
    """Interactive PTY terminal sessions: open, input, resize, close, list, read, stream."""
    action = str(_one(body, "action") or "list")
    sdk.require_permission("terminal.use", target=f"app:terminal:{action}", server=server)
    sdk.require_permission("host.control", target=f"app:terminal:{action}", server=server)
    if action in ("open", "input", "resize", "close"):
        sdk.require_write_method(f"terminal({action})")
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
            try:
                identity = _identity_row(server, _one(body, "identity"))["id"]
                chat = _one(body, "chat") or None
                place_id = _one(body, "place") or None
                ssh_row = _place_ssh(server, identity, chat, place_id=place_id)
                if ssh_row is not None:
                    ssh_cmd = harness_ssh.interactive_terminal_cmd(ssh_row)
                    label = f"ssh · {ssh_row.get('target')}"
                else:
                    folder = _place_folder(server, identity, chat, place_id=place_id)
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
    """POST {path, reveal?, editor?, identity?, chat?, place?, base_dir?}: open or reveal a local path."""
    sdk.require_write_method("open_path")
    sdk.require_permission("host.control", target="app:open_path", server=server)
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
    place = _one(body, "place") or None
    base_dir = _one(body, "base_dir") or None
    target = Path(path).expanduser()
    # A relative link in a chat or preview belongs to that context, even if a name matches in cwd.
    scoped = reveal and identity and (chat or place or base_dir) and not target.is_absolute()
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
            _, target, _ = _resolve_place_file(server, id_val, chat, place, raw, base_dir=base_dir)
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
    sdk.require_write_method("pick_folder")
    sdk.require_permission("host.control", target="app:pick_folder", server=server)
    from . import dialogs

    initial = str(_one(body, "initial") or "").strip()
    title = str(_one(body, "title") or "Open folder").strip() or "Open folder"
    return dialogs.pick_folder(initial=initial, title=title)


def pick_file(server, body):
    """POST {initial?, title?, extensions?}: invoke native OS file dialog; returns {path, cancelled, supported}."""
    sdk.require_write_method("pick_file")
    sdk.require_permission("host.control", target="app:pick_file", server=server)
    from . import dialogs

    initial = str(_one(body, "initial") or "").strip()
    title = str(_one(body, "title") or "Select file").strip() or "Select file"
    raw_ext = body.get("extensions") if isinstance(body, dict) else None
    extensions = tuple(str(e) for e in raw_ext if isinstance(e, str)) if isinstance(raw_ext, (list, tuple)) else ()
    return dialogs.pick_file(initial=initial, title=title, extensions=extensions)


def rules(server, body):
    """GET/POST {identity, chat?, scope?, file?, text?, action?, mem_scope?, place?}:
    read or edit Global, Project, Persona, and Scoped Memory files."""
    row = _identity_row(server, _one(body, "identity"))
    action = str(body.get("action") or "").strip().lower()
    is_write = body.get("file") is not None and (body.get("text") is not None or action in ("delete", "archive", "restore"))
    if is_write:
        sdk.require_write_method("rules(write)")
        scope_w = str(body.get("scope") or "")
        if scope_w == "global":
            sdk.require_permission("settings.global.write", target="rules:global", server=server)
        else:
            _require_identity_access(server, row["id"], write=True)
    else:
        _require_identity_access(server, row["id"], write=False)
    chat = _one(body, "chat") or None
    raw_place = _one(body, "place") or None
    identity_dir = Path(row["folder"])
    global_dir = sdk.home()
    places_map = _places_map(server, row["id"])
    if chat:
        meta = _chat_meta(server, row["id"], chat)
        place_id = meta.get("place") if isinstance(meta, dict) else None
        project_dir = _place_folder(server, row["id"], chat)
    else:
        place_id = raw_place if raw_place in places_map else None
        project_dir = _place_folder(server, row["id"], None, place_id=place_id)
    place_titles = {}
    for pid, prow in places_map.items():
        raw_title = str(prow.get("title") or pid)
        place_titles[pid] = raw_title.split("·", 1)[1].strip() if raw_title.lower().startswith("folder") and "·" in raw_title else raw_title
    place_title = place_titles.get(place_id) or (project_dir.name if project_dir else place_id)

    all_projects = []
    seen_proj_dirs = set()
    if project_dir is not None and project_dir.is_dir():
        seen_proj_dirs.add(str(project_dir.resolve()))
        all_projects.append({
            "place": place_id or "",
            "title": place_title or project_dir.name,
            "folder": project_dir,
            "active": True,
        })
    for pid, prow in places_map.items():
        if prow.get("kind") != "folder":
            continue
        raw_f = prow.get("folder")
        if not raw_f:
            continue
        pdir = Path(str(raw_f))
        if not pdir.is_dir():
            continue
        resolved = str(pdir.resolve())
        if resolved in seen_proj_dirs:
            continue
        seen_proj_dirs.add(resolved)
        all_projects.append({
            "place": pid,
            "title": place_titles.get(pid) or pdir.name,
            "folder": pdir,
            "active": False,
        })
    base_place_dir = _place_folder(server, row["id"], None, place_id=place_id) if place_id else None
    is_worktree_copy = bool(
        chat and place_id and project_dir is not None and base_place_dir is not None
        and project_dir.resolve() != base_place_dir.resolve()
    )
    active_place_id = f"{place_id}@worktree:{chat}" if is_worktree_copy else place_id
    active_place_title = f"{place_title} (worktree)" if (is_worktree_copy and place_title) else place_title
    if is_worktree_copy and all_projects and all_projects[0].get("active"):
        all_projects[0]["place"] = active_place_id
        all_projects[0]["title"] = active_place_title

    action = str(body.get("action") or "").strip().lower()
    if body.get("file") is not None and (body.get("text") is not None or action in ("delete", "archive", "restore")):
        scope = str(body.get("scope") or "")
        name = Path(str(body.get("file"))).name
        if scope == "global" and name == "AGENTS.md":
            global_dir.mkdir(parents=True, exist_ok=True)
            (global_dir / name).write_text(str(body["text"]), encoding="utf-8")
        elif scope == "persona" and name in PERSONA:
            (identity_dir / name).write_text(str(body["text"]), encoding="utf-8")
        elif scope in ("memory", "memory_archive") and name.endswith(".md") and not name.startswith("."):
            mem_root = identity_dir / "memory"
            arch_root = mem_root / "archive"
            is_arch = (scope == "memory_archive") or bool(body.get("archived"))
            src_folder = arch_root if is_arch else mem_root
            target_mem = src_folder / name
            if action == "delete":
                if target_mem.is_file() and not target_mem.is_symlink():
                    target_mem.unlink()
            elif action == "archive":
                arch_root.mkdir(parents=True, exist_ok=True)
                if (mem_root / name).is_file():
                    shutil.move(str(mem_root / name), str(arch_root / name))
            elif action == "restore":
                mem_root.mkdir(parents=True, exist_ok=True)
                if (arch_root / name).is_file():
                    shutil.move(str(arch_root / name), str(mem_root / name))
            else:
                src_folder.mkdir(parents=True, exist_ok=True)
                target_mem.write_text(str(body["text"]), encoding="utf-8")
        elif scope == "project" and name in ("AGENTS.md", "CLAUDE.md"):
            if is_worktree_copy and raw_place == active_place_id:
                write_project_dir = project_dir
            elif raw_place is not None:
                if raw_place not in places_map:
                    raise ValueError(f"unknown project place {raw_place!r}")
                write_project_dir = _place_folder(server, row["id"], None, place_id=raw_place)
            else:
                write_project_dir = project_dir
            if write_project_dir is None or not write_project_dir.is_dir():
                raise ValueError("this chat has no project folder")
            target_file = write_project_dir / name
            if target_file.is_symlink() or write_project_dir.resolve() not in target_file.resolve().parents:
                raise ValueError(f"cannot write rule {name!r} outside project folder")
            target_file.write_text(str(body["text"]), encoding="utf-8")
        else:
            raise ValueError(f"cannot write rule {name!r} in scope {scope!r}")

    def _entry(scope, folder, name, *, title=None, readonly=False, extra=None):
        path = folder / name
        exists = path.is_file()
        return {"scope": scope, "name": name, "path": str(path), "exists": exists,
                **({"title": title} if title else {}),
                **({"readonly": True} if readonly else {}),
                **(extra or {}),
                "text": path.read_text(encoding="utf-8", errors="replace") if exists else ""}

    items = [_entry("global", global_dir, "AGENTS.md")]
    if project_dir is not None:
        for name in ("AGENTS.md", "CLAUDE.md"):
            items.append(_entry("project", project_dir, name, extra={
                **({"place": active_place_id} if active_place_id else {}),
                **({"place_title": active_place_title} if active_place_title else {}),
            }))
    projects_payload = [
        {
            "place": proj["place"],
            "title": proj["title"],
            "folder": str(proj["folder"]),
            "active": proj["active"],
            "files": [
                _entry("project", proj["folder"], name, extra={
                    "place": proj["place"],
                    "place_title": proj["title"],
                })
                for name in ("AGENTS.md", "CLAUDE.md")
            ],
        }
        for proj in all_projects
    ]
    for name in PERSONA:
        items.append(_entry("persona", identity_dir, name, readonly=(name == "MEMORY.md")))

    mem_dir = identity_dir / "memory"
    arch_dir = mem_dir / "archive"
    for archived_flag, scope_name, folder in ((False, "memory", mem_dir), (True, "memory_archive", arch_dir)):
        if not folder.is_dir():
            continue
        mem_rows = []
        for path in sorted(folder.glob("*.md")):
            updated = float(path.stat().st_mtime)
            extra = {
                "mem_scope": "private",
                "visibility": "shared",
                "tier": "archive" if archived_flag else "core",
                "why_loaded": "archived" if archived_flag else "always_hot:global",
                "mounted_by": [],
                **({"archived": True} if archived_flag else {}),
                "updated": updated,
            }
            mem_rows.append((updated, _entry(scope_name, folder, path.name, title=path.stem, readonly=archived_flag, extra=extra)))
        mem_rows.sort(key=lambda pair: -pair[0])
        items.extend(entry for _, entry in mem_rows)

    return {
        "identity": row["id"],
        "project": project_dir.name if project_dir else None,
        "place": place_id,
        "place_title": place_title,
        "projects": projects_payload,
        "memory_stats": {},
        "files": items,
    }


def _artifacts_dir_from_row(row: dict, chat: str) -> Path:
    chat_id = str(chat or "main").strip() or "main"
    if (
        chat_id in (".", "..")
        or "/" in chat_id
        or "\\" in chat_id
        or ".." in chat_id
        or ":" in chat_id
        or "\x00" in chat_id
    ):
        raise ValueError("invalid chat id")
    sessions_root = (Path(row["folder"]) / "sessions").resolve()
    target = (sessions_root / chat_id / "artifacts").resolve()
    if sessions_root not in target.parents:
        raise ValueError("invalid chat id")
    return target


def _artifacts_dir(server, identity_id: str, chat: str) -> Path:
    return _artifacts_dir_from_row(_identity_row(server, identity_id), chat)


def _list_artifacts(directory: Path) -> list[dict]:
    if not directory.is_dir():
        return []
    rows = []
    for path in directory.iterdir():
        if not path.is_file() or path.is_symlink() or not sdk.artifacts.is_valid_chat_artifact_name(path.name):
            continue
        try:
            st = path.stat()
            mime = sdk.artifacts.chat_artifact_mime(path.name)
            is_img = sdk.artifacts.is_image_artifact_mime(mime)
            is_vid = sdk.artifacts.is_video_artifact_mime(mime)
            text = "" if (is_img or is_vid) else path.read_text(encoding="utf-8", errors="replace")[:16384]
        except (OSError, ValueError):
            continue
        title = sdk.artifacts.extract_chat_artifact_title(text, mime, path.name)
        rows.append({
            "name": path.name,
            "title": title,
            "mime": mime,
            "is_image": is_img,
            "is_video": is_vid,
            "path": str(path),
            "size": st.st_size,
            "updated": st.st_mtime,
        })
    rows.sort(key=lambda r: -r["updated"])
    return rows


def artifacts(server, body):
    """GET {identity, chat}: list local Markdown/HTML/image/video artifacts for a chat, newest first."""
    raw_identity = _one(body, "identity")
    identity_id = str(raw_identity).strip() if raw_identity else _identity_row(server, None)["id"]
    _require_identity_access(server, identity_id, write=False)
    directory = _artifacts_dir(server, raw_identity, _one(body, "chat") or "main")
    return {"artifacts": _list_artifacts(directory)}


def artifact(server, body):
    """GET {identity, chat, name, raw?}: read one local Markdown/HTML/image/video artifact as JSON,
    or serve its raw bytes with strict CSP and nosniff when `raw=1`. Markdown media may
    opt into an exact project-root lookup with `project_fallback=1`."""
    import hashlib

    identity = _one(body, "identity")
    identity_id = str(identity).strip() if identity else _identity_row(server, None)["id"]
    _require_identity_access(server, identity_id, write=False)
    chat = _one(body, "chat") or "main"
    directory = _artifacts_dir(server, identity, chat)
    name = str(_one(body, "name") or "").strip()
    if not sdk.artifacts.is_valid_chat_artifact_name(name):
        raise ValueError("artifact name must be a plain .md, .html, .png, .jpg, .jpeg, .webp, .svg, .mp4, .webm, .ogv, or .mov filename")
    raw_target = directory / name
    if raw_target.is_symlink():
        raise ValueError(f"artifact not found: {name}")
    target = raw_target.resolve()
    raw_requested = str(_one(body, "raw") or "").lower() in ("1", "true")
    mime = sdk.artifacts.chat_artifact_mime(name)
    is_img = sdk.artifacts.is_image_artifact_mime(mime)
    is_vid = sdk.artifacts.is_video_artifact_mime(mime)
    # Markdown embeds prefer siblings. Only try an exact local root match, never a suffix search.
    fallback = raw_requested and (is_img or is_vid) and _one(body, "project_fallback") == "1"
    if fallback and not raw_target.exists():
        root = _place_folder(server, identity, chat)
        if root is not None and not (root / name).is_symlink():
            hit = _try_file_in_root(root, name)
            if hit is not None:
                return file_response(hit[0].read_bytes(), mime, name, download=mime not in _INLINE_MEDIA_MIMES)
    if directory.resolve() not in target.parents or not target.is_file():
        raise ValueError(f"artifact not found: {name}")
    st = target.stat()
    if st.st_size > MAX_RAW_FILE_BYTES:
        raise sdk.Problem(
            f"artifact exceeds the {MAX_RAW_FILE_BYTES // (1024 * 1024)} MB limit",
            "open the artifact file locally",
            code="too_large",
        )
    raw_bytes = target.read_bytes()
    if raw_requested:
        headers = [
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Security-Policy", "default-src 'none'; img-src 'self' data:; media-src 'self' data: blob:; style-src 'unsafe-inline'"),
        ]
        return (raw_bytes, mime, headers)
    text = "" if (is_vid or (is_img and mime != "image/svg+xml")) else raw_bytes.decode("utf-8", errors="replace")
    title = sdk.artifacts.extract_chat_artifact_title(text, mime, target.name)
    rev = hashlib.sha256(raw_bytes).hexdigest()[:12]
    qs = urlencode({"identity": identity, "chat": chat, "name": target.name, "raw": "1", "v": rev})
    return {
        "name": target.name,
        "title": title,
        "mime": mime,
        "is_image": is_img,
        "is_video": is_vid,
        "rev": rev,
        "path": str(target),
        "url": f"/api/app/artifact?{qs}",
        "text": text,
        "size": st.st_size,
        "updated": st.st_mtime,
    }


def _resolve_preview_target(server, identity: str, chat: str | None, place_id: str | None,
                            raw_path: str, *, require_dir: bool = False) -> tuple[Path, Path, str]:
    """Resolve a static preview target or service cwd strictly within authorized local roots.

    Returns `(authorized_root, target_path, canonical_rel_posix)` with zero symlink traversal.
    """
    norm, is_abs = _clean_local_ref(raw_path)
    primary, secondary = _authorized_local_roots(server, identity, chat, place_id=place_id)
    roots: list[tuple[str, Path]] = []
    if primary is not None:
        roots.append(("primary", primary))
    roots.extend(secondary)
    if not roots:
        raise ValueError("this chat has no local workspace or project folder")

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
                if kind == "workspace":
                    canon = f"workspace/{rel_part}" if rel_part != "." else "workspace"
                elif kind == "artifacts":
                    canon = f"artifacts/{rel_part}" if rel_part != "." else "artifacts"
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

    # 1. Explicit workspace/ or artifacts/ prefix (works whether workspace is primary on `main` or secondary on project chats)
    ws_root: Path | None = None
    cand_ws = _workspace_dir_for(server, identity)
    if cand_ws is not None:
        try:
            resolved_ws = cand_ws.resolve()
            if resolved_ws.is_dir():
                ws_root = resolved_ws
        except OSError:
            ws_root = None

    if ws_root is not None and (rel_cand == "workspace" or rel_cand.startswith("workspace/")):
        sub = rel_cand[len("workspace/"):] if rel_cand.startswith("workspace/") else "."
        resolved = _preview._assert_inside_without_symlinks(ws_root, Path(sub or "."), label="preview path")
        if _matches_kind(resolved):
            rel_part = resolved.relative_to(ws_root).as_posix()
            return ws_root, resolved, f"workspace/{rel_part}" if rel_part != "." else "workspace"
        raise ValueError(f"preview path not found: {raw_path}")

    for kind, root in secondary:
        if kind == "artifacts" and (rel_cand == "artifacts" or rel_cand.startswith("artifacts/")):
            sub = rel_cand[len("artifacts/"):] if rel_cand.startswith("artifacts/") else "."
            resolved = _preview._assert_inside_without_symlinks(root, Path(sub or "."), label="preview path")
            if _matches_kind(resolved):
                rel_part = resolved.relative_to(root.resolve()).as_posix()
                return root.resolve(), resolved, f"artifacts/{rel_part}" if rel_part != "." else "artifacts"
            raise ValueError(f"preview path not found: {raw_path}")

    # 2. Primary bound folder (worktree or project or personal workspace for main chat)
    if primary is not None:
        resolved = _preview._assert_inside_without_symlinks(primary, Path(rel_cand), label="preview path")
        if _matches_kind(resolved):
            rel_part = resolved.relative_to(primary.resolve()).as_posix()
            return primary.resolve(), resolved, rel_part

    # 3. Identity personal workspace fallback
    for kind, root in secondary:
        if kind == "workspace":
            resolved = _preview._assert_inside_without_symlinks(root, Path(rel_cand), label="preview path")
            if _matches_kind(resolved):
                rel_part = resolved.relative_to(root.resolve()).as_posix()
                return root.resolve(), resolved, f"workspace/{rel_part}" if rel_part != "." else "workspace"

    raise ValueError(f"preview path not found: {raw_path}")


def previews(server, body):
    """GET/POST /api/app/previews: manage host-owned persistent static mounts and local preview services."""
    identity = _identity_row(server, _one(body, "identity"))["id"]
    chat = _one(body, "chat") or "main"
    place_id = _one(body, "place") or None
    action = str(_one(body, "action") or "list").strip().lower()
    if action in ("start", "mount", "stop"):
        sdk.require_write_method(f"previews({action})")
        sdk.require_permission("host.control", target=f"previews:{action}", server=server)
    else:
        _require_identity_access(server, identity, write=False)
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
            auth_root, target, canon = _resolve_preview_target(server, identity, chat, place_id, raw_path)
            mount_root = None
            raw_root = str(_one(body, "root") or "").strip()
            if raw_root:
                r_auth, mount_root, _ = _resolve_preview_target(server, identity, chat, place_id, raw_root, require_dir=True)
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
            auth_root, cwd_dir, _ = _resolve_preview_target(server, identity, chat, place_id, raw_cwd, require_dir=True)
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


api = {"moments": moments, "moment_media": moment_media, "stickers": stickers, "sticker_media": sticker_media,
       "artifact-preview": artifact_preview,
       "iris_projection_runtime.mjs": _runtime_asset("iris_projection_runtime.mjs"),
       "embodiment_runtime.mjs": _runtime_asset("embodiment_runtime.mjs"),
       "elsewhere": elsewhere, "persona": persona, "avatar": avatar, "rules": rules, "skill": skill, "place": place,
       "place_tree": place_tree, "place_file": place_file, "place_search": place_search,
       "place_changes": place_changes, "terminal": terminal, "previews": previews,
       "open_path": open_path, "pick_folder": pick_folder,
       "pick_file": pick_file,
       "ssh_hosts": ssh_hosts, "ssh_probe": ssh_probe, "ssh_browse": ssh_browse,
       "artifacts": artifacts, "artifact": artifact, "attachments": attachments,
       "overview": overview, "folders": folders, "about": about, "update": update,
       "github_star": github_star}

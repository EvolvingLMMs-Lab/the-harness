"""Partner directory, avatar/appearance management, and pure-stdlib workspace/place resolution.

Implements `/api/partners*` per v2 Contract §3.3 without importing `packages/agent`:
- Permissions: `partner.read`, `partner.create`, `partner.update`, `partner.delete`.
- Clone/import creates participants with default permissions only (never inherits privileges).
- Avatar uploads validate PNG/JPEG/WebP/GIF magic bytes and <= 8 MB.
- Appearance updates persist config and emit `partner.appearance.offered` to the target partner.
- Resolves `<data>/agents/<id>/places.json` and `sessions/<chat>/meta.json` directly so
  `packages/app` never needs `harness_agent` or `_life()`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import time
from typing import Any, Callable

from ..core import atomic_write
from ..host.auth import AuthStore, ConflictError, NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB
from .events import EventBus
from .moments import detect_image_format

MAX_AVATAR_BYTES = 8 * 1024 * 1024
_PARTNER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _safe_json(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def _read_json_file(path: Path, default):
    if not path.is_file() or path.is_symlink():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


_IDENTITY_NAME_RE = re.compile(r"^\s*-\s*Name\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _read_identity_md_name(folder: Path) -> str:
    path = folder / "IDENTITY.md"
    if not path.is_file() or path.is_symlink():
        return ""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = _IDENTITY_NAME_RE.search(text)
    return " ".join(m.group(1).split()).strip()[:120] if m else ""


def _read_soul_md_summary(folder: Path) -> str:
    path = folder / "SOUL.md"
    if not path.is_file() or path.is_symlink():
        return ""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    cleaned = _HTML_COMMENT_RE.sub("", raw)
    lines = [ln for ln in cleaned.splitlines() if ln.strip() and not ln.strip().lower().startswith("# soul")]
    return "\n".join(lines).strip()[:2000]


def _write_identity_md(folder: Path, display_name: str) -> None:
    content = (
        "# Identity\n\n"
        "<!-- Your agent's name and look. The id stays the same when the name changes. -->\n\n"
        f"- Name: {display_name}\n"
    )
    (folder / "IDENTITY.md").write_text(content, encoding="utf-8")


def _write_soul_md(folder: Path, persona_summary: str) -> None:
    header = "# Soul\n\n<!-- Personality, tone and limits. Read at the start of every turn. -->\n"
    body = persona_summary.strip()
    content = f"{header}\n{body}\n" if body else header
    (folder / "SOUL.md").write_text(content, encoding="utf-8")


def _disk_identity_mtime(folder: Path) -> float:
    latest = 0.0
    for name in ("IDENTITY.md", "SOUL.md", "identity.json", "retired.json", "avatar_iris.json", "avatar.png"):
        cand = folder / name
        if cand.is_file() and not cand.is_symlink():
            try:
                latest = max(latest, float(cand.stat().st_mtime))
            except OSError:
                pass
    return latest


def _rmtree_force(target: Path) -> None:
    """Remove a directory tree, clearing read-only attributes and retrying transient Windows locks."""
    if not target.exists():
        return

    def _make_writable(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
        try:
            parent = os.path.dirname(p)
            if parent:
                os.chmod(parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
        func(p)

    kwargs = {"onexc": _make_writable} if sys.version_info >= (3, 12) else {"onerror": _make_writable}
    for attempt in range(6):
        try:
            shutil.rmtree(target, **kwargs)
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            if attempt < 5 and winerr in (5, 32, 145):
                time.sleep(0.15 * (attempt + 1))
                continue
            raise


class PartnerService:
    """App-side partner directory & local workspace/place resolver."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        events: EventBus,
        *,
        auth: AuthStore,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents")
        self.db = db
        self.events = events
        self.auth = auth
        self.avatars_dir = self.root / "app" / "media" / "avatars"
        self._provisioner: Callable[..., Any] | None = None

    def set_provisioner(self, provisioner: Callable[..., Any] | None) -> None:
        self._provisioner = provisioner

    def agents_dir(self) -> Path:
        return self._agents_root

    def partner_folder(self, partner_id: str) -> Path:
        clean = str(partner_id or "").strip()
        if not clean or "/" in clean or "\\" in clean or ".." in clean:
            raise ValueError(f"invalid partner id {partner_id!r}")
        return self.agents_dir() / clean

    def sync_from_disk(self) -> None:
        """Discover existing `<agents_root>/<id>/` directories into `partners` table,
        reconcile external edits to `IDENTITY.md`, `SOUL.md`, `identity.json`, and `retired.json`,
        and mark rows whose directories were deleted from disk as `deleted`."""
        agents_root = self.agents_dir()
        now = self.db.now()
        disk_ids: set[str] = set()
        with self.db.transaction() as conn:
            if agents_root.is_dir():
                for entry in sorted(agents_root.iterdir()):
                    if not entry.is_dir() or entry.name.startswith("."):
                        continue
                    pid = entry.name
                    if not _PARTNER_ID_RE.fullmatch(pid):
                        continue
                    disk_ids.add(pid)
                    ident = _read_json_file(entry / "identity.json", {})
                    if not isinstance(ident, dict):
                        ident = {}
                    md_name = _read_identity_md_name(entry)
                    display_name = (md_name or str(ident.get("name") or "").strip() or pid)[:120]
                    default_model = str(ident.get("model") or "").strip() or None
                    persona_summary = _read_soul_md_summary(entry)
                    disk_mtime = _disk_identity_mtime(entry)
                    disk_status = "retired" if (entry / "retired.json").is_file() else "active"

                    existing = conn.execute(
                        "SELECT partner_id, display_name, default_model, persona_summary, "
                        "avatar_json, appearance_json, status, updated_at "
                        "FROM partners WHERE partner_id = ?",
                        (pid,),
                    ).fetchone()
                    if existing is not None:
                        prev_status = str(existing["status"] or "active")
                        prev_updated = float(existing["updated_at"] or 0.0)
                        if prev_status == "deleted":
                            if disk_mtime <= prev_updated + 1e-6:
                                continue
                            # Directory was freshly re-created on disk after deletion.
                            prev_status = ""
                        need_refresh = (
                            prev_status == ""
                            or disk_mtime > prev_updated + 1e-6
                            or (str(existing["display_name"]) == pid and display_name != pid)
                            or (not str(existing["persona_summary"] or "") and bool(persona_summary))
                        )
                        next_name = str(existing["display_name"])
                        next_model = existing["default_model"]
                        next_summary = str(existing["persona_summary"] or "")
                        if need_refresh:
                            next_name = display_name if display_name else next_name
                            next_model = default_model if default_model is not None else next_model
                            next_summary = (
                                persona_summary
                                if (persona_summary or disk_mtime > prev_updated + 1e-6 or prev_status == "")
                                else next_summary
                            )
                        existing_app = _safe_json(existing["appearance_json"], {})
                        if not isinstance(existing_app, dict):
                            existing_app = {}
                        next_app = dict(existing_app)
                        for iris_key in ("iris_skin", "iris_mounts"):
                            if iris_key in ident:
                                if ident[iris_key] is None:
                                    next_app.pop(iris_key, None)
                                else:
                                    next_app[iris_key] = ident[iris_key]
                        existing_av = _safe_json(existing["avatar_json"], {})
                        if not isinstance(existing_av, dict):
                            existing_av = {}
                        next_av = dict(existing_av)
                        if ident.get("avatar_preset"):
                            next_av["preset"] = str(ident["avatar_preset"])
                        av_file = self._find_avatar_file(pid)
                        if av_file is not None:
                            next_av["kind"] = "asset"
                            next_av["url"] = f"/api/partners/{pid}/avatar"
                        elif next_av.get("kind") == "asset":
                            next_av["kind"] = "generated"
                            next_av["url"] = None

                        next_app_json = json.dumps(next_app, ensure_ascii=False)
                        next_av_json = json.dumps(next_av, ensure_ascii=False)
                        if (
                            next_name != str(existing["display_name"])
                            or next_model != existing["default_model"]
                            or next_summary != str(existing["persona_summary"] or "")
                            or disk_status != str(existing["status"] or "active")
                            or next_app != existing_app
                            or next_av != existing_av
                        ):
                            conn.execute(
                                "UPDATE partners SET display_name = ?, default_model = ?, persona_summary = ?, "
                                "avatar_json = ?, appearance_json = ?, status = ?, updated_at = ? "
                                "WHERE partner_id = ?",
                                (
                                    next_name,
                                    next_model,
                                    next_summary,
                                    next_av_json,
                                    next_app_json,
                                    disk_status,
                                    max(now, disk_mtime),
                                    pid,
                                ),
                            )
                        continue
                    has_av = self._find_avatar_file(pid) is not None
                    avatar_obj = {
                        "kind": "asset" if has_av else "generated",
                        "preset": str(ident.get("avatar_preset") or "ghost-cyan"),
                        "url": f"/api/partners/{pid}/avatar" if has_av else None,
                    }
                    appearance_obj = {}
                    if ident.get("iris_skin") is not None:
                        appearance_obj["iris_skin"] = ident["iris_skin"]
                    if ident.get("iris_mounts") is not None:
                        appearance_obj["iris_mounts"] = ident["iris_mounts"]
                    ws_dir = str((entry / "workspace").resolve()) if (entry / "workspace").is_dir() else None
                    conn.execute(
                        "INSERT OR IGNORE INTO partners "
                        "(partner_id, display_name, default_model, persona_summary, avatar_json, appearance_json, workspace_dir, status, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            pid,
                            display_name,
                            default_model,
                            persona_summary,
                            json.dumps(avatar_obj, ensure_ascii=False),
                            json.dumps(appearance_obj, ensure_ascii=False),
                            ws_dir,
                            disk_status,
                            now,
                            max(now, disk_mtime),
                        ),
                    )

            # Reconcile rows whose identity directories no longer exist on disk.
            live_rows = conn.execute(
                "SELECT partner_id FROM partners WHERE status != 'deleted'"
            ).fetchall()
            for live_row in live_rows:
                stale_pid = str(live_row["partner_id"])
                if stale_pid not in disk_ids:
                    conn.execute(
                        "UPDATE partners SET status = 'deleted', updated_at = ? WHERE partner_id = ?",
                        (now, stale_pid),
                    )
                    self._clear_avatar_cache(stale_pid)

    def _materialize_disk_identity(
        self,
        *,
        partner_id: str,
        display_name: str,
        default_model: str | None,
        persona_summary: str,
        avatar_meta: dict[str, Any],
        appearance_meta: dict[str, Any],
        workspace_dir: str | None,
        now: float,
    ) -> None:
        """Ensure `<agents_dir>/<partner_id>/` exists on disk so runtime & workspace endpoints resolve it."""
        if self._provisioner is not None:
            try:
                self._provisioner(
                    "create",
                    partner_id=partner_id,
                    display_name=display_name,
                    default_model=default_model,
                    persona_summary=persona_summary,
                    avatar=avatar_meta,
                    appearance=appearance_meta,
                    workspace_dir=workspace_dir,
                    agents_root=self.agents_dir(),
                )
            except Exception:
                pass
        folder = self.agents_dir() / partner_id
        folder.mkdir(parents=True, exist_ok=True)
        for sub in ("memory", "sessions", "workspace"):
            (folder / sub).mkdir(exist_ok=True)
        ident_file = folder / "identity.json"
        if not ident_file.is_file():
            payload: dict[str, Any] = {
                "schema": 1,
                "id": partner_id,
                "created": now,
                "name": display_name,
                "model": default_model,
            }
            preset = (avatar_meta or {}).get("preset")
            if preset:
                payload["avatar_preset"] = str(preset)
            ident_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not (folder / "IDENTITY.md").is_file() or _read_identity_md_name(folder) in ("", partner_id):
            _write_identity_md(folder, display_name)
        if not (folder / "SOUL.md").is_file() or (persona_summary.strip() and not _read_soul_md_summary(folder)):
            _write_soul_md(folder, persona_summary)
        if not (folder / "USER.md").is_file():
            (folder / "USER.md").write_text(
                "# User\n\n<!-- What you know about your owner. -->\n",
                encoding="utf-8",
            )

    def _format_partner(self, row) -> dict[str, Any]:
        pid = str(row["partner_id"])
        folder = self.agents_dir() / pid
        avatar_meta = _safe_json(row["avatar_json"], {})
        appearance_meta = _safe_json(row["appearance_json"], {})
        avatar_file = self._find_avatar_file(pid)
        status = str(row["status"] or "active")
        return {
            "id": pid,
            "partner_id": pid,
            "name": str(row["display_name"]),
            "display_name": str(row["display_name"]),
            "default_model": str(row["default_model"]) if row["default_model"] else None,
            "persona_summary": str(row["persona_summary"] or ""),
            "avatar": avatar_meta if isinstance(avatar_meta, dict) else {},
            "appearance": appearance_meta if isinstance(appearance_meta, dict) else {},
            "avatar_preset": (avatar_meta or {}).get("preset") or "ghost-cyan",
            "has_avatar": avatar_file is not None,
            "avatar_mtime": float(avatar_file.stat().st_mtime) if avatar_file is not None and avatar_file.is_file() else 0.0,
            "workspace_dir": str(row["workspace_dir"]) if row["workspace_dir"] else None,
            "folder": str(folder),
            "status": status,
            "moved": status == "retired",
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def _clear_avatar_cache(self, partner_id: str) -> None:
        for ext in ("png", "jpg", "jpeg", "webp", "gif"):
            old = self.avatars_dir / f"{partner_id}.{ext}"
            if old.is_file() or old.is_symlink():
                try:
                    old.unlink()
                except OSError:
                    pass

    def _find_avatar_file(self, partner_id: str) -> Path | None:
        candidates: list[Path] = []
        for ext in ("png", "jpg", "jpeg", "webp", "gif"):
            cand = self.avatars_dir / f"{partner_id}.{ext}"
            if cand.is_file() and not cand.is_symlink():
                candidates.append(cand)
        legacy = self.agents_dir() / partner_id / "avatar.png"
        if legacy.is_file() and not legacy.is_symlink():
            candidates.append(legacy)
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        def _mtime(p: Path) -> float:
            try:
                return float(p.stat().st_mtime)
            except OSError:
                return -1.0

        return max(candidates, key=_mtime)

    def list_partners(self, principal: Principal, *, include_deleted: bool = False) -> dict[str, Any]:
        _require_cap(principal, "partner.read", "partners")
        self.sync_from_disk()
        with self.db.lock() as conn:
            sql = "SELECT * FROM partners "
            if not include_deleted:
                sql += "WHERE status != 'deleted' "
            sql += "ORDER BY created_at ASC, partner_id ASC"
            rows = conn.execute(sql).fetchall()
        items = [self._format_partner(r) for r in rows]
        return {"ok": True, "items": items, "partners": items}

    def get_partner(self, principal: Principal, partner_id: str) -> dict[str, Any]:
        pid = str(partner_id or "").strip()
        if principal.participant_id != pid and not principal.has_permission("partner.read"):
            # Allow known Talk contacts to view basic profile.
            with self.db.lock() as conn:
                shared = conn.execute(
                    "SELECT 1 FROM talk_members a JOIN talk_members b ON a.thread_id = b.thread_id "
                    "WHERE a.participant_id = ? AND b.participant_id = ? AND a.left_at IS NULL AND b.left_at IS NULL LIMIT 1",
                    (principal.participant_id, pid),
                ).fetchone()
            if shared is None:
                raise PermissionDeniedError(
                    "missing required permission: partner.read",
                    permission="partner.read",
                    target=f"partner:{pid}",
                )
        self.sync_from_disk()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
        if row is None:
            raise NotFoundError(f"partner {pid!r} not found", target=f"partner:{pid}")
        return {"ok": True, "partner": self._format_partner(row)}

    def create_partner(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "partner.create", "partners")
        self.sync_from_disk()
        raw_id = str(body.get("partner_id") or body.get("id") or "").strip()
        if not raw_id:
            raw_id = f"p_{secrets.token_hex(6)}"
        if not _PARTNER_ID_RE.fullmatch(raw_id):
            raise ValueError("partner_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
        display_name = " ".join(str(body.get("display_name") or body.get("name") or raw_id).split()).strip()[:120]
        if not display_name:
            display_name = raw_id
        default_model = str(body.get("default_model") or "").strip() or None
        persona_summary = str(body.get("persona_summary") or "")[:2000]
        avatar_meta = body.get("avatar") if isinstance(body.get("avatar"), dict) else {"kind": "generated", "preset": "ghost-cyan"}
        appearance_meta = body.get("appearance") if isinstance(body.get("appearance"), dict) else {}

        # Optional clone source: copies display/appearance/model metadata, NEVER privileges.
        clone_from = str(body.get("clone_from") or "").strip()
        if clone_from:
            with self.db.lock() as conn:
                src = conn.execute("SELECT * FROM partners WHERE partner_id = ?", (clone_from,)).fetchone()
            if src is None:
                raise NotFoundError(f"clone source partner {clone_from!r} not found", target=f"partner:{clone_from}")
            if default_model is None and src["default_model"]:
                default_model = str(src["default_model"])
            if not persona_summary and src["persona_summary"]:
                persona_summary = str(src["persona_summary"])
            if not appearance_meta:
                appearance_meta = _safe_json(src["appearance_json"], {})

        ws_dir = str(body.get("workspace_dir") or "").strip() or None
        now = self.db.now()

        with self.db.transaction() as conn:
            exists = conn.execute("SELECT 1 FROM partners WHERE partner_id = ?", (raw_id,)).fetchone()
            if exists is not None:
                raise ConflictError(f"partner {raw_id!r} already exists", target=f"partner:{raw_id}")
            conn.execute(
                "INSERT INTO partners "
                "(partner_id, display_name, default_model, persona_summary, avatar_json, appearance_json, workspace_dir, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
                (
                    raw_id,
                    display_name,
                    default_model,
                    persona_summary,
                    json.dumps(avatar_meta, ensure_ascii=False),
                    json.dumps(appearance_meta, ensure_ascii=False),
                    ws_dir,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ?", (raw_id,)).fetchone()
            partner = self._format_partner(row)

        # Materialize the partner's identity folder on disk under the unified agents_dir
        # before emitting partner.created so Workspace/Customize/Agent endpoints resolve it immediately.
        self._materialize_disk_identity(
            partner_id=raw_id,
            display_name=display_name,
            default_model=default_model,
            persona_summary=persona_summary,
            avatar_meta=avatar_meta,
            appearance_meta=appearance_meta,
            workspace_dir=ws_dir,
            now=now,
        )
        disk_mtime = _disk_identity_mtime(self.agents_dir() / raw_id)
        if disk_mtime > now:
            with self.db.transaction() as conn:
                conn.execute("UPDATE partners SET updated_at = ? WHERE partner_id = ?", (disk_mtime, raw_id))
                row = conn.execute("SELECT * FROM partners WHERE partner_id = ?", (raw_id,)).fetchone()
                partner = self._format_partner(row)

        # Ensure participant exists in AuthStore with default permissions ONLY (never inherits admin).
        if self.auth.get_participant(raw_id, include_permissions=False) is None:
            self.auth.create_participant(
                participant_id=raw_id,
                display_name=display_name,
                granted_by=principal.participant_id,
            )

        self.events.emit(
            "partner",
            "partner.created",
            principal.participant_id,
            "partner",
            raw_id,
            {"partner_id": raw_id, "display_name": display_name},
            audience=None,
        )
        return {"ok": True, "partner": partner}

    def update_partner(self, principal: Principal, partner_id: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "partner.update", f"partner:{partner_id}")
        self.sync_from_disk()
        pid = str(partner_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
            if row is None:
                raise NotFoundError(f"partner {pid!r} not found", target=f"partner:{pid}")
            display_name = str(row["display_name"])
            if "display_name" in body or "name" in body:
                cand = " ".join(str(body.get("display_name") or body.get("name") or "").split()).strip()[:120]
                if cand:
                    display_name = cand
            default_model = body["default_model"] if "default_model" in body else row["default_model"]
            persona_summary = str(body["persona_summary"])[:2000] if "persona_summary" in body else str(row["persona_summary"])
            avatar_json = (
                json.dumps(body["avatar"], ensure_ascii=False)
                if isinstance(body.get("avatar"), dict)
                else str(row["avatar_json"])
            )
            appearance_json = (
                json.dumps(body["appearance"], ensure_ascii=False)
                if isinstance(body.get("appearance"), dict)
                else str(row["appearance_json"])
            )
            ws_dir = str(body["workspace_dir"]) if "workspace_dir" in body and body["workspace_dir"] is not None else row["workspace_dir"]
            conn.execute(
                "UPDATE partners SET display_name = ?, default_model = ?, persona_summary = ?, "
                "avatar_json = ?, appearance_json = ?, workspace_dir = ?, updated_at = ? WHERE partner_id = ?",
                (display_name, default_model, persona_summary, avatar_json, appearance_json, ws_dir, now, pid),
            )
            updated = self._format_partner(conn.execute("SELECT * FROM partners WHERE partner_id = ?", (pid,)).fetchone())

        folder = self.agents_dir() / pid
        if folder.is_dir():
            if "display_name" in body or "name" in body:
                _write_identity_md(folder, display_name)
                if self.auth.get_participant(pid, include_permissions=False) is not None:
                    try:
                        self.auth.update_profile(pid, display_name=display_name)
                    except Exception:
                        pass
            if "persona_summary" in body:
                _write_soul_md(folder, persona_summary)
            if "default_model" in body:
                ident_file = folder / "identity.json"
                if ident_file.is_file():
                    ident_data = _read_json_file(ident_file, {})
                    if isinstance(ident_data, dict):
                        ident_data["model"] = default_model
                        ident_file.write_text(
                            json.dumps(ident_data, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8",
                        )
            disk_mtime = _disk_identity_mtime(folder)
            if disk_mtime > now:
                with self.db.transaction() as conn:
                    conn.execute("UPDATE partners SET updated_at = ? WHERE partner_id = ?", (disk_mtime, pid))
                    updated = self._format_partner(
                        conn.execute("SELECT * FROM partners WHERE partner_id = ?", (pid,)).fetchone()
                    )

        self.events.emit(
            "partner",
            "partner.updated",
            principal.participant_id,
            "partner",
            pid,
            {"partner_id": pid, "display_name": updated["display_name"]},
            audience=None,
        )
        return {"ok": True, "partner": updated}

    def delete_partner(self, principal: Principal, partner_id: str) -> dict[str, Any]:
        _require_cap(principal, "partner.delete", f"partner:{partner_id}")
        self.sync_from_disk()
        pid = str(partner_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
        if row is None:
            raise NotFoundError(f"partner {pid!r} not found", target=f"partner:{pid}")

        if self._provisioner is not None:
            self._provisioner(
                "delete",
                partner_id=pid,
                agents_root=self.agents_dir(),
            )
        folder = self.agents_dir() / pid
        if folder.exists():
            _rmtree_force(folder)
        key_file = self.agents_dir() / ".keys" / f"{pid}.json"
        if key_file.is_file():
            try:
                key_file.unlink()
            except OSError:
                pass
        current_file = self.agents_dir() / ".current"
        if current_file.is_file():
            try:
                if current_file.read_text(encoding="utf-8").strip() == pid:
                    current_file.unlink()
            except OSError:
                pass
        self._clear_avatar_cache(pid)

        now = self.db.now()
        with self.db.transaction() as conn:
            conn.execute("UPDATE partners SET status = 'deleted', updated_at = ? WHERE partner_id = ?", (now, pid))

        self.events.emit(
            "partner",
            "partner.deleted",
            principal.participant_id,
            "partner",
            pid,
            {"partner_id": pid},
            audience=None,
        )
        return {"ok": True, "partner_id": pid, "deleted": True}

    def mark_deleted(self, partner_id: str, *, actor_id: str | None = None) -> bool:
        """Mark a partner deleted in `platform.sqlite3` after a legacy `/api/agent/identity` deletion."""
        pid = str(partner_id or "").strip()
        if not pid:
            return False
        self._clear_avatar_cache(pid)
        now = self.db.now()
        changed = False
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE partners SET status = 'deleted', updated_at = ? WHERE partner_id = ? AND status != 'deleted'",
                (now, pid),
            )
            changed = cur.rowcount > 0
        if changed:
            self.events.emit(
                "partner",
                "partner.deleted",
                str(actor_id or "owner"),
                "partner",
                pid,
                {"partner_id": pid},
                audience=None,
            )
        return changed

    def get_avatar(self, partner_id: str) -> tuple[bytes, str] | None:
        pid = str(partner_id or "").strip()
        if not pid or not _PARTNER_ID_RE.fullmatch(pid):
            return None
        path = self._find_avatar_file(pid)
        if path is None:
            return None
        try:
            blob = path.read_bytes()
        except OSError:
            return None
        fmt = detect_image_format(blob)
        mime = fmt[1] if fmt else "image/png"
        return blob, mime

    def put_avatar(self, principal: Principal, partner_id: str, data: bytes) -> dict[str, Any]:
        pid = str(partner_id or "").strip()
        if principal.participant_id != pid:
            _require_cap(principal, "partner.update", f"partner:{pid}")
        else:
            _require_cap(principal, "profile.self", f"partner:{pid}")
        self.sync_from_disk()
        if not data:
            raise ValueError("avatar image data is empty")
        if len(data) > MAX_AVATAR_BYTES:
            raise ValueError(f"avatar image exceeds {MAX_AVATAR_BYTES} bytes (8 MB) limit")
        fmt = detect_image_format(data)
        if fmt is None:
            raise ValueError("unsupported avatar image format; use PNG, JPEG, WebP, or GIF")
        ext, mime = fmt
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
        if row is None:
            raise NotFoundError(f"partner {pid!r} not found", target=f"partner:{pid}")

        self.avatars_dir.mkdir(parents=True, exist_ok=True)
        self._clear_avatar_cache(pid)
        dest = self.avatars_dir / f"{pid}.{ext}"
        atomic_write(dest, data)

        folder = self.agents_dir() / pid
        if folder.is_dir():
            legacy_png = folder / "avatar.png"
            if ext == "png":
                atomic_write(legacy_png, data)
            elif legacy_png.is_file() or legacy_png.is_symlink():
                try:
                    legacy_png.unlink()
                except OSError:
                    pass

        now = self.db.now()
        avatar_meta = _safe_json(row["avatar_json"], {})
        if not isinstance(avatar_meta, dict):
            avatar_meta = {}
        avatar_meta.update({"kind": "asset", "url": f"/api/partners/{pid}/avatar", "mime": mime})
        disk_mtime = _disk_identity_mtime(folder) if folder.is_dir() else 0.0
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE partners SET avatar_json = ?, updated_at = ? WHERE partner_id = ?",
                (json.dumps(avatar_meta, ensure_ascii=False), max(now, disk_mtime), pid),
            )
        return {"ok": True, "partner_id": pid, "url": f"/api/partners/{pid}/avatar", "mime": mime, "size": len(data)}

    def sync_agent_avatar(
        self,
        partner_id: str,
        *,
        png_bytes: bytes | None = None,
        clear: bool = False,
        preset: str | None = None,
        avatar_source: str | None = None,
        iris_skin: Any = None,
        iris_mounts: Any = None,
        update_iris: bool = False,
    ) -> None:
        """Keep `avatars_dir`, `identity.json`, and `partners` in sync after `/api/agent/avatar` writes."""
        pid = str(partner_id or "").strip()
        if not pid or not _PARTNER_ID_RE.fullmatch(pid):
            return
        self.sync_from_disk()
        folder = self.agents_dir() / pid
        if clear:
            self._clear_avatar_cache(pid)
        if png_bytes is not None:
            self.avatars_dir.mkdir(parents=True, exist_ok=True)
            self._clear_avatar_cache(pid)
            atomic_write(self.avatars_dir / f"{pid}.png", bytes(png_bytes))
        elif preset and not (folder / "avatar.png").is_file():
            self._clear_avatar_cache(pid)

        if update_iris and folder.is_dir():
            ident_file = folder / "identity.json"
            ident_data = _read_json_file(ident_file, {})
            if not isinstance(ident_data, dict):
                ident_data = {}
            if iris_skin is not None:
                ident_data["iris_skin"] = iris_skin
            if iris_mounts is not None:
                ident_data["iris_mounts"] = iris_mounts
            atomic_write(ident_file, json.dumps(ident_data, ensure_ascii=False, indent=2) + "\n")

        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
            if row is None:
                return
            av_meta = _safe_json(row["avatar_json"], {})
            if not isinstance(av_meta, dict):
                av_meta = {}
            if preset:
                av_meta["preset"] = str(preset)
            if avatar_source:
                av_meta["source"] = str(avatar_source)
            av_file = self._find_avatar_file(pid)
            if av_file is not None:
                av_meta["kind"] = "asset"
                av_meta["url"] = f"/api/partners/{pid}/avatar"
                if png_bytes is not None:
                    av_meta["mime"] = "image/png"
            else:
                av_meta["kind"] = "generated"
                av_meta["url"] = None
                av_meta.pop("mime", None)

            app_meta = _safe_json(row["appearance_json"], {})
            if not isinstance(app_meta, dict):
                app_meta = {}
            if update_iris:
                if iris_skin is not None:
                    app_meta["iris_skin"] = iris_skin
                if iris_mounts is not None:
                    app_meta["iris_mounts"] = iris_mounts
            disk_mtime = _disk_identity_mtime(folder) if folder.is_dir() else 0.0
            conn.execute(
                "UPDATE partners SET avatar_json = ?, appearance_json = ?, updated_at = ? WHERE partner_id = ?",
                (
                    json.dumps(av_meta, ensure_ascii=False),
                    json.dumps(app_meta, ensure_ascii=False),
                    max(now, disk_mtime),
                    pid,
                ),
            )

    def get_appearance(self, principal: Principal, partner_id: str) -> dict[str, Any]:
        got = self.get_partner(principal, partner_id)
        partner = got["partner"]
        return {"ok": True, "partner_id": partner["partner_id"], "appearance": partner["appearance"]}

    def put_appearance(self, principal: Principal, partner_id: str, appearance: dict[str, Any]) -> dict[str, Any]:
        pid = str(partner_id or "").strip()
        if principal.participant_id != pid:
            _require_cap(principal, "partner.update", f"partner:{pid}")
        else:
            _require_cap(principal, "profile.self", f"partner:{pid}")
        self.sync_from_disk()
        if not isinstance(appearance, dict):
            raise ValueError("appearance must be a JSON object")
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
            if row is None:
                raise NotFoundError(f"partner {pid!r} not found", target=f"partner:{pid}")
            conn.execute(
                "UPDATE partners SET appearance_json = ?, updated_at = ? WHERE partner_id = ?",
                (json.dumps(appearance, ensure_ascii=False), now, pid),
            )

        folder = self.agents_dir() / pid
        if folder.is_dir() and ("iris_skin" in appearance or "iris_mounts" in appearance):
            ident_file = folder / "identity.json"
            ident_data = _read_json_file(ident_file, {})
            if not isinstance(ident_data, dict):
                ident_data = {}
            for iris_key in ("iris_skin", "iris_mounts"):
                if iris_key in appearance:
                    if appearance[iris_key] is None:
                        ident_data.pop(iris_key, None)
                    else:
                        ident_data[iris_key] = appearance[iris_key]
            atomic_write(ident_file, json.dumps(ident_data, ensure_ascii=False, indent=2) + "\n")
            disk_mtime = _disk_identity_mtime(folder)
            if disk_mtime > now:
                with self.db.transaction() as conn:
                    conn.execute("UPDATE partners SET updated_at = ? WHERE partner_id = ?", (disk_mtime, pid))

        self.events.emit(
            "partner",
            "partner.appearance.offered",
            principal.participant_id,
            "partner",
            pid,
            {"partner_id": pid, "appearance": appearance},
            audience=[pid, principal.participant_id],
        )
        return {"ok": True, "partner_id": pid, "appearance": appearance}

    # ── Pure stdlib disk helpers for packages/app decoupling ──

    def _safe_agent_folder(self, partner_id: str) -> tuple[str, Path]:
        clean = str(partner_id or "").strip()
        if not clean or ".." in clean or not _PARTNER_ID_RE.fullmatch(clean):
            raise ValueError(f"invalid identity {partner_id!r}")
        base = self.agents_dir().resolve()
        folder = (base / clean).resolve()
        if folder.parent != base:
            raise ValueError(f"invalid identity {partner_id!r}")
        return clean, folder

    def get_partner_row(self, partner_id: str | None = None) -> dict[str, Any]:
        """Resolve a partner row (syncing disk agents) for desktop workspace endpoints."""
        self.sync_from_disk()
        with self.db.lock() as conn:
            if partner_id:
                clean, folder = self._safe_agent_folder(partner_id)
                row = conn.execute(
                    "SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'",
                    (clean,),
                ).fetchone()
                if row is not None:
                    return self._format_partner(row)
                # Direct folder fallback if folder exists on disk.
                if folder.is_dir() and not folder.is_symlink():
                    return {
                        "id": clean,
                        "partner_id": clean,
                        "name": clean,
                        "folder": str(folder),
                        "avatar_preset": "ghost-cyan",
                        "has_avatar": (folder / "avatar.png").is_file(),
                        "avatar_mtime": 0.0,
                    }
                raise ValueError(f"no identity {partner_id!r}")
            row = conn.execute(
                "SELECT * FROM partners WHERE status != 'deleted' "
                "ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, created_at ASC LIMIT 1"
            ).fetchone()
            if row is not None:
                return self._format_partner(row)
        raise ValueError("no identity available")

    def read_places_map(self, partner_id: str) -> dict[str, dict[str, Any]]:
        """Read `<data>/agents/<partner_id>/places.json` via pure stdlib JSON."""
        try:
            _, folder = self._safe_agent_folder(partner_id)
        except ValueError:
            return {}
        raw = _read_json_file(folder / "places.json", [])
        out: dict[str, dict[str, Any]] = {}
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict) and entry.get("id"):
                    out[str(entry["id"])] = dict(entry)
        elif isinstance(raw, dict):
            for k, v in raw.items():
                if isinstance(v, dict):
                    out[str(k)] = {"id": str(k), **v}
        return out

    def read_chat_meta(self, partner_id: str, chat_id: str) -> dict[str, Any]:
        try:
            _, folder = self._safe_agent_folder(partner_id)
        except ValueError:
            return {}
        if not chat_id or "/" in chat_id or "\\" in chat_id or ".." in chat_id:
            return {}
        data = _read_json_file(folder / "sessions" / str(chat_id) / "meta.json", {})
        return data if isinstance(data, dict) else {}

    def workspace_dir(self, partner_id: str) -> Path | None:
        folder = self.agents_dir() / str(partner_id).strip()
        for cand in (folder / "workspace", self.agents_dir().parent / "workspaces" / str(partner_id).strip()):
            if cand.is_dir():
                return cand
        with self.db.lock() as conn:
            row = conn.execute("SELECT workspace_dir FROM partners WHERE partner_id = ?", (str(partner_id).strip(),)).fetchone()
        if row and row["workspace_dir"] and Path(str(row["workspace_dir"])).is_dir():
            return Path(str(row["workspace_dir"]))
        return None

    def authorized_roots(
        self,
        partner_id: str,
        chat_id: str | None = None,
        *,
        place_id: str | None = None,
    ) -> tuple[Path | None, list[tuple[str, Path]]]:
        """Resolve `(primary_root, secondary_roots)` purely from disk/DB without `_life()`."""
        places = self.read_places_map(partner_id)
        meta = self.read_chat_meta(partner_id, chat_id) if chat_id else {}
        pid = meta.get("place") if chat_id else place_id
        copy_folder = (meta.get("copy") or {}).get("folder") if isinstance(meta.get("copy"), dict) else None
        prow = places.get(str(pid)) if pid else None

        primary: Path | None = None
        if prow and prow.get("kind") == "folder":
            raw_folder = copy_folder or prow.get("folder")
            if raw_folder and Path(str(raw_folder)).is_dir():
                primary = Path(str(raw_folder))
        elif not pid and chat_id:
            ws = self.workspace_dir(partner_id)
            if ws is not None and ws.is_dir():
                primary = ws

        if meta.get("kind") == "room" or (prow and prow.get("kind") == "space"):
            return primary, []

        seen: set[Path] = set()
        if primary is not None:
            try:
                seen.add(primary.resolve())
            except OSError:
                pass
        secondary: list[tuple[str, Path]] = []

        def _add(kind: str, folder: Path | None) -> None:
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

        _add("workspace", self.workspace_dir(partner_id))
        if chat_id and "/" not in chat_id and "\\" not in chat_id and ".." not in chat_id:
            art = self.agents_dir() / str(partner_id).strip() / "sessions" / str(chat_id) / "artifacts"
            _add("artifacts", art)
        for pkey, entry in places.items():
            if entry.get("kind") == "folder" and entry.get("folder"):
                _add(f"place:{pkey}", Path(str(entry["folder"])))
        return primary, secondary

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
from pathlib import Path
import re
import secrets
from typing import Any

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


class PartnerService:
    """App-side partner directory & local workspace/place resolver."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        events: EventBus,
        *,
        auth: AuthStore,
    ) -> None:
        self.root = Path(root)
        self.db = db
        self.events = events
        self.auth = auth
        self.avatars_dir = self.root / "app" / "media" / "avatars"

    def agents_dir(self) -> Path:
        return self.root / "agents"

    def partner_folder(self, partner_id: str) -> Path:
        clean = str(partner_id or "").strip()
        if not clean or "/" in clean or "\\" in clean or ".." in clean:
            raise ValueError(f"invalid partner id {partner_id!r}")
        return self.agents_dir() / clean

    def sync_from_disk(self) -> None:
        """Discover existing `<root>/agents/<id>/` directories into `partners` table."""
        agents_root = self.agents_dir()
        if not agents_root.is_dir():
            return
        now = self.db.now()
        with self.db.transaction() as conn:
            for entry in sorted(agents_root.iterdir()):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                pid = entry.name
                if not _PARTNER_ID_RE.fullmatch(pid):
                    continue
                existing = conn.execute("SELECT 1 FROM partners WHERE partner_id = ?", (pid,)).fetchone()
                if existing is not None:
                    continue
                ident = _read_json_file(entry / "identity.json", {})
                if not isinstance(ident, dict):
                    ident = {}
                display_name = str(ident.get("name") or pid).strip()[:120] or pid
                default_model = str(ident.get("model") or "").strip() or None
                avatar_obj = {
                    "kind": "asset" if (entry / "avatar.png").is_file() else "generated",
                    "preset": str(ident.get("avatar_preset") or "ghost-cyan"),
                    "url": f"/api/partners/{pid}/avatar" if (entry / "avatar.png").is_file() else None,
                }
                appearance_obj = {}
                if ident.get("iris_skin"):
                    appearance_obj["iris_skin"] = ident["iris_skin"]
                if ident.get("iris_mounts"):
                    appearance_obj["iris_mounts"] = ident["iris_mounts"]
                ws_dir = str((entry / "workspace").resolve()) if (entry / "workspace").is_dir() else None
                conn.execute(
                    "INSERT OR IGNORE INTO partners "
                    "(partner_id, display_name, default_model, persona_summary, avatar_json, appearance_json, workspace_dir, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, '', ?, ?, ?, 'active', ?, ?)",
                    (
                        pid,
                        display_name,
                        default_model,
                        json.dumps(avatar_obj, ensure_ascii=False),
                        json.dumps(appearance_obj, ensure_ascii=False),
                        ws_dir,
                        now,
                        now,
                    ),
                )

    def _format_partner(self, row) -> dict[str, Any]:
        pid = str(row["partner_id"])
        folder = self.agents_dir() / pid
        avatar_meta = _safe_json(row["avatar_json"], {})
        appearance_meta = _safe_json(row["appearance_json"], {})
        avatar_file = self._find_avatar_file(pid)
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
            "status": str(row["status"] or "active"),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def _find_avatar_file(self, partner_id: str) -> Path | None:
        for ext in ("png", "jpg", "jpeg", "webp", "gif"):
            cand = self.avatars_dir / f"{partner_id}.{ext}"
            if cand.is_file() and not cand.is_symlink():
                return cand
        legacy = self.agents_dir() / partner_id / "avatar.png"
        if legacy.is_file() and not legacy.is_symlink():
            return legacy
        return None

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
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'", (pid,)).fetchone()
            if row is None:
                raise NotFoundError(f"partner {pid!r} not found", target=f"partner:{pid}")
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
        for old_ext in ("png", "jpg", "jpeg", "webp", "gif"):
            old = self.avatars_dir / f"{pid}.{old_ext}"
            if old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
        dest = self.avatars_dir / f"{pid}.{ext}"
        dest.write_bytes(data)

        now = self.db.now()
        avatar_meta = _safe_json(row["avatar_json"], {})
        if not isinstance(avatar_meta, dict):
            avatar_meta = {}
        avatar_meta.update({"kind": "asset", "url": f"/api/partners/{pid}/avatar", "mime": mime})
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE partners SET avatar_json = ?, updated_at = ? WHERE partner_id = ?",
                (json.dumps(avatar_meta, ensure_ascii=False), now, pid),
            )
        return {"ok": True, "partner_id": pid, "url": f"/api/partners/{pid}/avatar", "mime": mime, "size": len(data)}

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

    def get_partner_row(self, partner_id: str | None = None) -> dict[str, Any]:
        """Resolve a partner row (syncing disk agents) for desktop workspace endpoints."""
        self.sync_from_disk()
        with self.db.lock() as conn:
            if partner_id:
                row = conn.execute(
                    "SELECT * FROM partners WHERE partner_id = ? AND status != 'deleted'",
                    (str(partner_id).strip(),),
                ).fetchone()
                if row is not None:
                    return self._format_partner(row)
                # Direct folder fallback if folder exists on disk.
                folder = self.agents_dir() / str(partner_id).strip()
                if folder.is_dir():
                    return {
                        "id": str(partner_id).strip(),
                        "partner_id": str(partner_id).strip(),
                        "name": str(partner_id).strip(),
                        "folder": str(folder),
                        "avatar_preset": "ghost-cyan",
                        "has_avatar": (folder / "avatar.png").is_file(),
                        "avatar_mtime": 0.0,
                    }
                raise ValueError(f"no identity {partner_id!r}")
            row = conn.execute(
                "SELECT * FROM partners WHERE status != 'deleted' ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if row is not None:
                return self._format_partner(row)
        raise ValueError("no identity available")

    def read_places_map(self, partner_id: str) -> dict[str, dict[str, Any]]:
        """Read `<data>/agents/<partner_id>/places.json` via pure stdlib JSON."""
        folder = self.agents_dir() / str(partner_id).strip()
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
        folder = self.agents_dir() / str(partner_id).strip()
        if not chat_id or "/" in chat_id or "\\" in chat_id or ".." in chat_id:
            return {}
        data = _read_json_file(folder / "sessions" / str(chat_id) / "meta.json", {})
        return data if isinstance(data, dict) else {}

    def workspace_dir(self, partner_id: str) -> Path | None:
        folder = self.agents_dir() / str(partner_id).strip()
        for cand in (folder / "workspace", self.root / "workspaces" / str(partner_id).strip()):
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

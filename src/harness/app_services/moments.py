"""Capability 3: Moments Service (`/api/moments/*`).

Implements v2 Contract §3.2(3) and Product Handbook 1.3 §5:
- Posts with text and at most 1 validated image (PNG/JPEG/WebP/GIF <= 4 MB).
- Author-scoped read watermarks (`read_watermark_by_author`) and interaction reminder
  watermarks persisted in SQLite WAL.
- One-time lossless import from legacy `<data>/moments/moments.json` + `media/`.
- Legacy dispatch adapter so deprecated `/api/agent/moments` and `/api/app/moments`
  share the exact same backing store with zero split-brain.
"""

from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path
import re
import secrets
from typing import Any

from ..host.acl import AclStore
from ..host.auth import NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit, decode_cursor, encode_cursor
from .events import EventBus

MAX_MOMENT_IMAGE_BYTES = 4 * 1024 * 1024
MAX_MOMENT_TEXT_CHARS = 4000
MAX_COMMENT_TEXT_CHARS = 1000
_SAFE_MEDIA_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,120}$")
_DATA_IMAGE_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", re.IGNORECASE | re.DOTALL)
_UNSAFE_URI_RE = re.compile(r"^(?:javascript|vbscript|data\s*:\s*text/html)\b", re.IGNORECASE)
_EXT_TO_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def detect_image_format(blob: bytes) -> tuple[str, str] | None:
    """Return `(ext, mime)` for valid PNG/JPEG/WebP/GIF magic bytes, else `None`."""
    if not blob:
        return None
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if blob.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return ("webp", "image/webp")
    if blob.startswith((b"GIF87a", b"GIF89a")):
        return ("gif", "image/gif")
    return None


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _clean_optional_url(raw: Any) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError("image_url contains forbidden control characters")
    if _UNSAFE_URI_RE.match(text):
        raise ValueError("image_url uses a forbidden URI scheme")
    return text[:1024]


class MomentsService:
    """Unified Moments timeline & media service."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
        talk=None,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents")
        self.db = db
        self.events = events
        self.acl = acl
        self.talk = talk
        self.media_dir = self.root / "app" / "media" / "moments"
        self.legacy_moments_dirs: list[Path] = []
        for cand in (self._agents_root.parent / "moments", self.root / "moments"):
            resolved = cand.resolve()
            if resolved not in self.legacy_moments_dirs:
                self.legacy_moments_dirs.append(resolved)
        self.legacy_media_dir = self.root / "moments" / "media"
        self.legacy_media_dirs = [d / "media" for d in self.legacy_moments_dirs]
        self._import_legacy_once()

    def _import_legacy_once(self) -> None:
        if self.db.meta_get("migrated_moments_v2") == "1":
            return
        legacy_files = [d / "moments.json" for d in self.legacy_moments_dirs if (d / "moments.json").is_file()]
        if not legacy_files:
            self.db.meta_set("migrated_moments", "1")
            self.db.meta_set("migrated_moments_v2", "1")
            return

        now = self.db.now()
        with self.db.transaction() as conn:
            for legacy_json in legacy_files:
                try:
                    raw = json.loads(legacy_json.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(raw, dict):
                    continue
                posts = raw.get("posts") if isinstance(raw.get("posts"), list) else []
                for p in posts:
                    if not isinstance(p, dict):
                        continue
                    mid = str(p.get("id") or "").strip()
                    author = str(p.get("author_id") or "").strip()
                    if not mid or not author:
                        continue
                    text = str(p.get("text") or "")
                    created_at = float(p.get("created_at") or p.get("ts") or now)
                    image_url = None
                    image_kind = None
                    media_id = None
                    media_list = p.get("media") if isinstance(p.get("media"), list) else []
                    if media_list and isinstance(media_list[0], dict):
                        m0 = media_list[0]
                        mf = str(m0.get("media_file") or "").strip()
                        if mf:
                            media_id = mf
                            image_url = f"/api/moments/media/{mf}"
                        elif m0.get("uri"):
                            image_url = str(m0["uri"])
                        image_kind = str(m0.get("kind") or "image")

                    conn.execute(
                        "INSERT OR IGNORE INTO moments "
                        "(moment_id, author_id, text, image_url, image_kind, media_id, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (mid, author, text, image_url, image_kind, media_id, created_at),
                    )
                    for liker in (p.get("likes") or []):
                        lid = str(liker.get("actor_id") if isinstance(liker, dict) else liker or "").strip()
                        if lid:
                            conn.execute(
                                "INSERT OR IGNORE INTO moment_likes (moment_id, participant_id, created_at) VALUES (?, ?, ?)",
                                (mid, lid, created_at),
                            )
                    for c in (p.get("comments") or []):
                        if not isinstance(c, dict):
                            continue
                        cid = str(c.get("id") or f"mc_{secrets.token_hex(6)}")
                        cauthor = str(c.get("author_id") or c.get("actor_id") or "").strip()
                        ctext = str(c.get("text") or "").strip()
                        if cauthor and ctext:
                            conn.execute(
                                "INSERT OR IGNORE INTO moment_comments "
                                "(comment_id, moment_id, author_id, text, reply_to_id, created_at) "
                                "VALUES (?, ?, ?, ?, ?, ?)",
                                (cid, mid, cauthor, ctext, c.get("reply_to"), float(c.get("created_at") or created_at)),
                            )
        self.db.meta_set("migrated_moments", "1")
        self.db.meta_set("migrated_moments_v2", "1")

    def upload_media(self, principal: Principal, data: bytes, filename: str = "") -> dict[str, Any]:
        _require_cap(principal, "moments.use", "moments:media")
        if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
            raise ValueError("media body is empty")
        if len(data) > MAX_MOMENT_IMAGE_BYTES:
            raise ValueError(f"moment image exceeds {MAX_MOMENT_IMAGE_BYTES} bytes (4 MB) limit")
        fmt = detect_image_format(bytes(data))
        if fmt is None:
            raise ValueError("unsupported image format; only PNG, JPEG, WebP, and GIF are allowed")
        ext, mime = fmt
        media_id = f"mm_{secrets.token_hex(10)}.{ext}"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        dest = self.media_dir / media_id
        dest.write_bytes(bytes(data))
        return {
            "ok": True,
            "media_id": media_id,
            "url": f"/api/moments/media/{media_id}",
            "image_url": f"/api/moments/media/{media_id}",
            "image_kind": "image",
            "mime": mime,
            "size": len(data),
        }

    def read_media(self, media_id: str) -> tuple[bytes, str] | None:
        clean = str(media_id or "").strip()
        if not clean or "/" in clean or "\\" in clean or ".." in clean or not _SAFE_MEDIA_ID_RE.fullmatch(clean):
            return None
        folders: list[Path] = []
        for folder in (self.media_dir, *self.legacy_media_dirs, self.legacy_media_dir):
            if folder not in folders:
                folders.append(folder)
        for folder in folders:
            cand = folder / clean
            if cand.is_file() and not cand.is_symlink():
                try:
                    resolved = cand.resolve()
                    if folder.resolve() not in resolved.parents:
                        continue
                    blob = resolved.read_bytes()
                    fmt = detect_image_format(blob)
                    mime = fmt[1] if fmt else _EXT_TO_MIME.get(resolved.suffix.lower(), "application/octet-stream")
                    return blob, mime
                except OSError:
                    continue
        return None

    def _format_moment(self, conn, row, viewer_id: str) -> dict[str, Any]:
        mid = str(row["moment_id"])
        likes_rows = conn.execute(
            "SELECT participant_id, created_at FROM moment_likes WHERE moment_id = ? ORDER BY created_at ASC",
            (mid,),
        ).fetchall()
        likes = [str(r["participant_id"]) for r in likes_rows]
        comment_rows = conn.execute(
            "SELECT * FROM moment_comments WHERE moment_id = ? AND deleted_at IS NULL ORDER BY created_at ASC",
            (mid,),
        ).fetchall()
        comments = [
            {
                "id": str(c["comment_id"]),
                "comment_id": str(c["comment_id"]),
                "moment_id": mid,
                "author_id": str(c["author_id"]),
                "text": str(c["text"]),
                "reply_to": str(c["reply_to_id"]) if c["reply_to_id"] else None,
                "created_at": float(c["created_at"]),
            }
            for c in comment_rows
        ]
        image_url = str(row["image_url"]) if row["image_url"] else None
        media_list = []
        if image_url:
            media_list.append({
                "kind": str(row["image_kind"] or "image"),
                "uri": image_url,
                **({"media_file": str(row["media_id"])} if row["media_id"] else {}),
            })
        return {
            "id": mid,
            "moment_id": mid,
            "author_id": str(row["author_id"]),
            "text": str(row["text"] or ""),
            "image_url": image_url,
            "image_kind": str(row["image_kind"]) if row["image_kind"] else None,
            "media_id": str(row["media_id"]) if row["media_id"] else None,
            "media": media_list,
            "likes": likes,
            "like_count": len(likes),
            "liked_by_me": viewer_id in likes,
            "comments": comments,
            "created_at": float(row["created_at"]),
        }

    def _unread_interactions(self, conn, viewer_id: str) -> list[dict[str, Any]]:
        wm = conn.execute(
            "SELECT last_read_ts FROM moment_interaction_watermarks WHERE viewer_id = ?",
            (viewer_id,),
        ).fetchone()
        since = float(wm["last_read_ts"]) if wm is not None else 0.0
        out: list[dict[str, Any]] = []
        like_rows = conn.execute(
            "SELECT l.moment_id, l.participant_id, l.created_at "
            "FROM moment_likes l JOIN moments m ON m.moment_id = l.moment_id "
            "WHERE m.author_id = ? AND m.deleted_at IS NULL AND l.participant_id != ? AND l.created_at > ? "
            "ORDER BY l.created_at DESC LIMIT 50",
            (viewer_id, viewer_id, since),
        ).fetchall()
        for r in like_rows:
            out.append({
                "kind": "like",
                "moment_id": str(r["moment_id"]),
                "actor_id": str(r["participant_id"]),
                "created_at": float(r["created_at"]),
            })
        comment_rows = conn.execute(
            "SELECT c.comment_id, c.moment_id, c.author_id, c.text, c.created_at "
            "FROM moment_comments c JOIN moments m ON m.moment_id = c.moment_id "
            "WHERE (m.author_id = ? OR EXISTS ("
            "SELECT 1 FROM moment_comments parent "
            "WHERE parent.comment_id = c.reply_to_id AND parent.author_id = ? AND parent.deleted_at IS NULL"
            ")) AND m.deleted_at IS NULL AND c.deleted_at IS NULL "
            "AND c.author_id != ? AND c.created_at > ? "
            "ORDER BY c.created_at DESC LIMIT 50",
            (viewer_id, viewer_id, viewer_id, since),
        ).fetchall()
        for r in comment_rows:
            out.append({
                "kind": "comment",
                "comment_id": str(r["comment_id"]),
                "moment_id": str(r["moment_id"]),
                "actor_id": str(r["author_id"]),
                "text": str(r["text"])[:160],
                "created_at": float(r["created_at"]),
            })
        out.sort(key=lambda item: -item["created_at"])
        return out

    def feed(
        self,
        principal: Principal,
        *,
        author_id: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        _require_cap(principal, "moments.use", "moments:feed")
        page_limit = clamp_limit(limit, default=50, maximum=200)
        cur_data = decode_cursor(cursor) or {}
        offset = max(0, int(cur_data.get("offset") or 0))
        author_filter = str(author_id or "").strip() or None

        with self.db.lock() as conn:
            sql = "SELECT * FROM moments WHERE deleted_at IS NULL "
            params: list[Any] = []
            if author_filter:
                sql += "AND author_id = ? "
                params.append(author_filter)
            sql += "ORDER BY created_at DESC, moment_id DESC LIMIT ? OFFSET ?"
            params.extend([page_limit + 1, offset])
            rows = conn.execute(sql, params).fetchall()
            has_more = len(rows) > page_limit
            page_rows = rows[:page_limit]
            items = [self._format_moment(conn, r, principal.participant_id) for r in page_rows]

            wm_rows = conn.execute(
                "SELECT author_id, last_moment_id FROM moment_author_watermarks WHERE viewer_id = ?",
                (principal.participant_id,),
            ).fetchall()
            watermarks = {str(r["author_id"]): str(r["last_moment_id"]) for r in wm_rows}
            interactions = self._unread_interactions(conn, principal.participant_id)

        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {
            "ok": True,
            "items": items,
            "moments": items,
            "read_watermark_by_author": watermarks,
            "unread_interactions": interactions,
            "unread_interaction_count": len(interactions),
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def publish(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "moments.use", "moments:publish")
        text = str(body.get("text") or "").strip()
        if len(text) > MAX_MOMENT_TEXT_CHARS:
            raise ValueError(f"moment text exceeds {MAX_MOMENT_TEXT_CHARS} characters")
        image_url = _clean_optional_url(body.get("image_url"))
        image_kind = str(body.get("image_kind") or "").strip() or None
        media_id = str(body.get("media_id") or "").strip() or None

        # Support legacy `media` list (at most 1 image; decode data URLs into validated media).
        raw_media = body.get("media")
        if not image_url and isinstance(raw_media, list) and raw_media:
            if len(raw_media) > 1:
                raise ValueError("a moment supports at most 1 image")
            first = raw_media[0]
            if isinstance(first, dict):
                uri = str(first.get("uri") or first.get("data_url") or "").strip()
                m = _DATA_IMAGE_RE.match(uri)
                if m:
                    try:
                        blob = base64.b64decode(m.group(2), validate=True)
                    except (binascii.Error, ValueError) as exc:
                        raise ValueError("invalid base64 image data") from exc
                    uploaded = self.upload_media(principal, blob)
                    image_url = uploaded["url"]
                    media_id = uploaded["media_id"]
                    image_kind = "image"
                elif uri:
                    image_url = _clean_optional_url(uri)
                    image_kind = str(first.get("kind") or "image")

        if image_url and not image_kind:
            image_kind = "image"
        if not text and not image_url:
            raise ValueError("moment requires text or an image")

        now = self.db.now()
        moment_id = f"mom_{secrets.token_hex(10)}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO moments "
                "(moment_id, author_id, text, image_url, image_kind, media_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (moment_id, principal.participant_id, text, image_url, image_kind, media_id, now),
            )
            row = conn.execute("SELECT * FROM moments WHERE moment_id = ?", (moment_id,)).fetchone()
            moment = self._format_moment(conn, row, principal.participant_id)

        self.events.emit(
            "moments",
            "moments.post.created",
            principal.participant_id,
            "moment",
            moment_id,
            {"author_id": principal.participant_id, "text": text[:200]},
            audience=None,
        )
        return {"ok": True, "moment": moment}

    def delete(self, principal: Principal, moment_id: str) -> dict[str, Any]:
        _require_cap(principal, "moments.use", f"moment:{moment_id}")
        mid = str(moment_id or "").strip()
        if not mid:
            raise ValueError("moment_id is required")
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM moments WHERE moment_id = ? AND deleted_at IS NULL", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"moment {mid!r} not found", target=f"moment:{mid}")
            if str(row["author_id"]) != principal.participant_id:
                decision = self.acl.evaluate("moment", mid, principal.participant_id, "delete", default="deny")
                if decision.effect != "allow":
                    raise PermissionDeniedError(
                        "only the moment author can delete this moment",
                        permission="moments.use",
                        target=f"moment:{mid}",
                    )
            conn.execute("UPDATE moments SET deleted_at = ? WHERE moment_id = ?", (now, mid))

        self.events.emit(
            "moments",
            "moments.post.deleted",
            principal.participant_id,
            "moment",
            mid,
            {"moment_id": mid},
            audience=None,
        )
        return {"ok": True, "moment_id": mid, "deleted": True}

    def toggle_like(self, principal: Principal, moment_id: str, *, explicit: bool | None = None) -> dict[str, Any]:
        _require_cap(principal, "moments.use", f"moment:{moment_id}")
        mid = str(moment_id or "").strip()
        if not mid:
            raise ValueError("moment_id is required")
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM moments WHERE moment_id = ? AND deleted_at IS NULL", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"moment {mid!r} not found", target=f"moment:{mid}")
            exists = conn.execute(
                "SELECT 1 FROM moment_likes WHERE moment_id = ? AND participant_id = ?",
                (mid, principal.participant_id),
            ).fetchone()
            want_liked = (not bool(exists)) if explicit is None else bool(explicit)
            if want_liked and not exists:
                conn.execute(
                    "INSERT INTO moment_likes (moment_id, participant_id, created_at) VALUES (?, ?, ?)",
                    (mid, principal.participant_id, now),
                )
            elif not want_liked and exists:
                conn.execute(
                    "DELETE FROM moment_likes WHERE moment_id = ? AND participant_id = ?",
                    (mid, principal.participant_id),
                )
            moment = self._format_moment(conn, row, principal.participant_id)

        self.events.emit(
            "moments",
            "moments.liked",
            principal.participant_id,
            "moment",
            mid,
            {"moment_id": mid, "liked": want_liked, "author_id": moment["author_id"]},
            audience=None,
        )
        return {"ok": True, "moment_id": mid, "liked": want_liked, "moment": moment}

    def comment(self, principal: Principal, moment_id: str, text: str, *, reply_to: str | None = None) -> dict[str, Any]:
        _require_cap(principal, "moments.use", f"moment:{moment_id}")
        mid = str(moment_id or "").strip()
        clean_text = str(text or "").strip()
        if not mid:
            raise ValueError("moment_id is required")
        if not clean_text:
            raise ValueError("comment text is required")
        if len(clean_text) > MAX_COMMENT_TEXT_CHARS:
            raise ValueError(f"comment text exceeds {MAX_COMMENT_TEXT_CHARS} characters")
        reply_id = str(reply_to).strip() if reply_to is not None and str(reply_to).strip() else None
        now = self.db.now()
        cid = f"mc_{secrets.token_hex(10)}"

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM moments WHERE moment_id = ? AND deleted_at IS NULL", (mid,)).fetchone()
            if row is None:
                raise NotFoundError(f"moment {mid!r} not found", target=f"moment:{mid}")
            conn.execute(
                "INSERT INTO moment_comments (comment_id, moment_id, author_id, text, reply_to_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (cid, mid, principal.participant_id, clean_text, reply_id, now),
            )
            moment = self._format_moment(conn, row, principal.participant_id)

        comment_obj = {
            "id": cid,
            "comment_id": cid,
            "moment_id": mid,
            "author_id": principal.participant_id,
            "text": clean_text,
            "reply_to": reply_id,
            "created_at": now,
        }
        self.events.emit(
            "moments",
            "moments.comment.created",
            principal.participant_id,
            "moment",
            mid,
            {"comment_id": cid, "author_id": moment["author_id"], "reply_to": reply_id},
            audience=None,
        )
        return {"ok": True, "comment": comment_obj, "moment": moment}

    def delete_comment(self, principal: Principal, moment_id: str, comment_id: str) -> dict[str, Any]:
        _require_cap(principal, "moments.use", f"comment:{comment_id}")
        mid = str(moment_id or "").strip()
        cid = str(comment_id or "").strip()
        if not mid or not cid:
            raise ValueError("moment_id and comment_id are required")
        now = self.db.now()
        with self.db.transaction() as conn:
            mrow = conn.execute("SELECT * FROM moments WHERE moment_id = ?", (mid,)).fetchone()
            if mrow is None:
                raise NotFoundError(f"moment {mid!r} not found", target=f"moment:{mid}")
            crow = conn.execute(
                "SELECT * FROM moment_comments WHERE comment_id = ? AND moment_id = ? AND deleted_at IS NULL",
                (cid, mid),
            ).fetchone()
            if crow is None:
                raise NotFoundError(f"comment {cid!r} not found", target=f"comment:{cid}")
            if str(crow["author_id"]) != principal.participant_id and str(mrow["author_id"]) != principal.participant_id:
                raise PermissionDeniedError(
                    "only the comment author or moment author can delete this comment",
                    permission="moments.use",
                    target=f"comment:{cid}",
                )
            conn.execute("UPDATE moment_comments SET deleted_at = ? WHERE comment_id = ?", (now, cid))

        self.events.emit(
            "moments",
            "moments.comment.deleted",
            principal.participant_id,
            "moment",
            mid,
            {"comment_id": cid},
            audience=None,
        )
        return {"ok": True, "moment_id": mid, "comment_id": cid, "deleted": True}

    def mark_read(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "moments.use", "moments:read")
        now = self.db.now()
        interactions = bool(body.get("interactions"))
        author_id = str(body.get("author_id") or "").strip()
        last_moment_id = str(body.get("last_moment_id") or "").strip()
        moment_ids = body.get("moment_ids") if isinstance(body.get("moment_ids"), list) else None

        if not interactions and not (author_id and last_moment_id) and not moment_ids:
            raise ValueError("provide {author_id, last_moment_id}, {interactions: true}, or {moment_ids}")

        with self.db.transaction() as conn:
            if interactions:
                conn.execute(
                    "INSERT INTO moment_interaction_watermarks (viewer_id, last_read_ts) VALUES (?, ?) "
                    "ON CONFLICT(viewer_id) DO UPDATE SET last_read_ts = excluded.last_read_ts",
                    (principal.participant_id, now),
                )
            if author_id and last_moment_id:
                conn.execute(
                    "INSERT INTO moment_author_watermarks (viewer_id, author_id, last_moment_id, updated_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(viewer_id, author_id) DO UPDATE SET "
                    "last_moment_id = excluded.last_moment_id, updated_at = excluded.updated_at",
                    (principal.participant_id, author_id, last_moment_id, now),
                )
            if moment_ids:
                for mid in moment_ids:
                    row = conn.execute("SELECT author_id, moment_id FROM moments WHERE moment_id = ?", (str(mid),)).fetchone()
                    if row is not None:
                        conn.execute(
                            "INSERT INTO moment_author_watermarks (viewer_id, author_id, last_moment_id, updated_at) "
                            "VALUES (?, ?, ?, ?) "
                            "ON CONFLICT(viewer_id, author_id) DO UPDATE SET "
                            "last_moment_id = excluded.last_moment_id, updated_at = excluded.updated_at",
                            (principal.participant_id, str(row["author_id"]), str(row["moment_id"]), now),
                        )
            wm_rows = conn.execute(
                "SELECT author_id, last_moment_id FROM moment_author_watermarks WHERE viewer_id = ?",
                (principal.participant_id,),
            ).fetchall()
            watermarks = {str(r["author_id"]): str(r["last_moment_id"]) for r in wm_rows}
            unread_inter = self._unread_interactions(conn, principal.participant_id)

        return {
            "ok": True,
            "read_watermark_by_author": watermarks,
            "unread_interaction_count": len(unread_inter),
        }

    def get_moment(self, principal: Principal, moment_id: str) -> dict[str, Any] | None:
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM moments WHERE moment_id = ? AND deleted_at IS NULL", (str(moment_id),)).fetchone()
            if row is None:
                return None
            return self._format_moment(conn, row, principal.participant_id)

    def legacy_dispatch(self, principal: Principal, req: dict[str, Any]) -> dict[str, Any]:
        """Compatibility dispatcher for deprecated `/api/agent/moments` and `/api/app/moments`."""
        op = str(req.get("op") or "").strip().lower()
        if not op:
            return self.feed(
                principal,
                author_id=req.get("author_id"),
                cursor=req.get("cursor"),
                limit=clamp_limit(req.get("limit"), default=50, maximum=200),
            )
        if op == "publish":
            return self.publish(principal, req)
        if op == "delete":
            return self.delete(principal, str(req.get("moment_id") or ""))
        if op == "like":
            explicit = req["liked"] if "liked" in req and isinstance(req["liked"], bool) else None
            return self.toggle_like(principal, str(req.get("moment_id") or ""), explicit=explicit)
        if op == "comment":
            return self.comment(principal, str(req.get("moment_id") or ""), str(req.get("text") or ""), reply_to=req.get("reply_to"))
        if op == "delete_comment":
            return self.delete_comment(principal, str(req.get("moment_id") or ""), str(req.get("comment_id") or ""))
        if op == "mark_read":
            return self.mark_read(principal, req)
        if op == "open_dm":
            mid = str(req.get("moment_id") or "").strip()
            mom = self.get_moment(principal, mid)
            if mom is None:
                raise NotFoundError(f"moment {mid!r} not found", target=f"moment:{mid}")
            if self.talk is not None:
                dm = self.talk.get_or_create_dm(principal, mom["author_id"])
                return {"ok": True, "thread_id": dm["thread"]["thread_id"], "chat_id": dm["thread"]["thread_id"], "source_moment_id": mid}
            return {"ok": True, "author_id": mom["author_id"], "source_moment_id": mid}
        raise ValueError(f"unknown moments operation: {op!r}")

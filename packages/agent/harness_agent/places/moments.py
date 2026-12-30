"""Bidirectional Moments timeline store and HTTP/WorldObject dispatch (Ghost Bot v2 Wave 2A).

Provides atomic, lock-serialized persistence under ``<moments_root>/``:
- ``moments.json``: posts, likes, comments, per-viewer read sets and read watermarks.
- ``media/<moment_id>-<idx>.<ext>``: validated binary attachments (PNG/JPEG/WebP/GIF, <= 4 MB).

Implements all ``wave1_contracts.md`` §4.1 and ``wave2_contracts.md`` Frozen v1.5 §2.3
operations: ``list_moments`` (GET), ``publish``, idempotent ``like``, ``comment``,
``mark_read``, and side-effect-free ``open_dm`` (0 messages sent, 0 ref edges).
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import copy
import hashlib
import json
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from harness.sdk import atomic_write, file_lock
from harness_agent.memory import state

MOMENTS_SCHEMA = "moments-store-v2"
MAX_MOMENT_IMAGE_BYTES = 4 * 1024 * 1024
MAX_MOMENT_TEXT_CHARS = 4000
MAX_COMMENT_TEXT_CHARS = 1000
MAX_MOMENTS_STORED = 1000
MAX_COMMENTS_PER_MOMENT = 200
MAX_MEDIA_ITEMS = 9

MOMENT_WRITE_OPS: frozenset[str] = frozenset(
    {"publish", "like", "comment", "delete", "delete_comment", "mark_read", "open_dm"}
)
ALLOWED_MEDIA_KINDS: frozenset[str] = frozenset(
    {"image", "sticker", "link", "artifact", "file", "video", "html"}
)

_MEDIA_FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}\.(png|jpg|jpeg|webp|gif)$")
_UNSAFE_URI_SCHEME_RE = re.compile(
    r"^\s*(?:javascript|vbscript|data\s*:\s*text/html)\b",
    re.IGNORECASE,
)
_DATA_IMAGE_HEADER_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$",
    re.IGNORECASE | re.DOTALL,
)

_EXT_TO_MIME: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def default_moments_root(root: Path | str | None = None) -> Path:
    """Resolve ``<data_root>/moments`` relative to ``state.agents_root(root)``."""
    return state.agents_root(root).parent / "moments"


def detect_image_format(blob: bytes) -> tuple[str, str] | None:
    """Return ``(ext, mime)`` for valid PNG/JPEG/WebP/GIF magic bytes, else ``None``."""
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if blob.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return ("webp", "image/webp")
    if blob.startswith((b"GIF87a", b"GIF89a")):
        return ("gif", "image/gif")
    return None


def _clean_id(value: Any, field_name: str, *, max_len: int = 80) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a non-empty string")
    cleaned = value.strip()
    if not cleaned or "\x00" in cleaned or any(ord(ch) < 0x20 for ch in cleaned):
        raise ValueError(f"{field_name} must be a non-empty printable string")
    return cleaned[:max_len]


def _clean_optional_uri(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string or None")
    cleaned = value.strip()
    if not cleaned:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError(f"{field_name} contains forbidden control characters")
    if _UNSAFE_URI_SCHEME_RE.match(cleaned):
        raise ValueError(f"{field_name} uses a forbidden executable URI scheme")
    return cleaned[:1024]


def _normalize_source_ref(value: Any) -> tuple[str | dict[str, Any] | None, str | None]:
    """Accept either a URI string or a UI-2 `{uri, title?, kind?, mime?}` source descriptor."""
    if value is None:
        return None, None
    if isinstance(value, str):
        uri = _clean_optional_uri(value, "source_ref")
        return uri, uri
    if isinstance(value, Mapping):
        raw_uri = value.get("uri") or value.get("url") or value.get("path")
        uri = _clean_optional_uri(raw_uri, "source_ref.uri")
        if not uri:
            return None, None
        out: dict[str, Any] = {"uri": uri}
        title = str(value.get("title") or "").strip()[:200]
        if title:
            out["title"] = title
        kind = str(value.get("kind") or "").strip().lower()
        if kind:
            if kind not in ALLOWED_MEDIA_KINDS:
                raise ValueError(
                    f"source_ref.kind {kind!r} must be one of {sorted(ALLOWED_MEDIA_KINDS)}"
                )
            out["kind"] = kind
        mime = str(value.get("mime") or "").strip()[:80]
        if mime:
            out["mime"] = mime
        return out, uri
    raise TypeError("source_ref must be a URI string, descriptor object, or None")


def _dedup_str_list(values: Iterable[Any] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        s = values.strip()
        return [s] if s else []
    out: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            raise TypeError("identifier list entries must be strings")
        s = item.strip()
        if not s:
            continue
        if "\x00" in s:
            raise ValueError("identifier list entries must not contain NUL bytes")
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _default_resolve_display_name(actor_id: str, *, agents_dir: Path | None = None) -> str:
    if actor_id == "owner":
        return "Owner"
    with contextlib.suppress(OSError, ValueError, KeyError, RuntimeError):
        ident_dir = (agents_dir or state.agents_root()) / actor_id
        if (ident_dir / "identity.json").is_file():
            return state.display_name(ident_dir)
    return actor_id


class MomentsStore:
    """Thread-safe and cross-process atomic store for the shared Moments timeline."""

    SCHEMA = MOMENTS_SCHEMA

    def __init__(
        self,
        root: Path | str | None = None,
        *,
        clock: Callable[[], float] = time.time,
        name_resolver: Callable[[str], str] | None = None,
    ) -> None:
        self.root: Path = Path(root) if root is not None else default_moments_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self.store_path: Path = self.root / "moments.json"
        self.media_dir: Path = self.root / "media"
        self._lock_path: Path = self.root / ".moments.lock"
        self._lock = threading.RLock()
        self._clock = clock
        self._name_resolver = name_resolver

    def _now(self) -> float:
        return round(float(self._clock()), 3)

    def _resolve_name(self, actor_id: str, explicit_name: str | None = None) -> str:
        if explicit_name and str(explicit_name).strip():
            return str(explicit_name).strip()[:80]
        if self._name_resolver is not None:
            try:
                resolved = str(self._name_resolver(actor_id) or "").strip()
            except Exception:  # noqa: BLE001 - caller-supplied resolver callback
                resolved = ""
            if resolved:
                return resolved[:80]
        candidate_agents = self.root.parent / "agents"
        return _default_resolve_display_name(
            actor_id,
            agents_dir=candidate_agents if candidate_agents.is_dir() else None,
        )

    def _read_unlocked(self) -> dict[str, Any]:
        empty: dict[str, Any] = {
            "schema": MOMENTS_SCHEMA,
            "next_order": 1,
            "posts": [],
            "read_by_viewer": {},
            "read_watermarks": {},
        }
        if not self.store_path.is_file():
            return empty
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return empty
        if not isinstance(raw, dict):
            return empty
        raw_posts = raw.get("posts") if isinstance(raw.get("posts"), list) else []
        posts: list[dict[str, Any]] = [
            dict(p) for p in raw_posts if isinstance(p, dict) and str(p.get("id") or "").strip()
        ]
        max_order = 0
        for idx, p in enumerate(posts, 1):
            order_val = p.get("_order")
            if isinstance(order_val, int) and not isinstance(order_val, bool) and order_val > 0:
                max_order = max(max_order, order_val)
            else:
                p["_order"] = idx
                max_order = max(max_order, idx)
        next_order_raw = raw.get("next_order")
        next_order = (
            int(next_order_raw)
            if isinstance(next_order_raw, int)
            and not isinstance(next_order_raw, bool)
            and next_order_raw > max_order
            else max_order + 1
        )
        raw_rb = raw.get("read_by_viewer") if isinstance(raw.get("read_by_viewer"), dict) else {}
        read_by: dict[str, list[str]] = {}
        for viewer, mids in raw_rb.items():
            v_str = str(viewer or "").strip()
            if v_str and isinstance(mids, list):
                read_by[v_str] = [str(m).strip() for m in mids if str(m).strip()]
        raw_wm = raw.get("read_watermarks") if isinstance(raw.get("read_watermarks"), dict) else {}
        watermarks = {
            str(k).strip(): str(v).strip()
            for k, v in raw_wm.items()
            if str(k).strip() and str(v).strip()
        }
        return {
            "schema": MOMENTS_SCHEMA,
            "next_order": next_order,
            "posts": posts,
            "read_by_viewer": read_by,
            "read_watermarks": watermarks,
        }

    def _write_unlocked(self, store: Mapping[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(dict(store), ensure_ascii=False, indent=2) + "\n"
        atomic_write(self.store_path, payload)

    def _save_image_blob(self, raw_b64_or_data_url: str, moment_id: str, index: int) -> dict[str, Any]:
        text = str(raw_b64_or_data_url or "").strip()
        if text.lower().startswith("data:"):
            m = _DATA_IMAGE_HEADER_RE.match(text)
            if not m:
                raise ValueError("moment image data URL must be PNG, JPEG, WebP, or GIF base64")
            b64_part = "".join(m.group(2).split())
        else:
            b64_part = "".join(text.split())
        try:
            blob = base64.b64decode(b64_part, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("invalid moment image base64 encoding") from exc
        if not blob:
            raise ValueError("moment image must not be empty")
        if len(blob) > MAX_MOMENT_IMAGE_BYTES:
            raise ValueError("moment image exceeds 4 MB limit")
        detected = detect_image_format(blob)
        if detected is None:
            raise ValueError("moment image must be PNG, JPEG, WebP, or GIF")
        ext, mime = detected
        clean_b64 = base64.b64encode(blob).decode("ascii")
        digest = hashlib.sha256(blob).hexdigest()
        self.media_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{moment_id}-{index}.{ext}"
        atomic_write(self.media_dir / filename, blob)
        return {
            "kind": "image",
            "uri": f"data:{mime};base64,{clean_b64}",
            "mime": mime,
            "size": len(blob),
            "sha256": digest,
            "media_file": filename,
        }

    def _normalize_media(self, media: Any, moment_id: str) -> list[dict[str, Any]]:
        if media is None or media == "" or media == []:
            return []
        if isinstance(media, str | Mapping):
            items_in: list[Any] = [media]
        elif isinstance(media, Iterable):
            items_in = list(media)
        else:
            raise TypeError("media must be a list of media descriptors")
        if len(items_in) > MAX_MEDIA_ITEMS:
            raise ValueError(f"a moment supports at most {MAX_MEDIA_ITEMS} media items")

        normalized: list[dict[str, Any]] = []
        for idx, raw_item in enumerate(items_in):
            if isinstance(raw_item, str):
                s = raw_item.strip()
                if not s:
                    continue
                if s.lower().startswith("data:"):
                    normalized.append(self._save_image_blob(s, moment_id, idx))
                else:
                    uri = _clean_optional_uri(s, f"media[{idx}]")
                    if uri:
                        normalized.append({"kind": "link", "uri": uri})
                continue
            if not isinstance(raw_item, Mapping):
                raise TypeError(f"media[{idx}] must be an object or URI string")

            raw_kind = str(raw_item.get("kind") or "").strip().lower()
            raw_b64 = raw_item.get("image_b64") or raw_item.get("data_b64")
            raw_uri = raw_item.get("uri") or raw_item.get("url") or raw_item.get("path")
            if raw_b64 is not None and str(raw_b64).strip():
                saved = self._save_image_blob(str(raw_b64), moment_id, idx)
                if raw_kind in ("image", "sticker"):
                    saved["kind"] = raw_kind
                normalized.append(saved)
                continue
            if isinstance(raw_uri, str) and raw_uri.strip().lower().startswith("data:"):
                if raw_kind and raw_kind not in ("image", "sticker"):
                    raise ValueError(f"media[{idx}] data URL only supports image or sticker kind")
                saved = self._save_image_blob(raw_uri, moment_id, idx)
                if raw_kind in ("image", "sticker"):
                    saved["kind"] = raw_kind
                normalized.append(saved)
                continue

            uri = _clean_optional_uri(raw_uri, f"media[{idx}].uri")
            if not uri:
                raise ValueError(f"media[{idx}] requires a non-empty uri")
            kind = raw_kind or "link"
            if kind not in ALLOWED_MEDIA_KINDS:
                raise ValueError(
                    f"media[{idx}].kind {kind!r} must be one of {sorted(ALLOWED_MEDIA_KINDS)}"
                )
            entry: dict[str, Any] = {"kind": kind, "uri": uri}
            title = str(raw_item.get("title") or "").strip()[:200]
            if title:
                entry["title"] = title
            mime = str(raw_item.get("mime") or "").strip()[:80]
            if mime:
                entry["mime"] = mime
            normalized.append(entry)
        return normalized

    @staticmethod
    def _normalized_likes(raw_likes: Any) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for entry in raw_likes or ():
            if isinstance(entry, Mapping):
                uid = str(entry.get("id") or entry.get("author_id") or "").strip()
            else:
                uid = str(entry or "").strip()
            if uid and uid not in seen:
                seen.add(uid)
                out.append(uid)
        return out

    @classmethod
    def _is_unread_for(
        cls,
        post: Mapping[str, Any],
        viewer: str,
        read_set: set[str],
    ) -> bool:
        pid = str(post.get("id") or "").strip()
        author = str(post.get("author_id") or "").strip()
        if not pid or not viewer or author == viewer:
            return False
        return pid not in read_set

    @staticmethod
    def _post_has_shared_artifact(post: Mapping[str, Any]) -> bool:
        if post.get("has_shared_artifact") is True:
            return True
        src_ref = post.get("source_ref")
        if isinstance(src_ref, str) and src_ref.strip().lower().startswith("file://"):
            return True
        if isinstance(src_ref, Mapping) and str(src_ref.get("uri") or "").strip().lower().startswith("file://"):
            return True
        for item in post.get("media") or ():
            if isinstance(item, Mapping):
                u = str(item.get("uri") or "").strip().lower()
                if u.startswith("file://"):
                    return True
        for tid in post.get("target_ids") or ():
            if isinstance(tid, str) and tid.strip().lower().startswith("file://"):
                return True
        return False

    @classmethod
    def _project_post(
        cls,
        post: Mapping[str, Any],
        *,
        viewer: str,
        read_set: set[str],
    ) -> dict[str, Any]:
        likes = cls._normalized_likes(post.get("likes"))
        comments = [
            dict(c)
            for c in (post.get("comments") or ())
            if isinstance(c, Mapping) and str(c.get("id") or "").strip()
        ]
        media_raw = post.get("media")
        if isinstance(media_raw, list):
            media_out = copy.deepcopy(media_raw)
        elif isinstance(media_raw, str) and media_raw.strip():
            media_out = [{"kind": "image", "uri": media_raw.strip()}]
        else:
            media_out = []
        return {
            "id": str(post["id"]),
            "author_id": str(post.get("author_id") or "owner"),
            "author_name": str(post.get("author_name") or post.get("author_id") or "Owner"),
            "text": str(post.get("text") or ""),
            "media": media_out,
            "source_ref": post.get("source_ref"),
            "has_shared_artifact": cls._post_has_shared_artifact(post),
            "target_ids": list(post.get("target_ids") or ()),
            "created_at": float(post.get("created_at") or 0.0),
            "likes": likes,
            "like_count": len(likes),
            "liked_by_viewer": bool(viewer and viewer in likes),
            "comments": comments,
            "unread": cls._is_unread_for(post, viewer, read_set),
        }

    @staticmethod
    def _sorted_posts(posts: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            (dict(p) for p in posts),
            key=lambda p: (float(p.get("created_at") or 0.0), int(p.get("_order") or 0)),
            reverse=True,
        )

    def read_media(self, filename: str) -> tuple[bytes, str] | None:
        clean = str(filename or "").strip()
        m = _MEDIA_FILENAME_RE.fullmatch(clean)
        if not m:
            return None
        path = self.media_dir / clean
        if not path.is_file() or path.is_symlink():
            return None
        return (path.read_bytes(), _EXT_TO_MIME[m.group(1).lower()])

    def get_moment(self, moment_id: str, *, viewer: str = "owner") -> dict[str, Any] | None:
        mid = _clean_id(moment_id, "moment_id")
        clean_viewer = str(viewer or "owner").strip() or "owner"
        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            read_set = set(store["read_by_viewer"].get(clean_viewer) or ())
            found = next((p for p in store["posts"] if str(p.get("id")) == mid), None)
            if found is None:
                return None
            return self._project_post(found, viewer=clean_viewer, read_set=read_set)

    def list_moments(
        self,
        *,
        viewer: str = "owner",
        identity: str | None = None,
        limit: int | str | None = 30,
        before: str | float | None = None,
        author_id: str | None = None,
    ) -> dict[str, Any]:
        del identity  # Moments is a shared timeline across Owner and all partners
        clean_viewer = str(viewer or "owner").strip() or "owner"
        if limit is None or str(limit).strip() == "":
            cap = 30
        else:
            if isinstance(limit, bool):
                raise ValueError("limit must be a positive integer")
            try:
                cap = int(limit)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid moments limit {limit!r}") from exc
            if cap < 1:
                raise ValueError("limit must be >= 1")
            cap = min(cap, 200)

        filter_author = str(author_id).strip() if author_id else None
        before_token = str(before).strip() if before is not None and str(before).strip() else None

        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            read_set = set(store["read_by_viewer"].get(clean_viewer) or ())
            ordered = self._sorted_posts(store["posts"])
            unread_total = sum(
                1 for p in ordered if self._is_unread_for(p, clean_viewer, read_set)
            )
            if filter_author:
                ordered = [p for p in ordered if str(p.get("author_id")) == filter_author]

            if before_token is not None:
                anchor_idx = next(
                    (i for i, p in enumerate(ordered) if str(p.get("id")) == before_token),
                    None,
                )
                if anchor_idx is not None:
                    ordered = ordered[anchor_idx + 1 :]
                else:
                    try:
                        cutoff_ts = float(before_token)
                    except ValueError:
                        ordered = []
                    else:
                        ordered = [
                            p for p in ordered if float(p.get("created_at") or 0.0) < cutoff_ts
                        ]

            has_more = len(ordered) > cap
            page = ordered[:cap]
            cursor = str(page[-1]["id"]) if (has_more and page) else None
            projected = [
                self._project_post(p, viewer=clean_viewer, read_set=read_set) for p in page
            ]
            return {
                "ok": True,
                "moments": projected,
                "unread_count": unread_total,
                "cursor": cursor,
                "watermark": store["read_watermarks"].get(clean_viewer),
            }

    def publish(
        self,
        actor_id: str,
        *,
        text: str = "",
        media: Any = None,
        source_ref: str | Mapping[str, Any] | None = None,
        target_ids: Iterable[str] | None = None,
        author_name: str | None = None,
        moment_id: str | None = None,
    ) -> dict[str, Any]:
        aid = _clean_id(actor_id, "actor_id")
        clean_text = str(text or "").strip()
        if len(clean_text) > MAX_MOMENT_TEXT_CHARS:
            clean_text = clean_text[:MAX_MOMENT_TEXT_CHARS]
        clean_source_ref, source_ref_uri = _normalize_source_ref(source_ref)
        norm_targets = _dedup_str_list(target_ids)
        if source_ref_uri and source_ref_uri not in norm_targets:
            norm_targets.append(source_ref_uri)

        mid = _clean_id(moment_id, "moment_id") if moment_id else f"mom-{uuid.uuid4().hex[:12]}"
        norm_media = self._normalize_media(media, mid)
        for m_item in norm_media:
            m_uri = str(m_item.get("uri") or "")
            if m_uri and not m_uri.lower().startswith("data:") and m_uri not in norm_targets:
                norm_targets.append(m_uri)

        if not clean_text and not norm_media and not clean_source_ref:
            raise ValueError("moment publish requires non-empty text, media, or source_ref")

        resolved_name = self._resolve_name(aid, author_name)
        now_ts = self._now()

        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            if any(str(p.get("id")) == mid for p in store["posts"]):
                raise ValueError(f"duplicate moment_id {mid!r}")
            order_num = int(store["next_order"])
            store["next_order"] = order_num + 1
            post: dict[str, Any] = {
                "id": mid,
                "_order": order_num,
                "author_id": aid,
                "author_name": resolved_name,
                "text": clean_text,
                "media": norm_media,
                "source_ref": clean_source_ref,
                "target_ids": norm_targets,
                "created_at": now_ts,
                "likes": [],
                "comments": [],
            }
            ordered = self._sorted_posts([post, *store["posts"]])[:MAX_MOMENTS_STORED]
            store["posts"] = ordered
            actor_reads = store["read_by_viewer"].setdefault(aid, [])
            if mid not in actor_reads:
                actor_reads.append(mid)
            store["read_watermarks"][aid] = mid
            self._write_unlocked(store)
            projected = self._project_post(post, viewer=aid, read_set=set(actor_reads))
        return {"ok": True, "moment_id": mid, "moment": projected}

    def like(
        self,
        actor_id: str,
        moment_id: str,
        *,
        liked: bool = True,
    ) -> dict[str, Any]:
        aid = _clean_id(actor_id, "actor_id")
        mid = _clean_id(moment_id, "moment_id")
        if not isinstance(liked, bool):
            raise TypeError("liked must be a boolean")

        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            target = next((p for p in store["posts"] if str(p.get("id")) == mid), None)
            if target is None:
                raise KeyError(f"moment {mid!r} not found")
            likes = self._normalized_likes(target.get("likes"))
            if liked:
                if aid not in likes:
                    likes.append(aid)
            else:
                likes = [uid for uid in likes if uid != aid]
            target["likes"] = likes
            self._write_unlocked(store)
            read_set = set(store["read_by_viewer"].get(aid) or ())
            projected = self._project_post(target, viewer=aid, read_set=read_set)
        return {
            "ok": True,
            "moment_id": mid,
            "liked": liked,
            "likes": list(likes),
            "like_count": len(likes),
            "moment": projected,
        }

    def comment(
        self,
        actor_id: str,
        moment_id: str,
        text: str,
        *,
        author_name: str | None = None,
        reply_to_id: str | None = None,
    ) -> dict[str, Any]:
        aid = _clean_id(actor_id, "actor_id")
        mid = _clean_id(moment_id, "moment_id")
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("comment text must be non-empty")
        if len(clean_text) > MAX_COMMENT_TEXT_CHARS:
            clean_text = clean_text[:MAX_COMMENT_TEXT_CHARS]
        reply_id = str(reply_to_id).strip()[:64] if reply_to_id and str(reply_to_id).strip() else None
        resolved_name = self._resolve_name(aid, author_name)
        now_ts = self._now()

        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            target = next((p for p in store["posts"] if str(p.get("id")) == mid), None)
            if target is None:
                raise KeyError(f"moment {mid!r} not found")
            comment_row: dict[str, Any] = {
                "id": f"cmt-{uuid.uuid4().hex[:10]}",
                "author_id": aid,
                "author_name": resolved_name,
                "text": clean_text,
                "created_at": now_ts,
                **({"reply_to_id": reply_id} if reply_id else {}),
            }
            comments = [
                dict(c) for c in (target.get("comments") or ()) if isinstance(c, Mapping)
            ]
            comments.append(comment_row)
            target["comments"] = comments[-MAX_COMMENTS_PER_MOMENT:]
            self._write_unlocked(store)
            read_set = set(store["read_by_viewer"].get(aid) or ())
            projected = self._project_post(target, viewer=aid, read_set=read_set)
        return {
            "ok": True,
            "moment_id": mid,
            "comment": comment_row,
            "moment": projected,
        }

    def delete(self, actor_id: str, moment_id: str, *, comment_id: str | None = None) -> dict[str, Any]:
        """Remove a post, or one comment under it, that `actor_id` wrote itself."""
        aid = _clean_id(actor_id, "actor_id")
        mid = _clean_id(moment_id, "moment_id")
        cid = _clean_id(comment_id, "comment_id") if comment_id is not None else None
        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            post = next((p for p in store["posts"] if str(p.get("id")) == mid), None)
            if post is None:
                raise KeyError(f"moment {mid!r} not found")
            comments = [c for c in post.get("comments") or () if isinstance(c, Mapping)]
            gone = post if cid is None else next((c for c in comments if str(c.get("id")) == cid), None)
            if gone is None:
                raise KeyError(f"comment {cid!r} not found")
            if str(gone.get("author_id") or "owner") != aid:
                raise ValueError("only what you wrote yourself can be deleted")
            if cid is None:
                store["posts"] = [p for p in store["posts"] if p is not post]
            else:
                post["comments"] = [c for c in comments if c is not gone]
            self._write_unlocked(store)
            files = [m.get("media_file") for m in post.get("media") or () if isinstance(m, Mapping)] if cid is None else []
        for name in files:
            if name and _MEDIA_FILENAME_RE.fullmatch(str(name)):
                (self.media_dir / str(name)).unlink(missing_ok=True)
        return {"ok": True, "moment_id": mid, **({"comment_id": cid} if cid else {}), "deleted": True}

    def mark_read(
        self,
        actor_id: str,
        moment_ids: Iterable[str] | str,
    ) -> dict[str, Any]:
        aid = _clean_id(actor_id, "actor_id")
        if isinstance(moment_ids, str):
            wanted = _dedup_str_list([moment_ids])
        elif isinstance(moment_ids, Iterable):
            wanted = _dedup_str_list(moment_ids)
        else:
            raise TypeError("moment_ids must be a list of moment id strings")

        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            known_ids = {str(p.get("id")) for p in store["posts"]}
            valid_marked = [mid for mid in wanted if mid in known_ids]
            bucket = store["read_by_viewer"].setdefault(aid, [])
            read_set = set(bucket)
            changed = False
            for mid in valid_marked:
                if mid not in read_set:
                    bucket.append(mid)
                    read_set.add(mid)
                    changed = True
            if valid_marked and store["read_watermarks"].get(aid) != valid_marked[0]:
                store["read_watermarks"][aid] = valid_marked[0]
                changed = True
            if changed:
                if len(bucket) > MAX_MOMENTS_STORED * 2:
                    store["read_by_viewer"][aid] = bucket[-(MAX_MOMENTS_STORED * 2) :]
                self._write_unlocked(store)
            unread_remaining = sum(
                1 for p in store["posts"] if self._is_unread_for(p, aid, read_set)
            )
            watermark = store["read_watermarks"].get(aid)
        return {
            "ok": True,
            "marked": valid_marked,
            "unread_count": unread_remaining,
            "watermark": watermark,
        }

    def open_dm(
        self,
        actor_id: str,
        moment_id: str,
        *,
        default_chat_id: str = "main",
    ) -> dict[str, Any]:
        """Resolve author and DM route for ``moment_id`` without sending any message or ref edge."""
        aid = _clean_id(actor_id, "actor_id")
        mid = _clean_id(moment_id, "moment_id")
        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            target = next((p for p in store["posts"] if str(p.get("id")) == mid), None)
            if target is None:
                raise KeyError(f"moment {mid!r} not found")
            peer_id = str(target.get("author_id") or "owner")
            peer_name = str(target.get("author_name") or self._resolve_name(peer_id))
            raw_text = " ".join(str(target.get("text") or "").split())
            excerpt = raw_text[:160]

        if "owner" in (aid, peer_id):
            resolved_chat_id = str(default_chat_id or "main").strip() or "main"
        else:
            lo, hi = sorted((aid, peer_id))
            resolved_chat_id = f"dm:{lo}:{hi}"
        return {
            "ok": True,
            "chat_id": resolved_chat_id,
            "peer_id": peer_id,
            "peer_name": peer_name,
            "source_moment_id": mid,
            "moment_excerpt": excerpt,
        }

    def contact_watermarks(self, viewer: str) -> dict[str, Any]:
        """Per-author Moments summary for ``AppWorldObject.view(actor_id)`` (§2.5)."""
        clean_viewer = str(viewer or "").strip()
        with self._lock, file_lock(self._lock_path):
            store = self._read_unlocked()
            read_set = set(store["read_by_viewer"].get(clean_viewer) or ()) if clean_viewer else set()
            ordered = self._sorted_posts(store["posts"])
            by_author: dict[str, dict[str, Any]] = {}
            unread_total = 0
            for post in ordered:
                author = str(post.get("author_id") or "owner")
                is_unread = self._is_unread_for(post, clean_viewer, read_set) if clean_viewer else False
                if is_unread:
                    unread_total += 1
                entry = by_author.get(author)
                if entry is None:
                    entry = {
                        "author_id": author,
                        "author_name": str(post.get("author_name") or author),
                        "moment_count": 0,
                        "unread_moments_count": 0,
                        "latest_moment_id": str(post["id"]),
                        "latest_moment_ts": float(post.get("created_at") or 0.0),
                    }
                    by_author[author] = entry
                entry["moment_count"] += 1
                if is_unread:
                    entry["unread_moments_count"] += 1
            return {
                "total_count": len(ordered),
                "unread_count": unread_total,
                "watermark": store["read_watermarks"].get(clean_viewer) if clean_viewer else None,
                "by_author": by_author,
            }

    def dispatch(self, request: Mapping[str, Any]) -> dict[str, Any]:
        """Dispatch a read or write operation dictionary from ``api['moments']``."""
        if not isinstance(request, Mapping):
            raise TypeError("moments request must be a mapping")
        op_raw = request.get("op")
        if op_raw is None or (isinstance(op_raw, str) and not op_raw.strip()):
            viewer = request.get("viewer")
            if isinstance(viewer, list):
                viewer = viewer[0] if viewer else "owner"
            identity = request.get("identity")
            if isinstance(identity, list):
                identity = identity[0] if identity else None
            before = request.get("before")
            if isinstance(before, list):
                before = before[0] if before else None
            limit = request.get("limit")
            if isinstance(limit, list):
                limit = limit[0] if limit else None
            author_id = request.get("author_id")
            if isinstance(author_id, list):
                author_id = author_id[0] if author_id else None
            return self.list_moments(
                viewer=str(viewer or "owner"),
                identity=str(identity) if identity else None,
                before=before,
                limit=limit,
                author_id=str(author_id) if author_id else None,
            )

        op = str(op_raw).strip()
        if op not in MOMENT_WRITE_OPS:
            raise ValueError(
                f"unknown moments op {op!r}; expected one of {sorted(MOMENT_WRITE_OPS)}"
            )
        actor_id = str(request.get("actor_id") or "owner").strip() or "owner"
        author_name = (
            str(request["author_name"]).strip()
            if request.get("author_name") is not None and str(request["author_name"]).strip()
            else None
        )
        if op == "publish":
            return self.publish(
                actor_id,
                text=str(request.get("text") or ""),
                media=request.get("media"),
                source_ref=request.get("source_ref"),
                target_ids=request.get("target_ids"),
                author_name=author_name,
            )
        if op == "like":
            liked = request.get("liked", True)
            if not isinstance(liked, bool):
                raise ValueError("liked must be a boolean")
            return self.like(
                actor_id,
                str(request.get("moment_id") or ""),
                liked=liked,
            )
        if op == "comment":
            return self.comment(
                actor_id,
                str(request.get("moment_id") or ""),
                str(request.get("text") or ""),
                author_name=author_name,
                reply_to_id=request.get("reply_to_id"),
            )
        if op == "delete":
            return self.delete(actor_id, str(request.get("moment_id") or ""))
        if op == "delete_comment":
            return self.delete(actor_id, str(request.get("moment_id") or ""), comment_id=str(request.get("comment_id") or ""))
        if op == "mark_read":
            mids = request.get("moment_ids")
            if mids is None and request.get("moment_id") is not None:
                mids = [str(request["moment_id"])]
            return self.mark_read(actor_id, mids or [])
        return self.open_dm(
            actor_id,
            str(request.get("moment_id") or ""),
            default_chat_id=str(request.get("chat_id") or "main"),
        )


__all__ = [
    "ALLOWED_MEDIA_KINDS",
    "MAX_COMMENTS_PER_MOMENT",
    "MAX_MEDIA_ITEMS",
    "MAX_MOMENTS_STORED",
    "MAX_MOMENT_IMAGE_BYTES",
    "MAX_MOMENT_TEXT_CHARS",
    "MOMENTS_SCHEMA",
    "MOMENT_WRITE_OPS",
    "MomentsStore",
    "default_moments_root",
    "detect_image_format",
]

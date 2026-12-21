"""Persistent local Moments feed shared across the Owner and all Agents.

Storage layout under `<data_root>/moments/`:
- `moments.json`: `{posts: [...], read_watermarks: {<author_id>: <last_read_moment_id>}}`
- `media/<id>.<ext>`: optional single photo attached to a moment (<= 4 MB, PNG/JPEG/WebP/GIF)

All writes use atomic temp-file replacement under a process lock.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid
from typing import Any

from harness_agent.memory import state


_LOCK = threading.RLock()
_MEDIA_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{6,64}\.(png|jpg|jpeg|webp|gif)$")
_MAX_IMAGE_BYTES = 4 * 1024 * 1024
_MAX_POSTS = 500
_MAX_COMMENTS_PER_POST = 200


def moments_root(root: Path | None = None) -> Path:
    return state.agents_root(root).parent / "moments"


def _store_path(root: Path | None = None) -> Path:
    return moments_root(root) / "moments.json"


def _media_dir(root: Path | None = None) -> Path:
    return moments_root(root) / "media"


def _read_store(root: Path | None = None) -> dict[str, Any]:
    path = _store_path(root)
    if not path.is_file():
        return {"posts": [], "read_watermarks": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"posts": [], "read_watermarks": {}}
    if not isinstance(data, dict):
        return {"posts": [], "read_watermarks": {}}
    posts = data.get("posts") if isinstance(data.get("posts"), list) else []
    wm = data.get("read_watermarks") if isinstance(data.get("read_watermarks"), dict) else {}
    return {"posts": posts, "read_watermarks": {str(k): str(v) for k, v in wm.items() if k and v}}


def _write_store(data: dict[str, Any], root: Path | None = None) -> None:
    folder = moments_root(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = _store_path(root)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _detect_image_ext(blob: bytes) -> str | None:
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if blob.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "webp"
    if blob.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return None


def _save_moment_image(raw_b64: str, post_id: str, root: Path | None = None) -> str:
    text = str(raw_b64 or "").strip()
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1]
    try:
        blob = base64.b64decode(text, validate=True)
    except Exception:
        raise ValueError("invalid moment image encoding") from None
    if len(blob) > _MAX_IMAGE_BYTES:
        raise ValueError("moment image exceeds 4 MB limit")
    ext = _detect_image_ext(blob)
    if not ext:
        raise ValueError("moment image must be PNG, JPEG, WebP, or GIF")
    mdir = _media_dir(root)
    mdir.mkdir(parents=True, exist_ok=True)
    name = f"{post_id}.{ext}"
    target = mdir / name
    tmp = target.with_suffix(f".{ext}.tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, target)
    return name


def read_moment_media(filename: str, root: Path | None = None) -> tuple[bytes, str] | None:
    clean = str(filename or "").strip()
    m = _MEDIA_NAME_RE.fullmatch(clean)
    if not m:
        return None
    ext = m.group(1).lower()
    path = _media_dir(root) / clean
    if not path.is_file() or path.is_symlink():
        return None
    mime = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
    }[ext]
    return path.read_bytes(), mime


def list_moments(root: Path | None = None) -> dict[str, Any]:
    with _LOCK:
        store = _read_store(root)
        posts = sorted(
            (p for p in store["posts"] if isinstance(p, dict) and p.get("id")),
            key=lambda p: float(p.get("created_at") or 0.0),
            reverse=True,
        )
        return {
            "posts": posts,
            "read_watermarks": dict(store["read_watermarks"]),
        }


def create_post(
    *,
    author_id: str,
    author_name: str,
    author_kind: str = "owner",
    text: str = "",
    image_b64: str = "",
    location: str = "",
    root: Path | None = None,
) -> dict[str, Any]:
    clean_text = str(text or "").strip()[:2000]
    clean_loc = str(location or "").strip()[:80]
    has_img = bool(str(image_b64 or "").strip())
    if not clean_text and not has_img:
        raise ValueError("moment text or image is required")
    post_id = f"mom-{uuid.uuid4().hex[:12]}"
    media_file = _save_moment_image(image_b64, post_id, root=root) if has_img else ""
    post = {
        "id": post_id,
        "author_id": str(author_id or "owner").strip()[:64] or "owner",
        "author_name": str(author_name or "Owner").strip()[:80] or "Owner",
        "author_kind": "agent" if author_kind == "agent" else "owner",
        "text": clean_text,
        "media": media_file,
        "location": clean_loc,
        "created_at": round(time.time(), 3),
        "likes": [],
        "comments": [],
    }
    with _LOCK:
        store = _read_store(root)
        posts = [post, *store["posts"]][:_MAX_POSTS]
        store["posts"] = posts
        _write_store(store, root=root)
    return post


def toggle_like(*, post_id: str, actor_id: str = "owner", actor_name: str = "", root: Path | None = None) -> dict[str, Any]:
    pid = str(post_id or "").strip()
    aid = str(actor_id or "owner").strip()[:64] or "owner"
    aname = str(actor_name or aid).strip()[:80] or aid
    with _LOCK:
        store = _read_store(root)
        target = next((p for p in store["posts"] if p.get("id") == pid), None)
        if target is None:
            raise KeyError(f"moment {pid!r} not found")
        likes = list(target.get("likes") or [])
        existing_idx = next(
            (i for i, item in enumerate(likes) if (item.get("id") if isinstance(item, dict) else item) == aid),
            None,
        )
        if existing_idx is not None:
            likes.pop(existing_idx)
            liked = False
        else:
            likes.append({"id": aid, "name": aname})
            liked = True
        target["likes"] = likes
        _write_store(store, root=root)
        return {"post": target, "liked": liked}


def add_comment(
    *,
    post_id: str,
    author_id: str = "owner",
    author_name: str = "Owner",
    text: str = "",
    reply_to_name: str = "",
    root: Path | None = None,
) -> dict[str, Any]:
    pid = str(post_id or "").strip()
    clean_text = str(text or "").strip()[:1000]
    if not clean_text:
        raise ValueError("comment text is required")
    comment = {
        "id": f"cmt-{uuid.uuid4().hex[:10]}",
        "author_id": str(author_id or "owner").strip()[:64] or "owner",
        "author_name": str(author_name or "Owner").strip()[:80] or "Owner",
        "reply_to_name": str(reply_to_name or "").strip()[:80],
        "text": clean_text,
        "created_at": round(time.time(), 3),
    }
    with _LOCK:
        store = _read_store(root)
        target = next((p for p in store["posts"] if p.get("id") == pid), None)
        if target is None:
            raise KeyError(f"moment {pid!r} not found")
        comments = list(target.get("comments") or [])
        comments.append(comment)
        target["comments"] = comments[-_MAX_COMMENTS_PER_POST:]
        _write_store(store, root=root)
        return {"post": target, "comment": comment}


def delete_post(*, post_id: str, root: Path | None = None) -> dict[str, Any]:
    pid = str(post_id or "").strip()
    with _LOCK:
        store = _read_store(root)
        removed = None
        kept = []
        for p in store["posts"]:
            if p.get("id") == pid and removed is None:
                removed = p
            else:
                kept.append(p)
        if removed is None:
            raise KeyError(f"moment {pid!r} not found")
        store["posts"] = kept
        _write_store(store, root=root)
    media = str(removed.get("media") or "").strip()
    if media and _MEDIA_NAME_RE.fullmatch(media):
        (_media_dir(root) / media).unlink(missing_ok=True)
    return {"deleted": pid}


def mark_read(*, author_id: str, moment_id: str, root: Path | None = None) -> dict[str, str]:
    aid = str(author_id or "").strip()[:64]
    mid = str(moment_id or "").strip()[:64]
    if not aid or not mid:
        raise ValueError("author_id and moment_id are required")
    with _LOCK:
        store = _read_store(root)
        store["read_watermarks"][aid] = mid
        _write_store(store, root=root)
        return dict(store["read_watermarks"])

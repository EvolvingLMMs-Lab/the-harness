"""User sticker library (favorites, uploads, auto-favorite on send) and pluggable sticker search.

Zero bundled demo stickers: every sticker in the user's library comes from either:
- sending a sticker from online search (auto-downloaded and saved locally with its search tags),
- uploading a local image/GIF, or
- saving an image/sticker from a chat message.

Online search is served through a pluggable provider layer:
- Built-in keyless open-source index (`getActivity/EmojiPackage` + `zhaoolee/ChineseBQB`, fetched
  via GitHub Git Trees API and cached locally for 7 days, previewed & downloaded through an
  allowlisted HTTPS proxy with disk cache).
- Optional live KLIPY API when `HARNESS_KLIPY_API_KEY` is configured.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from harness import sdk

MAX_STICKER_BYTES = 4 * 1024 * 1024
MAX_INDEX_IMAGE_BYTES = 1500 * 1024
INDEX_TTL_SECONDS = 7 * 24 * 3600
MAX_PREVIEW_CACHE_FILES = 400
STICKER_ID_RE = re.compile(r"^stk_[a-f0-9]{16}$")

ALLOWED_REMOTE_HOSTS: frozenset[str] = frozenset({
    "cdn.jsdelivr.net",
    "raw.githubusercontent.com",
    "static.klipy.com",
    "media.klipy.com",
})

IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
MIME_TO_EXT: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}

OSS_REPOS: tuple[dict[str, str], ...] = (
    {
        "source": "emojipackage",
        "owner": "getActivity",
        "repo": "EmojiPackage",
        "branch": "master",
    },
    {
        "source": "chinesebqb",
        "owner": "zhaoolee",
        "repo": "ChineseBQB",
        "branch": "master",
    },
)

_LIB_LOCK = threading.RLock()
_INDEX_LOCK = threading.RLock()
_PREVIEW_LOCK = threading.RLock()
_MEM_INDEX: dict[str, Any] | None = None


def _stickers_dir(data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else sdk.data()
    return base / "stickers"


def _cache_root(cache_dir: Path | None = None) -> Path:
    base = Path(cache_dir) if cache_dir is not None else sdk.home()
    return base / "stickers"


def detect_image_mime(raw: bytes) -> str | None:
    """Strictly sniff PNG/JPEG/GIF/WebP magic bytes; reject everything else."""
    if not raw or len(raw) < 12:
        return None
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_remote_url(raw_url: str) -> str:
    """Allow only HTTPS URLs pointing at strictly allowlisted sticker CDN hosts."""
    url = str(raw_url or "").strip()
    if not url or len(url) > 2048:
        raise ValueError("invalid sticker url")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        raise ValueError("sticker url must use https")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_REMOTE_HOSTS:
        raise ValueError(f"sticker host {host!r} is not allowed")
    if parsed.username or parsed.password:
        raise ValueError("sticker url must not include credentials")
    return url


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        validate_remote_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _http_get_bytes(url: str, *, timeout: float = 12.0, max_bytes: int = MAX_STICKER_BYTES,
                    allow_api_github: bool = False) -> bytes:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https":
        raise ValueError("url must use https")
    allowed = ALLOWED_REMOTE_HOSTS | ({"api.github.com", "api.klipy.com"} if allow_api_github else set())
    if host not in allowed:
        raise ValueError(f"host {host!r} is not allowed")
    req_headers = {"User-Agent": "the-harness-stickers/1.0"}
    if host == "api.github.com":
        gh_tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
        if gh_tok:
            req_headers["Authorization"] = f"Bearer {gh_tok}"
        req_headers["Accept"] = "application/vnd.github+json"
    req = urllib.request.Request(url, headers=req_headers)
    opener = urllib.request.build_opener(_AllowlistedRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"remote sticker exceeds {max_bytes // (1024 * 1024)} MB limit")
            chunks.append(chunk)
        return b"".join(chunks)


def _clean_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, str):
        parts = [p.strip() for p in re.split(r"[,，;/\s]+", raw_tags) if p.strip()]
    elif isinstance(raw_tags, (list, tuple, set)):
        parts = [str(p).strip() for p in raw_tags if str(p).strip()]
    else:
        parts = []
    seen: set[str] = set()
    out: list[str] = []
    for tag in parts:
        cleaned = tag[:40]
        key = cleaned.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(cleaned)
        if len(out) >= 16:
            break
    return out


def _sticker_public(row: dict[str, Any]) -> dict[str, Any]:
    sid = str(row["id"])
    return {
        "id": sid,
        "title": str(row.get("title") or ""),
        "tags": list(row.get("tags") or []),
        "mime": str(row.get("mime") or "image/webp"),
        "source": str(row.get("source") or "upload"),
        "pinned": bool(row.get("pinned")),
        "use_count": int(row.get("use_count") or 0),
        "last_used_at": float(row.get("last_used_at") or 0.0),
        "created_at": float(row.get("created_at") or 0.0),
        "url": f"/api/app/sticker_media?id={urllib.parse.quote(sid, safe='')}",
    }


def _load_index(folder: Path) -> list[dict[str, Any]]:
    path = folder / "index.json"
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = raw.get("stickers") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and STICKER_ID_RE.match(str(r.get("id") or ""))]


def _save_index(folder: Path, rows: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema": 1, "stickers": rows}, ensure_ascii=False, indent=2)
    sdk.atomic_write(folder / "index.json", payload)


def _match_score(query: str, title: str, tags: list[str], extra: str = "") -> int:
    q = query.strip().lower()
    if not q:
        return 1
    tokens = [t for t in re.split(r"[\s,，/]+", q) if t]
    title_l = title.lower()
    tags_l = " ".join(t.lower() for t in tags)
    hay = f"{title_l} {tags_l} {extra.lower()}".strip()
    if title_l == q:
        return 100
    if q in title_l:
        return 80
    if tokens and all(tok in title_l for tok in tokens):
        return 65
    if q in tags_l:
        return 55
    if q in hay:
        return 45
    if tokens and all(tok in hay for tok in tokens):
        return 35
    return 0


def list_saved(query: str = "", *, data_dir: Path | None = None) -> list[dict[str, Any]]:
    folder = _stickers_dir(data_dir)
    with _LIB_LOCK:
        rows = [r for r in _load_index(folder) if r.get("saved", True)]
    if query.strip():
        scored: list[tuple[int, float, int, dict[str, Any]]] = []
        for r in rows:
            sc = _match_score(query, str(r.get("title") or ""), list(r.get("tags") or []), str(r.get("filename") or ""))
            if sc > 0:
                scored.append((
                    sc + (15 if r.get("pinned") else 0),
                    float(r.get("last_used_at") or 0.0),
                    int(r.get("use_count") or 0),
                    r,
                ))
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [_sticker_public(item[3]) for item in scored]
    rows.sort(
        key=lambda r: (
            1 if r.get("pinned") else 0,
            float(r.get("last_used_at") or 0.0),
            int(r.get("use_count") or 0),
            float(r.get("created_at") or 0.0),
        ),
        reverse=True,
    )
    return [_sticker_public(r) for r in rows]


def get_meta(sticker_id: str, *, data_dir: Path | None = None) -> dict[str, Any] | None:
    sid = str(sticker_id or "").strip()
    if not STICKER_ID_RE.match(sid):
        return None
    folder = _stickers_dir(data_dir)
    with _LIB_LOCK:
        for row in _load_index(folder):
            if row.get("id") == sid:
                return dict(row)
    return None


def describe_sticker(sticker_id: str, *, data_dir: Path | None = None) -> str:
    """Short human-readable label for AI partners receiving a sticker message."""
    meta = get_meta(sticker_id, data_dir=data_dir)
    if not meta:
        return ""
    title = str(meta.get("title") or "").strip()
    tags = [str(t).strip() for t in (meta.get("tags") or []) if str(t).strip()]
    parts: list[str] = []
    if title:
        parts.append(title)
    for tag in tags:
        if tag.lower() not in (p.lower() for p in parts):
            parts.append(tag)
        if len(parts) >= 3:
            break
    return " / ".join(parts)


def read_local_media(sticker_id: str, *, data_dir: Path | None = None) -> tuple[bytes, str] | None:
    sid = str(sticker_id or "").strip()
    if not STICKER_ID_RE.match(sid):
        return None
    folder = _stickers_dir(data_dir)
    with _LIB_LOCK:
        meta = next((r for r in _load_index(folder) if r.get("id") == sid), None)
    if meta is not None:
        fname = str(meta.get("filename") or "")
        if fname and "/" not in fname and "\\" not in fname:
            path = folder / fname
            if path.is_file() and not path.is_symlink():
                raw = path.read_bytes()
                mime = str(meta.get("mime") or detect_image_mime(raw) or "image/webp")
                return raw, mime
    for mime, ext in MIME_TO_EXT.items():
        path = folder / f"{sid}{ext}"
        if path.is_file() and not path.is_symlink():
            return path.read_bytes(), mime
    return None


def save_bytes(
    raw: bytes,
    *,
    title: str = "",
    tags: Any = (),
    source: str = "upload",
    source_url: str = "",
    mark_used: bool = False,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    if not raw:
        raise ValueError("empty sticker payload")
    if len(raw) > MAX_STICKER_BYTES:
        raise ValueError(f"sticker exceeds {MAX_STICKER_BYTES // (1024 * 1024)} MB limit")
    mime = detect_image_mime(raw)
    if mime is None:
        raise ValueError("unsupported sticker image format (only PNG, JPG, GIF, WebP)")
    ext = MIME_TO_EXT[mime]
    digest = hashlib.sha256(raw).hexdigest()
    sid = f"stk_{digest[:16]}"
    filename = f"{sid}{ext}"
    folder = _stickers_dir(data_dir)
    clean_title = str(title or "").strip()[:80]
    new_tags = _clean_tags(tags)
    now = time.time()

    with _LIB_LOCK:
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / filename
        if not dest.is_file():
            tmp = folder / f".{filename}.{os.getpid()}.tmp"
            tmp.write_bytes(raw)
            tmp.replace(dest)
        rows = _load_index(folder)
        existing = next((r for r in rows if r.get("id") == sid), None)
        if existing is not None:
            existing["saved"] = True
            existing["filename"] = filename
            existing["mime"] = mime
            if clean_title and not existing.get("title"):
                existing["title"] = clean_title
            if new_tags:
                existing["tags"] = _clean_tags([*(existing.get("tags") or []), *new_tags])
            if source_url and not existing.get("source_url"):
                existing["source_url"] = source_url[:1024]
            if mark_used:
                existing["use_count"] = int(existing.get("use_count") or 0) + 1
                existing["last_used_at"] = now
            row = existing
        else:
            row = {
                "id": sid,
                "filename": filename,
                "mime": mime,
                "title": clean_title,
                "tags": new_tags,
                "source": str(source or "upload")[:40],
                "source_url": str(source_url or "")[:1024],
                "saved": True,
                "pinned": False,
                "use_count": 1 if mark_used else 0,
                "last_used_at": now if mark_used else 0.0,
                "created_at": now,
            }
            rows.append(row)
        _save_index(folder, rows)
        return _sticker_public(row)


def save_base64(
    data: str,
    *,
    filename: str = "",
    title: str = "",
    tags: Any = (),
    source: str = "upload",
    mark_used: bool = False,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    raw_str = str(data or "").strip()
    if raw_str.startswith("data:"):
        comma = raw_str.find(",")
        if comma == -1:
            raise ValueError("invalid data url")
        raw_str = raw_str[comma + 1 :]
    try:
        raw = base64.b64decode(raw_str, validate=True)
    except Exception as exc:
        raise ValueError("invalid base64 image data") from exc
    inferred_title = title or (Path(filename).stem if filename else "")
    inferred_tags = list(_clean_tags(tags))
    if inferred_title and inferred_title not in inferred_tags:
        inferred_tags.append(inferred_title)
    return save_bytes(
        raw,
        title=inferred_title,
        tags=inferred_tags,
        source=source,
        mark_used=mark_used,
        data_dir=data_dir,
    )


def mark_used(sticker_id: str, *, data_dir: Path | None = None) -> dict[str, Any] | None:
    sid = str(sticker_id or "").strip()
    if not STICKER_ID_RE.match(sid):
        return None
    folder = _stickers_dir(data_dir)
    with _LIB_LOCK:
        rows = _load_index(folder)
        row = next((r for r in rows if r.get("id") == sid), None)
        if row is None:
            return None
        row["saved"] = True
        row["use_count"] = int(row.get("use_count") or 0) + 1
        row["last_used_at"] = time.time()
        _save_index(folder, rows)
        return _sticker_public(row)


def set_pinned(sticker_id: str, pinned: bool | None = None, *, data_dir: Path | None = None) -> dict[str, Any] | None:
    sid = str(sticker_id or "").strip()
    if not STICKER_ID_RE.match(sid):
        return None
    folder = _stickers_dir(data_dir)
    with _LIB_LOCK:
        rows = _load_index(folder)
        row = next((r for r in rows if r.get("id") == sid), None)
        if row is None:
            return None
        row["pinned"] = (not bool(row.get("pinned"))) if pinned is None else bool(pinned)
        _save_index(folder, rows)
        return _sticker_public(row)


def remove_favorite(sticker_id: str, *, data_dir: Path | None = None) -> bool:
    """Hide sticker from the user's favorites picker while keeping its file intact for chat history."""
    sid = str(sticker_id or "").strip()
    if not STICKER_ID_RE.match(sid):
        return False
    folder = _stickers_dir(data_dir)
    with _LIB_LOCK:
        rows = _load_index(folder)
        row = next((r for r in rows if r.get("id") == sid), None)
        if row is None:
            return False
        row["saved"] = False
        row["pinned"] = False
        _save_index(folder, rows)
        return True


def _prune_preview_cache(previews_dir: Path) -> None:
    try:
        files = [p for p in previews_dir.iterdir() if p.is_file() and not p.name.startswith(".")]
    except OSError:
        return
    if len(files) <= MAX_PREVIEW_CACHE_FILES:
        return
    files.sort(key=lambda p: p.stat().st_mtime)
    for victim in files[: len(files) - MAX_PREVIEW_CACHE_FILES]:
        try:
            victim.unlink(missing_ok=True)
        except OSError:
            pass


def read_remote_preview(
    url: str,
    *,
    fallback_url: str = "",
    cache_dir: Path | None = None,
) -> tuple[bytes, str]:
    clean_url = validate_remote_url(url)
    clean_fallback = validate_remote_url(fallback_url) if fallback_url else ""
    key = hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:24]
    previews_dir = _cache_root(cache_dir) / "previews"

    with _PREVIEW_LOCK:
        if previews_dir.is_dir():
            for mime, ext in MIME_TO_EXT.items():
                cached = previews_dir / f"{key}{ext}"
                if cached.is_file():
                    return cached.read_bytes(), mime

    last_err: Exception | None = None
    raw: bytes | None = None
    for candidate in ([clean_url] + ([clean_fallback] if clean_fallback and clean_fallback != clean_url else [])):
        try:
            raw = _http_get_bytes(candidate, timeout=10.0, max_bytes=MAX_STICKER_BYTES)
            break
        except Exception as exc:
            last_err = exc
    if raw is None:
        raise ValueError(f"failed to fetch sticker preview: {last_err}")

    mime = detect_image_mime(raw)
    if mime is None:
        raise ValueError("remote sticker is not a supported image")
    ext = MIME_TO_EXT[mime]

    with _PREVIEW_LOCK:
        previews_dir.mkdir(parents=True, exist_ok=True)
        dest = previews_dir / f"{key}{ext}"
        if not dest.is_file():
            tmp = previews_dir / f".{key}.{os.getpid()}.tmp"
            tmp.write_bytes(raw)
            tmp.replace(dest)
            _prune_preview_cache(previews_dir)
    return raw, mime


def save_remote(
    url: str,
    *,
    fallback_url: str = "",
    title: str = "",
    tags: Any = (),
    source: str = "remote",
    mark_used: bool = True,
    data_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    clean_url = validate_remote_url(url)
    raw, _mime = read_remote_preview(clean_url, fallback_url=fallback_url, cache_dir=cache_dir)
    return save_bytes(
        raw,
        title=title,
        tags=tags,
        source=source,
        source_url=clean_url,
        mark_used=mark_used,
        data_dir=data_dir,
    )


def _clean_category_name(folder_name: str) -> str:
    text = re.sub(r"^\d+", "", folder_name).strip()
    text = re.sub(r"BQB$", "", text, flags=re.IGNORECASE).strip()
    text = text.replace("_", " ").strip()
    return text


def _clean_item_title(rel_path: str) -> tuple[str, str]:
    parts = rel_path.split("/")
    category = _clean_category_name(parts[0]) if len(parts) > 1 else ""
    stem = Path(parts[-1]).stem
    # Strip hex-like noise or numeric prefixes in ChineseBQB filenames
    cleaned_stem = re.sub(r"^[a-zA-Z]*\d+[-_\s]+", "", stem).strip()
    if re.fullmatch(r"[0-9a-fA-F]{16,}", cleaned_stem) or re.fullmatch(r"\d+", cleaned_stem):
        cleaned_stem = ""
    title = cleaned_stem or category or stem
    return title[:60], category[:60]


def _build_oss_entries_from_tree(repo_cfg: dict[str, str], tree_payload: dict[str, Any]) -> list[dict[str, str]]:
    source = repo_cfg["source"]
    entries: list[dict[str, str]] = []
    for node in tree_payload.get("tree") or ():
        if node.get("type") != "blob":
            continue
        size = int(node.get("size") or 0)
        if size > MAX_INDEX_IMAGE_BYTES:
            continue
        rel = str(node.get("path") or "")
        ext = Path(rel).suffix.lower()
        if ext not in IMAGE_EXTS:
            continue
        title, category = _clean_item_title(rel)
        search_text = f"{title} {category} {Path(rel).stem}".strip()
        entries.append({
            "s": source,
            "p": rel,
            "t": title,
            "c": category,
            "k": search_text.lower(),
        })
    return entries


def _load_oss_index(*, cache_dir: Path | None = None, force_refresh: bool = False) -> tuple[list[dict[str, str]], str | None]:
    global _MEM_INDEX
    cache_path = _cache_root(cache_dir) / "oss_index.json"
    now = time.time()

    with _INDEX_LOCK:
        if not force_refresh and _MEM_INDEX is not None and _MEM_INDEX.get("path") == str(cache_path):
            if now - float(_MEM_INDEX.get("fetched_at") or 0) < INDEX_TTL_SECONDS:
                return _MEM_INDEX["entries"], None

        stale_entries: list[dict[str, str]] = []
        if cache_path.is_file():
            try:
                disk = json.loads(cache_path.read_text(encoding="utf-8"))
                fetched_at = float(disk.get("fetched_at") or 0)
                entries = disk.get("entries") or []
                if isinstance(entries, list) and entries:
                    stale_entries = entries
                    if not force_refresh and (now - fetched_at) < INDEX_TTL_SECONDS:
                        _MEM_INDEX = {"path": str(cache_path), "fetched_at": fetched_at, "entries": entries}
                        return entries, None
            except (OSError, ValueError):
                pass

    all_entries: list[dict[str, str]] = []
    errors: list[str] = []
    for cfg in OSS_REPOS:
        api_url = f"https://api.github.com/repos/{cfg['owner']}/{cfg['repo']}/git/trees/{cfg['branch']}?recursive=1"
        try:
            raw = _http_get_bytes(api_url, timeout=15.0, max_bytes=8 * 1024 * 1024, allow_api_github=True)
            payload = json.loads(raw.decode("utf-8"))
            all_entries.extend(_build_oss_entries_from_tree(cfg, payload))
        except Exception as exc:
            errors.append(f"{cfg['source']}: {exc}")

    if all_entries:
        with _INDEX_LOCK:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            sdk.atomic_write(
                cache_path,
                json.dumps({"schema": 1, "fetched_at": now, "entries": all_entries}, ensure_ascii=False),
            )
            _MEM_INDEX = {"path": str(cache_path), "fetched_at": now, "entries": all_entries}
        return all_entries, None

    if stale_entries:
        return stale_entries, None
    return [], "; ".join(errors) or "sticker index unavailable"


def _repo_for_source(source: str) -> dict[str, str] | None:
    for cfg in OSS_REPOS:
        if cfg["source"] == source:
            return cfg
    return None


def _search_oss_index(query: str, *, limit: int = 24, cache_dir: Path | None = None) -> tuple[list[dict[str, Any]], str | None]:
    q = query.strip().lower()
    if not q:
        return [], None
    entries, err = _load_oss_index(cache_dir=cache_dir)
    if not entries:
        return [], err

    tokens = [t for t in re.split(r"[\s,，/]+", q) if t]
    scored: list[tuple[int, int, dict[str, str]]] = []
    for entry in entries:
        title_l = entry["t"].lower()
        cat_l = entry["c"].lower()
        hay = entry["k"]
        score = 0
        if title_l == q:
            score = 100
        elif q in title_l:
            score = 80
        elif tokens and all(tok in title_l for tok in tokens):
            score = 65
        elif q in cat_l:
            score = 50
        elif q in hay:
            score = 45
        elif tokens and all(tok in hay for tok in tokens):
            score = 35
        if score <= 0:
            continue
        is_gif = 1 if entry["p"].lower().endswith((".gif", ".webp")) else 0
        scored.append((score, is_gif, entry))

    scored.sort(key=lambda item: (item[0], item[1], item[2]["s"] == "emojipackage"), reverse=True)
    results: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for _score, _gif, entry in scored:
        key = f"{entry['s']}:{entry['p']}"
        if key in seen_paths:
            continue
        seen_paths.add(key)
        cfg = _repo_for_source(entry["s"])
        if cfg is None:
            continue
        quoted_path = urllib.parse.quote(entry["p"], safe="/")
        cdn_url = f"https://cdn.jsdelivr.net/gh/{cfg['owner']}/{cfg['repo']}@{cfg['branch']}/{quoted_path}"
        raw_url = f"https://raw.githubusercontent.com/{cfg['owner']}/{cfg['repo']}/{cfg['branch']}/{quoted_path}"
        preview_url = (
            "/api/app/sticker_media?preview="
            + urllib.parse.quote(cdn_url, safe="")
            + "&fallback="
            + urllib.parse.quote(raw_url, safe="")
        )
        tags = _clean_tags([entry["c"], entry["t"], query.strip()])
        results.append({
            "remote_id": hashlib.sha256(key.encode("utf-8")).hexdigest()[:16],
            "title": entry["t"],
            "tags": tags,
            "source": entry["s"],
            "url": cdn_url,
            "fallback_url": raw_url,
            "preview_url": preview_url,
        })
        if len(results) >= limit:
            break
    return results, None


def _search_klipy(query: str, *, limit: int = 12) -> list[dict[str, Any]]:
    api_key = str(os.environ.get("HARNESS_KLIPY_API_KEY") or "").strip()
    if not api_key:
        return []
    q = urllib.parse.quote(query.strip())
    url = f"https://api.klipy.com/api/v1/{urllib.parse.quote(api_key, safe='')}/stickers/search?q={q}&per_page={min(limit, 24)}&locale=zh_CN"
    try:
        raw = _http_get_bytes(url, timeout=8.0, max_bytes=2 * 1024 * 1024, allow_api_github=True)
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return []
    items = (payload.get("data") or {}).get("data") if isinstance(payload.get("data"), dict) else payload.get("data")
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        files = item.get("file") or {}
        chosen_url = ""
        for size_key in ("sm", "md", "xs", "hd"):
            bucket = files.get(size_key) if isinstance(files, dict) else None
            if not isinstance(bucket, dict):
                continue
            for fmt in ("webp", "gif", "png", "jpg"):
                candidate = (bucket.get(fmt) or {}).get("url") if isinstance(bucket.get(fmt), dict) else ""
                if candidate:
                    try:
                        chosen_url = validate_remote_url(candidate)
                        break
                    except ValueError:
                        continue
            if chosen_url:
                break
        if not chosen_url:
            continue
        title = str(item.get("title") or query).strip()[:60]
        preview_url = "/api/app/sticker_media?preview=" + urllib.parse.quote(chosen_url, safe="")
        out.append({
            "remote_id": f"klipy_{item.get('id') or hashlib.sha256(chosen_url.encode()).hexdigest()[:12]}",
            "title": title,
            "tags": _clean_tags([title, query.strip()]),
            "source": "klipy",
            "url": chosen_url,
            "fallback_url": "",
            "preview_url": preview_url,
        })
        if len(out) >= limit:
            break
    return out


def search(
    query: str,
    *,
    limit: int = 24,
    online: bool = True,
    data_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    clean_q = str(query or "").strip()
    cap = max(1, min(int(limit or 24), 48))
    local_hits = list_saved(clean_q, data_dir=data_dir)
    remote_hits: list[dict[str, Any]] = []
    error: str | None = None
    if clean_q and online:
        oss_hits, err = _search_oss_index(clean_q, limit=cap, cache_dir=cache_dir)
        remote_hits.extend(oss_hits)
        if err:
            error = err
        if len(remote_hits) < cap:
            klipy_hits = _search_klipy(clean_q, limit=cap - len(remote_hits))
            remote_hits.extend(klipy_hits)
    providers = ["emojipackage", "chinesebqb"]
    if str(os.environ.get("HARNESS_KLIPY_API_KEY") or "").strip():
        providers.append("klipy")
    return {
        "query": clean_q,
        "local": local_hits,
        "remote": remote_hits,
        "providers": providers,
        **({"error": error} if error and not remote_hits else {}),
    }

"""Run evidence: immutable payloads and a small append-only index, independent of cell replies."""

import hashlib
import html as _html
import json
from pathlib import Path
import re
import threading
import time

# Single source of truth for chat-scoped artifacts (Markdown docs, interactive HTML widgets,
# safe static images, and inline videos) shared across agent host tools, desktop app HTTP API, TUI, and CLI.
CHAT_IMAGE_ARTIFACT_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
CHAT_VIDEO_ARTIFACT_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".ogv": "video/ogg",
    ".mov": "video/quicktime",
}
CHAT_ARTIFACT_TYPES: dict[str, str] = {
    ".md": "text/markdown",
    ".html": "text/html",
    **CHAT_IMAGE_ARTIFACT_TYPES,
    **CHAT_VIDEO_ARTIFACT_TYPES,
}
CHAT_ARTIFACT_DISPLAYS: tuple[str, ...] = ("card", "inline")
CHAT_ARTIFACT_MAX_BYTES: int = 512 * 1024
CHAT_IMAGE_MAX_BYTES: int = 10 * 1024 * 1024
CHAT_VIDEO_MAX_BYTES: int = 50 * 1024 * 1024

_HTML_TITLE_RE = re.compile(r"<title[^>]*>([\s\S]*?)</title>", re.IGNORECASE)
_HTML_HEADING_RE = re.compile(r"<h[12][^>]*>([\s\S]*?)</h[12]>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SVG_UNSAFE_RE = re.compile(
    r"<\s*script\b|javascript\s*:|\bon[a-z]+\s*=|<\s*foreignobject\b",
    re.IGNORECASE,
)


def is_image_artifact_mime(mime: str | None) -> bool:
    """True when `mime` is one of the supported static image artifact MIME types."""
    return str(mime or "").lower() in CHAT_IMAGE_ARTIFACT_TYPES.values()


def is_video_artifact_mime(mime: str | None) -> bool:
    """True when `mime` is one of the supported inline video artifact MIME types."""
    return str(mime or "").lower() in CHAT_VIDEO_ARTIFACT_TYPES.values()


def validate_video_artifact_bytes(raw: bytes, mime: str) -> None:
    """Validate magic bytes (MP4/MOV ISO-BMFF, WebM EBML, OGG) and enforce size bounds."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValueError("video artifact is empty")
    if len(raw) > CHAT_VIDEO_MAX_BYTES:
        raise ValueError(f"video artifact exceeds maximum size of {CHAT_VIDEO_MAX_BYTES} bytes")
    m = str(mime or "").lower()
    if m in ("video/mp4", "video/quicktime"):
        if len(raw) < 12 or (raw[4:8] not in (b"ftyp", b"moov", b"mdat", b"wide", b"free") and b"ftyp" not in raw[:32]):
            raise ValueError("file content does not match MP4/MOV signature")
    elif m == "video/webm":
        if not raw.startswith(b"\x1a\x45\xdf\xa3"):
            raise ValueError("file content does not match WebM signature")
    elif m == "video/ogg":
        if not raw.startswith(b"OggS"):
            raise ValueError("file content does not match Ogg video signature")
    else:
        raise ValueError(f"unsupported video artifact MIME type: {mime}")


def validate_image_artifact_bytes(raw: bytes, mime: str) -> None:
    """Validate magic bytes (PNG/JPEG/WEBP) or static safe SVG content and enforce size bounds."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValueError("image artifact is empty")
    if len(raw) > CHAT_IMAGE_MAX_BYTES:
        raise ValueError(f"image artifact exceeds maximum size of {CHAT_IMAGE_MAX_BYTES} bytes")
    m = str(mime or "").lower()
    if m == "image/png":
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("file content does not match PNG signature")
    elif m == "image/jpeg":
        if not raw.startswith(b"\xff\xd8\xff"):
            raise ValueError("file content does not match JPEG signature")
    elif m == "image/webp":
        if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
            raise ValueError("file content does not match WEBP signature")
    elif m == "image/svg+xml":
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("SVG artifact must be valid UTF-8") from exc
        if "<svg" not in text.lower():
            raise ValueError("SVG artifact must contain an <svg> root element")
        if _SVG_UNSAFE_RE.search(text):
            raise ValueError("SVG artifact contains disallowed active content (script/event handler)")
    else:
        raise ValueError(f"unsupported image artifact MIME type: {mime}")


def is_valid_chat_artifact_name(name: str) -> bool:
    """True when `name` is a plain filename (no separators/traversal) with a supported artifact suffix."""
    raw = str(name or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        return False
    return Path(raw).suffix.lower() in CHAT_ARTIFACT_TYPES


def chat_artifact_mime(name: str) -> str:
    """Return the canonical MIME type for a chat artifact filename."""
    ext = Path(str(name or "").strip()).suffix.lower()
    mime = CHAT_ARTIFACT_TYPES.get(ext)
    if mime is None:
        raise ValueError("artifact name must end with .md, .html, .png, .jpg, .jpeg, .webp, .svg, .mp4, .webm, .ogv, or .mov")
    return mime


def normalize_chat_artifact_name(raw_name: str | None, *, default: str = "implementation_plan.md") -> tuple[str, str]:
    """Validate and normalize a chat artifact filename, returning `(safe_name, mime)`."""
    raw = str(raw_name or default).strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        raise ValueError("artifact name must be a plain filename without path separators")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._") or Path(default).stem
    ext = Path(safe).suffix.lower()
    if ext == ".htm":
        safe = safe[:-4] + ".html"
        ext = ".html"
    elif not ext:
        safe += ".md"
        ext = ".md"
    mime = CHAT_ARTIFACT_TYPES.get(ext)
    if mime is None:
        raise ValueError("artifact name must end with .md, .html, .png, .jpg, .jpeg, .webp, .svg, .mp4, .webm, .ogv, or .mov")
    return safe, mime


def default_chat_artifact_display(mime: str, requested: str | None = None) -> str:
    """Resolve the display mode (`'inline'` or `'card'`) for a chat artifact."""
    supports_inline = mime == "text/html" or is_image_artifact_mime(mime) or is_video_artifact_mime(mime)
    if requested is None or str(requested).strip() == "":
        return "inline" if supports_inline else "card"
    mode = str(requested).strip().lower()
    if mode not in CHAT_ARTIFACT_DISPLAYS:
        raise ValueError(f"artifact display must be one of {', '.join(CHAT_ARTIFACT_DISPLAYS)}")
    if not supports_inline and mode == "inline":
        return "card"
    return mode


def extract_chat_artifact_title(content: str, mime: str, fallback: str) -> str:
    """Extract a clean short display title from Markdown, HTML, image, or video artifact content."""
    if is_image_artifact_mime(mime) or is_video_artifact_mime(mime):
        stem = Path(str(fallback or "")).stem.replace("_", " ").replace("-", " ").strip()
        return (stem or fallback)[:120]
    text = str(content or "")
    if mime == "text/html":
        for pat in (_HTML_TITLE_RE, _HTML_HEADING_RE):
            m = pat.search(text[:16384])
            if m:
                plain = _html.unescape(_HTML_TAG_RE.sub(" ", m.group(1)))
                plain = " ".join(plain.split()).strip()[:120]
                if plain:
                    return plain
        return fallback
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()[:120]
            if heading:
                return heading
    return fallback


class Evidence:
    """Bounded disk evidence. Repeated payloads share bytes, never mutable target paths.

    A record's reference can be resolved after the controller exits. Exhaustion is an
    explicit error; callers must not retry an action whose result could not be recorded.
    """

    def __init__(self, directory, limit=256 * 1024 * 1024):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.limit = limit
        self.lock = threading.RLock()
        self.used = sum(p.stat().st_size for p in self.directory.iterdir() if p.is_file())

    def reserve(self, size):
        with self.lock:
            if self.used + size > self.limit:
                raise OSError("run evidence limit reached; execution must stop")
            self.used += size

    def record(self, kind, payload, **identity):
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        filename = digest + ".json"
        row = (json.dumps({"kind": kind, "time": time.time(), **identity,
                           "payload": filename}, ensure_ascii=False) + "\n").encode("utf-8")
        with self.lock:
            path = self.directory / filename
            needed = len(row) + (0 if path.exists() else len(raw))
            self.reserve(needed)
            if not path.exists():
                path.write_bytes(raw)
            with (self.directory / "index.jsonl").open("ab") as stream:
                offset = stream.tell()
                stream.write(row)
                stream.flush()
        return {"path": str(path), "sha256": digest, "index_offset": offset}

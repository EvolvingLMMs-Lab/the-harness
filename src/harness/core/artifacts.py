"""Run evidence: immutable payloads and a small append-only index, independent of cell replies."""

import hashlib
import html as _html
import json
from pathlib import Path
import re
import threading
import time

# Single source of truth for chat-scoped artifacts (Markdown docs and interactive HTML widgets)
# shared across agent host tools, desktop app HTTP API, TUI, and CLI.
CHAT_ARTIFACT_TYPES: dict[str, str] = {
    ".md": "text/markdown",
    ".html": "text/html",
}
CHAT_ARTIFACT_DISPLAYS: tuple[str, ...] = ("card", "inline")
CHAT_ARTIFACT_MAX_BYTES: int = 512 * 1024

_HTML_TITLE_RE = re.compile(r"<title[^>]*>([\s\S]*?)</title>", re.IGNORECASE)
_HTML_HEADING_RE = re.compile(r"<h[12][^>]*>([\s\S]*?)</h[12]>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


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
        raise ValueError("artifact name must end with .md or .html")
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
        raise ValueError("artifact name must end with .md or .html")
    return safe, mime


def default_chat_artifact_display(mime: str, requested: str | None = None) -> str:
    """Resolve the display mode (`'inline'` or `'card'`) for a chat artifact."""
    if requested is None or str(requested).strip() == "":
        return "inline" if mime == "text/html" else "card"
    mode = str(requested).strip().lower()
    if mode not in CHAT_ARTIFACT_DISPLAYS:
        raise ValueError(f"artifact display must be one of {', '.join(CHAT_ARTIFACT_DISPLAYS)}")
    if mime != "text/html" and mode == "inline":
        return "card"
    return mode


def extract_chat_artifact_title(content: str, mime: str, fallback: str) -> str:
    """Extract a clean short display title from Markdown or HTML artifact content."""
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

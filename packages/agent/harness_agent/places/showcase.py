"""Zero-domain-prior passive Showcase for an identity's creations.

Stores any creation an identity chooses to exhibit (Markdown essay/notes, interactive
HTML widget, SVG/PNG/JPEG artwork, data visualization, plain text, or a copy of any
workspace file) under `<identity>/showcase/` without ever spamming the chat stream.
Consumed identically across Desktop GUI, Terminal TUI, CLI, and agent `life.showcase(...)`.
"""
from __future__ import annotations

import mimetypes
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from harness_agent.memory.state import read, save

MAX_ITEM_BYTES = 10 * 1024 * 1024
MAX_ITEMS = 120
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _kind_for_mime(mime: str, filename: str) -> str:
    low = str(mime or "").lower()
    ext = Path(filename).suffix.lower()
    if low == "text/html" or ext in (".html", ".htm"):
        return "html"
    if low == "text/markdown" or ext in (".md", ".markdown"):
        return "markdown"
    if low.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
        return "image"
    if low.startswith("text/") or low in ("application/json",) or ext in (".txt", ".json", ".py", ".js", ".css", ".csv"):
        return "text"
    return "file"


def _safe_filename(name: str, default: str = "piece.md") -> str:
    leaf = Path(str(name or default)).name.strip()
    clean = _SAFE_NAME_RE.sub("_", leaf).strip("._")
    if not clean:
        clean = default
    if "." not in clean:
        clean += ".md"
    return clean[:120]


class Showcase:
    """Passive exhibition shelf under `<identity>/showcase/`."""

    def __init__(self, identity, *, clock=time.time):
        self.identity = identity
        self.root = identity.directory / "showcase"
        self.items_dir = self.root / "items"
        self.index_path = self.root / "index.json"
        self.clock = clock
        self._lock = threading.RLock()

    def _load(self) -> list[dict[str, Any]]:
        rows = read(self.index_path, [])
        return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []

    def _save(self, rows: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        save(self.index_path, rows[-MAX_ITEMS:])

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._load()
        rows.sort(key=lambda r: -float(r.get("updated") or r.get("created") or 0.0))
        return [dict(r) for r in rows]

    def publish(
        self,
        *,
        title: str,
        summary: str = "",
        content: str | bytes | None = None,
        path: str | Path | None = None,
        name: str | None = None,
        item_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        clean_title = " ".join(str(title or "").split()).strip()[:160]
        if not clean_title:
            raise ValueError("showcase item needs a title")
        clean_summary = " ".join(str(summary or "").split()).strip()[:400]

        blob: bytes | None = None
        filename = ""
        if path is not None and str(path).strip():
            src = Path(str(path)).expanduser()
            if not src.is_absolute():
                src = self.identity.workspace_dir() / src
            src = src.resolve()
            if not src.is_file():
                raise ValueError(f"showcase source file not found: {src}")
            if src.stat().st_size > MAX_ITEM_BYTES:
                raise ValueError("showcase file exceeds 10 MB limit")
            blob = src.read_bytes()
            filename = _safe_filename(name or src.name)
        elif content is not None:
            blob = content if isinstance(content, bytes) else str(content).encode("utf-8")
            if len(blob) > MAX_ITEM_BYTES:
                raise ValueError("showcase content exceeds 10 MB limit")
            filename = _safe_filename(name or f"{clean_title[:40]}.md")
        else:
            raise ValueError("showcase publish needs either content or a workspace file path")

        guessed, _ = mimetypes.guess_type(filename)
        if filename.lower().endswith(".md"):
            mime = "text/markdown"
        elif filename.lower().endswith(".svg"):
            mime = "image/svg+xml"
        else:
            mime = guessed or "text/plain"
        kind = _kind_for_mime(mime, filename)
        preview = ""
        if kind in ("markdown", "text"):
            preview = " ".join(blob.decode("utf-8", errors="replace").split())[:220]

        now_ts = self.clock()
        with self._lock:
            self.items_dir.mkdir(parents=True, exist_ok=True)
            rows = self._load()
            existing = next((r for r in rows if item_id and r.get("id") == item_id), None)
            sid = existing["id"] if existing else ("s" + uuid.uuid4().hex[:10])
            stored_file = f"{sid}-{filename}"
            dest = self.items_dir / stored_file
            if existing and existing.get("file") and existing["file"] != stored_file:
                old = self.items_dir / str(existing["file"])
                if old.is_file():
                    try:
                        old.unlink()
                    except OSError:
                        pass
            dest.write_bytes(blob)
            clean_tags = [str(t).strip()[:32] for t in (tags or ()) if str(t).strip()][:8]
            row = {
                "id": sid,
                "title": clean_title,
                "summary": clean_summary,
                "name": filename,
                "file": stored_file,
                "mime": mime,
                "kind": kind,
                "size": len(blob),
                "preview": preview,
                "tags": clean_tags,
                "created": float(existing["created"]) if existing else now_ts,
                "updated": now_ts,
            }
            rows = [r for r in rows if r.get("id") != sid]
            rows.append(row)
            self._save(rows)
            return dict(row)

    def read_item(self, item_id: str) -> dict[str, Any]:
        target = str(item_id or "").strip()
        with self._lock:
            rows = self._load()
            row = next((r for r in rows if r.get("id") == target), None)
        if row is None:
            raise ValueError(f"no showcase item {target!r}")
        file_path = self.items_dir / str(row["file"])
        if not file_path.is_file():
            raise ValueError(f"showcase file missing for {target!r}")
        out = dict(row)
        if row.get("kind") in ("markdown", "html", "text") or row.get("mime") == "image/svg+xml":
            out["content"] = file_path.read_text(encoding="utf-8", errors="replace")
        else:
            import base64

            out["content_b64"] = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return out

    def file_path(self, item_id: str) -> tuple[dict[str, Any], Path]:
        target = str(item_id or "").strip()
        with self._lock:
            row = next((r for r in self._load() if r.get("id") == target), None)
        if row is None:
            raise ValueError(f"no showcase item {target!r}")
        path = self.items_dir / str(row["file"])
        if not path.is_file():
            raise ValueError(f"showcase file missing for {target!r}")
        return dict(row), path

    def remove(self, item_id: str) -> dict[str, Any]:
        target = str(item_id or "").strip()
        with self._lock:
            rows = self._load()
            found = next((r for r in rows if r.get("id") == target), None)
            if found is None:
                raise ValueError(f"no showcase item {target!r}")
            kept = [r for r in rows if r.get("id") != target]
            self._save(kept)
            file_path = self.items_dir / str(found.get("file") or "")
            if file_path.is_file():
                try:
                    file_path.unlink()
                except OSError:
                    pass
            return {"removed": target}

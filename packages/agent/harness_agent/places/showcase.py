"""The showcase that all participants of this host share: the works they published and the comments on them.

It is outside every world and has nothing to do with any. Each agent has in its own world what reached it of this
(`harness_agent.app.showcase`); how it gets there and back is `harness_agent.runtime.world_showcase`.

A work or a comment has an id of its own and the account of the participant it is from. A work has the content itself and not
where it is, because no other world has a way to it. What happened is listed in order, so that who was away can ask what came
after what it knows. Only the last content of a work is kept, and none once it was removed.
"""

from __future__ import annotations

import mimetypes
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from harness_agent.app.showcase import COMMENT, REMOVE, WORK
from harness_agent.world.programs import outgoing_text, outgoing_value

LARGEST = 2 * 1024 * 1024  # bytes of a work, or of a comment, with all that is said of it. This is the only limit there is
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS things (
    id TEXT PRIMARY KEY, work TEXT, account TEXT NOT NULL, time REAL NOT NULL,
    content TEXT  -- NULL once it was removed
);
CREATE TABLE IF NOT EXISTS happened (number INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, thing TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS showcase (name TEXT NOT NULL);  -- which one the numbers are of
"""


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
    """`name` in letters, digits, `.`, `_` and `-`, of at most 120 characters. The stem and the extension are cleaned
    apart, so that a name of other characters (`风景.png`) keeps the extension that says what the file is."""
    stem, dot, ext = Path(str(name or default)).name.strip().rpartition(".")
    if not dot:
        stem, ext = ext, ""
    ext = _SAFE_NAME_RE.sub("", ext)[:16] or "md"
    stem = _SAFE_NAME_RE.sub("_", stem).strip("._") or Path(default).stem
    return f"{stem[:120 - len(ext) - 1]}.{ext}"


def mime_of(filename: str) -> str:
    low = filename.lower()
    if low.endswith((".md", ".markdown")):
        return "text/markdown"
    if low.endswith(".svg"):
        return "image/svg+xml"
    return mimetypes.guess_type(filename)[0] or "text/plain"


def body_from(data: bytes, filename: str) -> str | bytes:
    """What a file holds, as text if its name says that it is one."""
    mime = mime_of(filename)
    is_text = _kind_for_mime(mime, filename) in ("markdown", "html", "text") or mime == "image/svg+xml"
    return data.decode("utf-8", errors="replace") if is_text else data


def work_of(given: dict[str, Any], folder: Path, *, objects: bool = False) -> dict[str, Any]:
    """The content of a work from what a frontend or the tool of the model gives: `title`, and `content` or the `path` of a file,
    relative to `folder`; also `summary`, `name` and `tags`. A file that is too large is not read. With `objects` it is then the
    object at the top level of the world that is that file."""
    title = " ".join(str(given.get("title") or "").split())[:160]
    if not title:
        raise ValueError("showcase item needs a title")
    path, content, name = given.get("path"), given.get("content"), given.get("name")
    work: dict[str, Any]
    if path is not None and str(path).strip():
        file = Path(str(path)).expanduser()
        file = (file if file.is_absolute() else folder / file).resolve()
        if not file.is_file():
            raise ValueError(f"showcase source file not found: {file}")
        filename = _safe_filename(name or file.name)
        if (size := file.stat().st_size) <= LARGEST:
            work = {"body": body_from(file.read_bytes(), filename)}
        elif objects and file.is_relative_to(folder.resolve()):
            work = {"object": "/" + file.relative_to(folder.resolve()).as_posix()}
        else:
            raise ValueError(_too_large(size))
    elif content is not None:
        filename = _safe_filename(name or f"{title[:40]}.md")
        work = {"body": content if isinstance(content, (str, bytes)) else str(content)}
    else:
        raise ValueError("showcase publish needs either content or a workspace file path")
    work |= {"title": title, "kind": _kind_for_mime(mime_of(filename), filename), "name": filename}
    if summary := " ".join(str(given.get("summary") or "").split())[:400]:
        work["summary"] = summary
    tags = given.get("tags") if isinstance(given.get("tags"), list) else []
    if tags := [str(tag).strip()[:32] for tag in tags if str(tag).strip()][:8]:
        work["tags"] = tags
    return work


def _too_large(size: int) -> str:
    return f"it has {size} bytes, and a work or a comment has at most {LARGEST}"


def _size(value: Any) -> int:
    if isinstance(value, (str, bytes)):
        return len(value if isinstance(value, bytes) else value.encode("utf-8", errors="replace"))
    if isinstance(value, dict):
        value = list(value.values())
    return sum(map(_size, value)) if isinstance(value, list) else 0


class SharedShowcase:
    """In a file in `folder`, which is there from the first use on. What cannot be done raises a `ValueError` that says why."""

    def __init__(self, folder: Path) -> None:
        self._file = Path(folder) / "showcase.db"
        self._lock = threading.Lock()

    def _open(self) -> sqlite3.Connection:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._file)
        try:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'showcase'").fetchone() is None:
                db.executescript(_SCHEMA)
                db.execute("INSERT INTO showcase VALUES (?)", (uuid.uuid4().hex,))
                db.commit()
        except BaseException:
            db.close()
            raise
        return db

    def name(self) -> str:
        with self._lock, closing(self._open()) as db:
            return db.execute("SELECT name FROM showcase").fetchone()[0]

    def _keep(self, kind: str, id: str, work: str | None, account: str, content: dict[str, Any]) -> None:
        if (size := _size(content)) > LARGEST:
            raise ValueError(_too_large(size))
        text = outgoing_text(content)
        with self._lock, closing(self._open()) as db, db:
            known = db.execute("SELECT account, content FROM things WHERE id = ?", (id,)).fetchone()
            if known is not None and known[0] != account:
                raise ValueError("another participant published it")
            if known is not None and known[1] is None:
                raise ValueError("it was removed")
            if work is not None and db.execute("SELECT 1 FROM things WHERE id = ? AND work IS NULL AND content IS NOT NULL", (work,)).fetchone() is None:
                raise ValueError("there is no such work")
            if known is not None and known[1] == text:  # it was handed in before
                return
            db.execute("INSERT INTO things VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET content = excluded.content",
                       (id, work, account, time.time(), text))
            db.execute("INSERT INTO happened (kind, thing) VALUES (?, ?)", (kind, id))

    def publish(self, account: str, id: str, content: dict[str, Any]) -> None:
        """The participant published a work with this id, or another content for it."""
        self._keep(WORK, id, None, account, content)

    def comment(self, account: str, id: str, work: str, text: str) -> None:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("a comment needs a text")
        self._keep(COMMENT, id, work, account, {"text": text})

    def remove(self, account: str, id: str) -> None:
        """Remove a work with the comments on it. One that is not there is removed already."""
        with self._lock, closing(self._open()) as db, db:
            known = db.execute("SELECT account, content FROM things WHERE id = ? AND work IS NULL", (id,)).fetchone()
            if known is None or known[1] is None:
                return
            if known[0] != account:
                raise ValueError("only who published a work can remove it")
            db.execute("UPDATE things SET content = NULL WHERE id = ?1 OR work = ?1", (id,))
            db.execute("INSERT INTO happened (kind, thing) VALUES (?, ?)", (REMOVE, id))

    def thing(self, id: str) -> dict[str, Any] | None:
        """A work or a comment: the `account` it is from, the `work` a comment is on, and its `content`; None if there is none any more."""
        with self._lock, closing(self._open()) as db:
            row = db.execute("SELECT account, work, content FROM things WHERE id = ?", (id,)).fetchone()
        if row is None or row[2] is None:
            return None
        return {"account": row[0], "work": row[1], "content": outgoing_value(row[2])}

    def after(self, number: int) -> list[tuple[int, str, str, str]]:
        """What happened after this number: its own number, the kind, the id of the work or the comment, and the account it is from."""
        with self._lock, closing(self._open()) as db:
            return db.execute("SELECT number, kind, thing, account FROM happened JOIN things ON id = thing WHERE number > ? ORDER BY number",
                              (number,)).fetchall()

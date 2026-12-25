"""Where the objects of a world are stored.

A backend holds a tree of objects, each known by a key that only the backend interprets. A world
always has its own `WorldStore`; storage that already exists is attached as further backends, so
that its content is read where it is and never copied.
"""

from __future__ import annotations

import errno
import json
import os
import sqlite3
import stat
import sys
import threading
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol


class WorldError(ValueError):
    """A request to a world that was not carried out; the world is as it was."""


class NoSuchObject(WorldError):
    """The world has no such object."""


class Refused(WorldError):
    """The request would break a rule of the world."""


class Backend(Protocol):
    """Storage of a tree of objects.

    `top` is the key of the outermost container. A container may contain very many objects, so
    `part` finds one by name without reading the others, and `parts` yields them as they are asked
    for. No method reads the content of an object except `content`.
    """

    top: str

    def entry(self, key: str) -> tuple[str, str] | None:
        """The key of the container of an object and the object's name in it; None if the object is gone.
        Never asked about `top`."""

    def part(self, key: str, name: str) -> str | None:
        """The key of the object with this name in a container; None if there is none."""

    def parts(self, key: str) -> Iterator[tuple[str, str]]:
        """The name and key of each object a container contains, in an order that stays the same."""

    def content(self, key: str) -> dict[str, Any]:
        """The content of an object: named fields. A reader ignores the fields it does not know."""

    def create(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        """Create an object in a container and return its key. Raises `Refused`, changing nothing, when the
        name is taken, the container is gone, or this storage cannot hold the name or the content."""

    def remove(self, key: str) -> None:
        """Remove an object together with everything it contains."""


class WorldStore:
    """The world's own storage: one SQLite file. Content is JSON.

    A container is a foreign key given at creation to an object that already exists and never changed
    after, so an object cannot contain itself through others or lack its container.
    """

    top = "0"
    FORMAT = 1
    PAGE = 256

    def __init__(self, file: Path | str) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(file), timeout=10.0, check_same_thread=False, isolation_level=None)
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            with self._writing():
                found = self._db.execute("PRAGMA user_version").fetchone()[0]
                if found == 0:
                    self._db.execute(
                        """CREATE TABLE objects (
                            id        INTEGER PRIMARY KEY AUTOINCREMENT,
                            container INTEGER REFERENCES objects(id),
                            name      TEXT NOT NULL,
                            content   TEXT NOT NULL,
                            UNIQUE (container, name),
                            CHECK ((id = 0) = (container IS NULL))
                        )"""
                    )
                    self._db.execute("CREATE INDEX objects_in_order ON objects (container, id)")
                    self._db.execute("INSERT INTO objects (id, container, name, content) VALUES (0, NULL, '', '{}')")
                    self._db.execute(f"PRAGMA user_version={self.FORMAT}")
                elif found != self.FORMAT:
                    raise WorldError(f"{file} has format {found}; this version reads format {self.FORMAT}")
        except BaseException:
            self._db.close()
            raise

    @contextmanager
    def _writing(self) -> Iterator[None]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def _row(self, query: str, *values: Any) -> tuple | None:
        with self._lock:
            return self._db.execute(query, values).fetchone()

    def entry(self, key: str) -> tuple[str, str] | None:
        row = self._row("SELECT container, name FROM objects WHERE id = ?", int(key))
        return (str(row[0]), row[1]) if row else None

    def part(self, key: str, name: str) -> str | None:
        if not _is_text(name):
            return None
        row = self._row("SELECT id FROM objects WHERE container = ? AND name = ?", int(key), name)
        return str(row[0]) if row else None

    def parts(self, key: str) -> Iterator[tuple[str, str]]:
        last = 0
        while True:
            with self._lock:
                page = self._db.execute(
                    "SELECT id, name FROM objects WHERE container = ? AND id > ? ORDER BY id LIMIT ?",
                    (int(key), last, self.PAGE),
                ).fetchall()
            for found, name in page:
                yield name, str(found)
            if len(page) < self.PAGE:
                return
            last = page[-1][0]

    def content(self, key: str) -> dict[str, Any]:
        row = self._row("SELECT content FROM objects WHERE id = ?", int(key))
        if row is None:
            raise NoSuchObject("the object is gone")
        return json.loads(row[0])

    def create(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        if not _is_text(name):
            raise Refused(f"the name {name!r} is not valid text")
        try:
            text = json.dumps(dict(content), allow_nan=False)
        except (TypeError, ValueError, RecursionError) as err:
            raise Refused(f"the content is not JSON: {err}") from None
        if json.loads(text) != content:  # JSON would read back something else: a number as a key, a tuple
            raise Refused("the content is not JSON: it would not read back the same")
        try:
            with self._writing():
                made = self._db.execute("INSERT INTO objects (container, name, content) VALUES (?, ?, ?)",
                                        (int(key), name, text)).lastrowid
        except sqlite3.IntegrityError as err:
            if err.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise Refused(f"the name {name!r} is taken") from None
            raise Refused("the container is gone") from None
        return str(made)

    def remove(self, key: str) -> None:
        with self._writing():
            self._db.execute(
                """WITH RECURSIVE inside(id) AS (
                    VALUES (?) UNION ALL SELECT objects.id FROM objects JOIN inside ON objects.container = inside.id
                ) DELETE FROM objects WHERE id IN inside""",
                (int(key),),
            )

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _is_text(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


_LINK_TAG = 0x20000000  # Windows marks every reparse point that stands for another file (symlink, junction) so.
_NOT_THERE = {errno.ENOENT, errno.ENOTDIR, errno.EINVAL, errno.ENAMETOOLONG}


def _is_link(found: os.stat_result) -> bool:
    return stat.S_ISLNK(found.st_mode) or bool(getattr(found, "st_reparse_tag", 0) & _LINK_TAG)


class WorkDirectory:
    """A directory on disk: each file and directory in it is an object, looked up when asked for.

    The content of a file is `{"data": bytes}`, that of a directory is `{}`. A key is the path below
    the directory. A link is not an object, wherever it points: followed, it would lead out of the
    directory, or give one object two containers.
    """

    top = ""

    def __init__(self, directory: Path | str) -> None:
        base = os.path.realpath(directory)
        if not os.path.isdir(base):
            raise Refused(f"{directory} is not a directory")
        self._plain = base
        if os.name == "nt" and not base.startswith("\\\\?\\"):  # literal names, and no limit on the length of a path
            base = "\\\\?\\UNC\\" + base[2:] if base.startswith("\\\\") else "\\\\?\\" + base
        self._base = base

    def _file(self, key: str) -> str:
        return os.path.join(self._base, *key.split("/")) if key else self._base

    def _found(self, key: str) -> os.stat_result | None:
        """The state of the file or directory behind a key. The real path must be the one the key spells:
        a link on the way, or another spelling of a name (its case, a short name), makes them differ."""
        file = self._file(key)
        try:
            if os.path.realpath(file) != file:
                steps = key.split("/")
                for end in range(1, len(steps) + 1):
                    if _is_link(os.lstat(self._file("/".join(steps[:end])))):
                        raise Refused(f"{'/'.join(steps[:end])!r} is a link; a link is not followed")
                return None
            found = os.lstat(file)
        except OSError as err:
            if err.errno in _NOT_THERE:
                return None
            raise
        return found if stat.S_ISDIR(found.st_mode) or stat.S_ISREG(found.st_mode) else None

    def _is_directory(self, key: str) -> bool:
        found = self._found(key)
        return found is not None and stat.S_ISDIR(found.st_mode)

    @staticmethod
    def _join(key: str, name: str) -> str:
        return f"{key}/{name}" if key else name

    @staticmethod
    def _can_name(name: str) -> bool:
        return "\0" not in name and not (os.name == "nt" and ("\\" in name or ":" in name))

    def entry(self, key: str) -> tuple[str, str] | None:
        if self._found(key) is None:
            return None
        container, _, name = key.rpartition("/")
        return container, name

    def part(self, key: str, name: str) -> str | None:
        if not self._can_name(name) or not self._is_directory(key):
            return None
        if sys.platform == "darwin" and name not in os.listdir(self._file(key)):
            return None  # the real path keeps the asked spelling there, so compare with the names themselves
        found = self._join(key, name)
        return found if self._found(found) is not None else None

    def parts(self, key: str) -> Iterator[tuple[str, str]]:
        if not self._is_directory(key):
            return
        with os.scandir(self._file(key)) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
        for entry in entries:
            try:
                found = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not _is_link(found) and (stat.S_ISDIR(found.st_mode) or stat.S_ISREG(found.st_mode)):
                yield entry.name, self._join(key, entry.name)

    def content(self, key: str) -> dict[str, Any]:
        found = self._found(key)
        if found is None:
            raise NoSuchObject("the object is gone")
        return {} if stat.S_ISDIR(found.st_mode) else {"data": Path(self._file(key)).read_bytes()}

    def create(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        data = content.get("data")
        if content and (set(content) != {"data"} or not isinstance(data, bytes)):
            raise Refused("a file holds {'data': bytes}, a directory holds nothing")
        if not self._is_directory(key):
            raise Refused("only a directory contains objects here")
        if not self._can_name(name) or os.name == "nt" and not self._opens_plainly(key, name):
            raise Refused(f"the name {name!r} cannot name a file here")
        made = self._join(key, name)
        try:
            if data is None:
                os.mkdir(self._file(made))
            else:
                self._write_new(self._file(made), data)
        except FileExistsError:
            raise Refused(f"the name {name!r} is taken") from None
        except (OSError, UnicodeError) as err:
            if isinstance(err, UnicodeError) or err.errno in _NOT_THERE:
                raise Refused(f"the name {name!r} cannot name a file here") from None
            raise
        return made

    def _opens_plainly(self, key: str, name: str) -> bool:
        """Whether other Windows programs reach the name as it is: not a device, no dot or space at the end."""
        file = os.path.join(self._plain, *key.split("/"), name) if key else os.path.join(self._plain, name)
        return os.path.abspath(file) == file

    @staticmethod
    def _write_new(file: str, data: bytes) -> None:
        with open(file, "xb") as out:  # never over a file that another program made meanwhile
            try:
                out.write(data)
                out.flush()
            except BaseException:
                out.close()
                os.unlink(file)
                raise

    def remove(self, key: str) -> None:
        from harness_agent.memory.state import rmtree_force

        if self._found(key) is None:
            raise NoSuchObject("the object is gone")
        # Taken out of the tree in one step: a file still in use refuses the whole removal, not half of it.
        going = os.path.join(self._base, f".removing-{uuid.uuid4().hex}")
        try:
            os.rename(self._file(key), going)
        except PermissionError as err:
            raise Refused(f"{key!r} is in use or may not be removed: {err.strerror}") from None
        if os.path.isdir(going):
            rmtree_force(going)
            return
        try:
            os.unlink(going)
        except PermissionError:  # Windows does not delete a read-only file
            os.chmod(going, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(going)

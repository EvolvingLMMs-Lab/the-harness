"""What a storage that is `shared` has no place for, kept in the world's own file (`backends.WorldStore`).

A file of the work directory has a place for its bytes and its name. The other fields of its content are here, and so are the objects that it contains, and which of the
objects that were at its place one after another it is. All of it is part of the change of the world in which it is written, and is taken back with that.

A key is made of the names on the way to an object, `src/main.py`. A name for which there was an object before that the world knows to be gone, or that a program of the
world has created, comes after a number and two more slashes: `/7/src/main.py`, `src//7/main.py`. No name is empty, so nothing else is written like that, and what a key begins with
is always what contains the object. A number is never given twice.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from harness_agent.world.backends import WorldStore

# CHOICE, REPLACEABLE: where these are. Nothing outside of the world's own file and `WorkDirectory` relies on it.
TABLES = (
    """CREATE TABLE IF NOT EXISTS kept (
        number    INTEGER PRIMARY KEY, -- in the order they were first kept
        storage   TEXT NOT NULL,
        key       TEXT NOT NULL,
        container TEXT NOT NULL, -- the key of it
        name      TEXT NOT NULL,
        content   TEXT NOT NULL,
        inside    INTEGER NOT NULL, -- whether the object is nowhere but here
        bare      INTEGER NOT NULL, -- whether the content is without bytes, as long as the file is empty
        link      INTEGER NOT NULL, -- whether the content has the field `link`,
        waits     INTEGER NOT NULL, -- the field `waits`,
        moved     INTEGER NOT NULL, -- the field `location`,
        startup   INTEGER NOT NULL, -- and the field `startup`
        UNIQUE (storage, key)
    )""",
    "CREATE INDEX IF NOT EXISTS kept_in ON kept (storage, container)",
    *(f"CREATE INDEX IF NOT EXISTS kept_{which} ON kept (storage, number) WHERE {which} = 1" for which in ("inside", "link", "waits", "moved", "startup")),
    "CREATE TABLE IF NOT EXISTS places (storage TEXT NOT NULL, container TEXT NOT NULL, name TEXT NOT NULL, number INTEGER NOT NULL, "
    "PRIMARY KEY (storage, container, name)) WITHOUT ROWID",
    # The objects that were there when something came to point to them.
    "CREATE TABLE IF NOT EXISTS noted_there (storage TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY (storage, key)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS numbered (last INTEGER NOT NULL)",
    "INSERT INTO numbered SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM numbered)",
)
FIELDS = {"link": "link", "waits": "waits", "moved": "location", "startup": "startup"}  # by the column that says whether a content has one


class Step(NamedTuple):
    """One name on the way to an object."""

    container: str  # the key of what contains it
    name: str
    number: int | None
    key: str


class Kept(NamedTuple):
    content: dict[str, Any]
    inside: bool
    bare: bool


def joined(container: str, name: str, number: int | None = None) -> str:
    """The key of an object in a container."""
    return (f"{container}/" if container else "") + (name if number is None else f"/{number}/{name}")


def steps(key: str) -> list[Step]:
    """The way to an object, from outside inwards; none if it is not a key."""
    found, container, ahead = [], "", iter(key.split("/"))
    for name in ahead:
        number = None
        if name == "":
            written, name = next(ahead, ""), next(ahead, "")
            if not (written.isascii() and written.isdigit() and len(written) < 19) or not name:
                return []
            number = int(written)
        found.append(Step(container, name, number, container := joined(container, name, number)))
    return found if container == key else []


def _text(name: str) -> str:
    """A name or a key as it is in a column: a file can have a name that is not valid text. What one begins with, its text begins with."""
    return json.dumps(name)[1:-1]


def _name(text: str) -> str:
    return json.loads(f'"{text}"')


class KeptFields:
    """That of one storage."""

    def __init__(self, store: WorldStore, storage: str) -> None:
        self._store, self._storage = store, json.dumps(storage)

    def _rows(self, query: str, *values: Any) -> list[tuple]:
        with self._store._lock:
            return self._store._db.execute(query, (self._storage, *values)).fetchall()

    def _write(self, query: str, *values: Any) -> None:
        self._store._db.execute(query, (self._storage, *values))

    # The fields.

    def text(self, content: Mapping[str, Any]) -> str:
        """A content as it is kept. Raises `Refused` for one that cannot be."""
        return self._store.whole_text(content)

    def get(self, key: str) -> Kept | None:
        for content, inside, bare in self._rows("SELECT content, inside, bare FROM kept WHERE storage = ? AND key = ?", _text(key)):
            return Kept(self._store.of_whole_text(content), bool(inside), bool(bare))
        return None

    def is_inside(self, key: str) -> bool:
        """Whether the object with this key is nowhere but here."""
        return bool(self._rows("SELECT 1 FROM kept WHERE storage = ? AND key = ? AND inside = 1", _text(key)))

    def put(self, at: Step, content: Mapping[str, Any], *, inside: bool = False, bare: bool = False) -> None:
        text = self.text(content)
        flags = [content.get(field) is not None for field in FIELDS.values()]
        self._write(f"INSERT INTO kept (storage, key, container, name, content, inside, bare, {', '.join(FIELDS)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (storage, key) DO UPDATE SET (content, inside, bare, link, waits, moved, startup) = "
                    "(excluded.content, excluded.inside, excluded.bare, excluded.link, excluded.waits, excluded.moved, excluded.startup)",
                    _text(at.key), _text(at.container), _text(at.name), text, inside, bare, *flags)

    def drop(self, key: str) -> None:
        """Nothing is kept of this object any more. What it contains stays."""
        self._write("DELETE FROM kept WHERE storage = ? AND key = ?", _text(key))

    def forget(self, key: str) -> None:
        """This object is gone, with all that it contains."""
        text = _text(key)
        for table in ("kept", "noted_there"):
            self._write(f"DELETE FROM {table} WHERE storage = ? AND (key = ? OR key > ? AND key < ?)", text, text + "/", text + "0")  # "0" comes after "/"
        self._write("DELETE FROM places WHERE storage = ? AND (container = ? OR container > ? AND container < ?)", text, text + "/", text + "0")

    def having(self, which: str) -> Iterator[str]:
        """The key of each object whose content has a field, by the name of the column that says so, in the order they were first kept."""
        assert which in FIELDS
        return iter([_name(key) for key, in self._rows(f"SELECT key FROM kept WHERE storage = ? AND {which} = 1 ORDER BY number")])

    def keys(self) -> list[str]:
        return [_name(key) for key, in self._rows("SELECT key FROM kept WHERE storage = ? ORDER BY number")]

    def note(self, key: str) -> None:
        self._write("INSERT OR IGNORE INTO noted_there (storage, key) VALUES (?, ?)", _text(key))

    def noted(self) -> list[str]:
        return [_name(key) for key, in self._rows("SELECT key FROM noted_there WHERE storage = ?")]

    # The objects that are nowhere but here.

    def component(self, key: str, name: str) -> str | None:
        found = self._rows("SELECT key FROM kept WHERE storage = ? AND container = ? AND name = ? AND inside = 1", _text(key), _text(name))
        return _name(found[0][0]) if found else None

    def components(self, key: str) -> list[tuple[str, str]]:
        return [(_name(name), _name(found)) for name, found in
                self._rows("SELECT name, key FROM kept WHERE storage = ? AND container = ? AND inside = 1 ORDER BY number", _text(key))]

    def containers(self) -> set[str]:
        """The key of each object that contains one of these."""
        return {_name(key) for key, in self._rows("SELECT DISTINCT container FROM kept WHERE storage = ? AND inside = 1")}

    def snapshot(self) -> tuple[dict[str, dict[str, int]], dict[str, list[tuple[str, str]]], set[str]]:
        """A consistent read of `places`, `inside` components, and all kept/noted keys in one lock acquisition."""
        with self._store._lock:
            places_rows = self._store._db.execute(
                "SELECT container, name, number FROM places WHERE storage = ?", (self._storage,)
            ).fetchall()
            inside_rows = self._store._db.execute(
                "SELECT container, name, key FROM kept WHERE storage = ? AND inside = 1 ORDER BY number", (self._storage,)
            ).fetchall()
            tracked_rows = self._store._db.execute(
                "SELECT key FROM kept WHERE storage = ? UNION SELECT key FROM noted_there WHERE storage = ?",
                (self._storage, self._storage),
            ).fetchall()
        numbers: dict[str, dict[str, int]] = {}
        for container, name, number in places_rows:
            numbers.setdefault(_name(container), {})[_name(name)] = number
        inside: dict[str, list[tuple[str, str]]] = {}
        for container, name, key in inside_rows:
            inside.setdefault(_name(container), []).append((_name(name), _name(key)))
        tracked = {_name(key) for key, in tracked_rows}
        return numbers, inside, tracked

    def links_in(self, key: str) -> list[tuple[str, str]]:
        return [(_name(name), _name(found)) for name, found in
                self._rows("SELECT name, key FROM kept WHERE storage = ? AND container = ? AND link = 1 ORDER BY number", _text(key))]

    # Which of the objects that were at a place one after another is there.

    def number(self, container: str, name: str) -> int | None:
        found = self._rows("SELECT number FROM places WHERE storage = ? AND container = ? AND name = ?", _text(container), _text(name))
        return found[0][0] if found else None

    def numbers_in(self, container: str) -> dict[str, int]:
        return {_name(name): number for name, number in self._rows("SELECT name, number FROM places WHERE storage = ? AND container = ?", _text(container))}

    def set_number(self, container: str, name: str, number: int) -> None:
        self._write("INSERT OR REPLACE INTO places (storage, container, name, number) VALUES (?, ?, ?, ?)", _text(container), _text(name), number)

    def new_number(self) -> int:
        self._store._db.execute("UPDATE numbered SET last = last + 1")
        return self._store._row("SELECT last FROM numbered")[0]

    def give_no_number_up_to(self, last: int) -> None:
        self._store._db.execute("UPDATE numbered SET last = MAX(last, ?)", (last,))

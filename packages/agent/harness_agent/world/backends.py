"""Where the objects of a world are stored.

A backend holds a tree of objects, each known by a key that only the backend interprets. A world
always has its own `WorldStore`; storage that already exists is attached as further backends, so
that its content is read where it is and never copied. What a backend contains outermost are objects
of the top level or the components of one object, as the world says.
"""

from __future__ import annotations

import base64
import ctypes
import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import struct
import sys
import threading
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from typing import Any, Protocol

from harness_agent.memory.state import STORAGE, is_storage
from harness_agent.world import blocks
from harness_agent.world.kept import TABLES, KeptFields, Step, joined, steps

_LOG = logging.getLogger(__name__)
NOT_GIVEN: Any = object()  # where `None` has a meaning of its own
ANY = "*"  # in permissions: every program, or every object, that is not named
ITSELF = "."  # in permissions: the object they are of, which whoever creates it cannot name by its id


class WorldError(ValueError):
    """A request to a world that was not carried out; the world is as it was."""


class NoSuchObject(WorldError):
    """The world has no such object."""


class Refused(WorldError):
    """The request would break a rule of the world."""


class NoSuchProgram(WorldError):
    """The content of the object has no such program."""


class Failed(WorldError):
    """A program was executed and did not finish."""


class OtherFormat(WorldError):
    """The files of a world are in another format than this version reads, and are as they were. Nothing says that they are
    damaged: what is in them is there for a version that can read them."""


# A program that comes with the storage of an object: called with what a program can do (`programs.Own`)
# and the arguments. The other form is text: Python source that defines `run(me, arguments)`.
Native = Callable[[Any, dict[str, Any]], Any]


READ_AS_TEXT = "read_as_text"  # the name of the program `read_as_text` of every object whose content is a file
CHANGE_PERMISSIONS = "change_permissions"  # the name of the program `_change_permissions` of every file and directory


# What a program takes: for each of its arguments by name, `{"required": true or false, "about": text}`. A native program
# has it in its attribute `parameters`, which `takes` sets; for one that is source it is in the content of the object, next to
# the program. It is for whoever wants to call the program: nothing checks a call against it, and a program can be without.


def takes(required: Mapping[str, str] | None = None, optional: Mapping[str, str] | None = None) -> Callable[[Native], Native]:
    """Say of a native program which arguments it takes, each by its name with a word on what it is."""
    def say(program: Native) -> Native:
        program.parameters = {name: {"required": needed, "about": about}
                              for given, needed in ((required, True), (optional, False)) for name, about in (given or {}).items()}
        return program

    return say


def said_to_take(said: Any) -> dict[str, dict[str, Any]] | None:
    """What is said that a program takes, as a copy; None if nothing is, or nothing that can be read."""
    if not isinstance(said, dict):
        return None
    found = {}
    for name, one in said.items():
        if not isinstance(one, dict) or not isinstance(one.get("required"), bool) or not isinstance(one.get("about"), str):
            return None
        found[name] = {"required": one["required"], "about": one["about"]}
    return found


# The permissions of an object say who may call its programs: `{program: {id of an object: true or false}}`. `ANY` in place of a program
# is for every program that is not named, and in place of an id for every object that is not named; `ITSELF` in place of an id is the object
# itself. What is not allowed there is refused, so
# `{"read": {id: true}}` lets that one object call `read`, and nobody call anything. An object has permissions from its creation on.


def default_permissions() -> dict[str, Any]:
    """What an object is created with if whoever creates it gives no permissions: every object may call every program of it."""
    return {ANY: {ANY: True}}


def with_permissions(content: Mapping[str, Any]) -> dict[str, Any]:
    """The content that a new object gets: the one given, and the default permissions if it has none."""
    return dict(content) if content.get("permissions") is not None else {**content, "permissions": default_permissions()}


def permitting(permissions: Any, program: str, creator: str | None) -> Any:
    """The permissions of a new object with a `program` that changes them: if they do not name it, only the `creator` may call it, or any object if nobody knows
    which one that is. It is written there like all else, and can be changed like it."""
    if not isinstance(permissions, dict) or program in permissions or creator is None and permissions.get(ANY) == {ANY: True}:
        return permissions
    return permissions | {program: {ANY if creator is None else creator: True}}


def earlier_permissions(written: Any) -> Any:
    """The permissions of an object from before each was created with some. What its content did not say was allowed, and is."""
    if written is None:
        return default_permissions()
    if not isinstance(written, dict):
        return written
    return {program: {ANY: True} | who if isinstance(who, dict) else who for program, who in written.items()} | default_permissions()


def native_name(program: Any) -> str | None:
    """The name by which a program in a content is a function that comes with the storage; None if it is another program."""
    return program["native"] if isinstance(program, dict) and set(program) == {"native"} and isinstance(program["native"], str) else None


def natives(kind: str, names: Iterable[str]) -> dict[str, Any]:
    """How a content holds programs that come with the storage, by their names, for a `kind` of object."""
    return {name: {"native": f"{kind}.{name}"} for name in names}


class Backend(Protocol):
    """Storage of a tree of objects.

    `top` is the key of the outermost container, which is itself no object of this storage: the top level or
    an object stored elsewhere is in its place. A container may contain very many objects, so
    `component` finds one by name without reading the others, and `components` yields them as they are asked
    for.

    `create`, `change` and `remove` are called only between `begin` and `commit` or `rollback`. What they
    do is seen by every later call at once, and `rollback` takes all of it back. `rollback_to` takes back what was done since a
    `savepoint`; these are inside one another, and each is ended by `rollback_to` or by `release`, the last one first.

    `shared` says whether others than the world create and remove objects in this storage too. Then the world looks at what is
    there whenever it has to know. Such a storage is given where to keep what it has no place for (`keep_in`), as the others have a place for
    whatever a content holds. The rules are the same for the objects of both.

    The strength of a signal is no part of a content, and no storage is given one: the world keeps them itself.
    """

    top: str
    shared: bool

    def keep_in(self, kept: KeptFields) -> None:
        """What this storage has no place for is kept there, from before anything else is asked of it. Only of a storage that is `shared`."""

    def entry(self, key: str) -> tuple[str, str] | None:
        """The key of the container of an object and the object's name in it; None if the object is gone.
        Never asked about `top`."""

    def component(self, key: str, name: str) -> str | None:
        """The key of the object with this name in a container; None if there is none."""

    def components(self, key: str) -> Iterator[tuple[str, str]]:
        """The name and key of each object a container contains, in an order that stays the same."""

    def containers(self, key: str) -> Iterator[str]:
        """The key of each object in a container that can contain objects. Only asked of a storage that is `shared`."""

    def appeared(self, key: str) -> Iterator[tuple[str, str, float | None]]:
        """The name and the key of each object in a container and when it appeared there, in seconds since the epoch, None if this storage does not
        know. It stays the same as long as the object is there. Only asked of a storage that is `shared`."""

    def moved(self) -> Iterator[str]:
        """The key of each object whose content says where it is. Only asked of a storage that is `shared`: of the others the world notes it."""

    def note(self, key: str) -> None:
        """This object is there, and something points to it, so it is to be among those that are `lost` once it is not. Only asked of a storage that is `shared`,
        in a change."""

    def lost(self, keys: Iterable[str]) -> set[str]:
        """The keys, of these and of the objects of which something is kept or noted, of those that are not there any more and were not forgotten. Only asked
        of a storage that is `shared`."""

    def forget(self, keys: Collection[str]) -> None:
        """The world knows from now on that these objects are gone. Nothing of them is kept any more, and what is found at the place of one is
        another object, with another key. Only asked of a storage that is `shared`, in a change."""

    def file_size(self, key: str) -> int | None:
        """How many bytes the file has that an object is; None if it is none. Only asked of a storage that is `shared`."""

    def content(self, key: str, *, data: bool = True) -> dict[str, Any]:
        """The content of an object: named fields. A reader ignores the fields it does not know. Without `data`, which is only asked of a storage that is
        `shared`, the bytes of a file are not read and left out."""

    def create(self, key: str, name: str, content: Mapping[str, Any], creator: str | None = None) -> str:
        """Create an object in a container and return its key. If the content gives no permissions, the default ones are written into
        it (`with_permissions`). `creator` is the id of the object that creates it, None if that is not known: a storage that gives an object a program
        that changes its permissions writes there who may call it (`permitting`). Raises `Refused`, changing nothing, when the
        name is taken, the container is gone, or this storage cannot hold the name or the content."""

    def change(self, key: str, content: Mapping[str, Any]) -> None:
        """Replace the content of an object. Raises `Refused`, changing nothing, when this storage cannot
        hold the content."""

    def remove(self, key: str) -> None:
        """Remove an object together with everything it contains."""

    def programs(self, key: str) -> Mapping[str, Any]:
        """What the content holds to be executed, by name: source or `Native`."""

    def parameters(self, key: str) -> Mapping[str, Any]:
        """What the content says that its programs take, by the name of the program (`said_to_take`). A `Native` says it itself, unless it is one for programs that
        take different things: then the content does."""

    def permissions(self, key: str) -> Any:
        """Who may call the programs of an object (`programs.allows`): what its content says. Of an object from before it was written into
        each, this storage gives the default. None: nobody may call any."""

    def location(self, key: str) -> str | None:
        """What the content says about the object's current location: `World.TOP_LEVEL` or an id; None if nothing."""

    def waits(self, key: str) -> list[dict[str, Any]] | None:
        """What the content says about the events the object waits for (`events`); None if nothing."""

    def waiting(self) -> Iterator[str]:
        """The key of every object that waits for an event, found without reading the other objects."""

    def startups(self) -> Iterator[tuple[str, str]]:
        """The key of every object whose content names a program to execute when the world begins, and the name."""

    def link(self, key: str) -> Any:
        """What the content of a link points to, an id; None if the object is not a link."""

    def links(self) -> Iterator[str]:
        """The key of every link in this storage, found without reading the other objects."""

    def links_in(self, key: str) -> Iterable[tuple[str, str]]:
        """The name and the key of every link that the object with this key contains."""

    def linked(self, key: str) -> Iterable[tuple[str, Any]]:
        """For each link that is contained in a component of the object with this key: the name of the component, and what the link points to, an id.
        In the order the links were created, and found without reading the components."""

    def reading(self) -> AbstractContextManager[None]:
        """Every read inside sees one state of this storage, as far as only the world changes it."""

    def begin(self, folder: Path, number: int) -> None:
        """A change of the world begins, the `number`th. What it takes to undo it after a crash may be kept
        in `folder`. A number found there from before belongs to a change that was cut short: a lower one
        was committed, any other was not and is undone now."""

    def savepoint(self) -> Any:
        """What is done in the change from now on may be taken back by itself. Gives what `rollback_to` and `release` are to be given."""

    def rollback_to(self, savepoint: Any) -> None:
        """What was done since the savepoint did not happen. A key that an object was given since is still given to no other."""

    def release(self, savepoint: Any) -> None:
        """What was done since the savepoint is as what was done before it."""

    def prepare(self) -> None:
        """Nothing more is done in the change, and the world is about to decide on it. After this returns it can be committed, also after
        a crash."""

    def commit(self) -> None:
        """The change is part of the world."""

    def rollback(self) -> None:
        """The change did not happen."""


class WorldStore:
    """The world's own storage: one SQLite file with the objects, the record of executions, which of
    them have not ended, where external events enter the world, which backend gives the components of which object,
    the values still to be sent out of the world, and the signals of the objects of all storages. Ids and names in columns of
    their own are JSON, which can hold any text.

    Content is JSON. The field `programs` holds the object's programs by name, each the text of its source; the field
    `parameters` says by the same names what they take (`said_to_take`), and `permissions` who may call them. Each object is created with
    permissions; those with an id up to the one kept in `earlier` were there before that was so, and `permissions` gives what holds for them. Their
    contents stay as they are. The field `location` holds the object's current location, only
    while that is not its container; an object with a field `link` is a link to the object with that id. The
    field `startup` names the program to execute when the world begins with the object; `waits` holds the events
    the object waits for (`events`).

    A change is one SQLite transaction. Reading writes nothing to the disk, and neither does a transaction
    that is rolled back: hence a rollback journal, not a write-ahead log.

    Bytes in a content are written as `{PLACE: {"bytes": base64}}`.

    A text in a content that is longer than `APART` is kept by itself, in `apart`, with the object it is of, and in the content its digest is in its
    place. Whoever reads the content or writes it finds no difference. A change that leaves such a text in the content does not write it again, and one
    that leaves it out removes it.

    A container is a foreign key given at creation to an object that already exists and never changed
    after, so an object cannot contain itself through others or lack its container.

    The strength of every signal is here, whichever storage the object is in: a change of the world determines it or
    does not in one place, and so does the upgrade of a world from before there were signals. It is inserted once, and nothing
    here changes it. What the storages that are `shared` have no place for is here, too (`kept`).
    """

    top = "0"
    shared = False
    FORMAT = 13
    # The formats that `add_signals`, `add_times`, `add_permissions`, `add_apart`, `add_kept` and `add_change_permissions` make the present one of.
    UPGRADED = (7, 8, 9, 10, 11, 12)
    PAGE = 256
    APART = 32_768  # characters. CHOICE, REPLACEABLE: it is only how a content is stored
    PLACE = "$apart"  # the field that is in place of a text, with its digest, or of bytes, with these as text
    FEW = 32  # the signals that are read at once

    def __init__(self, file: Path | str) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(file), timeout=10.0, check_same_thread=False, isolation_level=None)
        self._texts: dict[tuple[int, str], str] = {}  # those that are kept apart and were read or written since the file was opened
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA journal_mode=DELETE")
            with self.transaction():
                found = self._db.execute("PRAGMA user_version").fetchone()[0]
                if found == 0:
                    self._db.execute(
                        """CREATE TABLE objects (
                            id        INTEGER PRIMARY KEY AUTOINCREMENT,
                            container INTEGER REFERENCES objects(id),
                            name      TEXT NOT NULL,
                            content   TEXT NOT NULL,
                            link      INTEGER NOT NULL DEFAULT 0, -- whether the content has the field `link`
                            waits     INTEGER NOT NULL DEFAULT 0, -- and the field `waits`
                            UNIQUE (container, name),
                            CHECK ((id = 0) = (container IS NULL))
                        )"""
                    )
                    self._db.execute("CREATE INDEX objects_in_order ON objects (container, id)")
                    self._db.execute("CREATE INDEX links ON objects (id) WHERE link = 1")
                    self._db.execute("CREATE INDEX waiting ON objects (id) WHERE waits = 1")
                    self._db.execute("INSERT INTO objects (id, container, name, content) VALUES (0, NULL, '', '{}')")
                    self._db.execute(
                        """CREATE TABLE world (
                            changes  INTEGER NOT NULL,
                            begun    INTEGER NOT NULL,
                            entrance TEXT  -- the object external events enter at
                        )"""
                    )
                    self._db.execute("INSERT INTO world VALUES (0, 0, NULL)")
                    self._db.execute("CREATE TABLE attached (object TEXT PRIMARY KEY, backend TEXT NOT NULL UNIQUE)")
                    # The startups still to be executed: the id of the object and, as JSON, the program.
                    self._db.execute("CREATE TABLE startups (object TEXT PRIMARY KEY, program TEXT NOT NULL)")
                    self._db.execute(
                        """CREATE TABLE executions (
                            number  INTEGER PRIMARY KEY,
                            object  TEXT NOT NULL,
                            program TEXT NOT NULL,
                            caller  TEXT, -- NULL when no object called
                            time    REAL NOT NULL,
                            record  TEXT NOT NULL
                        )"""
                    )
                    self._db.execute("CREATE INDEX executions_of ON executions (object, number)")
                    self._db.execute("CREATE INDEX executions_for ON executions (caller, number)")
                    self._db.execute("CREATE INDEX executions_named ON executions (program, number)")
                    self._db.execute("CREATE INDEX executions_of_named ON executions (object, program, number)")
                    # The executions that have not ended: the value handed over with each, and whether it was taken.
                    self._db.execute("CREATE TABLE unfinished (number INTEGER PRIMARY KEY REFERENCES executions (number), "
                                     "value TEXT NOT NULL, handed_over INTEGER NOT NULL DEFAULT 0)")
                    # What they changed after their program returned: each object once for each way.
                    self._db.execute("CREATE TABLE changed_later (execution INTEGER NOT NULL, how TEXT NOT NULL, "
                                     "object TEXT NOT NULL, path TEXT NOT NULL, UNIQUE (execution, object, how))")
                    # A number is never given twice, so it tells one value from every other.
                    self._db.execute("CREATE TABLE outgoing (number INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT NOT NULL)")
                    self._begin_format()
                    self._db.execute("COMMIT")
                elif found != self.FORMAT and found not in self.UPGRADED:
                    raise OtherFormat(f"{file} has format {found}; this version reads format {self.FORMAT}")
        except BaseException:
            self._db.close()
            raise

    def _begin_format(self) -> None:
        """What a new file has besides the objects and what is executed."""
        self.add_signals()
        self.note_storage("")
        self.add_permissions()
        self.add_apart()
        self.add_kept()
        self.set_format()

    # Signals. Every object that a change of the world created in a storage that is not shared has a row in `signals`. In `seen`
    # are the objects of shared storages whose strength was computed. Those that are `noticed` the world knows to be there: the ones it created,
    # and all of them while something waits for signals. `time` is when an object appeared, NULL if that is not known.

    def format(self) -> int:
        """The format of the file, which is still an earlier one if an earlier version wrote it."""
        return self._row("PRAGMA user_version")[0]

    def add_signals(self) -> None:
        self._db.execute("CREATE TABLE creations (seed TEXT NOT NULL, number INTEGER NOT NULL)")  # how many there were
        self._db.execute("INSERT INTO creations VALUES (?, 0)", (os.urandom(32).hex(),))
        self._db.execute(
            """CREATE TABLE signals (
                number    INTEGER PRIMARY KEY, -- which creation it was
                object    TEXT NOT NULL UNIQUE,
                container TEXT NOT NULL,
                moved     INTEGER NOT NULL, -- whether the content has the field `location`
                strength  REAL NOT NULL,
                within    REAL, -- no signal of what was ever contained in the object is stronger; NULL if nothing was
                time      REAL
            )"""
        )
        self._db.execute("CREATE INDEX strongest_in ON signals (container, strength DESC, number DESC) WHERE moved = 0")
        self._db.execute("CREATE INDEX strongest_within ON signals (container, within DESC, number DESC) WHERE within IS NOT NULL")
        self._db.execute("CREATE INDEX moved ON signals (number) WHERE moved = 1")
        self._db.execute("CREATE INDEX appeared_in ON signals (container, time)")
        self._db.execute("CREATE TABLE seen (object TEXT PRIMARY KEY, strength REAL NOT NULL, time REAL, noticed INTEGER NOT NULL DEFAULT 1)")
        self._db.execute("CREATE TABLE storages (name TEXT PRIMARY KEY)")  # those whose objects all were given a strength, or seen
        # What arrived and has no program executed yet: the id of the object, what it waits for, and the value of the event.
        self._db.execute("CREATE TABLE arrivals (number INTEGER PRIMARY KEY AUTOINCREMENT, object TEXT NOT NULL, wait TEXT NOT NULL, "
                         "value TEXT NOT NULL)")

    def add_times(self) -> None:
        """Add to a file of format 8 when its objects appeared, as far as the records say it. The strengths stay as they are."""
        for change in ("signals ADD COLUMN time REAL", "seen ADD COLUMN time REAL", "seen ADD COLUMN noticed INTEGER NOT NULL DEFAULT 1"):
            self._db.execute(f"ALTER TABLE {change}")
        self._db.execute("DROP TABLE noted")
        self._db.execute("CREATE INDEX appeared_in ON signals (container, time)")
        times = [(time, json.dumps(id)) for id, (time, _) in self.recorded_creations().items()]
        for table in ("signals", "seen"):
            self._db.executemany(f"UPDATE {table} SET time = ? WHERE object = ?", times)

    def add_permissions(self) -> None:
        """Add to a file of format 9 which objects were created without permissions, and that a record can be of an execution that failed.
        No earlier version opens the file from then on, so none creates such an object any more."""
        self._note_earlier()
        self._db.execute("ALTER TABLE executions ADD COLUMN failed INTEGER NOT NULL DEFAULT 0")

    def add_apart(self) -> None:
        """Add to a file of format 10 the place for long texts. An earlier version would take a digest for what the content is, and does not open the file."""
        self._add_place_apart()

    def add_kept(self) -> None:
        """Add to a file of format 11 the place for what files have no place for. Nothing is written of the files that are there. An earlier version would
        take each of them for one without permissions and programs of its own."""
        for table in TABLES:
            self._db.execute(table)

    def add_change_permissions(self) -> None:
        """Give in a file of format 12 each file and directory of which something is kept, and that has the programs of any, the one that changes its
        permissions. One of which nothing is kept has it already, and one with programs of its own keeps those. Nobody knows who created it."""
        for number, text in self._db.execute("SELECT number, content FROM kept WHERE inside = 0").fetchall():
            content = self.of_whole_text(text)
            for kind, names in (("file", ("read", "write", "remove", READ_AS_TEXT)), ("directory", ("create", "remove"))):
                if content.get("programs") == natives(kind, names):
                    content |= {"programs": natives(kind, (*names, CHANGE_PERMISSIONS)),
                                "permissions": permitting(content.get("permissions"), CHANGE_PERMISSIONS, None)}
                    self._db.execute("UPDATE kept SET content = ? WHERE number = ?", (self.whole_text(content), number))
                    break

    def set_format(self) -> None:
        self._db.execute(f"PRAGMA user_version={self.FORMAT}")

    def _add_place_apart(self) -> None:
        """`value` is JSON, as all text here that can be any."""
        self._db.execute("CREATE TABLE IF NOT EXISTS apart (object INTEGER NOT NULL REFERENCES objects (id) ON DELETE CASCADE, digest TEXT NOT NULL, "
                         "value TEXT NOT NULL, PRIMARY KEY (object, digest))")

    def _note_earlier(self) -> None:
        self._db.execute("CREATE TABLE earlier (last INTEGER NOT NULL)")
        self._db.execute("INSERT INTO earlier SELECT MAX(id) FROM objects")

    def _last_earlier(self) -> int | None:
        """The highest id of an object that was there before each was created with permissions; None if all are from before."""
        if self._row("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'earlier'") is None:
            return None
        return self._row("SELECT last FROM earlier")[0]

    def commit_only(self) -> None:
        """End a transaction that is no change of the world."""
        self._db.execute("COMMIT")

    def storages(self) -> set[str]:
        with self._lock:
            return {json.loads(name) for name, in self._db.execute("SELECT name FROM storages")}

    def note_storage(self, name: str) -> None:
        self._db.execute("INSERT INTO storages VALUES (?)", (json.dumps(name),))

    def seed(self) -> bytes:
        return bytes.fromhex(self._row("SELECT seed FROM creations")[0])

    def number_creations(self, count: int) -> range:
        self._db.execute("UPDATE creations SET number = number + ?", (count,))
        last = self._row("SELECT number FROM creations")[0]
        return range(last - count + 1, last + 1)

    def times_in(self, container: str, after: float, until: float) -> dict[float, int]:
        """How many objects appeared in a container at each time after the one and up to the other."""
        with self._lock:
            return dict(self._db.execute("SELECT time, COUNT(*) FROM signals WHERE container = ? AND time > ? AND time <= ? GROUP BY time",
                                         (json.dumps(container), after, until)).fetchall())

    def add_signal(self, number: int, object: str, container: str, moved: bool, strength: float, time: float | None) -> None:
        self._db.execute("INSERT INTO signals (number, object, container, moved, strength, time) VALUES (?, ?, ?, ?, ?, ?)",
                         (number, json.dumps(object), json.dumps(container), moved, strength, time))

    def note_within(self, object: str, strength: float) -> bool:
        """A signal of this strength is in an object. False if one as strong was already."""
        return self._db.execute("UPDATE signals SET within = ?2 WHERE object = ?1 AND (within IS NULL OR within < ?2)",
                                (json.dumps(object), strength)).rowcount == 1

    def note_moved(self, object: str, moved: bool) -> None:
        self._db.execute("UPDATE signals SET moved = ? WHERE object = ?", (moved, json.dumps(object)))

    def see(self, object: str, strength: float, time: float | None) -> None:
        """The world has created this object in a shared storage."""
        self._db.execute("INSERT OR REPLACE INTO seen (object, strength, time) VALUES (?, ?, ?)", (json.dumps(object), strength, time))

    def keep_strength(self, object: str, strength: float, time: float | None) -> None:
        """The strength of one that others created was computed. One that is kept already stays."""
        self._db.execute("INSERT OR IGNORE INTO seen (object, strength, time, noticed) VALUES (?, ?, ?, 0)", (json.dumps(object), strength, time))

    def notice(self, object: str) -> bool:
        """The world knows from now on that this object is there. False if its strength is not kept."""
        return self._db.execute("UPDATE seen SET noticed = 1 WHERE object = ?", (json.dumps(object),)).rowcount == 1

    def seen(self) -> dict[str, bool]:
        """The id of each object of a shared storage whose strength is kept, and whether it is noticed."""
        with self._lock:
            return {json.loads(id): bool(noticed) for id, noticed in self._db.execute("SELECT object, noticed FROM seen")}

    def strength(self, object: str) -> float | None:
        row = self._row("SELECT strength FROM signals WHERE object = ?1 UNION ALL SELECT strength FROM seen WHERE object = ?1",
                        json.dumps(object))
        return None if row is None else row[0]

    def seen_as(self, objects: list[str]) -> dict[str, tuple[float, float | None]]:
        """The strength and the time of those of some objects of which they are kept."""
        found = {}
        for start in range(0, len(objects), self.PAGE):
            asked = [json.dumps(id) for id in objects[start:start + self.PAGE]]
            with self._lock:
                rows = self._db.execute(f"SELECT object, strength, time FROM seen WHERE object IN ({', '.join('?' * len(asked))})", asked)
                found |= {json.loads(id): (strength, time) for id, strength, time in rows}
        return found

    def strongest_within(self, object: str) -> float | None:
        row = self._row("SELECT within FROM signals WHERE object = ?", json.dumps(object))
        return None if row is None else row[0]

    def moved(self) -> list[str]:
        """The id of each object with a current location other than its container, but for those of storages that are `shared`."""
        with self._lock:
            return [json.loads(id) for id, in self._db.execute("SELECT object FROM signals WHERE moved = 1 ORDER BY number")]

    def strongest_in(self, container: str) -> Iterator[tuple[str, float]]:
        """The same of what a container contains and that is there, the strongest first, read as it is asked for."""
        return self._strongest("strength", "moved = 0", container)

    def places_in(self, container: str) -> Iterator[tuple[str, float]]:
        """The id of each object in a container that has contained one, with what no signal in it is stronger than, the
        strongest first."""
        return self._strongest("within", "within IS NOT NULL", container)

    def _strongest(self, column: str, which: str, container: str) -> Iterator[tuple[str, float]]:
        after = (float("inf"), 2 ** 63 - 1)
        while True:
            with self._lock:
                page = self._db.execute(f"SELECT object, {column}, number FROM signals WHERE container = ? AND {which} "
                                        f"AND ({column}, number) < (?, ?) ORDER BY {column} DESC, number DESC LIMIT ?",
                                        (json.dumps(container), *after, self.FEW)).fetchall()
            for id, strength, number in page:
                yield json.loads(id), strength
            if len(page) < self.FEW:
                return
            after = strength, number

    def forget_signals(self, objects: list[str]) -> None:
        """These objects are gone."""
        for table in ("signals", "seen"):
            self._db.executemany(f"DELETE FROM {table} WHERE object = ?", [(json.dumps(id),) for id in objects])

    def creation_numbers(self, objects: list[str]) -> dict[str, int]:
        """Which creation that of each object was, of those of which it is known."""
        found = {}
        for start in range(0, len(objects), self.PAGE):
            asked = [json.dumps(id) for id in objects[start:start + self.PAGE]]
            with self._lock:
                rows = self._db.execute(f"SELECT object, number FROM signals WHERE object IN ({', '.join('?' * len(asked))})", asked)
                found |= {json.loads(id): number for id, number in rows}
        return found

    def keep_arrival(self, object: str, wait: dict[str, Any], value: Any) -> int:
        """What a wait has a program executed for once: the value of a signal, or of a wait `together` a list of them. Gives its number."""
        return self._db.execute("INSERT INTO arrivals (object, wait, value) VALUES (?, ?, ?)",
                                (json.dumps(object), json.dumps(wait), json.dumps(value))).lastrowid

    def next_arrival(self, held: Collection[int] = ()) -> tuple[int, str, dict[str, Any], Any] | None:
        """The first that is left, but for those with the numbers that are `held`: looked at only when no change is under way, as one
        that is can add to both."""
        with self._lock:
            held = tuple(held)
            row = self._row(f"SELECT number, object, wait, value FROM arrivals WHERE number NOT IN ({', '.join('?' * len(held))}) "
                            "ORDER BY number LIMIT 1", *held)
        return None if row is None else (row[0], *map(json.loads, row[1:]))

    def take_arrival(self, number: int) -> bool:
        """Whether this arrival was still left; it no longer is."""
        return self._db.execute("DELETE FROM arrivals WHERE number = ?", (number,)).rowcount == 1

    def forget_arrival(self, number: int) -> None:
        """Nothing is executed for it. This is a transaction of its own and no change of the world."""
        with self.transaction():
            if self.take_arrival(number):
                self._db.execute("COMMIT")

    def recorded_creations(self) -> dict[str, tuple[float, int]]:
        """For each object that an execution created before its program returned the time of the execution, and its number."""
        found = {}
        with self._lock:
            rows = self._db.execute("SELECT number, record FROM executions WHERE record LIKE '%[\"created\", %' ORDER BY number")
            for number, record in rows:
                record = json.loads(record)
                found |= {id: (record["time"], number) for how, id, _ in record["changed"] if how == "created"}
        return found

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Holds the world, against every other thread and process that would change it. What is not
        committed inside is rolled back."""
        with self._lock:
            if self._db.in_transaction:
                raise Refused("a change of this world is already under way")
            try:
                self._db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as err:
                raise WorldError(f"the world cannot be changed now: {err}") from None
            try:
                yield
            finally:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")

    @contextmanager
    def reading(self) -> Iterator[None]:
        """Every read inside sees one state of the world, which no change comes between."""
        with self._lock:
            if self._db.in_transaction:
                yield
                return
            self._db.execute("BEGIN")
            try:
                yield
            finally:
                self._db.execute("ROLLBACK")

    def changes(self) -> int:
        """How many changes were committed."""
        return self._row("SELECT changes FROM world")[0]

    def begin(self, folder: Path, number: int) -> None:
        pass  # `transaction` has begun it

    def commit(self) -> None:
        self._db.execute("UPDATE world SET changes = changes + 1")
        self._db.execute("COMMIT")

    def rollback(self) -> None:
        pass  # leaving `transaction` does it

    def savepoint(self) -> Any:
        self._db.execute("SAVEPOINT call")  # those inside one another can have one name: the last is meant

    def rollback_to(self, savepoint: Any) -> None:
        self._texts.clear()
        last = self._last_key()
        self._db.execute("ROLLBACK TO call")
        self._db.execute("RELEASE call")
        if self._last_key() != last:  # the record of what failed can have them
            self._give_no_key_up_to(last)

    def release(self, savepoint: Any) -> None:
        self._db.execute("RELEASE call")

    def _last_key(self) -> int:
        return self._row("SELECT seq FROM sqlite_sequence WHERE name = 'objects'")[0]

    def _give_no_key_up_to(self, last: int) -> None:
        self._db.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'objects'", (last,))

    def begun(self) -> bool:
        return bool(self._row("SELECT begun FROM world")[0])

    def begin_world(self, startups: list[tuple[str, str]]) -> None:
        """The world has begun; what is left to do for it are these startups, each an object's id and a program."""
        self._db.execute("UPDATE world SET begun = 1")
        self._db.executemany("INSERT INTO startups VALUES (?, ?)", [(id, json.dumps(name)) for id, name in startups])

    def startups_left(self) -> list[tuple[str, str]]:
        with self._lock:
            rows = self._db.execute("SELECT object, program FROM startups ORDER BY rowid").fetchall()
        return [(id, json.loads(name)) for id, name in rows]

    def take_startup(self, id: str) -> bool:
        """Whether this startup was still left; it no longer is."""
        return self._db.execute("DELETE FROM startups WHERE object = ?", (id,)).rowcount == 1

    def entrance(self) -> str | None:
        found = self._row("SELECT entrance FROM world")[0]
        return None if found is None else json.loads(found)

    def set_entrance(self, id: str) -> None:
        self._db.execute("UPDATE world SET entrance = ?", (json.dumps(id),))

    def attached(self) -> list[tuple[str, str]]:
        """The id of each object whose components a backend gives, and the name of the backend."""
        with self._lock:
            rows = self._db.execute("SELECT object, backend FROM attached ORDER BY rowid").fetchall()
        return [(json.loads(id), json.loads(name)) for id, name in rows]

    def attach(self, id: str, backend: str) -> None:
        self._db.execute("INSERT INTO attached VALUES (?, ?)", (json.dumps(id), json.dumps(backend)))

    def detach(self, id: str) -> None:
        self._db.execute("DELETE FROM attached WHERE object = ?", (json.dumps(id),))

    def executions(self, after: int, before: int | None, limit: int, latest_first: bool, *, object: str = NOT_GIVEN,
                   program: str = NOT_GIVEN, caller: str | None = NOT_GIVEN, since: float = NOT_GIVEN,
                   failed: bool = NOT_GIVEN) -> list[tuple[int, str]]:
        """The number and record of the first `limit` executions between two numbers, in order or the latest first:
        those of an object, of a program with a name, called by an object or, with None, by none, at a time or later, and that failed or did not."""
        query, values = "SELECT number, record FROM executions WHERE number > ?", [after]
        if before is not None:
            query += " AND number < ?"
            values.append(before)
        for column, asked in (("object", object), ("program", program), ("caller", caller)):
            if asked is not NOT_GIVEN:
                query += f" AND {column} IS ?"
                values.append(None if asked is None else json.dumps(asked))
        if since is not NOT_GIVEN:
            query += " AND time >= ?"
            values.append(float(since))
        if failed is not NOT_GIVEN:
            query += " AND failed = ?"
            values.append(failed)
        with self._lock:
            return self._db.execute(f"{query} ORDER BY number {'DESC' if latest_first else 'ASC'} LIMIT ?", (*values, limit)).fetchall()

    def last_execution(self) -> int:
        return self._row("SELECT COALESCE(MAX(number), 0) FROM executions")[0]

    def record(self, number: int, object: str, program: str, caller: str | None, time: float, text: str, failed: bool = False) -> None:
        self._db.execute("INSERT INTO executions (number, object, program, caller, time, record, failed) VALUES (?, ?, ?, ?, ?, ?, ?)", (
            number, json.dumps(object), json.dumps(program), None if caller is None else json.dumps(caller),
            float(time), text, failed))

    def record_again(self, number: int, text: str) -> None:
        self._db.execute("UPDATE executions SET record = ? WHERE number = ?", (text, number))

    def record_changed(self, number: int, how: str, object: str, path: str) -> None:
        self._db.execute("INSERT OR IGNORE INTO changed_later VALUES (?, ?, ?, ?)",
                         (number, how, json.dumps(object), json.dumps(path)))

    def changed_later(self, number: int) -> list[tuple[str, str, str]]:
        """What an execution changed after its program returned: how, the id of the object and its path."""
        with self._lock:
            rows = self._db.execute("SELECT how, object, path FROM changed_later WHERE execution = ? ORDER BY rowid",
                                    (number,)).fetchall()
        return [(how, json.loads(id), json.loads(path)) for how, id, path in rows]

    def keep_unfinished(self, number: int, value: str) -> None:
        """This execution goes on."""
        self._db.execute("INSERT INTO unfinished (number, value) VALUES (?, ?)", (number, value))

    def forget_unfinished(self, number: int) -> None:
        """This execution has ended."""
        self._db.execute("DELETE FROM unfinished WHERE number = ?", (number,))

    def unfinished(self, number: int | None = None) -> list[tuple[int, str, bool, str]]:
        """The number of each execution that has not ended, or of this one, what is handed over with it, whether it was,
        and its record."""
        with self._lock:
            rows = self._db.execute("SELECT number, value, handed_over, record FROM unfinished JOIN executions USING (number) "
                                    "WHERE ?1 IS NULL OR number = ?1 ORDER BY number", (number,)).fetchall()
        return [(number, value, bool(handed_over), record) for number, value, handed_over, record in rows]

    def note_handed_over(self, number: int) -> None:
        """An execution that goes on was taken. This is a transaction of its own and no change of the world."""
        with self.transaction():
            self._db.execute("UPDATE unfinished SET handed_over = 1 WHERE number = ?", (number,))
            self._db.execute("COMMIT")

    def keep_outgoing(self, values: list[str]) -> None:
        self._db.executemany("INSERT INTO outgoing (value) VALUES (?)", [(value,) for value in values])

    def next_outgoing(self) -> tuple[int, str] | None:
        """The number and the text of the value that was registered first of those still to be sent."""
        return self._row("SELECT number, value FROM outgoing ORDER BY number LIMIT 1")

    def forget_outgoing(self, number: int) -> None:
        """It was handed over. This is a transaction of its own and no change of the world."""
        with self.transaction():
            self._db.execute("DELETE FROM outgoing WHERE number = ?", (number,))
            self._db.execute("COMMIT")

    def _row(self, query: str, *values: Any) -> tuple | None:
        with self._lock:
            return self._db.execute(query, values).fetchone()

    def entry(self, key: str) -> tuple[str, str] | None:
        row = self._row("SELECT container, name FROM objects WHERE id = ?", int(key))
        return (str(row[0]), row[1]) if row else None

    def component(self, key: str, name: str) -> str | None:
        if not is_text(name):
            return None
        row = self._row("SELECT id FROM objects WHERE container = ? AND name = ?", int(key), name)
        return str(row[0]) if row else None

    def components(self, key: str) -> Iterator[tuple[str, str]]:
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

    def _kept(self, key: str) -> tuple[dict[str, Any], bool]:
        """A content as it is stored, and whether a text of it is kept apart."""
        row = self._row("SELECT content FROM objects WHERE id = ?", int(key))
        if row is None:
            raise NoSuchObject("the object is gone")
        return json.loads(row[0]), self.PLACE in row[0]

    def content(self, key: str) -> dict[str, Any]:
        with self._lock:
            kept, apart = self._kept(key)
            return self._whole(int(key), kept) if apart else kept

    def _whole(self, key: int, value: Any) -> Any:
        """A value of a content with its bytes and with the texts that are kept apart."""
        if isinstance(value, list):
            return [self._whole(key, item) for item in value]
        if not isinstance(value, dict):
            return value
        if set(value) == {self.PLACE}:
            if isinstance(value[self.PLACE], dict):
                return base64.b64decode(self._whole(key, value[self.PLACE]["bytes"]))
            name = key, value[self.PLACE]
            if name not in self._texts:
                self._texts[name] = json.loads(self._row("SELECT value FROM apart WHERE object = ? AND digest = ?", *name)[0])
            return self._texts[name]
        return {name.replace("$$", "$", 1) if name.lstrip("$") == "apart" else name: self._whole(key, item) for name, item in value.items()}

    def _parted(self, value: Any, apart: dict[str, str] | None) -> Any:
        """A value of a content as it is stored. The long texts of it are added to `apart`, by their digests; without that they stay in it."""
        if isinstance(value, bytes):
            return {self.PLACE: {"bytes": self._parted(base64.b64encode(value).decode("ascii"), apart)}}
        if isinstance(value, str):
            if apart is None or len(value) <= self.APART:
                return value
            digest = hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()
            apart[digest] = value
            return {self.PLACE: digest}
        if isinstance(value, list):
            return [self._parted(item, apart) for item in value]
        if isinstance(value, dict):
            return {f"${name}" if isinstance(name, str) and name.startswith("$") and name.lstrip("$") == "apart" else name: self._parted(item, apart)
                    for name, item in value.items()}
        return value

    def _as_stored(self, content: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """A content as it is stored, and the texts of it that are kept apart, by their digests."""
        apart: dict[str, str] = {}
        try:
            return self._parted(dict(content), apart), apart
        except RecursionError as err:
            raise Refused(f"the content is not JSON: {err}") from None

    def whole_text(self, content: Mapping[str, Any]) -> str:
        """A content as one text, with nothing kept apart."""
        try:
            return self._text(self._parted(dict(content), None))
        except RecursionError as err:
            raise Refused(f"the content is not JSON: {err}") from None

    def of_whole_text(self, text: str) -> dict[str, Any]:
        return self._whole(0, json.loads(text))

    def _keep_apart(self, key: int, kept: Any, texts: Mapping[str, str]) -> dict[str, str]:
        """An object has this content as it is stored from now on, so the long texts whose digests are in it and no other. `texts` has those that it did not have
        before. Gives these, which are all that is written of them."""
        wanted: set[str] = set()

        def look(value: Any) -> None:
            if isinstance(value, dict) and set(value) == {self.PLACE} and isinstance(value[self.PLACE], str):
                wanted.add(value[self.PLACE])
            elif isinstance(value, (dict, list)):
                for item in value.values() if isinstance(value, dict) else value:
                    look(item)

        look(kept)
        there = {digest for digest, in self._db.execute("SELECT digest FROM apart WHERE object = ?", (key,))}
        for digest in there - wanted:
            self._db.execute("DELETE FROM apart WHERE object = ? AND digest = ?", (key, digest))
            self._texts.pop((key, digest), None)
        new = {digest: texts[digest] for digest in wanted - there}
        self._db.executemany("INSERT INTO apart VALUES (?, ?, ?)", [(key, digest, json.dumps(value)) for digest, value in new.items()])
        self._texts |= {(key, digest): value for digest, value in new.items()}
        return new

    def programs(self, key: str) -> Mapping[str, Any]:
        found = self.content(key).get("programs")
        return found if isinstance(found, dict) else {}

    def parameters(self, key: str) -> Mapping[str, Any]:
        found = self.content(key).get("parameters")
        return found if isinstance(found, dict) else {}

    def permissions(self, key: str) -> Any:
        written, last = self._kept(key)[0].get("permissions"), self._last_earlier()
        return earlier_permissions(written) if last is None or int(key) <= last else written

    def location(self, key: str) -> str | None:
        return self._kept(key)[0].get("location")

    def link(self, key: str) -> Any:
        return self._kept(key)[0].get("link")

    def links(self) -> Iterator[str]:
        for id, in self._pages("SELECT id FROM objects WHERE link = 1 AND id > ? ORDER BY id LIMIT ?"):
            yield str(id)

    def links_in(self, key: str) -> list[tuple[str, str]]:
        with self._lock:
            found = self._db.execute("SELECT name, id FROM objects WHERE container = ? AND link = 1 ORDER BY id", (int(key),)).fetchall()
        return [(name, str(id)) for name, id in found]

    def linked(self, key: str) -> list[tuple[str, Any]]:
        with self._lock:
            found = self._db.execute("SELECT one.name, link.content FROM objects AS link JOIN objects AS one ON link.container = one.id "
                                     "WHERE link.link = 1 AND one.container = ? ORDER BY link.id", (int(key),)).fetchall()
        return [(name, json.loads(content)["link"]) for name, content in found]

    def waits(self, key: str) -> list[dict[str, Any]] | None:
        return self._kept(key)[0].get("waits")

    def waiting(self) -> Iterator[str]:
        for id, in self._pages("SELECT id FROM objects WHERE waits = 1 AND id > ? ORDER BY id LIMIT ?"):
            yield str(id)

    def startups(self) -> Iterator[tuple[str, str]]:
        for id, content in self._pages("SELECT id, content FROM objects WHERE id > ? ORDER BY id LIMIT ?"):
            if (program := json.loads(content).get("startup")) is not None:
                yield str(id), program

    def _pages(self, query: str) -> Iterator[tuple]:
        """The rows of a query, read a page at a time. It takes the id to go on after, which begins each row,
        and how many rows to give."""
        last = 0
        while True:
            with self._lock:
                page = self._db.execute(query, (last, self.PAGE)).fetchall()
            yield from page
            if len(page) < self.PAGE:
                return
            last = page[-1][0]

    @staticmethod
    def _text(content: Mapping[str, Any]) -> str:
        try:
            text = json.dumps(dict(content), allow_nan=False)
        except (TypeError, ValueError, RecursionError) as err:
            raise Refused(f"the content is not JSON: {err}") from None
        if json.loads(text) != content:  # JSON would read back something else: a number as a key, a tuple
            raise Refused("the content is not JSON: it would not read back the same")
        return text

    @staticmethod
    def _flags(content: Mapping[str, Any]) -> tuple[bool, bool]:
        return content.get("link") is not None, content.get("waits") is not None

    def create(self, key: str, name: str, content: Mapping[str, Any], creator: str | None = None) -> str:
        return self._insert(key, name, with_permissions(content))

    def _insert(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        return self._insert_stored(key, name, *self._as_stored(content))

    def _insert_stored(self, key: str, name: str, content: Mapping[str, Any], texts: Mapping[str, str]) -> str:
        if not is_text(name):
            raise Refused(f"the name {name!r} is not valid text")
        text = self._text(content)
        try:
            made = self._db.execute("INSERT INTO objects (container, name, content, link, waits) "
                                    "VALUES (?, ?, ?, ?, ?)", (int(key), name, text, *self._flags(content))).lastrowid
        except sqlite3.IntegrityError as err:
            if err.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise Refused(f"the name {name!r} is taken") from None
            raise Refused("the container is gone") from None
        if texts:
            self._keep_apart(made, content, texts)
        return str(made)

    def change(self, key: str, content: Mapping[str, Any]) -> None:
        self._change_stored(key, *self._as_stored(content))

    def _change_stored(self, key: str, content: Mapping[str, Any], texts: Mapping[str, str]) -> dict[str, str]:
        """The content as it is stored, and the texts it has apart, at least those that are new. Gives these."""
        self._db.execute("UPDATE objects SET content = ?, link = ?, waits = ? WHERE id = ?",
                         (self._text(content), *self._flags(content), int(key)))
        return self._keep_apart(int(key), content, texts)

    def remove(self, key: str) -> None:
        self._texts.clear()
        self._db.execute(
            """WITH RECURSIVE inside(id) AS (
                VALUES (?) UNION ALL SELECT objects.id FROM objects JOIN inside ON objects.container = inside.id
            ) DELETE FROM objects WHERE id IN inside""",
            (int(key),),
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()


def is_text(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


_LINK_TAG = 0x20000000  # Windows marks every reparse point that stands for another file (symlink, junction) so.
_NOT_THERE = {errno.ENOENT, errno.ENOTDIR, errno.EINVAL, errno.ENAMETOOLONG}
_KeptSnapshot = tuple[dict[str, dict[str, int]], dict[str, list[tuple[str, str]]], set[str]]


def literal(directory: Path | str) -> str:
    """The path of a directory by which Windows takes the names of what is in it as they are, and has no limit on how long they are."""
    path = os.path.realpath(directory)
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def is_link(found: os.stat_result) -> bool:
    return stat.S_ISLNK(found.st_mode) or bool(getattr(found, "st_reparse_tag", 0) & _LINK_TAG)


def _appeared_at(file: str, found: os.stat_result) -> float | None:
    """When a file or directory was created, as its file system has it; None if it does not. Nothing that is done with the file changes it, unlike
    the other times of a file."""
    if (born := getattr(found, "st_birthtime", None)) is not None:
        return born
    if os.name == "nt":  # an earlier Python gives it under this name there
        return found.st_ctime
    return _born_on_linux(file) if sys.platform == "linux" else None


def _born_on_linux(file: str) -> float | None:
    """Python does not give this time on Linux; the call `statx` of the C library does, if the kernel and the file system know it."""
    try:
        statx = ctypes.CDLL(None, use_errno=True).statx
    except (OSError, AttributeError):
        return None
    statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_char_p]
    got = ctypes.create_string_buffer(256)  # `struct statx`: what was filled in is its first field, the time is at 80
    here, follow_no_link, birth = -100, 0x100, 0x800
    if statx(here, os.fsencode(file), follow_no_link, birth, got) != 0 or not struct.unpack_from("=I", got, 0)[0] & birth:
        return None
    seconds, nanoseconds = struct.unpack_from("=qI", got, 80)
    return seconds + nanoseconds / 1e9


@takes(optional={"text": "true to get text, which fails if the file is not UTF-8; without it, bytes"})
def _read_file(me: Any, arguments: dict[str, Any]) -> bytes | str:
    as_text = arguments.get("text", False)
    if not isinstance(as_text, bool):
        raise ValueError("text is true or false")
    data = me.content().get("data")
    if not isinstance(data, bytes):
        raise ValueError("there are no bytes in it")
    if not as_text:
        return data
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise ValueError(f"the file is not text in UTF-8, from byte {err.start} on; it can be read as bytes, without `text`") from None


@takes(optional={"text": "what the file is to hold, as text, which is written in UTF-8; this or `data`",
                 "data": "what the file is to hold, as bytes; this or `text`"})
def _write_file(me: Any, arguments: dict[str, Any]) -> None:
    given = _file_content(arguments)
    if not given:
        raise ValueError("what the file is to hold is given as `text` or as `data`")
    me.change(me.content() | given)


@takes({"name": "the name of the new file or directory"},
       {"text": "what the new file is to hold, as text, which is written in UTF-8",
        "data": "the same as bytes",
        "object": "the path of an object: the new file is to hold what the program `read` of that gives, such as an attachment of a message. Without `text`, `data` "
                  "or `object` it is a directory",
        "content": "the other fields of its content by their names, such as `permissions`, `programs` or `link`; without `permissions` every object may call every program "
                   "of it, and without `programs` it has those of every file or directory. Only the object that calls this may call `change_permissions` of it, "
                   "unless `permissions` names that program"})
def _create_in_directory(me: Any, arguments: dict[str, Any]) -> None:
    if unknown := arguments.keys() - _create_in_directory.parameters.keys():
        raise ValueError(f"a new file or directory is given no {', '.join(sorted(unknown))}")
    if "object" in arguments and {"text", "data"} & set(arguments):
        raise ValueError("what a file is to hold is given as `text`, as `data` or as `object`, not as several")
    content = arguments.get("content", {})
    if not isinstance(content, dict):
        raise ValueError("the other fields of the content are given by their names")
    held = held_by(me, arguments["object"]) if "object" in arguments else _file_content(arguments)
    if held and "data" in content:
        raise ValueError("what a file is to hold is given once, not in `content` as well")
    me.create_for_caller(arguments["name"], content | held)


def held_by(me: Any, object: Any) -> dict[str, Any]:
    """The content of a file that is to hold what the object at a path gives by its program `read`. Whoever called this has to be allowed to read that itself."""
    path = me.given_path(object) if isinstance(object, str) and object else None
    if path in (None, "/"):
        raise ValueError(f"there is no object {object!r}")
    if not me.lets(path, "read"):
        raise ValueError(f"{path!r} does not let {me.caller()['path']!r} call 'read'")
    return {"data": blocks.data_of(me.call(path, "read"))}


@takes()
def read_as_text(me: Any, _arguments: dict[str, Any]) -> None:
    """Give the text that a program reads out of the file that this object is, as content blocks: what it is and what is missing, the text, and for the pages of a PDF
    that have none their images. It takes longer than a change of the world may, so the execution goes on, and what it gives is the result it ends with."""
    me.go_on(me.call(me.path(), "read"))


def _file_content(arguments: dict[str, Any]) -> dict[str, Any]:
    """The content of a file from the bytes or the text that is given; no field if neither is."""
    if "text" not in arguments:
        if not isinstance(arguments.get("data", b""), bytes):
            raise ValueError("`data` is bytes; text is given as `text`")
        return {"data": arguments["data"]} if "data" in arguments else {}
    if "data" in arguments:
        raise ValueError("what a file is to hold is given as `text` or as `data`, not as both")
    if not isinstance(arguments["text"], str):
        raise ValueError("the text is text; bytes are given as `data`")
    return {"data": arguments["text"].encode("utf-8")}


@takes()
def _remove_file(me: Any, _arguments: dict[str, Any]) -> None:
    me.remove()


@takes(optional={"name": "what to remove in the directory; without it, the directory itself"})
def _remove_directory(me: Any, arguments: dict[str, Any]) -> None:
    if "name" in arguments:
        me.remove(arguments["name"])
    else:
        me.remove()


@takes({"permissions": 'what is to be different: `{program: {id of an object, "." for this object itself, or "*" for all others: true or false}}`, with "*" in place of a '
                       "program for all that are not named. What is not given here stays as it is"})
def _change_permissions(me: Any, arguments: dict[str, Any]) -> None:
    """Change who may call the programs of this object. Nothing else of it changes."""
    if unknown := arguments.keys() - _change_permissions.parameters.keys():
        raise ValueError(f"only permissions are changed, not {', '.join(sorted(unknown))}")
    given = arguments.get("permissions")
    if not isinstance(given, dict) or not all(isinstance(who, dict) and all(isinstance(may, bool) for may in who.values()) for who in given.values()):
        raise ValueError("permissions are given as `{program: {id of an object, \".\" or \"*\": true or false}}`")
    own = me.content()
    before = own["permissions"]
    # CHOICE, REPLACEABLE: what is given is added to what is there, and does not take its place. A program that was not named goes on from what held for it.
    me.change(own | {"permissions": before | {program: _who(before.get(program, before.get(ANY))) | who for program, who in given.items()}})


def _who(written: Any) -> dict[str, Any]:
    return written if isinstance(written, dict) else {}  # what cannot be read allows nobody (`programs.allows`)


class _UndoLog:
    """What one change did to files, noted on disk before each step, so that it can be undone after a crash.

    It is kept with the world and not in the directory it is about: other programs write there, and a log
    of theirs would be carried out here.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._log = folder / "log"

    def keep(self, data: bytes) -> str:
        """Put away the bytes a file had."""
        self.folder.mkdir(parents=True, exist_ok=True)
        name = uuid.uuid4().hex
        with open(self.folder / name, "xb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        return name

    def kept(self, name: str) -> bytes:
        return (self.folder / name).read_bytes()

    def note(self, did: str, place: str, held: str = "") -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self._log, "ab") as out:
            out.write(json.dumps([did, place, held]).encode() + b"\n")
            out.flush()
            os.fsync(out.fileno())

    def _lines(self) -> list[bytes]:
        try:
            return self._log.read_bytes().split(b"\n")[:-1]  # a line cut short by a crash was not acted on
        except FileNotFoundError:
            return []

    def notes(self) -> list[tuple[str, str, str]]:
        return [tuple(json.loads(line)) for line in self._lines()]

    def forget_last(self) -> None:
        with open(self._log, "r+b") as out:
            out.truncate(sum(len(line) + 1 for line in self._lines()[:-1]))
            out.flush()
            os.fsync(out.fileno())


class WorkDirectory:
    """A directory on disk: each file and directory in it is an object, looked up when asked for. The directory
    itself is none.

    The content of an object here is named fields, as that of any. Of a file the bytes are one of them, `data`, and are on the disk; all other fields are
    kept in the world's own file (`kept.KeptFields`), and so is what an object has that no file system holds: what a file contains, and the
    `data` of a directory. A file of which nothing is kept has the default permissions and the programs of every file, as a file system gives each
    file some permissions, and a directory those of every directory; so one that a command makes needs nothing written. When an object is created
    with bytes as `data` it is a file, and else a directory. A file whose content is given no bytes is empty, and has the bytes again that others write into it.

    A program in a content is source, or `{"native": name}`: `file.` or `directory.` and the name of one of these. A file has `read()`, `write(data)`
    and `remove()`, a directory `create(name, data)`, which makes a directory when there is no data, and `remove(name)`, without a name of the
    directory itself. `read(text=True)` gives text and not bytes, and `text` in place of `data` is written in UTF-8. Both have `change_permissions(permissions)`.
    Who may call that is an entry of the permissions like any: what creates the object, if nothing else is given, and every object if nobody knows what
    created it, as when a command did (CHOICE, REPLACEABLE).

    A symbolic link on the disk is not an object, wherever it points: followed, it would lead out of the directory, or give one object two containers.

    A file that takes the place of another between two looks of the world is the same object with another content, as when an editor saves by putting a
    new file there. If the world knows that the one before is gone, or creates the new one itself, that is another object: a key says which one it is of those that
    were at its place (`kept`). A file that a command moves to another place is another object there.

    What a change removes waits in the directory `HELD` until the change is committed. `HELD` is no object. Nor is the storage of the world, which is here too,
    or anything else at the top level whose name begins as its name (`is_storage`).

    A `place` below is the path of a file below the directory, which a key names as long as the object is there.
    """

    top = ""
    shared = True
    HELD = ".harness-removed"
    FILE_PROGRAMS: Mapping[str, Native] = {"read": _read_file, "write": _write_file, "remove": _remove_file, READ_AS_TEXT: read_as_text,
                                            CHANGE_PERMISSIONS: _change_permissions}
    DIRECTORY_PROGRAMS: Mapping[str, Native] = {"create": _create_in_directory, "remove": _remove_directory, CHANGE_PERMISSIONS: _change_permissions}

    def __init__(self, directory: Path | str) -> None:
        base = os.path.realpath(directory)
        if not os.path.isdir(base):
            raise Refused(f"{directory} is not a directory")
        self._plain, self._base = base, literal(base)
        self._undo: _UndoLog | None = None
        self._natives = {f"{kind}.{name}": program for kind, programs in (("file", self.FILE_PROGRAMS), ("directory", self.DIRECTORY_PROGRAMS))
                         for name, program in programs.items()}
        self._numbered = 0  # the last number that an object was given in the change under way

    def keep_in(self, kept: KeptFields) -> None:
        self._kept = kept

    def _file(self, place: str) -> str:
        return os.path.join(self._base, *place.split("/")) if place else self._base

    def _found(self, place: str) -> os.stat_result | None:
        """The state of the file or directory at a place. The real path must be the one the place spells:
        a link on the way, or another spelling of a name (its case, a short name), makes them differ."""
        file = self._file(place)
        if self._is_reserved(place.partition("/")[0]):
            return None
        try:
            if os.path.realpath(file) != file:
                names = place.split("/")
                for end in range(1, len(names) + 1):
                    if is_link(os.lstat(self._file("/".join(names[:end])))):
                        raise Refused(f"{'/'.join(names[:end])!r} is a link; a link is not followed")
                return None
            found = os.lstat(file)
        except OSError as err:
            if err.errno in _NOT_THERE:
                return None
            raise
        return found if stat.S_ISDIR(found.st_mode) or stat.S_ISREG(found.st_mode) else None

    @classmethod
    def _is_reserved(cls, name: str) -> bool:
        """Whether what has this name at the top level is no object."""
        return name == cls.HELD or is_storage(name)

    def _is_directory(self, place: str) -> bool:
        found = self._found(place)
        return found is not None and stat.S_ISDIR(found.st_mode)

    def _place(self, key: str) -> str | None:
        """Where the file with this key is, if it is there. None if the world knows it to be gone, and for what is no file."""
        way = steps(key) if key else []
        if key and not way or any(not self._can_name(step.name) or self._kept.number(step.container, step.name) != step.number for step in way):
            return None
        return "/".join(step.name for step in way)

    def _state(self, key: str) -> tuple[str, os.stat_result] | None:
        """The place of a file or directory and its state; None if no such object is there."""
        place = self._place(key)
        found = None if place is None else self._found(place)
        return None if found is None else (place, found)

    def _directory(self, key: str) -> str | None:
        """The place of a directory; None if the object is none."""
        found = self._state(key)
        return found[0] if found is not None and stat.S_ISDIR(found[1].st_mode) else None

    @staticmethod
    def _can_name(name: str) -> bool:
        """Whether a file can have this name here. Not every text can be encoded as the file system has its names: a lone surrogate cannot on Linux."""
        try:
            os.fsencode(name)
        except UnicodeError:
            return False
        return "\0" not in name and not (os.name == "nt" and ("\\" in name or ":" in name))

    def entry(self, key: str) -> tuple[str, str] | None:
        if not (way := steps(key)):
            return None
        container, name, _, _ = way[-1]
        if self._kept.is_inside(key):
            there = (container == self.top or self.entry(container) is not None) and self.component(container, name) == key
        else:
            there = self._state(key) is not None
        return (container, name) if there else None

    def component(self, key: str, name: str) -> str | None:
        if self._can_name(name) and (place := self._directory(key)) is not None:
            # The real path keeps the asked spelling on a Mac, so there it is compared with the names themselves.
            if (sys.platform != "darwin" or name in os.listdir(self._file(place))) and self._found(joined(place, name)) is not None:
                return joined(key, name, self._kept.number(key, name))
        return self._kept.component(key, name)

    def components(self, key: str) -> Iterator[tuple[str, str]]:
        files = set()
        if (place := self._directory(key)) is not None:
            numbers = self._kept.numbers_in(key)
            for entry, _ in self._entries(place):
                files.add(entry.name)
                yield entry.name, joined(key, entry.name, numbers.get(entry.name))
        yield from ((name, found) for name, found in self._kept.components(key) if name not in files)

    def _entries(self, place: str) -> Iterator[tuple[os.DirEntry, os.stat_result]]:
        """Each file and directory in a directory, in the order of their names, with its state."""
        with os.scandir(self._file(place)) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
        for entry in entries:
            if not place and self._is_reserved(entry.name):
                continue
            try:
                found = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not is_link(found) and (stat.S_ISDIR(found.st_mode) or stat.S_ISREG(found.st_mode)):
                yield entry, found

    def containers(self, key: str) -> Iterator[str]:
        holding = self._kept.containers()
        if (place := self._directory(key)) is not None:
            numbers = self._kept.numbers_in(key)
            for entry, found in self._entries(place):
                inside = joined(key, entry.name, numbers.get(entry.name))
                if stat.S_ISDIR(found.st_mode) or inside in holding:
                    yield inside
        yield from (found for _, found in self._kept.components(key) if found in holding)

    def appeared(self, key: str) -> Iterator[tuple[str, str, float | None]]:
        if (place := self._directory(key)) is not None:
            numbers = self._kept.numbers_in(key)
            yield from ((entry.name, joined(key, entry.name, numbers.get(entry.name)), _appeared_at(entry.path, found)) for entry, found in self._entries(place))
        yield from ((name, found, None) for name, found in self._kept.components(key))

    def _defaults(self, directory: bool) -> dict[str, Any]:
        """The fields of a file or directory of which nothing is kept, but for the bytes."""
        kind, programs = ("directory", self.DIRECTORY_PROGRAMS) if directory else ("file", self.FILE_PROGRAMS)
        return {"permissions": default_permissions(), "programs": natives(kind, programs)}

    def content(self, key: str, *, data: bool = True) -> dict[str, Any]:
        kept = self._kept.get(key)
        if kept is not None and kept.inside:
            return kept.content
        found = self._state(key)
        if found is None:
            raise NoSuchObject("the object is gone")
        place, state = found
        directory = stat.S_ISDIR(state.st_mode)
        fields = self._defaults(directory) if kept is None else kept.content
        if directory or kept is not None and kept.bare and state.st_size == 0:
            return fields
        fields.pop("data", None)
        return {"data": Path(self._file(place)).read_bytes()} | fields if data else fields

    def file_size(self, key: str) -> int | None:
        kept, found = self._kept.get(key), self._state(key)
        if found is None or not stat.S_ISREG(found[1].st_mode) or kept is not None and kept.bare and found[1].st_size == 0:
            return None
        return found[1].st_size

    def programs(self, key: str) -> Mapping[str, Any]:
        found = self._fields(key).get("programs")
        return {name: self._natives.get(native_name(program), program) for name, program in found.items()} if isinstance(found, dict) else {}

    def parameters(self, key: str) -> Mapping[str, Any]:
        found = self._fields(key).get("parameters")
        return found if isinstance(found, dict) else {}

    def permissions(self, key: str) -> Any:
        return self._fields(key).get("permissions")

    def _fields(self, key: str) -> dict[str, Any]:
        return self.content(key, data=False)

    def _field(self, key: str, name: str) -> Any:
        """A field that a file has only if it is kept, without looking at the file."""
        kept = self._kept.get(key)
        return None if kept is None else kept.content.get(name)

    def location(self, key: str) -> str | None:
        return self._field(key, "location")

    def link(self, key: str) -> Any:
        return self._field(key, "link")

    def waits(self, key: str) -> list[dict[str, Any]] | None:
        return self._field(key, "waits")

    def links(self) -> Iterator[str]:
        return self._kept.having("link")

    def waiting(self) -> Iterator[str]:
        return self._kept.having("waits")

    def moved(self) -> Iterator[str]:
        return self._kept.having("moved")

    def startups(self) -> Iterator[tuple[str, str]]:
        return ((key, self._field(key, "startup")) for key in self._kept.having("startup"))

    def links_in(self, key: str) -> Iterator[tuple[str, str]]:
        return ((name, found) for name, found in self._kept.links_in(key) if self._is_there(found))

    def linked(self, key: str) -> Iterator[tuple[str, Any]]:
        for link in self.links():
            way = steps(link)
            if len(way) > 1 and way[-2].container == key and self._is_there(link):
                yield way[-2].name, self.link(link)

    def _is_there(self, key: str) -> bool:
        """Whether an object is there. One that cannot be looked at is taken to be."""
        try:
            return self.entry(key) is not None
        except Refused:
            return False
        except OSError:
            return True

    def note(self, key: str) -> None:
        self._kept.note(key)

    def lost(self, keys: Iterable[str]) -> set[str]:
        kept = {*self._kept.keys(), *self._kept.noted()}
        return {key for key in kept if not self._is_there(key)} | {key for key in keys if self._place(key) is not None and not self._is_there(key)}

    def kept_snapshot(self) -> _KeptSnapshot:
        """Snapshot `kept` tables once so directory scanning and loss checks can run outside the world store lock."""
        return self._kept.snapshot()

    def _scan_dir(self, place: str) -> tuple[list[str], list[str]] | None:
        """Return `(regular_file_names, subdir_names)` in `place` in one `scandir` pass."""
        path = self._file(place)
        try:
            st = os.lstat(path)
        except OSError as err:
            if err.errno in _NOT_THERE:
                return None
            raise
        if is_link(st):
            raise Refused(f"{place!r} is a link; a link is not followed")
        if not stat.S_ISDIR(st.st_mode):
            return None
        files: list[str] = []
        dirs: list[str] = []
        for entry, found in self._entries(place):
            if stat.S_ISDIR(found.st_mode):
                dirs.append(entry.name)
            else:
                files.append(entry.name)
        return files, dirs

    def _place_in(self, key: str, numbers_by_dir: dict[str, dict[str, int]]) -> str | None:
        way = steps(key) if key else []
        if key and not way or any(not self._can_name(step.name) or numbers_by_dir.get(step.container, {}).get(step.name) != step.number for step in way):
            return None
        return "/".join(step.name for step in way)

    def _is_there_in(self, key: str, numbers_by_dir: dict[str, dict[str, int]], inside_keys: set[str]) -> bool:
        try:
            way = steps(key)
            if not way:
                return False
            current = key
            while current in inside_keys:
                parent_way = steps(current)
                if not parent_way:
                    return False
                container = parent_way[-1].container
                if container == self.top:
                    return True
                current = container
            place = self._place_in(current, numbers_by_dir)
            return place is not None and self._found(place) is not None
        except Refused:
            return False
        except OSError:
            return True

    def lost_from_snapshot(self, snapshot: _KeptSnapshot, keys: Iterable[str]) -> set[str]:
        """Same as `lost(keys)`, using a pre-captured `kept` snapshot so it can run outside the world store lock."""
        numbers_by_dir, inside_by_dir, tracked = snapshot
        inside_keys = {k for pairs in inside_by_dir.values() for _, k in pairs}
        missing = {key for key in tracked if not self._is_there_in(key, numbers_by_dir, inside_keys)}
        for key in keys:
            if key not in missing and self._place_in(key, numbers_by_dir) is not None and not self._is_there_in(key, numbers_by_dir, inside_keys):
                missing.add(key)
        return missing

    def scan_tree(self, snapshot: _KeptSnapshot, hidden_top: Collection[str] = ()) -> tuple[dict[str, str], set[str], set[str]]:
        """Single-pass, lock-free scan of visible objects in this directory using a pre-captured `kept` snapshot."""
        numbers_by_dir, inside_by_dir, tracked = snapshot
        hidden = set(hidden_top)
        present: dict[str, str] = {}
        unreadable: set[str] = set()
        dir_stack: list[tuple[str, str]] = [("", self.top)]
        inside_stack: list[str] = []
        while dir_stack:
            place, dir_key = dir_stack.pop()
            try:
                scanned = self._scan_dir(place)
            except (OSError, WorldError) as err:
                _LOG.info("%r cannot be looked at: %s", dir_key, err)
                unreadable.add(dir_key)
                continue
            numbers = numbers_by_dir.get(dir_key, {})
            disk_names: set[str] = set()
            if scanned is not None:
                files, dirs = scanned
                for name in files:
                    disk_names.add(name)
                    if dir_key == self.top and name in hidden:
                        continue
                    child_key = joined(dir_key, name, numbers.get(name))
                    present[child_key] = dir_key
                    if child_key in inside_by_dir:
                        inside_stack.append(child_key)
                for name in dirs:
                    disk_names.add(name)
                    if dir_key == self.top and name in hidden:
                        continue
                    child_key = joined(dir_key, name, numbers.get(name))
                    present[child_key] = dir_key
                    dir_stack.append((f"{place}/{name}" if place else name, child_key))
            for name, child_key in inside_by_dir.get(dir_key, ()):
                if name in disk_names or dir_key == self.top and name in hidden:
                    continue
                present[child_key] = dir_key
                if child_key in inside_by_dir:
                    inside_stack.append(child_key)
        while inside_stack:
            parent_key = inside_stack.pop()
            for _, child_key in inside_by_dir.get(parent_key, ()):
                present[child_key] = parent_key
                if child_key in inside_by_dir:
                    inside_stack.append(child_key)
        missing_tracked: set[str] = set()
        inside_keys: set[str] | None = None
        for key in tracked:
            if key in present:
                continue
            if unreadable and (self.top in unreadable or any(key == u or key.startswith(f"{u}/") for u in unreadable)):
                continue
            way = steps(key)
            if way and way[0].name in hidden:
                if inside_keys is None:
                    inside_keys = {k for pairs in inside_by_dir.values() for _, k in pairs}
                if self._is_there_in(key, numbers_by_dir, inside_keys):
                    continue
            missing_tracked.add(key)
        return present, unreadable, missing_tracked

    def forget(self, keys: Collection[str]) -> None:
        keys = set(keys)
        for key in keys:
            way = steps(key)
            if any(step.container in keys for step in way):
                continue  # it is forgotten with that
            if self._is_there(key):
                continue  # only hidden, by an object of the top level with its name
            self._kept.forget(key)
            for step in way:
                if self._kept.number(step.container, step.name) != step.number:
                    break
                if not self._is_there(step.key):
                    self._kept.forget(step.key)
                    self._number(step.container, step.name)
                    break

    def _new_number(self) -> int:
        self._numbered = self._kept.new_number()
        return self._numbered

    def _number(self, container: str, name: str) -> int:
        """What is found at a place from now on is another object than what was there."""
        number = self._new_number()
        self._kept.set_number(container, name, number)
        return number

    def _changing(self) -> _UndoLog:
        if self._undo is None:
            raise RuntimeError("files change only as part of a change of the world")
        return self._undo

    def create(self, key: str, name: str, content: Mapping[str, Any], creator: str | None = None) -> str:
        content = with_permissions(content)
        container = self._directory(key)
        if container is None:
            return self._create_inside(key, name, self._permitting(content, creator))
        data = content.get("data")
        if not isinstance(data, bytes):
            data = None
        fields = content if data is None else {field: value for field, value in content.items() if field != "data"}
        if fields.get("programs") is None:
            fields["programs"] = self._defaults(data is None)["programs"]
        fields = self._permitting(fields, creator)
        self._kept.text(fields)  # it can be kept
        if not key and name.lower() == self.HELD:
            raise Refused(f"the name {name!r} is kept for what a change removes")
        if not key and is_storage(name):
            raise Refused(f"names that begin with {STORAGE!r} are kept for the world")
        if not self._can_name(name) or os.name == "nt" and not self._opens_plainly(container, name):
            raise Refused(f"the name {name!r} cannot name a file here")
        place = joined(container, name)
        if os.path.lexists(self._file(place)) or self._kept.component(key, name) is not None:
            raise Refused(f"the name {name!r} is taken")
        undo = self._changing()
        undo.note("created", place)
        try:
            if data is None:
                os.mkdir(self._file(place))
            else:
                self._write_new(self._file(place), data)
        except FileExistsError:
            undo.forget_last()
            raise Refused(f"the name {name!r} is taken") from None
        except (OSError, UnicodeError) as err:
            undo.forget_last()
            if isinstance(err, UnicodeError) or err.errno in _NOT_THERE:
                raise Refused(f"the name {name!r} cannot name a file here") from None
            raise
        self._kept.forget(joined(key, name, self._kept.number(key, name)))  # what was there before, if that is gone unnoticed
        number = self._number(key, name)
        made = Step(key, name, number, joined(key, name, number))
        self._keep(made, fields, directory=data is None)
        return made.key

    def _permitting(self, content: dict[str, Any], creator: str | None) -> dict[str, Any]:
        """The content of a new object in which its permissions say who may change them, if it has the program for that."""
        programs = content.get("programs")
        for name, program in programs.items() if isinstance(programs, dict) else ():
            if self._natives.get(native_name(program)) is _change_permissions:
                content = content | {"permissions": permitting(content["permissions"], name, creator)}
        return content

    def _create_inside(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        """Create an object in one that is no directory."""
        if self.entry(key) is None:
            raise Refused("the container is gone")
        if not is_text(name):
            raise Refused(f"the name {name!r} is not valid text")
        if self.component(key, name) is not None:
            raise Refused(f"the name {name!r} is taken")
        number = self._new_number()
        made = Step(key, name, number, joined(key, name, number))
        self._kept.put(made, content, inside=True)
        return made.key

    def _keep(self, at: Step, fields: Mapping[str, Any], *, directory: bool, bare: bool = False) -> None:
        """Keep the fields of a file or directory, unless they are those of any."""
        if not bare and fields == self._defaults(directory):
            self._kept.drop(at.key)
        else:
            self._kept.put(at, fields, bare=bare)

    def _opens_plainly(self, place: str, name: str) -> bool:
        """Whether other Windows programs reach the name as it is: not a device, no dot or space at the end."""
        file = os.path.join(self._plain, *place.split("/"), name) if place else os.path.join(self._plain, name)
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

    def change(self, key: str, content: Mapping[str, Any]) -> None:
        self._changing()
        if self._kept.is_inside(key):
            self._kept.put(steps(key)[-1], content, inside=True)
            return
        found = self._state(key)
        if found is None:
            raise NoSuchObject("the object is gone")
        (place, state), at = found, steps(key)[-1]
        if stat.S_ISDIR(state.st_mode):
            self._keep(at, content, directory=True)
            return
        bare = not isinstance(content.get("data"), bytes)
        fields = content if bare else {field: value for field, value in content.items() if field != "data"}
        self._kept.text(fields)  # it can be kept
        self._write(place, b"" if bare else content["data"])
        self._keep(at, fields, directory=False, bare=bare)

    def _write(self, place: str, data: bytes) -> None:
        """Give a file other bytes. If they are the same nothing is written, and the time at which the file was changed stays."""
        if Path(self._file(place)).read_bytes() == data:
            return
        undo = self._changing()
        try:
            out = open(self._file(place), "r+b")
        except PermissionError as err:
            raise Refused(f"{place!r} may not be changed: {err.strerror}") from None
        with out:  # the same file with other bytes: who may open it and what runs it stay as they are
            undo.note("changed", place, undo.keep(out.read()))
            self._overwrite(out, data)

    @staticmethod
    def _overwrite(out: Any, data: bytes) -> None:
        out.seek(0)
        out.write(data)
        out.truncate()
        out.flush()

    def remove(self, key: str) -> None:
        undo = self._changing()
        if self._kept.is_inside(key):
            self._kept.forget(key)
            return
        found = self._state(key)
        if found is None:
            raise NoSuchObject("the object is gone")
        place, held, name = found[0], os.path.join(self._base, self.HELD), uuid.uuid4().hex
        os.makedirs(held, exist_ok=True)
        if os.path.realpath(held) != held:
            raise Refused(f"{self.HELD!r} is a link; a link is not followed")
        undo.note("removed", place, name)
        # Taken out of the tree in one step: a file still in use refuses the whole removal, not half of it.
        try:
            os.rename(self._file(place), os.path.join(held, name))
        except OSError as err:
            undo.forget_last()
            if isinstance(err, PermissionError):
                raise Refused(f"{place!r} is in use or may not be removed: {err.strerror}") from None
            raise

    def begin(self, folder: Path, number: int) -> None:
        for left in sorted(folder.iterdir()) if folder.is_dir() else ():
            undo = _UndoLog(left)
            if int(left.name) >= number:
                self._take_back(undo)
            self._discard(undo)
        self._undo, self._numbered = _UndoLog(folder / str(number)), 0

    def reading(self) -> AbstractContextManager[None]:
        return nullcontext()

    def savepoint(self) -> int:
        return len(self._changing().notes())

    def rollback_to(self, savepoint: int) -> None:
        self._take_back(self._changing(), savepoint)
        self._kept.give_no_number_up_to(self._numbered)  # the world's own file is as it was at the savepoint

    def release(self, savepoint: int) -> None:
        pass

    def prepare(self) -> None:
        pass  # each step is done already

    def commit(self) -> None:
        undo, self._undo = self._changing(), None
        self._discard(undo)

    def rollback(self) -> None:
        undo, self._undo = self._undo, None
        if undo is not None:
            self._take_back(undo)
            self._discard(undo)

    def _take_back(self, undo: _UndoLog, but: int = 0) -> None:
        """Undo the noted steps `but` for so many of the first, the last one first. Each is forgotten once undone, so this can be cut short
        and done again. What another program changed in the meantime is left as it is."""
        for did, place, name in reversed(undo.notes()[but:]):
            file, held = self._file(place), os.path.join(self._base, self.HELD, name)
            try:
                in_place = self._is_directory(place.rpartition("/")[0])
                found = self._found(place) if in_place else None
            except Refused:
                in_place, found = False, None
            if did == "created" and found is not None:
                if not stat.S_ISDIR(found.st_mode):
                    self._delete(file)
                elif not os.listdir(file):
                    os.rmdir(file)
            elif did == "changed" and found is not None and stat.S_ISREG(found.st_mode):
                with open(file, "r+b") as out:
                    self._overwrite(out, undo.kept(name))
            elif did == "removed" and os.path.lexists(held):
                if in_place and not os.path.lexists(file):
                    os.rename(held, file)
                else:
                    _LOG.warning("%r cannot be put back: its place was changed by another program", place)
                    self._delete(held)
            undo.forget_last()

    def _discard(self, undo: _UndoLog) -> None:
        """Clear away what is only needed to undo a change. What is still in use is left for the next time."""
        if not undo.folder.is_dir():
            return
        held = os.path.join(self._base, self.HELD)
        try:
            for did, _, name in undo.notes():
                if did == "removed":
                    self._delete(os.path.join(held, name))
            shutil.rmtree(undo.folder)
        except OSError as err:
            _LOG.warning("%s is cleared away later: %s", undo.folder, err)
        for folder in (held, undo.folder.parent, undo.folder.parent.parent):
            try:
                os.rmdir(folder)
            except OSError:
                pass  # not empty, or not there

    @staticmethod
    def _delete(file: str) -> None:
        from harness_agent.memory.state import rmtree_force

        if not os.path.lexists(file):
            return
        if os.path.isdir(file):
            rmtree_force(file)
            return
        try:
            os.unlink(file)
        except PermissionError:  # Windows does not delete a read-only file
            os.chmod(file, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(file)

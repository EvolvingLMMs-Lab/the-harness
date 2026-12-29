"""The tables in the files of a world, each said once: a new file is laid out by them, and one of an earlier version is brought to them (`upgrade`).

Every statement does nothing where what it makes is there already.
"""

from __future__ import annotations

import os
import sqlite3

from harness_agent.world import kept

# What a file has that holds objects, whichever part of the world they are.
OBJECTS = (
    """CREATE TABLE IF NOT EXISTS objects (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        container INTEGER REFERENCES objects(id),
        name      TEXT NOT NULL,
        content   TEXT NOT NULL,
        link      INTEGER NOT NULL DEFAULT 0, -- whether the content has the field `link`
        waits     INTEGER NOT NULL DEFAULT 0, -- and the field `waits`
        UNIQUE (container, name),
        CHECK ((id = 0) = (container IS NULL))
    )""",
    "CREATE INDEX IF NOT EXISTS objects_in_order ON objects (container, id)",
    "CREATE INDEX IF NOT EXISTS links ON objects (id) WHERE link = 1",
    "CREATE INDEX IF NOT EXISTS waiting ON objects (id) WHERE waits = 1",
    "INSERT OR IGNORE INTO objects (id, container, name, content) VALUES (0, NULL, '', '{}')",
    # The long texts of the contents. `value` is JSON, as all text here that can be any.
    """CREATE TABLE IF NOT EXISTS apart (
        object INTEGER NOT NULL REFERENCES objects (id) ON DELETE CASCADE,
        digest TEXT NOT NULL,
        value  TEXT NOT NULL,
        PRIMARY KEY (object, digest)
    )""",
    """CREATE TABLE IF NOT EXISTS world (
        changes  INTEGER NOT NULL,
        begun    INTEGER NOT NULL,
        entrance TEXT  -- the object external events enter at
    )""",
    "INSERT INTO world SELECT 0, 0, NULL WHERE NOT EXISTS (SELECT 1 FROM world)",
)

# What the world's own file has besides: what is so of the world as a whole, and of the objects of all its storages.
WORLD = (
    *OBJECTS,
    "CREATE TABLE IF NOT EXISTS attached (object TEXT PRIMARY KEY, backend TEXT NOT NULL UNIQUE)",
    # The startups still to be executed: the id of the object and, as JSON, the program.
    "CREATE TABLE IF NOT EXISTS startups (object TEXT PRIMARY KEY, program TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS executions (
        number  INTEGER PRIMARY KEY,
        object  TEXT NOT NULL,
        program TEXT NOT NULL,
        caller  TEXT, -- NULL when no object called
        time    REAL NOT NULL,
        record  TEXT NOT NULL,
        failed  INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS executions_of ON executions (object, number)",
    "CREATE INDEX IF NOT EXISTS executions_for ON executions (caller, number)",
    "CREATE INDEX IF NOT EXISTS executions_named ON executions (program, number)",
    "CREATE INDEX IF NOT EXISTS executions_of_named ON executions (object, program, number)",
    # The executions that have not ended: the value handed over with each, and whether it was taken.
    """CREATE TABLE IF NOT EXISTS unfinished (
        number      INTEGER PRIMARY KEY REFERENCES executions (number),
        value       TEXT NOT NULL,
        handed_over INTEGER NOT NULL DEFAULT 0
    )""",
    # What they changed after their program returned: each object once for each way.
    """CREATE TABLE IF NOT EXISTS changed_later (
        execution INTEGER NOT NULL,
        how       TEXT NOT NULL,
        object    TEXT NOT NULL,
        path      TEXT NOT NULL,
        UNIQUE (execution, object, how)
    )""",
    # What a file held before and after a change, in the order of the changes, compressed. No size: there was no such file. A size and no bytes: these were too many to keep.
    """CREATE TABLE IF NOT EXISTS file_changes (
        number      INTEGER PRIMARY KEY,
        execution   INTEGER NOT NULL,
        part        INTEGER NOT NULL, -- 0 for what the program itself changed (`programs.FileChange`)
        path        TEXT NOT NULL,
        before_size INTEGER,
        before      BLOB,
        after_size  INTEGER,
        after       BLOB
    )""",
    "CREATE INDEX IF NOT EXISTS file_changes_of ON file_changes (execution, part)",
    # A number is never given twice, so it tells one value from every other.
    "CREATE TABLE IF NOT EXISTS outgoing (number INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS creations (seed TEXT NOT NULL, number INTEGER NOT NULL)",  # how many there were
    "INSERT INTO creations SELECT drawn_seed(), 0 WHERE NOT EXISTS (SELECT 1 FROM creations)",
    # Every object that a change of the world created in a storage that is not shared.
    """CREATE TABLE IF NOT EXISTS signals (
        number    INTEGER PRIMARY KEY, -- which creation it was
        object    TEXT NOT NULL UNIQUE,
        container TEXT NOT NULL,
        moved     INTEGER NOT NULL, -- whether the content has the field `location`
        strength  REAL NOT NULL,
        within    REAL, -- no signal of what was ever contained in the object is stronger; NULL if nothing was
        time      REAL  -- when it appeared; NULL if that is not known
    )""",
    "CREATE INDEX IF NOT EXISTS strongest_in ON signals (container, strength DESC, number DESC) WHERE moved = 0",
    "CREATE INDEX IF NOT EXISTS strongest_within ON signals (container, within DESC, number DESC) WHERE within IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS moved ON signals (number) WHERE moved = 1",
    "CREATE INDEX IF NOT EXISTS appeared_in ON signals (container, time)",
    # The objects of shared storages whose strength was computed. Those that are `noticed` the world knows to be there: the ones it created, and all of
    # them while something waits for signals.
    """CREATE TABLE IF NOT EXISTS seen (
        object   TEXT PRIMARY KEY,
        strength REAL NOT NULL,
        time     REAL,
        noticed  INTEGER NOT NULL DEFAULT 1
    )""",
    "CREATE TABLE IF NOT EXISTS storages (name TEXT PRIMARY KEY)",  # those whose objects all were given a strength, or seen
    # What arrived and has no program executed yet: the id of the object, what it waits for, and the value of the event.
    """CREATE TABLE IF NOT EXISTS arrivals (
        number INTEGER PRIMARY KEY AUTOINCREMENT,
        object TEXT NOT NULL,
        wait   TEXT NOT NULL,
        value  TEXT NOT NULL
    )""",
    # Of each wait for the clock with an interval the time up to which the world has looked for it.
    "CREATE TABLE IF NOT EXISTS reached (object TEXT NOT NULL, wait TEXT NOT NULL, time REAL NOT NULL, PRIMARY KEY (object, wait))",
    *kept.TABLES,
)


def lay_out(db: sqlite3.Connection, layout: tuple[str, ...]) -> None:
    db.create_function("drawn_seed", 0, lambda: os.urandom(32).hex())
    for statement in layout:
        db.execute(statement)


def columns(db: sqlite3.Connection) -> dict[str, dict[str, str]]:
    """The tables there are, and of each its columns with what was declared of them."""
    names = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {table: {name: kind + (" NOT NULL" if needed else "") + ("" if value is None else f" DEFAULT {value}")
                    for _, name, kind, needed, value, _ in db.execute(f"PRAGMA table_info({table})")} for table in names}

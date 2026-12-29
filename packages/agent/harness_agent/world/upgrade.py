"""A file of a world that an earlier version wrote becomes one of this version.

This is the only place that knows what the earlier ones were like. It does not go from one to the next: whatever the file lacks of the present
`layout` is added, what is no longer there is dropped, and what was said in an earlier way is said in the present one. From then on nothing tells the file from
one that this version made. An earlier version no longer opens it.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Any

from harness_agent.world import layout
from harness_agent.world.backends import (ANY, CHANGE_PERMISSIONS, READ_AS_TEXT, WorldStore, default_permissions,
                                          natives, permitting)


def is_earlier(store: WorldStore) -> bool:
    return store.format() != store.FORMAT


def upgrade(store: WorldStore) -> None:
    """Part of a transaction of the file. What of it can only be found by looking at the world is left to that (`World._adopt`)."""
    db, found = store._db, store.format()
    before = layout.columns(db)
    # Each object is created with permissions. Those up to this one were there before that was so; a file that says nothing of it is from before.
    last = db.execute("SELECT last FROM earlier" if "earlier" in before else "SELECT MAX(id) FROM objects").fetchone()[0]
    _lay_out(db, store.LAYOUT, before)
    for id, text in db.execute("SELECT id, content FROM objects WHERE id BETWEEN 1 AND ?", (last,)).fetchall():
        content = json.loads(text)
        db.execute("UPDATE objects SET content = ? WHERE id = ?", (json.dumps(content | {"permissions": _permissions(content.get("permissions"))}), id))
    if "time" not in before.get("signals", {"time": None}):
        times = [(time, json.dumps(id)) for id, (time, _) in store.recorded_creations().items()]
        for table in ("signals", "seen"):
            db.executemany(f"UPDATE {table} SET time = ? WHERE object = ?", times)
    if "kept" in before and found < 13:
        _let_change_permissions(store)
    store.set_format()


def _lay_out(db: sqlite3.Connection, wanted: tuple[str, ...], before: dict[str, dict[str, str]]) -> None:
    with closing(sqlite3.connect(":memory:")) as new:
        layout.lay_out(new, wanted)
        now = layout.columns(new)
    for table, there in before.items():
        if table not in now:
            db.execute(f"DROP TABLE {table}")
            continue
        for column, declared in now[table].items():
            if column not in there:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declared}")
    layout.lay_out(db, wanted)


def _permissions(written: Any) -> Any:
    """What the content of an object from before each was created with permissions did not say was allowed, and is."""
    if written is None:
        return default_permissions()
    if not isinstance(written, dict):
        return written
    return {program: {ANY: True} | who if isinstance(who, dict) else who for program, who in written.items()} | default_permissions()


def _let_change_permissions(store: WorldStore) -> None:
    """Each file and directory of which something is kept, and that has the programs of any, has the one that changes its permissions too. One of which nothing
    is kept has it already, and one with programs of its own keeps those. Nobody knows who created it."""
    for number, text in store._db.execute("SELECT number, content FROM kept WHERE inside = 0").fetchall():
        content = store.of_whole_text(text)
        for kind, names in (("file", ("read", "write", "remove", READ_AS_TEXT)), ("directory", ("create", "remove"))):
            if content.get("programs") == natives(kind, names):
                content |= {"programs": natives(kind, (*names, CHANGE_PERMISSIONS)),
                            "permissions": permitting(content.get("permissions"), CHANGE_PERMISSIONS, None)}
                store._db.execute("UPDATE kept SET content = ? WHERE number = ?", (store.whole_text(content), number))
                break


def carried_out_again(store: WorldStore) -> dict[str, Any]:
    """The steps of a change of the world as an earlier version noted them for a file of objects (`app.storage`), for a crash can have left some. They are for the
    file as it was then, before the `upgrade` of it."""
    layout.lay_out(store._db, layout.OBJECTS)  # a long text of such a step has a place then

    def note_earlier() -> None:
        store._db.execute("CREATE TABLE earlier AS SELECT MAX(id) AS last FROM objects")

    return {"create": store._insert, "change": lambda key, content: WorldStore.change(store, key, content), "note earlier": note_earlier}

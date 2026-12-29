"""Worlds that earlier versions stored.

Those in `stored_worlds` were made by the code of these commits, with a life and the stand-in for its model, and are kept as the SQL of their files, as Chromium keeps the databases of its earlier
versions (`sql/test`, "version_NN.sql"). In each but the first, ada was said hello, wrote a note, made an object, connected the folder `C:\\old\\papers`, and added a node to its tree."""

from __future__ import annotations

import sqlite3
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path

from harness_agent.app import AGENT, AGENT_STORAGE, NOBODY, STORAGE, InitialAgent, ObjectStore, create_initial_objects, having, native, natives
from harness_agent.world import EXTERNAL_EVENT, open_world

BEFORE_TICKS = "a5ca4006"  # the App was new, and its Agent had nothing of its own
FIRST = "44849493"  # the first whose Agent had a tree, a blackboard and a memory
WITH_ACCESSORIES = "72621b61"  # it wears a hat, and has no objects for the rest of its look
WITH_GROWN = "eafb186f"  # nodes grew, for objects without their ids, and until some time
STORED = (BEFORE_TICKS, FIRST, WITH_ACCESSORIES, WITH_GROWN)

FILES = ("world", "app", "agent")


def lay(identity, version):
    """Have an identity whose world was not opened yet have a stored one."""
    folder = identity.world_storage
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(Path(__file__).with_name("stored_worlds") / f"{version}.zip") as stored:
        for name in FILES:
            with closing(sqlite3.connect(folder / f"{name}.db")) as db:
                db.executescript(stored.read(f"{name}.sql").decode("utf-8"))


def _agent(_app):
    return {"startup": "start"} | having(start=(native("Agent.start"), NOBODY), receive=(native("Agent.receive"), NOBODY))


def _start(me, _arguments):
    me.wait(EXTERNAL_EVENT, "receive")
    me.go_on()


BEFORE = InitialAgent(_agent, {f"{AGENT}.start": _start, f"{AGENT}.receive": lambda me, _arguments: me.go_on()})


@contextmanager
def before_ticks(identity, clock):
    """A world of an identity, open, whose Agent has nothing of its own, as in `BEFORE_TICKS`: for what a test has the App of such a world contain. Gives it with the execution by which its Agent does what
    it does."""
    folder = identity.world_storage
    folder.mkdir(parents=True, exist_ok=True)
    app, agent = ObjectStore(folder / "app.db", natives()), ObjectStore(folder / "agent.db", natives([BEFORE]))
    world = open_world(identity, clock=clock, top_level={AGENT_STORAGE: agent}, attached={STORAGE: app},
                       go_on=lambda execution: execution.record.program == "receive" and execution.end())
    try:
        create_initial_objects(world, agent=BEFORE)
        world.begin()
        yield world, next(one for one in world.unfinished() if one.record.program == "start")
    finally:
        for one in (world, app, agent):
            one.close()

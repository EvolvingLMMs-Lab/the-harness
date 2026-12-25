"""A world as versions before the Agent of `harness_agent.agent` began it: its Agent had two programs, contained nothing, and did all it did by the
execution of `start`, which went on for good."""

from __future__ import annotations

from contextlib import contextmanager

from harness_agent.app import AGENT, AGENT_STORAGE, NOBODY, STORAGE, InitialAgent, ObjectStore, create_initial_objects, having, native, natives
from harness_agent.world import EXTERNAL_EVENT, open_world


def _agent(_app):
    return {"startup": "start"} | having(start=(native("Agent.start"), NOBODY), receive=(native("Agent.receive"), NOBODY))


def _start(me, _arguments):
    me.wait(EXTERNAL_EVENT, "receive")
    me.go_on()


EARLIER_AGENT = InitialAgent(_agent, {f"{AGENT}.start": _start, f"{AGENT}.receive": lambda me, _arguments: me.go_on()})


@contextmanager
def earlier_world(identity, clock):
    """Such a world of an identity, open, and the execution by which its Agent does what it does."""
    folder = identity.directory / "world"
    folder.mkdir(parents=True, exist_ok=True)
    app, agent = ObjectStore(folder / "app.db", natives()), ObjectStore(folder / "agent.db", natives([EARLIER_AGENT]))
    world = open_world(identity, clock=clock, top_level={AGENT_STORAGE: agent}, attached={STORAGE: app},
                       go_on=lambda execution: execution.record.program == "receive" and execution.end())
    try:
        create_initial_objects(world, agent=EARLIER_AGENT)
        world.begin()
        yield world, next(one for one in world.unfinished() if one.record.program == "start")
    finally:
        for one in (world, app, agent):
            one.close()

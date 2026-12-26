"""What participants decide on in an agent's world (`harness_agent.app.consent`), as the frontends have it, and how a world that began with an earlier
version gets it.

It is read from the contents of the objects, and nothing is executed for that. What the person decides goes the way of every participant
(`Exchange.consent`).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from harness_agent.agent.initial import CREATE
from harness_agent.app import AGENT, APP, COMPONENTS, exchanged
from harness_agent.app.consent import CONSENTING, PERMIT, RENEWED, WAITING
from harness_agent.app.terminal import NAME as TERMINAL, OPEN_THERE
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.life_terminal import is_here
from harness_agent.world import EXTERNAL_EVENT, World, WorldObject

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SHOWN = ("number", "program", "arguments", "where", "by", "time")  # of a request that waits


class LifeConsent:
    def __init__(self, life: Life) -> None:
        self._life = life
        self.renewing = False  # the Agent does not go on yet

    def shown(self) -> dict[str, Any]:
        """The `requests` that wait, the earliest first, and the `objects` on whose programs participants decide; none if no world is open."""
        requests, objects = [], []
        with self._life._world_lock:
            if (world := self._life.world) is None:
                return {"requests": [], "objects": []}
            with world.reading():
                agent = world.resolve(f"/{AGENT}").id
                for obj, open in self._deciding():
                    own, path = world.content(obj), world.path(obj)
                    objects.append({"object": path, "consenting": own.get(CONSENTING, []),
                                    "programs": {name: _who(own["permissions"].get(name), agent) for name in open if name in own["programs"]}})
                    requests += [{"object": path} | {name: one[name] for name in SHOWN} for one in own.get("requests", []) if one["state"] == WAITING]
        return {"requests": sorted(requests, key=lambda one: one["time"]), "objects": objects}

    def _deciding(self) -> Iterator[tuple[WorldObject, tuple[str, ...]]]:
        """The components and the workspaces, each with the programs that participants decide on."""
        world = self._life.world
        for component in COMPONENTS:
            obj = world.resolve(f"/{APP}/{component.name}")
            yield obj, component.open
            if component.name == TERMINAL:
                yield from ((workspace, OPEN_THERE) for _, workspace in world.components(obj))

    def renew(self) -> None:
        """A world that began with an earlier version gets what one has now, once: every component changes its own content for an external event that no
        participant brings about. The Terminal is the last, and of that event alone the Agent is told if it lacks a program, which it then gives itself.
        It is called before the Agent goes on with anything, so there is no time in which it can call what is no longer allowed. If one of the events
        does not enter, the world does not go on."""
        life = self._life
        world = life.world
        lacking = [component.name for component in COMPONENTS
                   if PERMIT not in world.content(world.resolve(f"/{APP}/{component.name}"))["programs"]]
        told = CREATE not in world.content(world.resolve(f"/{AGENT}"))["programs"]
        if told and TERMINAL not in lacking:
            lacking.append(TERMINAL)  # the process ended before the Agent had been told
        self.renewing = True
        try:
            for name in sorted(lacking, key=lambda name: name == TERMINAL):
                self._renew(world, name, told)
        finally:
            self.renewing = False

    @staticmethod
    def _renew(world: World, name: str, told: bool) -> None:
        content = {"consenting": [PERSON]}
        if name == TERMINAL:
            held = world.components(world.resolve(f"/{APP}/{name}"))
            content |= {"told": told, "here": [step for step, obj in held if is_here(world.content(obj)["place"].get("ssh"))]}
        occurred = world.event_occurred(EXTERNAL_EVENT, exchanged(name, RENEWED, content=content))
        if not occurred.entered:  # no `ValueError`: the files are not damaged
            raise RuntimeError(f"{name} did not get what it has in this version: {occurred.reason}")


def _who(allowed: Any, agent: str) -> str:
    allowed = allowed if isinstance(allowed, dict) else {}
    return "anyone" if allowed.get("*") is True else "agent" if allowed.get(agent) is True else "nobody"

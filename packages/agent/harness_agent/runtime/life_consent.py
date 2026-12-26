"""What participants decide on in an agent's world (`harness_agent.app.consent`), as the frontends have it, and how a world that began with an earlier
version gets it.

It is read from the contents of the objects, and nothing is executed for that. What the person decides goes the way of every participant
(`Exchange.consent`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from harness_agent.agent.initial import CREATE
from harness_agent.app import AGENT, APP, COMPONENTS, exchanged
from harness_agent.app.consent import ALLOW_ONCE, CONSENTING, CONSENTS, PERMIT, REFUSE, RENEWED, WAITING
from harness_agent.app.terminal import NAME as TERMINAL, OPEN_THERE, where_of
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.life_terminal import is_here
from harness_agent.world import EXTERNAL_EVENT, World, WorldObject

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SHOWN = ("number", "program", "arguments", "where", "by", "time")  # of a request that waits
ANSWER = ("state", "answered_by", "answered")  # besides, of one that was answered
BECAME = ("number", "state", "exit_code", "reason")  # of the command that was executed for one


class LifeConsent:
    def __init__(self, life: Life) -> None:
        self._life = life
        self.renewing = False  # the Agent does not go on yet
        self._known: tuple[str, list[dict[str, Any]]] | None = None  # until the world changes: a stamp of what is shown, and the requests of it

    def world_changed(self) -> None:
        self._known = None

    def shown(self) -> dict[str, Any]:
        """The `requests` that wait, the earliest first; those that were `answered`, in the order they were, each with the `command` that was
        executed for it, if that is still known; the `objects` on whose programs participants decide, each that executes commands with `where`; and
        what is `held` of what was decided while the world is stopped, `{object, kind, content}`. Nothing if no world is open."""
        requests, answered, objects = [], [], []
        with self._life._world_lock:
            if (world := self._life.world) is None:
                return {"requests": [], "answered": [], "objects": [], "held": []}
            with world.reading():
                agent = world.resolve(f"/{AGENT}").id
                for obj, open in self._deciding():
                    own, path = world.content(obj), world.path(obj)
                    where = {"where": where_of(own)} if "requests" in own else {}
                    objects.append({"object": path, "consenting": own.get(CONSENTING, []),
                                    "programs": {name: _who(own["permissions"].get(name), agent) for name in open if name in own["programs"]}} | where)
                    commands = {one["number"]: one for one in own.get("commands", [])}
                    for one in own.get("requests", []):
                        row = {"object": path} | {name: one[name] for name in SHOWN}
                        if one["state"] == WAITING:
                            requests.append(row)
                            continue
                        command = commands.get(one.get("result"))
                        answered.append(row | {name: one[name] for name in ANSWER} | {
                            "command": command and {name: command.get(name) for name in BECAME}})
        return {"requests": sorted(requests, key=lambda one: one["time"]), "answered": sorted(answered, key=lambda one: one["answered"]),
                "objects": objects, "held": self._held()}

    def _held(self) -> list[dict[str, Any]]:
        values = [one["value"] for one in self._life.entering()]
        return [{name: value[name] for name in ("object", "kind", "content")} for value in values if value["kind"] in CONSENTS]

    def stamp(self) -> tuple[str, int]:
        """What is another when what is shown is, and how many requests are `unanswered`."""
        return f"{self._now()[0]}:{len(self._held())}", len(self.unanswered())

    def unanswered(self) -> list[dict[str, Any]]:
        """The requests that wait and that nobody has answered while the world is stopped."""
        held = {(one["object"], one["content"].get("request")) for one in self._held() if one["kind"] in (ALLOW_ONCE, REFUSE)}
        return [one for one in self._now()[1] if (one["object"], one["number"]) not in held]

    def _now(self) -> tuple[str, list[dict[str, Any]]]:
        with self._life._world_lock:
            if self._known is None:
                shown = self.shown()
                self._known = hashlib.sha256(json.dumps(shown | {"held": []}).encode()).hexdigest()[:16], shown["requests"]
            return self._known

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

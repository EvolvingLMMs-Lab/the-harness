"""What participants decide on in an agent's world (`harness_agent.app.consent`), as the frontends have it, and how a world that began with an earlier
version gets it.

It is read from the contents of the objects, and nothing is executed for that. What the person decides goes the way of every participant
(`Exchange.consent`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.agent.accessories import WEAR
from harness_agent.agent.initial import CREATE
from harness_agent.agent.initial import PERMIT as PERMITTING
from harness_agent.app import AGENT, AGENT_STORAGE, APP, COMPONENTS, ObjectStore, exchanged, natives
from harness_agent.app.connected import RULES
from harness_agent.app.consent import ALLOW, ALLOW_ONCE, CHOOSE, CONSENTING, CONSENTS, DECIDED, PERMIT, REFUSE, RENEWED, WAITING, who_may
from harness_agent.app.initial_state import lacks
from harness_agent.app.installing import OPEN as OF_THE_APP
from harness_agent.app.terminal import NAME as TERMINAL, OPEN_THERE, where_of
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.life_terminal import is_here
from harness_agent.world import EXTERNAL_EVENT, NoSuchObject, World, WorldError, WorldObject

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SHOWN = ("number", "program", "arguments", "where", "by", "time")  # of a request that waits, and `of`, the object whose program it is if that is another
ANSWER = ("state", "answered_by", "answered")  # besides, of one that was answered
FAILURES = 20  # what did not enter after the world was stopped: as many are shown
BECAME = ("number", "state", "exit_code", "reason")  # of the command that was executed for one


class LifeConsent:
    def __init__(self, life: Life) -> None:
        self._life = life
        self.renewing = False  # the Agent does not go on yet
        self._failures: list[dict[str, Any]] = []  # of this process
        self._known: tuple[str, list[dict[str, Any]]] | None = None  # until the world changes: a stamp of what is shown, and the requests of it

    def world_changed(self) -> None:
        self._known = None

    def shown(self) -> dict[str, Any]:
        """The `requests` that wait, the earliest first, each that a model asked itself with its `options`; those that were `answered`, in the order they were, each with the `command` that was
        executed for it, if that is still known; the `objects` on whose programs participants decide, each that executes commands with `where`; and
        what is `held` of what was decided while the world is stopped, `{object, kind, content}`, and what of that did `not_entered` when it went on,
        with the `reason` and the `time`. Nothing if no world is open."""
        requests, answered, objects = [], [], []
        with self._life._world_lock:
            if (world := self._life.world) is None:
                return {"requests": [], "answered": [], "objects": [], "held": [], "not_entered": []}
            with world.reading():
                agent = world.resolve(f"/{AGENT}").id
                for obj, open in self._deciding():
                    own, path = world.content(obj), world.path(obj)
                    where = {"where": where_of(own)} if "commands" in own else {}
                    if open is None:  # a connection, which has what was decided itself
                        where, who = {"title": own["title"]}, {name: RULES.who(None, own, name) for name in RULES.open(own)}
                    else:
                        who = {name: who_may(own["permissions"].get(name), agent) for name in open if name in own["programs"]}
                    objects.append({"object": path, "consenting": own.get(CONSENTING, []), "programs": who} | where)
                    commands = {one["number"]: one for one in own.get("commands", [])}
                    for one in own.get("requests", []):
                        row = {"object": path} | {name: one[name] for name in SHOWN} | ({"of": one["object"]} if one.get("object") not in (None, path) else {}) | ({"options": one["options"]} if "options" in one else {})
                        if one["state"] == WAITING:
                            requests.append(row)
                            continue
                        command = commands.get(one.get("result")) if "commands" in own else None
                        answered.append(row | {name: one.get(name) for name in ANSWER} | {
                            "command": command and {name: command.get(name) for name in BECAME}})
        return {"requests": sorted(requests, key=lambda one: one["time"]), "answered": sorted(answered, key=lambda one: one["answered"]),
                "objects": objects, "held": self._held(), "not_entered": list(self._failures)}

    def _held(self) -> list[dict[str, Any]]:
        values = [one["value"] for one in self._life.entering()]
        return [{name: value[name] for name in ("object", "kind", "content")} for value in values
                if value["kind"] in CONSENTS and isinstance(value["content"], dict)]

    def did_not_enter(self, value: dict[str, Any], reason: str | None) -> None:
        """What came while the world was stopped did not enter when it went on. Of a consent of the person the frontends say why."""
        if value["kind"] in CONSENTS and value["participant"] == PERSON:
            failure = {name: value[name] for name in ("object", "kind", "content")} | {"reason": reason, "time": self._life.clock()}
            self._failures = [*self._failures, failure][-FAILURES:]
            self.world_changed()
            self._life.chats.notify()

    def stamp(self) -> tuple[str, int]:
        """What is another when what is shown is, and how many requests are `unanswered`."""
        return f"{self._now()[0]}:{len(self._held())}", len(self.unanswered())

    def unanswered(self) -> list[dict[str, Any]]:
        """The requests that wait and that nobody has answered while the world is stopped."""
        held = [(one["object"], one["content"].get("request")) for one in self._held() if one["kind"] in (ALLOW, ALLOW_ONCE, REFUSE, CHOOSE)]
        return [one for one in self._now()[1] if (one["object"], one["number"]) not in held]

    def _now(self) -> tuple[str, list[dict[str, Any]]]:
        with self._life._world_lock:
            if self._known is None:
                shown = self.shown()
                self._known = hashlib.sha256(json.dumps(shown | {"held": []}).encode()).hexdigest()[:16], shown["requests"]
            return self._known

    def _deciding(self) -> Iterator[tuple[WorldObject, tuple[str, ...] | None]]:
        """The App, its components, the workspaces and the connections, each with the programs that participants decide on; those of a connection are as it declares."""
        world = self._life.world
        yield world.resolve(f"/{APP}"), OF_THE_APP
        yield from ((world.resolve(f"/{APP}/{name}"), None) for name in self._life.connected.names())
        for component in COMPONENTS:
            obj = world.resolve(f"/{APP}/{component.name}")
            yield obj, component.open
            if component.name == TERMINAL:
                yield from ((workspace, OPEN_THERE) for _, workspace in world.components(obj))

    def bring_from(self, aside: Path) -> None:
        """What participants had decided in a world that was put aside is so in this one, for each object that is here too: whose consent counts, who may
        call the programs, and what was requested. A world from before they decided has nothing of that."""
        if not (aside / "app.db").is_file():
            return
        failed = []
        store = ObjectStore(aside / "app.db", natives())
        try:
            for component in COMPONENTS:
                if (there := store.component(store.top, component.name)) is None:
                    continue
                path = f"/{APP}/{component.name}"
                found = [(path, there, component.open)]
                if component.name == TERMINAL:
                    found += [(f"{path}/{name}", held, OPEN_THERE) for name, held in store.components(there)]
                for path, obj, open in found:
                    try:
                        self._bring(component.name, path, store.content(obj), open)
                    except (WorldError, ValueError, KeyError, TypeError) as error:  # the others are brought
                        failed.append(f"{path}: {error}")
        finally:
            store.close()
        if failed:
            raise WorldError("; ".join(failed))

    def _bring(self, component: str, path: str, own: dict[str, Any], open: tuple[str, ...]) -> None:
        if PERMIT not in own["programs"]:
            return
        content = {CONSENTING: own[CONSENTING], "programs": {name: _who_there(own["permissions"].get(name)) for name in open if name in own["programs"]}}
        if "requests" in own:
            requests = [one | {"by": {"id": self._id(one["by"]["path"]), "path": one["by"]["path"]}} for one in own["requests"]]
            content |= {"requests": requests, "last_request": own["last_request"]}
        became = self._life._world_event(exchanged(component, DECIDED, object=path, content=content))
        if not became.entered:
            raise WorldError(became.reason)

    def _id(self, path: str) -> str | None:
        """The id that the object at a path has in this world."""
        try:
            return self._life.world.resolve(path).id
        except NoSuchObject:
            return None

    def renew(self) -> None:
        """A world that began with an earlier version gets what one has now, once: the App and every component change their own content for an external event that no
        participant brings about. The Terminal is the last, and of that event alone the Agent is told if it lacks a program, which it then gives itself, with what it wore before there were objects for that.
        It is called before the Agent goes on with anything, so there is no time in which it can call what is no longer allowed. If one of the events
        does not enter, the world does not go on."""
        life = self._life
        world = life.world
        lacking = [] if not lacks(world.content(world.resolve(f"/{APP}")), None) else [APP]
        lacking += [component.name for component in COMPONENTS if lacks(world.content(world.resolve(f"/{APP}/{component.name}")), component)]
        told = not {CREATE, WEAR, PERMITTING} <= set(world.content(world.resolve(f"/{AGENT}"))["programs"])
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


def _who_there(allowed: Any) -> str:
    """The same of an object of another world, in which the Agent has another id: no participant lets an object of its storage call a program but the Agent."""
    allowed = allowed if isinstance(allowed, dict) else {}
    return who_may(allowed, next((id for id, may in allowed.items() if may is True and id.startswith(f"{AGENT_STORAGE}/")), ""))

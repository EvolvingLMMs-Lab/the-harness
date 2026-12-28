"""When the signal of an object arrives at the current location of another, which has the programs executed that wait for it.

A signal is there as long as its object, whether or not anything changes. It arrives at an object

- when the object that emits it is created;
- when the object moves to another location, where every signal that is received arrives, whatever was received before;
- when the object that emits it moves and it is received that was not, or with another strength;
- when a link has begun to lead somewhere and it is received that was not.

As long as none of this happens nothing arrives again. For an object that already is, what is there when it begins to wait has not
arrived. The removal of an object has nothing arrive from it; what had its current location there is in another one now.

CHOICES, REPLACEABLE: for an object that begins to wait in the change in which it is created, all that is received there arrives
once. And a signal that was received before arrives when the object that emits it moves so that it is received with another
strength.

It is judged when a change is complete, from what was noted while it was made (`Changes`).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import copy
from itertools import count, takewhile
from typing import TYPE_CHECKING, Any, NamedTuple

from harness_agent.world.distances import Surroundings
from harness_agent.world.events import SIGNAL

if TYPE_CHECKING:
    from harness_agent.world.objects import WorldObject, World

    Location = WorldObject | None  # None: the top level


class Creation(NamedTuple):
    """What is known of the creation of one object, from which its strength is determined (`signals.strengths`). It is the same
    for every object, and says nothing of what the object is or holds."""

    name: str  # which creation it is; no other in the world has the name
    containers: tuple[str, ...]  # the ids of the objects around it, from its container outwards
    time: float | None  # when it appeared: what the clock of the world showed, or of what the world did not create, what its storage says; None if unknown


class Arrival(NamedTuple):
    object: WorldObject  # which waits
    wait: dict[str, Any]
    emitted_by: WorldObject
    location: Location  # where it arrived: the current location of the object that waits, at that time
    strength: float  # that it is received with there
    created: bool  # whether it arrives because the object was created, and not because something moved or a link leads elsewhere


def written(wait: dict[str, Any]) -> str:
    return json.dumps(wait, sort_keys=True)


class Changes:
    """What one change of the world has done so far that has to do with signals. Each thing is noted with a number that says what came
    before what."""

    def __init__(self) -> None:
        self._number = count(1)
        self.time: float | None = None  # when the first object was created
        self.undetermined: list[WorldObject] = []  # the new objects that have no strength yet
        self.attached: list[str] = []  # the storages that have come to hold what an object contains
        self.created: dict[WorldObject, int] = {}
        self.moved: dict[WorldObject, tuple[int, Location]] = {}  # with where it was before the first of its moves
        self.moves: list[tuple[int, WorldObject, Location]] = []  # and where each led to
        self.linked: dict[WorldObject, tuple[int, Any]] = {}  # what points elsewhere now, with the id it pointed to before
        self.links_differ = False  # a link that was there points elsewhere, or what one leads to can be gone
        self.began: dict[tuple[WorldObject, str], tuple[int, Location]] = {}  # waits, with where the object was

    def copy(self) -> Changes:
        """The same as it is now. What is noted from now on in the one is not in the other."""
        other = copy(self)
        for name, noted in vars(self).items():
            if isinstance(noted, (dict, list)):
                setattr(other, name, noted.copy())
        return other

    def create(self, obj: WorldObject, link: Any = None) -> None:
        self.created[obj] = next(self._number)
        if link is not None:
            self.point(obj, None)

    def remove(self, gone: set[WorldObject]) -> None:
        self.links_differ = self.links_differ or bool(gone)
        self.undetermined = [obj for obj in self.undetermined if obj not in gone]
        for noted in (self.created, self.moved, self.linked):
            for obj in gone & noted.keys():
                del noted[obj]

    def move(self, obj: WorldObject, before: Location, after: Location) -> None:
        number = next(self._number)
        self.moves.append((number, obj, after))
        self.moved[obj] = number, self.moved[obj][1] if obj in self.moved else before

    def point(self, obj: WorldObject, before: Any) -> None:
        self.links_differ = self.links_differ or obj not in self.created
        self.linked[obj] = next(self._number), self.linked[obj][1] if obj in self.linked else before

    def begin_to_wait(self, obj: WorldObject, wait: dict[str, Any], location: Location) -> None:
        self.began[obj, written(wait)] = next(self._number), location

    def can_have_arrivals(self) -> bool:
        return bool(self.created or self.moved or self.linked)


def arrivals(world: World, changes: Changes) -> list[Arrival]:
    """What has arrived by a change that is complete, in the order in which the objects that wait were created, and for each of them in the order in which it was at the locations."""
    waiting = [(obj, wait) for obj, wait in world._waiting() if wait["event"] == SIGNAL] if changes.can_have_arrivals() else []
    if not waiting:
        return []
    around = Surroundings(world)
    before = Surroundings(world, {link: pointed for link, (_, pointed) in changes.linked.items()}) if changes.linked else None
    return [Arrival(obj, wait, emitted_by, location, strength, created) for obj, wait in waiting
            for (emitted_by, location), (strength, created) in _arrived(world, changes, around, before, obj, wait).items()]


def _arrived(world: World, changes: Changes, around: Surroundings, before: Surroundings | None, obj: WorldObject,
             wait: dict[str, Any]) -> dict[tuple[WorldObject, Location], tuple[float, bool]]:
    """The objects whose signals have arrived for one wait, each with the location it arrived at. Gives the strength, and whether it is because the object was created."""
    found: dict[tuple[WorldObject, Location], tuple[float, bool]] = {}
    least, only, without = wait.get("strength"), wait.get("object"), wait.get("without")
    here = world.location(obj)

    def arrives(emitted_by: WorldObject, location: Location, strength: float, created: bool = False) -> None:
        if enough(strength) and world._exists(emitted_by) and not (without and left_out(emitted_by)):
            found.setdefault((emitted_by, location), (strength, created))

    def left_out(emitted_by: Location) -> bool:
        while emitted_by is not None and emitted_by.id != without:
            emitted_by = world.container(emitted_by)
        return emitted_by is not None

    def enough(strength: float) -> bool:
        return strength > 0 and (least is None or strength >= least)

    def received(location: Location, nearer_than: Surroundings | None = None) -> Iterator[tuple[WorldObject, float]]:
        if only is None:
            yield from takewhile(lambda one: enough(one[1]), around.signals(location, nearer_than=nearer_than))
        elif world._exists(emitted_by := world._named(only)):
            yield emitted_by, around.received(emitted_by, location)

    began, began_at = changes.began.get((obj, written(wait)), (0, None))
    if obj in changes.created and world._is_location(began_at):  # it is new, and so it began to wait in this change
        for emitted_by, strength in received(began_at):
            if changes.created.get(emitted_by, 0) < began:
                arrives(emitted_by, began_at, strength)
    for number, moved, location in changes.moves:
        if moved == obj and number > began and world._is_location(location):
            for emitted_by, strength in received(location):
                if changes.created.get(emitted_by, 0) < number:
                    arrives(emitted_by, location, strength)
    concerned = [] if only is None else [world._named(only)]
    for emitted_by in concerned or changes.created:
        if changes.created.get(emitted_by, 0) > began and world._exists(emitted_by):
            arrives(emitted_by, here, around.received(emitted_by, here), created=True)
    for emitted_by in concerned or changes.moved:
        number, left = changes.moved.get(emitted_by, (0, None))
        if number > began and world._exists(emitted_by):
            strength = around.received(emitted_by, here)
            if not world._is_location(left) or (before or around).received(emitted_by, here, emitted_at=left) != strength:
                arrives(emitted_by, here, strength)
    if before is not None and any(number > began for number, _ in changes.linked.values()):
        for emitted_by, strength in received(here, before):
            if before.received(emitted_by, here) == 0:
                arrives(emitted_by, here, strength)
    return found


__all__ = ["Arrival", "Changes", "Creation", "arrivals", "written"]

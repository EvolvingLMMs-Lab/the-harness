"""Distances between the locations of a world, and which signals are emitted where around a location.

The distance from one location to another is the least number of steps. A step leads from a location to what contains it, or to an
object it contains; to a link among these it does not lead, but to what the link points to. So the way there and the way
back can differ.

No way is searched among all objects. Besides going up from the start, a shortest way only passes locations that a goal, a container
of a link or what a link points to is, or is in: these are looked at, and every other location is some steps up from
the first of them that contains it.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict, deque
from collections.abc import Iterable, Iterator, Mapping
from operator import itemgetter
from typing import TYPE_CHECKING, Any

from harness_agent.world import signals
from harness_agent.world.backends import NOT_GIVEN, WorldError

if TYPE_CHECKING:
    from harness_agent.world.objects import World, WorldObject

Location = "WorldObject | None"  # None: the top level


class _Ways:
    """The locations that are looked at, with from where one step leads to each. With a `base` these are the ones besides those that it has."""

    def __init__(self, world: World, base: _Ways | None = None) -> None:
        self._world, self._base = world, base
        self._links: set[WorldObject] = set()
        self._back: defaultdict[Location, list[Location]] = defaultdict(list)
        self._known: set[Location] = {None}

    def _is_known(self, location: Location) -> bool:
        return location in self._known or self._base is not None and self._base._is_known(location)

    def _is_link(self, location: Location) -> bool:
        return location in self._links or self._base is not None and self._base._is_link(location)

    def _lead(self, links: Iterable[WorldObject], pointed: Mapping[WorldObject, Any] | None = None) -> list[WorldObject]:
        """Take the steps through links into account. Returns the links through which no step leads."""
        nowhere = []
        for link in links:
            try:
                container, target = self._world.container(link), self._world._followed(link, pointed)
            except WorldError:
                nowhere.append(link)
                continue
            self._include(container)
            self._include(target)
            self._back[target].append(container)
        return nowhere

    def _include(self, location: Location) -> None:
        while not self._is_known(location):
            container = self._world.container(location)
            self._known.add(location)
            self._back[container].append(location)
            if not self._is_link(location):  # a step to a link leads to what it points to
                self._back[location].append(container)
            location = container


class LinkWays(_Ways):
    """What the links of a world add to its distances. It stays right until a link points elsewhere or an object is removed, and a link that is
    created is only added (`include`), so the world keeps it (`World._link_ways`). Links that lead nowhere yet, or to where others create
    and remove objects, are `uncertain` and followed each time."""

    def __init__(self, world: World) -> None:
        super().__init__(world)
        self.uncertain: list[WorldObject] = []
        self.include(world._links())

    def include(self, links: Iterable[WorldObject]) -> None:
        """Take links into account that were not there."""
        new = set(links)
        self._links |= new  # all of them, before one is found to be in another
        others = [link for link in new if self._world._leads_to_others(link)]
        self.uncertain += [*others, *self._lead(new.difference(others))]


class Distances(_Ways):
    """The distances in a world as it is now. It is made for one question or for those of one change, and does not see what
    changes after. `pointed` gives for some links what they pointed to, an id, to be taken in place of what they point to now; None
    for an object that was none."""

    def __init__(self, world: World, pointed: Mapping[WorldObject, Any] | None = None) -> None:
        ways, new = world._link_ways()
        if pointed and not new:  # what the world keeps is not how it was with these
            super().__init__(world)
            self._links = {link for link in (*world._links(), *pointed) if pointed.get(link, link) is not None}
            self._lead(self._links, pointed)
        else:
            super().__init__(world, ways)
            if not pointed:
                self._links = set(new)
            self._lead([*self._links, *ways.uncertain], pointed)
        self._near: dict[Location, dict[Location, int]] = {}

    def near(self, goal: Location) -> dict[Location, int]:
        """How far it is to a location from each of those that are looked at, if steps lead there."""
        if goal not in self._near:
            self._include(goal)
            found, ahead = {goal: 0}, deque([goal])
            steps = [ways._back for ways in (self._base, self) if ways is not None]
            while ahead:
                here = ahead.popleft()
                for back in steps:
                    for there in back.get(here, ()):
                        if there not in found:
                            found[there] = found[here] + 1
                            ahead.append(there)
            self._near[goal] = found
        return self._near[goal]

    def distance(self, start: Location, goal: Location) -> int | None:
        """The least number of steps from one location to another; None if no steps lead there."""
        near, up = self.near(goal), 0
        while start not in near:
            if start is None:
                return None
            start, up = self._world.container(start), up + 1
        return up + near[start]

    def received(self, obj: WorldObject, location: Location, *, emitted_at: Location = NOT_GIVEN) -> float:
        """The strength that the signal of an object is received with at a location. With `emitted_at`: if that were where the
        object is."""
        distance = self.distance(self._world.location(obj) if emitted_at is NOT_GIVEN else emitted_at, location)
        return 0.0 if distance is None else signals.received(self._world._strength(obj), distance)


class Surroundings(Distances):
    """The same, and which signals are emitted where."""

    def __init__(self, world: World, pointed: Mapping[WorldObject, Any] | None = None) -> None:
        super().__init__(world, pointed)
        self._moved: defaultdict[Location, list[tuple[float, WorldObject]]] = defaultdict(list)
        for obj in world._moved():
            try:
                location, strength = world.location(obj), world._strength(obj)
                self._include(location)
            except WorldError:
                continue  # it is not in the world: another object of the top level has its name
            self._moved[location].append((strength, obj))
        for found in self._moved.values():
            found.sort(key=itemgetter(0), reverse=True)

    def signals(self, location: Location, *, nearer_than: Distances | None = None) -> Iterator[tuple[WorldObject, float]]:
        """Every signal that is received at a location, the strongest first; with `nearer_than` only those that are emitted
        nearer to it than they were according to that."""
        near = self.near(location)
        places = [_Place(self, near, there, distance, self._strongest(there)) for there, distance in near.items()
                  if nearer_than is None or _farther(nearer_than.distance(there, location), distance)]
        for obj, strength in signals.listed(places):
            if self._world._exists(obj):  # a file can be gone, or have the name of another object of the top level
                yield obj, strength

    def _strongest(self, location: Location) -> float:
        if location is None or self._world._storages_in(location)[1]:
            return math.inf
        moved = self._moved.get(location)
        return max(self._world._own.strongest_within(location.id) or 0.0, moved[0][0] if moved else 0.0)


def _farther(before: int | None, now: int) -> bool:
    return before is None or before > now


class _Place:
    """A location, as `signals.listed` takes it. Those that `near` has are given to it one by one, and are not among the `places` of
    another."""

    def __init__(self, around: Surroundings, near: Mapping[Location, int], location: Location, distance: int, strongest: float) -> None:
        self._around, self._near, self._location = around, near, location
        self.distance, self.strongest = distance, strongest

    def signals(self) -> Iterator[tuple[float, WorldObject]]:
        world = self._around._world
        kept, shared = world._storages_in(self._location)
        streams: list[Any] = [self._around._moved.get(self._location, ())]
        if kept is not None:
            streams.append((strength, world._named(id)) for id, strength in world._own.strongest_in(kept))
        streams += [self._of_others(name, key) for name, key in shared]
        return heapq.merge(*streams, key=itemgetter(0), reverse=True)

    def _of_others(self, name: str, key: str) -> Iterator[tuple[float, WorldObject]]:
        """All that others may have put there has to be looked at, to know which of it is the strongest. What has moved elsewhere, or back, is among
        those that have."""
        world = self._around._world
        try:
            moved = set(world._backend(name).moved())
            found = [world._object(name, inside) for _, inside in world._backend(name).components(key) if inside not in moved]
        except (OSError, WorldError):
            return  # it cannot be looked at now
        yield from sorted(zip(world._strengths_of_others(found, self._location), found), key=itemgetter(0), reverse=True)

    def places(self) -> Iterator[_Place]:
        world = self._around._world
        kept, shared = world._storages_in(self._location)
        found = []
        for name, key in shared:
            try:
                found += [(world._object(name, inside), math.inf) for inside in world._backend(name).containers(key)]
            except (OSError, WorldError):
                continue  # it cannot be looked at now
        inside = () if kept is None else ((world._named(id), strongest) for id, strongest in world._own.places_in(kept))
        for source in (found, inside):
            for obj, strongest in source:
                if obj not in self._near:
                    yield _Place(self._around, self._near, obj, self.distance + 1, strongest)

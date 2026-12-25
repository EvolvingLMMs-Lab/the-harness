"""The records of triggers, by what a condition judges.

A condition covers every situation it holds for that is recorded, and there can be very many. So they are kept here a second time, in the
memory of the process and in order: for each item that a judgment of the tree names, the values it had, sorted, those with one result
apart from those with another. Which situations a condition covers, and whether one of them has another result, is then found without
going through the others. Nothing of this is in the world: it is read from the records of the memory once, when it is needed for the first time after
the world was opened, and each record is added when it has its result."""

from __future__ import annotations

import sys
from bisect import bisect_left, insort
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from harness_agent.agent import nodes, situation, thresholds
from harness_agent.agent.wake import DONE
from harness_agent.world import World, WorldObject

Outcome = frozenset[tuple[Any, Any]]  # which programs of which objects were called, whatever came of it
CALLED_NOTHING: Outcome = frozenset()


def outcome(result: dict[str, Any] | None) -> Outcome | None:
    """The result of the trigger of a leaf as two are compared, None if it is not known: it is not there yet, or was cut short, and then it is
    not what would have been done."""
    if result is None or result.get("ended", DONE) != DONE:
        return None
    return frozenset((call.get("path"), call.get("program")) for call in result["calls"] if isinstance(call, dict))


@dataclass
class Point:
    """A situation, which is that of one tick, with the leaves that were triggered in it and what each did."""

    items: tuple[tuple[str, str | None, float], ...]
    cause: int
    by: dict[str, Outcome | None] = field(default_factory=dict)

    @property
    def outcome(self) -> Outcome | None:
        """All that was called in the tick."""
        return None if None in self.by.values() else CALLED_NOTHING.union(*self.by.values())

    def outcome_for(self, node: str) -> Outcome:
        """What a node did, and if it was not triggered what was done instead."""
        return self.by[node] if node in self.by else self.outcome

    def situation(self) -> dict[str, Any]:
        return {"items": [situation.item(what, value, object) for what, object, value in self.items], "cause": self.cause}


Name = tuple[Any, ...]  # of what a judgment asks for
Rows = dict[Outcome, list[tuple[float, int]]]  # by the result: the values, each with the number of its tick


class Records:
    def __init__(self, world: World, memory: WorldObject) -> None:
        self._world, self._memory = world, memory
        self._points: dict[int, Point] = {}
        self._rows: dict[Name, Rows] = {}
        for _, record in world.components(memory):
            self._take(world.content(record))

    def add(self, name: str) -> Point | None:
        """Take a record as it is now, by its name in the memory. Gives the situation if all that was done in it is known."""
        return self._take(self._world.content(self._world.resolve(name, self._memory)))

    def _take(self, found: dict[str, Any]) -> Point | None:
        if "node" not in found or found["result"] is not None and "calls" not in found["result"]:
            return None  # what the model recorded, or of a node that is no leaf
        point = self._points.get(found["tick"])
        if point is None:
            now = found["situation"]
            point = self._points[found["tick"]] = Point(
                tuple((sys.intern(one["what"]), one["object"] and sys.intern(one["object"]), one["value"]) for one in now["items"]), now["cause"])
        if point.outcome is not None and point.by:
            for rows, row in self._places(found["tick"], self._rows):
                rows[point.outcome].remove(row)
        point.by[sys.intern(found["node"])] = outcome(found["result"])
        if point.outcome is None:
            return None
        for rows, row in self._places(found["tick"], self._rows):
            insort(rows[point.outcome], row)
        return point

    def covered(self, condition: list[dict[str, Any]], but: Outcome | None = None) -> Iterator[Point]:
        """The situations a condition holds for, in the order they were; `but` leaves out those with one result."""
        least: list[list[tuple[float, int]]] | None = None
        for place, judgment in enumerate(condition):
            passing = [part for result, rows in self._named(judgment["item"]).items() if result != but and (part := _passing(rows, judgment))]
            if least is None or sum(map(len, passing)) < sum(map(len, least)):
                least, others = passing, [*condition[:place], *condition[place + 1:]]
        for tick in sorted({tick for part in least or () for _, tick in part}):
            point = self._points[tick]
            if not others or nodes.holds(others, point.situation()):
                yield point

    def _named(self, item: Any) -> Rows:
        name = _name(item)
        if name not in self._rows:
            rows = {name: defaultdict(list)}
            for tick, point in self._points.items():
                if point.outcome is not None:
                    for found, row in self._places(tick, rows):
                        found[point.outcome].append(row)
            for found in rows[name].values():
                found.sort()
            self._rows |= rows
        return self._rows[name]

    def _places(self, tick: int, among: dict[Name, Rows]) -> Iterator[tuple[Rows, tuple[float, int]]]:
        """Where a situation is entered, among some names."""
        point = self._points[tick]
        for number, (what, object, value) in enumerate(point.items):
            for caused in (False, True) if number == point.cause else (False,):
                for name in ((what, "object", object, caused), (what, "object", None, caused) if object is not None else None,
                             (what, "in", situation.container(object), caused) if object is not None else None):
                    if name in among:
                        yield among[name], (value, tick)
        if (nodes.CAUSE,) in among:
            yield among[nodes.CAUSE,], (point.items[point.cause][2], tick)


def _name(item: Any) -> Name:
    if item == nodes.CAUSE:
        return (nodes.CAUSE,)
    field = "in" if item.get("in") is not None else "object"
    return item["what"], field, item.get(field), item.get("cause", False)


def _passing(rows: list[tuple[float, int]], judgment: dict[str, Any]) -> list[tuple[float, int]]:
    """Those of some sorted values for which a judgment holds."""
    at_least = judgment["direction"] == thresholds.NOT_BELOW
    first = bisect_left(rows, True, key=lambda row: thresholds.holds(judgment["threshold"], *nodes.kind_of(judgment), row[0]) == at_least)
    return rows[first:] if at_least else rows[:first]

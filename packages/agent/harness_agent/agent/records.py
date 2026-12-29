"""The records of triggers, by what a condition judges.

A condition covers every situation it holds for that is recorded, and there can be very many. So they are kept here a second time, in the
memory of the process and in order: for each item that a judgment of the tree names, the values it had, sorted, those with one outcome
apart from those with another. Which situations a condition covers, and whether one of them has another outcome, is then found without
going through the others. Nothing of this is in the world: it is read from the records of the memory once, when it is needed for the first time after
the world was opened, each record is added when it has its result, and one that was removed from the memory is dropped."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from bisect import bisect_left, insort
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from harness_agent.agent import nodes, situation, thresholds
from harness_agent.agent.memory import REMOVE, only_wrote
from harness_agent.agent.tick import FAILURE
from harness_agent.agent.wake import DONE, NOT_BEGUN
from harness_agent.world import NoSuchObject, World, WorldObject
from harness_agent.world.programs import RECORDED_TEXT, begun_of

# The calls by which objects changed, each with the path of the object, the program, and what stands for its arguments (`_said`), None if they are not known.
Outcome = frozenset[tuple[Any, Any, str | None]]
CHANGED_NOTHING: Outcome = frozenset()


class Did(NamedTuple):
    """What the trigger of a leaf came to. `outcome` is that as two are compared (`did`), None if it is not known. `in_vain` is whether it was a wake that was cut short, or in which a call failed: it is not known
    what the model would have changed. `wrote` is whether all it did was to write to the context. `record` is the number of the record. `failed` is whether the leaf returned that it failed."""

    outcome: Outcome | None = None
    in_vain: bool = False
    wrote: bool = False
    record: int = 0
    failed: bool = False


def did(result: dict[str, Any] | None) -> Did:
    """What is recorded of the trigger of a leaf, as it is compared with others. What was cut short has no outcome, as that is not what would have
    been done.

    CHOICE, REPLACEABLE: two have the same outcome if objects changed by the same programs of the same objects with the same arguments. What was only read, or called in vain, is
    no difference. Nothing else knows how it is compared."""
    if result is None:
        return Did()
    ended, outcome = result.get("ended"), _with_arguments(result["changed_by"], result["calls"])
    in_vain = ended not in (None, NOT_BEGUN) and bool(ended != DONE or result["failed"])
    return Did(outcome if ended in (None, DONE) else None, in_vain, failed=result.get("returned") == FAILURE)


def outcome_of(calls: Iterable[dict[str, Any]]) -> Outcome:
    """What comes of these calls if each changes something."""
    return frozenset((one.get("path"), one.get("program"), _said(one.get("arguments"))) for one in calls)


def may_be(outcome: Outcome, own: Outcome) -> bool:
    """Whether it is not known if two outcomes are the same: they are by the same programs of the same objects, and of a call the arguments are not known."""
    pairs = lambda one: {call[:2] for call in one}
    return outcome != own and pairs(outcome) == pairs(own) and any(call[2] is None for call in (*outcome, *own))


def _with_arguments(by: list[dict[str, Any]], calls: list[Any]) -> Outcome:
    """The calls `by` which something changed, which are recorded without their arguments. These are in the `calls`, as far as it is known which of them it was."""
    made: dict[tuple[Any, Any], list[Any]] = {}
    for one in calls:
        if isinstance(one, dict) and "failed" not in one:
            made.setdefault((one.get("path"), one.get("program")), []).append(one.get("arguments"))
    counted = Counter((one.get("path"), one.get("program")) for one in by)
    return frozenset((*name, _said(arguments)) for name, count in counted.items()
                     for arguments in (made[name] if len(made.get(name, ())) == count else [_NOT_KNOWN]))


_NOT_KNOWN = "... [1 more]"
_MORE, _BYTES = re.compile(r"\.\.\. \[\d+ more\]", re.ASCII), re.compile(r"\[(\d+) bytes\]", re.ASCII)


def _said(arguments: Any) -> str | None:
    """The same for the same arguments, whole or as a record keeps them (`programs.shortened`, `programs.sizes_for_bytes`); None if the record left some of them out. Of a long text it is the beginning and how long it is, of bytes about how many they are."""
    def short(value: Any) -> Any:
        if isinstance(value, bytes):
            return {"bytes": -(-len(value) // 3)}
        if isinstance(value, str):
            if _MORE.fullmatch(value):
                raise LookupError
            if of := _BYTES.fullmatch(value):
                return {"bytes": -(-int(of[1]) // 3)}
            begun, whole = begun_of(value)
            if len(begun) < min(whole, RECORDED_TEXT):
                raise LookupError
            return [begun[:RECORDED_TEXT], whole]
        if isinstance(value, dict):
            if set(value) == {"$bytes"}:
                return {"bytes": begun_of(value["$bytes"])[1] // 4}
            if "..." in value:
                raise LookupError
            return {name: short(one) for name, one in value.items()}
        return list(map(short, value)) if isinstance(value, list) else value

    try:
        return hashlib.sha256(json.dumps(short(arguments or {}), sort_keys=True, default=str).encode()).hexdigest()[:32]
    except LookupError:
        return None


def deciding(by: dict[str, Did]) -> dict[str, Did]:
    """Of the leaves that were triggered in one tick those whose results say what was done in it, whichever node is looked at: what only wrote to the context for another
    is none of them."""
    return {node: one for node, one in by.items() if not one.wrote} or by


@dataclass
class Point:
    """A situation, which is that of one tick, with the leaves that were triggered in it and what each did."""

    items: tuple[tuple[str, str | None, float, str | None], ...]  # what, the path of the object, the value, and the id of the object if it has one
    by: dict[str, Did] = field(default_factory=dict)
    tick: int = 0  # the number of its tick

    @property
    def last_record(self) -> int:
        """The number of the last record there is of it."""
        return max(one.record for one in self.by.values())

    @property
    def outcome(self) -> Outcome | None:
        """All that was done in the tick, None if it is not known of each: one was cut short, or a call failed in a wake that changed nothing. What a leaf that failed did is not what was to be done, and
        what was done instead is."""
        return self.outcome_without(lambda _node: False)

    def outcome_without(self, beside: Callable[[str], bool]) -> Outcome | None:
        """The same without what the leaves did that are `beside` one, and None if there is no other."""
        every = [None if one.in_vain and not one.outcome else one.outcome for node, one in deciding(self.by).items() if not one.failed and not beside(node)]
        return None if None in every or not every else CHANGED_NOTHING.union(*every)

    def is_done_by(self, node: str) -> bool:
        """Whether a node was triggered and did what it does."""
        return node in self.by and self.by[node].outcome is not None and not self.by[node].failed

    def situation(self) -> dict[str, Any]:
        return {"items": [situation.item(what, value, object, id) for what, object, value, id in self.items]}


Name = tuple[Any, ...]  # of what a judgment asks for
Rows = dict[Outcome | None, list[tuple[float, int]]]  # by the outcome: the values, each with the number of its tick


class Records:
    def __init__(self, world: World, memory: WorldObject) -> None:
        self._world, self._memory = world, memory
        self._agent = world.path(world.container(memory))
        self._points: dict[int, Point] = {}
        self._rows: dict[Name, Rows] = {}
        self._nodes: dict[str, Outcome] = {}
        self._removals = next((one.number for one in world.executions(object=memory, program=REMOVE, latest_first=True, limit=1)), 0)  # up to which it is known here what was removed
        for name, record in world.components(memory):
            self._take(name, world.content(record))

    def add(self, name: str) -> Point | None:
        """Take a record as it is now, by its name in the memory. Gives the situation if all that was done in it is known, None also if the record was removed."""
        record = self._there(name)
        return None if record is None else self._take(name, self._world.content(record))

    def _there(self, name: str) -> WorldObject | None:
        try:
            return self._world.resolve(name, self._memory)
        except NoSuchObject:
            return None

    def drop_removed(self) -> bool:
        """Have none here that was removed from the memory. Gives whether there was one."""
        dropped = False
        for one in self._world.executions(self._removals, object=self._memory, program=REMOVE):
            self._removals = one.number
            names = {change.path.rpartition("/")[2] for change in one.changed if change.how == "removed"}
            dropped = any([self._drop(int(name)) for name in names if self._there(name) is None]) or dropped  # it is there if what called for it was undone
        return dropped

    def _drop(self, record: int) -> bool:
        found = next(((tick, node) for tick, point in self._points.items() for node, one in point.by.items() if one.record == record), None)
        if found is None:
            return False
        tick, node = found
        point = self._points[tick]
        for rows, row in self._places(tick, self._rows):
            rows[point.outcome].remove(row)
        del point.by[node]
        if point.by:
            for rows, row in self._places(tick, self._rows):
                insort(rows[point.outcome], row)
        else:
            del self._points[tick]
        if left := self.done_by(node):
            self._nodes[node] = CHANGED_NOTHING.union(*(one.by[node].outcome for one in left))
        else:
            self._nodes.pop(node, None)
        return True

    def _take(self, name: str, found: dict[str, Any]) -> Point | None:
        if "node" not in found or found["result"] is not None and "calls" not in found["result"]:
            return None  # what the model recorded, or of a node that is no leaf
        point = self._points.get(found["tick"])
        if point is None:
            point = self._points[found["tick"]] = Point(tuple(
                (sys.intern(one["what"]), one["object"] and sys.intern(one["object"]), one["value"], one.get("id")) for one in found["situation"]["items"]), tick=found["tick"])
        if point.by:
            for rows, row in self._places(found["tick"], self._rows):
                rows[point.outcome].remove(row)
        node = sys.intern(found["node"])
        point.by[node] = did(found["result"])._replace(wrote=only_wrote(found["result"] or {}, self._agent), record=int(name))
        if point.is_done_by(node):
            self._nodes[node] = self._nodes.get(node, CHANGED_NOTHING) | point.by[node].outcome
        for rows, row in self._places(found["tick"], self._rows):
            insort(rows[point.outcome], row)
        return None if point.outcome is None else point

    def of_node(self, node: str) -> Outcome | None:
        """All that a node did whenever it was triggered and did not fail, None if it never was."""
        return self._nodes.get(node)

    def covered(self, condition: list[dict[str, Any]], but: Outcome | None = None) -> Iterator[Point]:
        """The situations a condition holds for, in the order they were, with those of which not all is known. `but` leaves out those with one outcome."""
        return self.covered_by([condition], but)

    def covered_by(self, conditions: Iterable[list[dict[str, Any]]], but: Outcome | None = None) -> Iterator[Point]:
        """Those that one of some conditions holds for, each once."""
        for tick in sorted(set().union(*(self._ticks(condition, but) for condition in conditions))):
            yield self._points[tick]

    def done_by(self, node: str) -> list[Point]:
        """The situations in which a node was triggered and did what it does, in the order they were."""
        return [point for _, point in sorted(self._points.items()) if point.is_done_by(node)]

    def naming(self, items: Iterable[Any]) -> list[Point]:
        """The situations in which there is what one of these items names, in the order they were."""
        return [self._points[tick] for tick in sorted({tick for rows in self.look_up(items) for row in rows.values() for _, tick in row})]

    def look_up(self, items: Iterable[Any]) -> list[Rows]:
        """The rows of all that these items name. What is not kept yet is found by going through the situations once, so whoever asks for one after another looks all of them up before."""
        names = [name for item in items for each in _each(item) for name in _names(each)]
        if new := {name: defaultdict(list) for name in names if name not in self._rows}:
            for tick, point in self._points.items():
                for found, row in self._places(tick, new):
                    found[point.outcome].append(row)
            for rows in new.values():
                for found in rows.values():
                    found.sort()
            self._rows |= new
        return [self._rows[name] for name in names]

    def _ticks(self, condition: list[dict[str, Any]], but: Outcome | None) -> Iterator[int]:
        least: list[list[tuple[float, int]]] | None = None
        for place, judgment in enumerate(condition):
            passing = [part for named in self.look_up([judgment["item"]]) for outcome, rows in named.items()
                       if (but is None or outcome != but) and (part := _passing(rows, judgment))]
            if least is None or sum(map(len, passing)) < sum(map(len, least)):
                least, others = passing, [*condition[:place], *condition[place + 1:]]
        for tick in {tick for part in least or () for _, tick in part}:
            if not others or nodes.holds(others, self._points[tick].situation()):
                yield tick

    def _places(self, tick: int, among: dict[Name, Rows]) -> Iterator[tuple[Rows, tuple[float, int]]]:
        """Where a situation is entered, among some names."""
        point = self._points[tick]
        for what, object, value, id in point.items:
            for name in ((what, "object", object), (what, "object", None) if object is not None else (what, "no_object"), (what, "object", object, id),
                         (what, "in", situation.container(object)) if object is not None else None,
                         (nodes.CAUSE,) if situation.arrives(what) else None):
                if name in among:
                    yield among[name], (value, tick)


def _each(item: Any) -> list[Any]:
    """The items that one item of a judgment names, one by one."""
    return item[nodes.ANY] if item != nodes.CAUSE and nodes.ANY in item else [item]


def _names(item: Any) -> list[Name]:
    """Under which names there is what an item of a judgment asks for, each situation under one of them."""
    if item == nodes.CAUSE:
        return [(nodes.CAUSE,)]
    if item.get("no_object"):
        return [(item["what"], "no_object")]
    if item.get("id") is not None:
        return [(item["what"], "object", item["object"], item["id"])]
    field = "in" if item.get("in") is not None else "object"
    return [(item["what"], field, item.get(field))]


def _passing(rows: list[tuple[float, int]], judgment: dict[str, Any]) -> list[tuple[float, int]]:
    """Those of some sorted values for which a judgment holds."""
    at_least = judgment["direction"] == thresholds.NOT_BELOW
    first = bisect_left(rows, True, key=lambda row: thresholds.holds(judgment["threshold"], *nodes.kind_of(judgment), row[0]) == at_least)
    return rows[first:] if at_least else rows[:first]

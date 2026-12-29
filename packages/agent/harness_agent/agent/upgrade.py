"""A world that an earlier version stored has what the present one creates: the App and the Agent, with all that they contain.

There is one step from whatever is there to what there is now, and it is said by what there is now: each object gets the programs that one has now, with who may call them, and the fields that go
with them (`harness_agent.app.upgrade.as_now`), and what was written of what came is written as it is now. So all else knows only that. It is one change of the world without an execution, made
before anything else happens there, and it is made once: the Agent has the version in its content (`initial.BROUGHT`). What can be kept is kept: what was said and done, the records of it, the tree
with its thresholds, and what a participant or the model decided or wrote. What nothing could come of any more is not:
- a node that grew is as one that grows now, or it is removed, and what it handled comes to the last node again: none wakes the model, each is for objects that it names, or for what is about none, and none was for the clock;
- one that grew to do nothing until some time after that does so without that end;
- the threshold of the last node, if that is not triggered any more by whatever comes: it begins anew;
- an Agent from before there were ticks had nothing of its own, and begins as in a new world.

With another version of what is created there, `initial.VERSION` is one more, and what is not said by the fresh contents is added here. No other code is to ask of which version something is."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import Any

from harness_agent.agent import accessories, behavior_tree, blackboard, growth, initial, memory, nodes, situation, thresholds
from harness_agent.agent.context import EXECUTED, TICKS
from harness_agent.agent.nodes import AGENT, TICK
from harness_agent.agent.tick import read_tree
from harness_agent.app import upgrade as of_the_app
from harness_agent.app.given import unused
from harness_agent.app.installing import APP
from harness_agent.app.upgrade import as_now
from harness_agent.world import CLOCK_EVENT, NoSuchObject, Upgrading, World, WorldObject
from harness_agent.world.backends import ANY

# What the contents alone do not say, by the first version that is as it is now.
OWN_DOINGS = 2  # the tree began with the node for what a wake in progress brought about
LOOK = 4  # the Agent has what it looks like as objects; one of the version before had its accessories so
WITHOUT_END = 10  # what grew has a judgment of the clock only where nothing else keeps it apart
BY_ALL = 13  # every object may rewrite the tree at first, and the Agent can say what holds for all of whom it says nothing


def upgrade(world: World, *, consenting: list[dict[str, str]], is_here: Callable[[dict[str, Any] | None], bool], given: Callable[[], dict[str, Any]],
            worn: Callable[[], list[dict[str, Any]]], look: Callable[[], list[dict[str, Any]]], pictures: of_the_app.Pictures) -> bool:
    """Have a world be as one that the present version creates. Gives whether there was something to do.

    `consenting`, `is_here` and `pictures` are as for the App (`harness_agent.app.upgrade`). `given` is what an Agent begins with (`initial.beginning`), for one that has nothing of its own yet; `worn` what the Agent wears,
    each `{"name", "content"}`, if there are no objects for that, and `look` the same without accessories, if there are objects for these."""
    agent = world.resolve(AGENT)
    if world.content(agent).get(initial.BROUGHT, 0) >= initial.VERSION:
        return False
    with world.upgrading() as state:
        of_the_app.upgrade(world, state, consenting, is_here, pictures)
        _Agent(world, state, agent).upgrade(given, worn, look)
    return True


class _Agent:
    def __init__(self, world: World, state: Upgrading, agent: WorldObject) -> None:
        self._world, self._state, self._agent = world, state, agent
        self._own = world.content(agent)
        self._parts = dict(world.components(agent))

    def upgrade(self, given: Callable[[], dict[str, Any]], worn: Callable[[], list[dict[str, Any]]], look: Callable[[], list[dict[str, Any]]]) -> None:
        app, left = self._world.resolve(f"/{APP}").id, [one for one in self._world.unfinished() if one.object == self._agent]
        if behavior_tree.NAME not in self._parts:  # it has not started, or there was nothing in it yet
            for one in left:
                self._state.end(one)
            self._state.waits(self._agent, [])
            self._state.change(self._agent, initial.initial_agent(given()).content(app))
            if self._world.begun():
                self._state.begins(self._agent, initial.START)
            return
        brought, self._created = self._own.get(initial.BROUGHT, 0), self._all_created()
        self._content(app)
        for one in left:
            if one.record.program == TICK:
                self._state.goes_on_with(one, self._items(one.value, one.number))
        self._memory()
        self._tree(brought)
        if brought < LOOK:
            self._accessories(look() if brought == LOOK - 1 else worn())

    def _content(self, app: str) -> None:
        agent, own = self._agent.id, self._own
        fresh = initial.content(app)
        fresh["permissions"] = {name: who if name == initial.START else who | {agent: True} for name, who in fresh["permissions"].items()}
        now = as_now(own, fresh, fresh["programs"] if initial.PERMIT in own["programs"] else ())
        ticks = {number: {"event": None, "since": int(number), "at": None, "received": None, "created": [], "during": []} | kept for number, kept in now[TICKS].items()}
        executed = [*now[EXECUTED], *now.pop("answered", ())]
        self._state.change(self._agent, now | {initial.BROUGHT: initial.VERSION, TICKS: ticks, EXECUTED: executed})
        waits = initial.waits(agent, self._world.time())
        kept = [one for one in own.get("waits", ()) if one["event"] == CLOCK_EVENT and one | {"time": None} == waits[-1] | {"time": None}]
        self._state.waits(self._agent, [*waits[:-1], *(kept or waits[-1:])])

    # What came.

    def _all_created(self) -> dict[str, list[tuple[int, str]]]:
        """By its path which objects were created there, each with the number of the execution that did."""
        found: dict[str, list[tuple[int, str]]] = {}
        for one in self._world.executions():
            for change in one.changed:
                if change.how == "created":
                    found.setdefault(change.path, []).append((one.number, change.object.id))
        return found

    def _id(self, path: str, before: float) -> str | None:
        """The id of the object that was at a path before an execution, as far as that is known."""
        if (created := self._created.get(path)) is not None:
            return next((id for number, id in reversed(created) if number < before), None)
        try:
            return self._world.resolve(path).id
        except NoSuchObject:
            return None

    def _named(self, item: dict[str, Any], before: float) -> dict[str, Any]:
        """With the id of the object, if it is an item that came and has none."""
        if not situation.arrives(item["what"]) or item.get("object") is None or item.get("id") is not None or (id := self._id(item["object"], before)) is None:
            return item
        return item | {"id": id}

    def _items(self, items: Iterable[dict[str, Any]], before: float) -> list[dict[str, Any]]:
        """The items of a situation, or those that came. The clock event is none, and there is the time of day beside the clock."""
        found = [self._named(one, before) for one in items if one["what"] != CLOCK_EVENT]
        if not any(one["what"] == situation.TIME_OF_DAY for one in found):
            found = [also for one in found for also in ([one, situation.item(situation.TIME_OF_DAY, situation.time_of_day(one["value"]))] if one["what"] == situation.CLOCK else [one])]
        return found

    def _memory(self) -> None:
        agent, board, records = self._agent.id, self._parts[blackboard.NAME], self._parts[memory.NAME]
        own = self._world.content(board)
        self._state.change(board, as_now(own, blackboard.content(agent)) | {"items": self._items(own["items"], math.inf)})
        own = self._world.content(records)  # it has itself call `record`, if it has to
        self._state.change(records, as_now(own, memory.content(agent), ("record", *(memory.BY_PERMISSION if initial.PERMIT in own["programs"] else ()))))
        for _, record in list(self._world.components(records)):
            own = self._world.content(record)
            now = as_now(own, memory.of_record(agent, records.id))
            if "situation" in own:
                now |= {"situation": {"items": self._items(own["situation"]["items"], own["tick"])}}
            if now != own:
                self._state.change(record, now)

    # The tree.

    def _tree(self, brought: int) -> None:
        tree, agent = self._parts[behavior_tree.NAME], self._agent.id
        self._ends, self._grew = brought < WITHOUT_END, growth.all_that_grew(self._world, tree)
        self._programs = nodes.programs(tree.id, agent)
        own = self._world.content(tree)
        fresh = behavior_tree.content(agent)
        now = as_now(own, fresh, behavior_tree.BY_PERMISSION if initial.PERMIT in own["programs"] else ())
        if brought < BY_ALL:  # what it said of one stays
            now["permissions"] |= {name: now["permissions"][name] | {ANY: fresh["permissions"][name][ANY]} for name in behavior_tree.BY_PERMISSION}
        self._state.change(tree, self._within(tree, now, self._world.path(tree), None))
        if brought < OWN_DOINGS:
            selector = self._world.resolve(read_tree(self._world, tree).selector.path)
            own = self._world.content(selector)
            name = str(behavior_tree.last_name(own, dict(self._world.components(selector))) + 1)
            self._state.change(selector, own | {"children": [name, *own["children"]]})
            self._state.create(selector, name, nodes.content(behavior_tree.of_own_doings(self._world.drawn), tree.id, agent, self._world.time()))

        last = read_tree(self._world, tree).last
        condition = last.condition if nodes.holds_for_the_least(last.condition) else behavior_tree.for_the_rest(self._world.drawn)
        obj = self._world.resolve(last.path)
        self._state.change(obj, self._world.content(obj) | {"condition": condition, "computed_until": self._world.time(), nodes.HANDLES_REST: True})

    def _node(self, obj: WorldObject, path: str, grew: tuple[int, float] | None) -> bool:
        """Have a node be as it is now, with those that it contains. `grew` is the number of the execution by which what this is in grew, and when, None if it did not. Gives whether the node stays."""
        if grew is None and path in self._grew and (added := growth.inserted(self._world, path)) is not None:
            grew = added.number, added.time
        own = self._within(obj, as_now(self._world.content(obj), self._programs), path, grew)
        if grew is not None and nodes.REWRITTEN not in own:
            if own["kind"] == nodes.LEAF:
                if nodes.wakes(own) or (condition := self._grown(own["condition"], *grew)) is None:
                    return False
                own |= {"condition": condition}
            elif not own["children"] or own["kind"] != nodes.SELECTOR and not self._is_rewritten(obj):
                return False
        self._state.change(obj, own)
        return True

    def _within(self, obj: WorldObject, own: dict[str, Any], path: str, grew: tuple[int, float] | None) -> dict[str, Any]:
        """Have what a node or the tree contains be as it is now, and remove what is not among its children or does not stay. Gives its content, from its `own`."""
        inside = dict(self._world.components(obj))
        gone = [name for name, child in inside.items() if name not in own.get("children", inside) or not self._node(child, f"{path}/{name}", grew)]
        for name in gone:
            self._state.remove(inside[name])
        return own | {"children": [name for name in own["children"] if name not in gone], nodes.LAST_NAME: behavior_tree.last_name(own, inside)} if gone else own

    def _is_rewritten(self, node: WorldObject) -> bool:
        """Whether somebody rewrote a node, or one in it."""
        return nodes.REWRITTEN in self._world.content(node) or any(self._is_rewritten(child) for _, child in self._world.components(node))

    def _grown(self, condition: list[dict[str, Any]], number: int, time: float) -> list[dict[str, Any]] | None:
        """The condition of a leaf that grew, as it is now. None if none grows any more that is for that: it covers whatever is in an object, or was for the clock."""
        def named(item: Any) -> Any:
            if item == nodes.CAUSE:
                return item
            if nodes.ANY in item:
                return nodes.any_of(map(named, item[nodes.ANY]))
            if not situation.known(item["what"]) or item.get("in") is not None:
                raise LookupError
            return situation.itself(self._named({"object": None} | item, number)) if situation.arrives(item["what"]) else item

        try:
            return [judgment | {"item": named(judgment["item"])} for judgment in condition if not self._ends or nodes.kind_of(judgment) != (situation.CLOCK, thresholds.NOT_ABOVE)
                    or judgment["threshold"]["given"] <= time + growth.MOMENT]
        except LookupError:
            return None

    # What it wears.

    def _accessories(self, more: list[dict[str, Any]]) -> None:
        for name, one in self._parts.items():
            if name not in accessories.OWN_PARTS:  # these had one program to be read by, which was none that the top level knows
                own = self._world.content(one)
                programs = {program: source for program, source in own["programs"].items() if isinstance(source, str)}
                kept = {field: value for field, value in own.items() if field not in ("programs", "permissions")}
                self._state.change(one, accessories.as_worn(self._agent.id, kept | ({"programs": programs, "permissions": own["permissions"]} if programs else {})))
        there = set(self._parts)
        for one in more:
            there.add(name := unused(there, one["name"]))
            self._state.create(self._agent, name, accessories.as_worn(self._agent.id, one["content"]))

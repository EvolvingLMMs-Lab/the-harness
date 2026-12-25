"""How the behavior tree changes by itself: the node that grows from a wake, and the split of a node whose condition no longer holds for its
records.

What is computed here only reads. The changes are made by programs of the behavior tree and of the node (`behavior_tree`).

Growth. When a wake ends, its situation is judged by the tree as it is then. If a node other than the last of the root handles it, nothing
grows. Else a leaf does, whose condition covers this one situation: the item that caused the tick, and which object it is about.

Split. The records of a node have situations for which the same condition held. If they have different results, one more judgment is
looked for that keeps the results apart, a value with a threshold; with it the node becomes two. If there is none, nothing is done, and it is
looked for again when there is one more record.

CHOICES, REPLACEABLE, all of them here:
- what the condition names of the object that the cause is about (`named`);
- that a node grown from a clock event also judges which signal is the strongest (`grown`);
- what a grown node does: nothing if the model asked for no call, and else the same as the last node of the root;
- what the result of a trigger is when two are compared (`outcome`), and which judgment keeps them apart (`apart`);
- the numbers below, none of which was measured."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

from harness_agent.agent import nodes, situation, thresholds
from harness_agent.agent.tick import FAILURE, SUCCESS, Node, walk
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import CLOCK_EVENT, World, WorldObject

JUST_CREATED = 600.0  # seconds before the tick
RECENT = 32  # records of a node that are looked at, the latest
ENOUGH = 4  # records with the same result, on each side of a split

Outcome = frozenset[tuple[Any, Any]]


# Growth.


def handled(root: Node, now: dict[str, Any]) -> bool:
    """Whether a node other than the last of the root handles a situation: whether the walk of the others, if what they do succeeded, would
    end before it comes to the last."""
    others = replace(root, children=root.children[:-1])
    return walk(others, now, lambda _node, inside: SUCCESS if inside is None else inside()) != FAILURE


def grown(world: World, wake: Wake, root: Node) -> dict[str, Any]:
    """The leaf that grows from a wake. Its thresholds are inherited from the node that woke the model, as they were when it was triggered."""
    now, source = wake.tick.situation, wake.condition[0]

    def judgment(what: str, value: float, number: int, **about: Any) -> dict[str, Any]:
        threshold = thresholds.inherited(source["threshold"], nodes.kind_of(source), (what, thresholds.NOT_BELOW),
                                         world.drawn(f"{wake.record} {number}"), [value])
        return {"item": {"what": what} | about, "direction": thresholds.NOT_BELOW, "threshold": threshold}

    cause = situation.cause(now)
    condition = [judgment(cause["what"], cause["value"], 0, **named(world, wake, cause["object"]), cause=True)]
    if cause["what"] == CLOCK_EVENT:  # it is about no object, and with this alone nothing would be done for any clock event anywhere
        condition += [judgment(one["what"], one["value"], 1, object=one["object"]) for one in situation.found(now, situation.STRONGEST)]
    return {"kind": nodes.LEAF, "condition": condition, "action": root.children[-1].action if wake.calls else {"kind": nodes.NOTHING}}


def named(world: World, wake: Wake, path: str | None) -> dict[str, Any]:
    """How the condition names the object that the cause is about. An object that was created just before the tick is one of those that come
    anew each time, as the messages of a conversation do; no other situation would be about it. So what contains it is named, and the
    condition covers what is in there. Any other object is named itself."""
    if path is None or not _just_created(world, wake, path):
        return {"object": path}
    return {"in": situation.container(path)}


def _just_created(world: World, wake: Wake, path: str) -> bool:
    tick = wake.tick.execution.record
    for execution in world.executions(before=tick.number, latest_first=True):
        if execution.time < tick.time - JUST_CREATED:
            return False
        if any(change.how == "created" and change.path == path for change in execution.changed):
            return True
    return False


# Split.


def parts(world: World, path: str) -> list[dict[str, Any]] | None:
    """The two leaves that the node at a path is split into, None if it is not split."""
    obj = world.resolve(path)
    records = [one for one in _records(world, obj) if one["result"] is not None and one["result"].get("ended", DONE) == DONE]
    found = apart([(one["situation"], outcome(one["result"])) for one in records])
    node = world.content(obj)
    if found is None or node["kind"] != nodes.LEAF:
        return None
    item, number, sides = found
    children = []
    for direction, side in zip((thresholds.NOT_ABOVE, thresholds.NOT_BELOW), sides):
        what = None if item == nodes.CAUSE else item["what"]
        condition = [_inherited(world, judgment, [records[one]["situation"] for one in side], f"{path} {direction} {place}")
                     for place, judgment in enumerate(node["condition"])]
        condition.append({"item": item, "direction": direction, "threshold": thresholds.initial(what, direction, 0.0, number)})
        calls = any(outcome(records[one]["result"]) for one in side)
        children.append({"kind": nodes.LEAF, "condition": condition, "action": node["action"] if calls else {"kind": nodes.NOTHING}})
    return sorted(children, key=nodes.wakes)


def _records(world: World, node: WorldObject) -> list[dict[str, Any]]:
    """The contents of the last records of a node, the latest first. No others are read."""
    return [world.content(world.resolve(one.arguments["record"]))
            for one in world.executions(object=node, program=nodes.TRIGGER, latest_first=True, limit=RECENT)]


def _inherited(world: World, judgment: dict[str, Any], covered: list[dict[str, Any]], name: str) -> dict[str, Any]:
    """The same judgment of a part. It holds for the situations it holds for now."""
    values = [value for now in covered if (value := nodes.value_that_holds(judgment, now)) is not None]
    kind = nodes.kind_of(judgment)
    return judgment | {"threshold": thresholds.inherited(judgment["threshold"], kind, kind, world.drawn(name), values)}


def outcome(result: dict[str, Any]) -> Outcome:
    """The result of a trigger as two are compared: which programs of which objects were called, whatever came of it."""
    return frozenset((call.get("path"), call.get("program")) for call in result["calls"] if isinstance(call, dict))


def apart(records: list[tuple[dict[str, Any], Outcome]]) -> tuple[Any, float, tuple[list[int], list[int]]] | None:
    """What keeps records with different results apart: the item, the number between, and which records are below and above it, by their
    places in the list. No result is on both sides, and each side has one that was there often enough. Of several items it is the one
    whose values are the farthest apart."""
    outcomes = [one for _, one in records]
    if len(set(outcomes)) < 2 or len(records) < 2 * ENOUGH:
        return None
    best, widest = None, 0.0
    values = [_values(now) for now, _ in records]
    for name in values[0]:
        if not all(name in one for one in values):
            continue
        order = sorted(range(len(records)), key=lambda number: values[number][name])
        for cut in range(ENOUGH, len(order) - ENOUGH + 1):
            low, high = order[:cut], order[cut:]
            below, above = values[low[-1]][name], values[high[0]][name]
            sides = [Counter(outcomes[number] for number in side) for side in (low, high)]
            if above - below > widest and not sides[0].keys() & sides[1].keys() and all(max(side.values()) >= ENOUGH for side in sides):
                what, object = name
                item = nodes.CAUSE if what is None else {"what": what, "object": object}
                best, widest = (item, (below + above) / 2, (low, high)), above - below
    return best


def _values(now: dict[str, Any]) -> dict[tuple[str | None, str | None], float]:
    """The values of a situation by what a judgment can name. The clock is none of them: it only goes on, so it keeps what was from what
    comes and not one situation from another, and all that comes would be on one side."""
    return dict(_named_values(now))


def _named_values(now: dict[str, Any]) -> Iterator[tuple[tuple[str | None, str | None], float]]:
    yield (None, None), situation.cause(now)["value"]
    times = Counter((one["what"], one["object"]) for one in now["items"])
    yield from (((one["what"], one["object"]), one["value"]) for one in now["items"]
                if one["what"] != situation.CLOCK and times[one["what"], one["object"]] == 1)

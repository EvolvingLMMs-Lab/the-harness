"""How the behavior tree changes by itself: the node that grows from a wake, and the condition of a node that is determined anew when it no
longer holds for what is recorded.

What is computed here only reads. The changes are made by programs of the behavior tree and of the node (`behavior_tree`).

Growth. When a wake ends, its situation is judged by the tree as it is then. If a node other than the last of the root handles it, nothing
grows. Else a leaf does, whose condition covers this one situation: the item that caused the tick, and which object it is about.

Determination. A condition covers the records of all situations it holds for now, whichever node was triggered then (`records`). It is in
order if all of them have the same result. If they do not, it is determined anew with the fewest judgments, in this order:
- the threshold of one of its judgments is put between what has one result and what has another, if what is no longer covered then is
  handled by another node (`_moved`);
- else the value of one of its judgments is bounded from the other side as well, under the same terms (`_bounded`);
- else one more judgment, of another value, keeps the results apart, which takes more records. If what is on one side of it is handled by
  another node, it is added; if the node itself has to do another thing there, the node is split in two (`_apart`).
If neither is found nothing is done, until there is another record or a threshold has changed. That holds for every leaf, whatever its
action, but for the last node of the root: it is to handle all that no other does.

CHOICES, REPLACEABLE, all of them here:
- what the condition names of the object that the cause is about (`named`);
- that a node grown from a clock event also judges which signal is the strongest (`grown`);
- what a grown node does: nothing if the model asked for no call and ended the wake itself, and else the same as the last node of the root;
- what the result of a trigger is when two are compared (`records.outcome`), and which judgment keeps them apart;
- that a value the node judges already comes before any other;
- that only leaves are looked at: what a Selector, a Sequence or a Parallel leads to is different by its nodes;
- of the two parts of a split, the one that wakes the model comes first. Where both conditions hold it is the one that is triggered, and by
  what the wake comes to its thresholds change;
- the numbers below, none of which was measured."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import replace
from typing import Any

from harness_agent.agent import nodes, situation, thresholds
from harness_agent.agent.records import CALLED_NOTHING, Outcome, Point, Records
from harness_agent.agent.tick import FAILURE, SUCCESS, Node, walk
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import CLOCK_EVENT, World

JUST_CREATED = 600.0  # seconds before the tick
ENOUGH = 4  # situations with the same result, on each side of one more judgment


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
    nothing_to_do = wake.ended == DONE and not wake.calls  # and of a wake that was cut short it is not known
    return {"kind": nodes.LEAF, "condition": condition, "action": {"kind": nodes.NOTHING} if nothing_to_do else root.children[-1].action}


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


# Determination.


def determined(world: World, root: Node, node: Node, records: Records, own: Outcome | None) -> list[dict[str, Any]] | tuple[dict[str, Any], ...] | None:
    """The condition of a leaf as it is determined anew, or the two leaves it is split into; None if it stays. `own` is the result that the action
    of the node always has, None if it wakes the model, which can do one thing or another."""
    def result(point: Point) -> Outcome:
        return own if own is not None and node.path in point.by else point.outcome_for(node.path)

    # That all have the one result that the node has itself is found without looking at them.
    if own is not None and all(result(point) == own for point in records.covered(node.condition, but=own)):
        return None
    covered = [(point, result(point)) for point in records.covered(node.condition)]
    if len({outcome for _, outcome in covered}) < 2:
        return None

    def is_own(point: Point, outcome: Outcome) -> bool:
        return outcome == own if own is not None else outcome != CALLED_NOTHING or node.path in point.by

    def without(dropped: Iterable[Point], condition: list[dict[str, Any]]) -> bool:
        """Whether another node handles these, or did, once the node has this condition."""
        tree = _with_condition(root, node.path, condition)
        return all(node.path not in point.by or handled(tree, point.situation()) for point in dropped)

    return _moved(node, covered, is_own, without) or _bounded(node, covered, is_own, without) or _apart(world, node, covered, is_own, without)


Covered = list[tuple[Point, Outcome]]


def _moved(node: Node, covered: Covered, is_own: Callable[[Point, Outcome], bool],
           without: Callable[[Iterable[Point], list[dict[str, Any]]], bool]) -> list[dict[str, Any]] | None:
    """The condition with one threshold moved. Of several ways it is the one that leaves the fewest different results, and of these the one
    that leaves out the fewest situations."""
    return _best(node.condition, covered, is_own, without, lambda place, judgment: [
        *node.condition[:place], judgment, *node.condition[place + 1:]])


def _bounded(node: Node, covered: Covered, is_own: Callable[[Point, Outcome], bool],
             without: Callable[[Iterable[Point], list[dict[str, Any]]], bool]) -> list[dict[str, Any]] | None:
    """The condition with one more judgment of an item that it judges in one direction, in the other. Which way is chosen as for `_moved`."""
    judged = [(judgment["item"], judgment["direction"]) for judgment in node.condition]
    other = {thresholds.NOT_BELOW: thresholds.NOT_ABOVE, thresholds.NOT_ABOVE: thresholds.NOT_BELOW}
    open_ones = [{"item": item, "direction": other[direction]} for item, direction in judged if (item, other[direction]) not in judged]
    return _best(open_ones, covered, is_own, without, lambda _place, judgment: [*node.condition, judgment])


def _best(judgments: list[dict[str, Any]], covered: Covered, is_own: Callable[[Point, Outcome], bool],
          without: Callable[[Iterable[Point], list[dict[str, Any]]], bool],
          condition_with: Callable[[int, dict[str, Any]], list[dict[str, Any]]]) -> list[dict[str, Any]] | None:
    best, least = None, None
    for place, judgment in enumerate(judgments):
        at_least = judgment["direction"] == thresholds.NOT_BELOW
        values = [(max if at_least else min)(one["value"] for one in nodes.asked(judgment["item"], point.situation())) for point, _ in covered]
        for below, above in _cuts(zip(values, (outcome for _, outcome in covered))):
            kept, dropped = [], []
            for value, one in zip(values, covered):
                (kept if (value >= above if at_least else value <= below) else dropped).append(one)
            size = len({outcome for _, outcome in kept}), len(dropped)
            if least is not None and size >= least or not any(is_own(*one) for one in kept):
                continue
            condition = condition_with(place, judgment | {"threshold": thresholds.initial(*nodes.kind_of(judgment), 0.0, _between(below, above))})
            if without((point for point, _ in dropped), condition):
                best, least = condition, size
    return best


def _apart(world: World, node: Node, covered: Covered, is_own: Callable[[Point, Outcome], bool],
           without: Callable[[Iterable[Point], list[dict[str, Any]]], bool]) -> list[dict[str, Any]] | tuple[dict[str, Any], ...] | None:
    """The condition with one more judgment, or two leaves with one each, one for either direction. It is of a value that all these situations
    have, and each side has a result that was there often enough. Of several it is the one whose values are the farthest apart."""
    if len(covered) < 2 * ENOUGH:
        return None
    every = [_values(point) for point, _ in covered]
    found, widest = None, 0.0
    for name in every[0]:
        if not all(name in values for values in every):
            continue
        for below, above in _cuts((values[name], outcome) for values, (_, outcome) in zip(every, covered)):
            if above - below <= widest:
                continue
            sides = [[one for values, one in zip(every, covered) if (values[name] <= below) == low] for low in (True, False)]
            if all(max(map([outcome for _, outcome in side].count, {outcome for _, outcome in side})) >= ENOUGH for side in sides):
                found, widest = (name, _between(below, above), sides), above - below
    if found is None:
        return None
    (what, object), number, sides = found
    parts = []
    for direction, side, other in zip((thresholds.NOT_ABOVE, thresholds.NOT_BELOW), sides, reversed(sides)):
        more = {"item": nodes.CAUSE if what is None else {"what": what, "object": object}, "direction": direction,
                "threshold": thresholds.initial(what, direction, 0.0, number)}
        if any(is_own(*one) for one in side) and without((point for point, _ in other), [*node.condition, more]):
            return [*node.condition, more]
        points = [point for point, _ in side]
        condition = [_inherited(world, judgment, points, f"{node.path} {direction} {place}") for place, judgment in enumerate(node.condition)]
        calls = any(outcome != CALLED_NOTHING for _, outcome in side)
        parts.append({"kind": nodes.LEAF, "condition": [*condition, more], "action": node.action if calls else {"kind": nodes.NOTHING}})
    return tuple(sorted(parts, key=lambda part: not nodes.wakes(part))) if nodes.wakes({"kind": node.kind, "action": node.action}) else None


def _cuts(found: Iterable[tuple[float, Hashable]]) -> Iterator[tuple[float, float]]:
    """Between which two values, next to each other, no result is on both sides."""
    ends: dict[Hashable, tuple[float, float]] = {}
    for value, outcome in found:
        low, high = ends.get(outcome, (value, value))
        ends[outcome] = min(low, value), max(high, value)
    reached = None
    for low, high in sorted(ends.values()):
        if reached is not None and reached < low:
            yield reached, low
        reached = high if reached is None else max(reached, high)


def _between(below: float, above: float) -> float:
    return (below + above) / 2


def _with_condition(root: Node, path: str, condition: list[dict[str, Any]]) -> Node:
    if root.path == path:
        return replace(root, condition=condition)
    return replace(root, children=tuple(_with_condition(child, path, condition) if f"{path}/".startswith(f"{child.path}/") else child
                                        for child in root.children))


def _inherited(world: World, judgment: dict[str, Any], points: list[Point], name: str) -> dict[str, Any]:
    """The same judgment of a part. It holds for the situations it holds for now."""
    values = [value for point in points if (value := nodes.value_that_holds(judgment, point.situation())) is not None]
    kind = nodes.kind_of(judgment)
    return judgment | {"threshold": thresholds.inherited(judgment["threshold"], kind, kind, world.drawn(name), values)}


def _values(point: Point) -> dict[tuple[str | None, str | None], float]:
    """The values of a situation by what one more judgment can name, what there are several of left out. The clock is none of them: it only
    goes on, so it keeps what was from what comes and not one situation from another, and all that comes would be on one side."""
    found: dict[tuple[str | None, str | None], float] = {(None, None): point.items[point.cause][2]}
    several = set()
    for what, object, value in point.items:
        if (what, object) in found:
            several.add((what, object))
        elif what != situation.CLOCK:
            found[what, object] = value
    return {name: value for name, value in found.items() if name not in several}

"""How the behavior tree changes by itself: the node that grows from a wake, and the condition of a node that is determined anew when it no
longer holds for what is recorded.

What is computed here only reads. The changes are made by programs of the behavior tree and of the node (`behavior_tree`).

Growth. When a wake ends, its situation is judged by the tree as it is then. If a node other than the last of the root handles it, nothing
grows. Else a leaf does, whose condition covers this one situation: the item that caused the tick, and which object it is about. A
leaf that does nothing and holds for clock events holds only until a time (`until`). When that is over, and the situation is one for which it is
still to do nothing, it is determined anew for the time that follows, and no other is added (`there_again`).

Determination. A condition covers the records of all situations it holds for now, whichever node was triggered then (`records`). It is in
order if all of them have the same outcome. If they do not, it is determined anew with the fewest judgments, in this order:
- the threshold of one of its judgments is put between what has one outcome and what has another (`_moved`);
- else the value of one of its judgments is bounded from the other side as well (`_bounded`);
- else one more judgment, of another value, keeps the outcomes apart, which takes more records. It is added, or if the node itself has to do
  another thing on the other side of it, the node is split in two (`_apart`).
Whatever is done, each situation that is recorded and that the condition covered is still covered by it, or by a part of the node, or is handled by
another node than the last of the root, whichever node was triggered then. A way that would drop one is not taken. If none is left nothing is
done, until there is another record or a threshold has changed. That holds for every leaf, whatever its
action, but for the last node of the root: it is to handle all that no other does. What the triggers, the time and the wakes do to a threshold is
another thing: by that a node can come to cover less.

CHOICES, REPLACEABLE, all of them here:
- what the condition names of the object that the cause is about (`named`);
- that a node grown from a clock event also judges which signal is the strongest (`grown`);
- until when one that does nothing holds for clock events (`until`), and that it is determined anew when that is over (`there_again`);
- what a grown node does, and a part of a split (`action_after`, `_nothing_to_do`);
- what the outcome of a trigger is when two are compared (`records.did`), and which judgment keeps them apart;
- that no judgment of the clock is moved or bounded or added to keep outcomes apart: it only goes on, so it keeps what was from what comes and
  not one situation from another. The price is that outcomes which differ only by when they were are not kept apart;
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
from harness_agent.agent.initial import CLOCK_INTERVAL
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Point, Records
from harness_agent.agent.tick import FAILURE, SUCCESS, Node, walk
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import CLOCK_EVENT, World

JUST_CREATED = 600.0  # seconds before the tick
ENOUGH = 4  # situations with the same outcome, on each side of one more judgment
HOLDS_FOR = 1.5  # intervals of the clock events, from the last one there was: it holds for the next one, and not for the one after that


# Growth.


def handled(root: Node, now: dict[str, Any]) -> bool:
    """Whether a node other than the last of the root handles a situation: whether the walk of the others, if what they do succeeded, would
    end before it comes to the last."""
    others = replace(root, children=root.children[:-1])
    return walk(others, now, lambda _node, inside: SUCCESS if inside is None else inside()) != FAILURE


def grown(world: World, wake: Wake, root: Node, records: Records) -> dict[str, Any]:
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
    action = action_after(wake, root.children[-1], records, condition)
    if action["kind"] == nodes.NOTHING and _for_clock_events(condition):
        condition.append(until(_clock(now), world.drawn(f"{wake.record} 2")))
    return {"kind": nodes.LEAF, "condition": condition, "action": action}


def _for_clock_events(condition: list[dict[str, Any]]) -> bool:
    """Whether a condition can hold when a clock event is what came. An external event or a signal that arrives does not come with one."""
    return all(what is None or what in (*situation.WITHOUT_OBJECT, situation.RECEIVED, situation.STRONGEST) for what, _ in map(nodes.kind_of, condition))


def until(time: float, draw: float) -> dict[str, Any]:
    """The judgment by which a node that does nothing holds, of the clock events after one at a time, for the next one only. In a world where nothing
    changes the clock is all that is another one each time: without this such a node would hold for ever, and the Agent would do nothing by itself
    any more. Its threshold changes as all others do. What is left between the next clock event and the one after is given as the most that can
    make it easier, so however often the node is triggered it does not come to hold for that one.

    A node that does nothing for clock events and grew in a world of an earlier version has no such judgment, and does not get one by itself. In a
    world that is to be kept, it has to be given one by the program of the node (`determine`).

    CHOICE, REPLACEABLE: how long that is."""
    kind, number, most = (situation.CLOCK, thresholds.NOT_ABOVE), time + HOLDS_FOR * CLOCK_INTERVAL, (2 - HOLDS_FOR) * CLOCK_INTERVAL
    return {"item": {"what": kind[0], "object": None}, "direction": kind[1], "threshold": thresholds.initial(*kind, draw, number, most)}


def _clock(now: dict[str, Any]) -> float:
    return situation.found(now, situation.CLOCK)[0]["value"]


def action_after(wake: Wake, last: Node, records: Records, condition: list[dict[str, Any]]) -> dict[str, Any]:
    """What a node does that grows from a wake.

    CHOICE, REPLACEABLE: it does nothing if the model gave nothing at all, neither a call nor text, and ended the wake itself; but not if the model
    changed an object in one of the wakes that are recorded for the situations the node covers. If the model called something and nothing changed,
    or gave text that is no call, which reached no object, this one wake does not show that there is nothing to do. The node wakes the model
    again, and if that goes on to come to nothing its thresholds rise until it is not triggered any more. When the last node is triggered for such
    a situation then, and nothing changes once more, the records show it, and the node that grows does nothing; but not if one of them is of a wake
    that was in vain. If one takes this for nothing to do at once, no wake would ever show that it was wrong; the other way round one does."""
    let_be = wake.ended == DONE and not wake.changed and not any("failed" in call for call in wake.calls)
    if not let_be:
        return last.action
    points = records.covered(condition)
    rests = _nothing_to_do(points, last.path) if wake.calls or wake.said else not any(one.acted for point in points for one in point.by.values())
    return {"kind": nodes.NOTHING} if rests else last.action


def _nothing_to_do(points: Iterable[Point], last: str) -> int:
    """How many wakes show that the model has nothing to do in some situations: it ended them itself, no call failed and nothing changed. It is none
    if in any of them an object was changed, or a wake was cut short or had a call that failed. Those that the last node of the root began do not
    count, as each situation has one at first."""
    every = [(node, one) for point in points for node, one in point.by.items()]
    return 0 if any(one.changed or one.in_vain for _, one in every) else sum(one.let_be for node, one in every if node != last)


def there_again(world: World, wake: Wake, root: Node, leaf: dict[str, Any], records: Records,
                made: Callable[[], set[str]]) -> tuple[str, list[dict[str, Any]]] | None:
    """The leaf of the tree that is determined anew in place of `leaf`, which would grow, by its path, with its condition then; the first in the
    order they are walked, None if there is none. The clock goes on, so a node whose time is over (`until`) would never hold again, and there
    would be more of them with the time. It is one for which all of this is so:
    - it does nothing, and its time is over;
    - all else that it judges holds in this situation, or it judges the same as `leaf`, and then what does not hold gets the threshold of that;
    - by the condition it has then, a node that grew from this wake would do nothing (`action_after`), so not if an object was changed;
    - it grew, or is a part of one that did: its path is in `made()`. What the model added stays as it is, with what that was split into.
    Its other thresholds stay what triggers, time and wakes have made them. Nothing is removed, and what it does is not changed."""
    now = wake.tick.situation
    given = {_name(judgment): judgment for judgment in leaf["condition"] if not _is_time(judgment)}
    for node in root.each():
        if node.kind != nodes.LEAF or node.action["kind"] != nodes.NOTHING or not any(
                _is_time(judgment) and not nodes.holds([judgment], now) for judgment in node.condition):
            continue
        same = {_name(judgment) for judgment in node.condition if not _is_time(judgment)} == set(given)
        condition = [until(_clock(now), world.drawn(f"{wake.record} 2")) if _is_time(judgment)
                     else given[_name(judgment)] if same and not nodes.holds([judgment], now) else judgment for judgment in node.condition]
        if nodes.holds(condition, now) and action_after(wake, root.children[-1], records, condition)["kind"] == nodes.NOTHING and node.path in made():
            return node.path, condition
    return None


def _is_time(judgment: dict[str, Any]) -> bool:
    return nodes.kind_of(judgment) == (situation.CLOCK, thresholds.NOT_ABOVE)


def _name(judgment: dict[str, Any]) -> str:
    """What is the same of two judgments that differ by their threshold at most."""
    return repr((nodes.kind_of(judgment), judgment["item"] != nodes.CAUSE and sorted(judgment["item"].items(), key=str)))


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
    """The condition of a leaf as it is determined anew, or the two leaves it is split into; None if it stays. `own` is the outcome that the action
    of the node always has, None if it wakes the model, which can do one thing or another."""
    def result(point: Point) -> Outcome | None:
        return own if own is not None and node.path in point.by else point.outcome_for(node.path)

    # That all have the one outcome that the node has itself is found without looking at them.
    if own is not None and all(result(point) in (own, None) for point in records.covered(node.condition, but=own)):
        return None
    every = list(records.covered(node.condition))
    covered = [(point, outcome) for point in every if (outcome := result(point)) is not None]
    if len({outcome for _, outcome in covered}) < 2:
        return None

    def is_own(point: Point, outcome: Outcome) -> bool:
        return outcome == own if own is not None else outcome != CHANGED_NOTHING or node.path in point.by

    def drops_none(condition: list[dict[str, Any]]) -> bool:
        """Whether each situation is covered by this condition, or another node than the last of the root handles it once the node has this one."""
        tree = _with_condition(root, node.path, condition)
        return all(nodes.holds(condition, one) or handled(tree, one) for one in map(Point.situation, every))  # also if its outcome is not known

    return (_moved(node, covered, is_own, drops_none) or _bounded(node, covered, is_own, drops_none)
            or _apart(world, node, every, covered, is_own, drops_none, root.children[-1].path))


Covered = list[tuple[Point, Outcome]]


def _moved(node: Node, covered: Covered, is_own: Callable[[Point, Outcome], bool],
           drops_none: Callable[[list[dict[str, Any]]], bool]) -> list[dict[str, Any]] | None:
    """The condition with one threshold moved. Of several ways it is the one that leaves the fewest different outcomes, and of these the one
    that leaves out the fewest situations."""
    return _best(node.condition, covered, is_own, drops_none, lambda place, judgment: [
        *node.condition[:place], judgment, *node.condition[place + 1:]])


def _bounded(node: Node, covered: Covered, is_own: Callable[[Point, Outcome], bool],
             drops_none: Callable[[list[dict[str, Any]]], bool]) -> list[dict[str, Any]] | None:
    """The condition with one more judgment of an item that it judges in one direction, in the other. Which way is chosen as for `_moved`."""
    judged = [(judgment["item"], judgment["direction"]) for judgment in node.condition]
    other = {thresholds.NOT_BELOW: thresholds.NOT_ABOVE, thresholds.NOT_ABOVE: thresholds.NOT_BELOW}
    open_ones = [{"item": item, "direction": other[direction]} for item, direction in judged if (item, other[direction]) not in judged]
    return _best(open_ones, covered, is_own, drops_none, lambda _place, judgment: [*node.condition, judgment])


def _best(judgments: list[dict[str, Any]], covered: Covered, is_own: Callable[[Point, Outcome], bool],
          drops_none: Callable[[list[dict[str, Any]]], bool],
          condition_with: Callable[[int, dict[str, Any]], list[dict[str, Any]]]) -> list[dict[str, Any]] | None:
    best, least = None, None
    for place, judgment in enumerate(judgments):
        if nodes.kind_of(judgment)[0] == situation.CLOCK:
            continue
        at_least = judgment["direction"] == thresholds.NOT_BELOW
        values = [(max if at_least else min)(one["value"] for one in nodes.asked(judgment["item"], point.situation())) for point, _ in covered]
        for below, above in _cuts(zip(values, (outcome for _, outcome in covered))):
            kept = [one for value, one in zip(values, covered) if (value >= above if at_least else value <= below)]
            size = len({outcome for _, outcome in kept}), len(covered) - len(kept)
            if least is not None and size >= least or not any(is_own(*one) for one in kept):
                continue
            condition = condition_with(place, judgment | {"threshold": thresholds.initial(*nodes.kind_of(judgment), 0.0, _between(below, above))})
            if drops_none(condition):
                best, least = condition, size
    return best


def _apart(world: World, node: Node, every: list[Point], covered: Covered, is_own: Callable[[Point, Outcome], bool],
           drops_none: Callable[[list[dict[str, Any]]], bool], last: str) -> list[dict[str, Any]] | tuple[dict[str, Any], ...] | None:
    """The condition with one more judgment, or two leaves with one each, one for either direction. It is of a value that all these situations
    have, and each side has an outcome that was there often enough. Of several it is the one whose values are the farthest apart. `every` has
    also the situations of which the outcome is not known."""
    if len(covered) < 2 * ENOUGH:
        return None
    having = {id(point): _values(point) for point in every}
    of = [(having[id(point)], outcome) for point, outcome in covered]
    found, widest = None, 0.0
    for name in of[0][0]:
        if not all(name in values for values in having.values()):
            continue
        for below, above in _cuts((values[name], outcome) for values, outcome in of):
            if above - below <= widest:
                continue
            sides = [[outcome for values, outcome in of if (values[name] <= below) == low] for low in (True, False)]
            if all(max(map(side.count, set(side))) >= ENOUGH for side in sides):
                found, widest = (name, _between(below, above)), above - below
    if found is None:
        return None
    name, number = found
    what, object = name
    parts = []
    for direction in (thresholds.NOT_ABOVE, thresholds.NOT_BELOW):
        points = [point for point in every if (having[id(point)][name] <= number) == (direction == thresholds.NOT_ABOVE)]
        side = [(point, outcome) for point, outcome in covered if (having[id(point)][name] <= number) == (direction == thresholds.NOT_ABOVE)]
        more = {"item": nodes.CAUSE if what is None else {"what": what, "object": object}, "direction": direction,
                "threshold": thresholds.initial(what, direction, 0.0, number)}
        if any(is_own(*one) for one in side) and drops_none([*node.condition, more]):
            return [*node.condition, more]
        condition = [_inherited(world, judgment, points, f"{node.path} {direction} {place}") for place, judgment in enumerate(node.condition)]
        rests = all(outcome == CHANGED_NOTHING for _, outcome in side) and _nothing_to_do(points, last) > 1
        if rests and _for_clock_events([*condition, more]):
            condition.append(_until_after(every, points, world.drawn(f"{node.path} {direction} until")))
        parts.append({"kind": nodes.LEAF, "condition": [*condition, more], "action": {"kind": nodes.NOTHING} if rests else node.action})
    return tuple(sorted(parts, key=lambda part: not nodes.wakes(part))) if nodes.wakes({"kind": node.kind, "action": node.action}) else None


def _until_after(every: list[Point], points: list[Point], draw: float) -> dict[str, Any]:
    """The judgment of the time (`until`) for a part of a node, after the last clock event there was, that holds for all situations of the part."""
    times = [_clock(now) for now in map(Point.situation, every) if situation.cause(now)["what"] == CLOCK_EVENT]
    latest = max(_clock(point.situation()) for point in points)
    judgment = until(max(times, default=latest), draw)
    return judgment if thresholds.holds(judgment["threshold"], *nodes.kind_of(judgment), latest) else until(latest, draw)


def _cuts(found: Iterable[tuple[float, Hashable]]) -> Iterator[tuple[float, float]]:
    """Between which two values, next to each other, no outcome is on both sides."""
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
    """The values of a situation by what one more judgment can name, what there are several of left out. The clock is none of them."""
    found: dict[tuple[str | None, str | None], float] = {(None, None): point.items[point.cause][2]}
    several = set()
    for what, object, value in point.items:
        if (what, object) in found:
            several.add((what, object))
        elif what != situation.CLOCK:
            found[what, object] = value
    return {name: value for name, value in found.items() if name not in several}

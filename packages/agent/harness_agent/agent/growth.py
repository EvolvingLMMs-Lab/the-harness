"""How the behavior tree changes by itself: the node that grows from a wake, and the condition of a node that is determined anew when it no
longer holds for what is recorded.

What is computed here only reads. The changes are made by programs of the behavior tree and of the node (`behavior_tree`).

The last node is here the one that handles what no other does, and the Selector the one that contains it (`tick.Tree`).

Growth. When a wake ends, each thing that came is judged by the tree as it is then, as if it had come alone. For those that another leaf
handles nothing grows (`tick.handler`). For each of the others it is found first what there is to do (`action_after`), and then the condition is written: the item that came, and which object it is about; several that come to the same
condition are one. What grows is of two forms (`grown`). For what there is nothing to do, a leaf each that does nothing, for that one object itself. For all the rest together one Sequence
(`behavior_tree.group`): a node for each that writes what is of it, of which one is enough, and then the node that wakes the model, whose condition is that one of these came. So
when some of them come again the model is woken once, with what is of those.
A leaf that does nothing can grow for a situation in which the model changed an object once, or in which a wake was in vain: if there was none of that any more since (`_since_the_last`).
It holds from a time after that on, so it does not cover what is recorded of that, and until a time (`_times`). When that is over the last node has the model look again. If there is still nothing to do, the times are determined anew and no other leaf is added
(`there_again`). And what is to wake the model again when a node that did so is not triggered any more is no other node either (`_woken_again`): that node is determined anew, or
if it is for other things too, what came is taken out of it into the one that grows. So each thing is in one such node at most.
If nothing came, the node that woke the model is there for the situation already, and nothing grows; unless that was removed or rewritten in the wake (`_in_place_of_what_woke`).

Determination. What is looked at is a leaf, or such a Sequence as one (`Unit`). A condition covers the records of all situations it holds for now, whichever node was triggered then
(`records`), and for which the walk comes to the node (`tick.Reach`); that of a Sequence those that one of its writing nodes holds for. The outcome is that of the node that decided what was done, for a Sequence the one that wakes the
model. What only wrote to the context for another decided nothing, so its own result is no other outcome, and it is not looked at. The condition is in
order if all of the situations have the same outcome. If they do not, it is determined anew with the fewest judgments, in this order:
- the threshold of one of its judgments is put between what has one outcome and what has another (`_moved`);
- else the value of one of its judgments is bounded from the other side as well (`_bounded`);
- else, if which of the things came keeps the outcomes apart, the Sequence is split in two that have some of them each (`_by_what_came`);
- else one more judgment, of another value, keeps the outcomes apart, which takes more records. It is added, or if the node itself has to do
  another thing on the other side of it, the node is split in two (`_apart`). For a Sequence it is a judgment of the whole.
Whatever is done, each situation that is recorded and that the condition covered is still covered by it, or by a part of the node, or is handled by
another node than the last of the Selector, whichever node was triggered then. A way that would drop one is not taken. If none is left nothing is
done, until there is another record or a threshold has changed. That holds for every leaf, whatever its
action, but for the last node of the Selector: it is to handle all that no other does. What the triggers, the time and the wakes do to a threshold is
another thing: by that a node can come to cover less. A Selector, a Sequence or a Parallel with a condition is not looked at itself: what they lead to is
kept apart by the conditions of the nodes in them.

A node that was rewritten by a program of the tree (`behavior_tree`) got what it is for from whoever did that, and what was recorded before does not show that it is
wrong. So a record that is older, and that the node covered already at that moment, is no reason to determine the condition anew (`_is_old`). One that came
later is, and so is an older one that the node comes to cover only later. None of them is dropped when the condition is determined anew.

CHOICES, REPLACEABLE, all of them here:
- what the condition of a node that wakes the model names of the object that something that came is about (`named`);
- that all that wakes the model grows as one Sequence. The price is that the threshold which rises when the model was not due is one for all of it, until it is split;
- that what grows in place of the node which woke the model when nothing came does nothing, and that nothing on the blackboard says that nothing came, so that it
  holds for no later situation (`_in_place_of_what_woke`);
- that what comes from one participant or one conversation, and for which the model never does anything, does not become one node that does nothing for all of it. The price is
  a wake and a node for each; the model can add such a node itself;
- from when and until when one that does nothing holds (`_times`), and that it is determined anew when that is over (`there_again`). The price is that what there is
  to do in such a situation meanwhile is not done, until the model looks again;
- which node that woke the model is determined anew (`_woken_again`);
- what a grown node does, and a part of a split (`action_after`, `_nothing_to_do`);
- what the outcome of a trigger is when two are compared (`records.did`), and which judgment keeps them apart;
- that no judgment of the clock is moved or bounded or added to keep outcomes apart: it only goes on, so it keeps what was from what comes and
  not one situation from another. The price is that outcomes which differ only by when they were are not kept apart;
- that a value the node judges already comes before any other;
- that of all others only leaves are looked at: what a Selector, a Sequence or a Parallel leads to is different by its nodes;
- that a node that was rewritten is known by the last record at that moment and what it covered then (`nodes.REWRITTEN`);
- of the two parts of a split, the one that wakes the model comes first. Where both conditions hold it is the one that is triggered, and by
  what the wake comes to its thresholds change;
- the numbers below, none of which was measured."""

from __future__ import annotations

import functools
import itertools
import math
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from harness_agent.agent import behavior_tree, nodes, situation, thresholds
from harness_agent.agent.nodes import TICK
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Point, Records, deciding
from harness_agent.agent.tick import Node, Reach, Tree, handler, reaches
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import SIGNAL, NoSuchObject, World

JUST_CREATED = 600.0  # seconds before the tick
ENOUGH = 4  # situations with the same outcome, on each side of one more judgment


# Growth.


def grown(world: World, wake: Wake, tree: Tree, records: Records, made: Callable[[], set[str]]) -> dict[str, Any] | None:
    """What grows from a wake: the `nodes`, each with its `position` in the Selector, which is at the path `under` and whose nodes are `beside` it now; the nodes that are
    determined `again` in place of others, each with the `conditions` that it, or nodes in it, have then; and what is `taken` out of others, as it is in one that grows: by the path of a node the names of those it contains
    no longer, with the nodes that have `fewer` things in their condition by that. None if the situation is handled. The thresholds are inherited from the node that woke the model, as they were when it was triggered."""
    now, source = wake.tick.situation, wake.condition[0]
    left = [one for one in situation.came(now) if handler(tree, situation.alone(now, one)) is None]
    if not left:
        rests = None if situation.came(now) else _in_place_of_what_woke(world, wake, tree, records)
        return None if rests is None else _all_that_grows(tree, [rests])
    made = functools.cache(made)

    def threshold(kind: tuple[str | None, str], values: Iterable[float], name: Any) -> Any:
        return thresholds.inherited(source["threshold"], nodes.kind_of(source), kind, world.drawn(f"{wake.record} {name}"), values)

    def judgment(item: dict[str, Any], values: Iterable[float], name: Any) -> dict[str, Any]:
        return {"item": item, "direction": thresholds.NOT_BELOW, "threshold": threshold((item["what"], thresholds.NOT_BELOW), values, name)}

    def holding(condition: list[dict[str, Any]], alone: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
        """A condition with another threshold for each judgment that does not hold in all of these situations."""
        return [one if all(nodes.holds([one], each) for each in alone) else one | {"threshold": threshold(
            nodes.kind_of(one), [found["value"] for each in alone for found in nodes.asked(one["item"], each)], f"{name} {place}")} for place, one in enumerate(condition)]

    created = _just_created(world, wake)
    each: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}  # what names it, and what came of that
    for one in left:
        item = {"what": one["what"]} | named(created, one["object"])
        each.setdefault(repr(item), (item, []))[1].append(one)
    waking, grows, again = [], [], []
    for number, (item, ones) in enumerate(each.values()):
        condition = [judgment(item, [one["value"] for one in ones], number)]
        rests, others = action_after(world, wake, tree.last, records.covered(condition))["kind"] == nodes.NOTHING, []
        for place, path in enumerate(dict.fromkeys(one["object"] for one in ones)):  # one that does nothing is for one object itself
            same_object, name = [one for one in ones if one["object"] == path], f"{number} {place}" if place else number
            itself, alone = [judgment({"what": item["what"], "object": path}, [one["value"] for one in same_object], name)], [situation.alone(now, one) for one in same_object]
            if (same := there_again(world, wake, tree, itself, records, made, alone, name)) is not None:
                again.append({"node": same[0], "conditions": [dict(zip(("node", "condition"), same))]})
            elif rests and (times := _times_now(world, wake, records, itself, name)) is not None:
                grows.append(_resting([*itself, *times]))
            else:
                others += alone
        if others:
            waking.append((condition, others))
    taken: dict[str, set[str]] = {}
    fewer: list[dict[str, Any]] = []
    if waking:
        there = [_woken_again(tree, condition, alone, made) for condition, alone in waking]
        whole = next((unit for unit, _ in there[0] if len(unit.covers) == len(waking) and all(any(unit.path == one.path for one, _ in found) for found in there)), None)
        every = [one for _, alone in waking for one in alone]
        if whole is not None:
            leaves = [next(leaf for unit, leaf in found if unit.path == whole.path) for found in there]
            anew = {leaf.path: holding(leaf.condition, alone, f"again {number}") for number, (leaf, (_, alone)) in enumerate(zip(leaves, waking))}
            anew |= {node.path: holding(node.condition, every, "wakes again") for node in (whole.node, whole.handles) if node.path not in anew}
            again.append({"node": whole.path, "conditions": [{"node": node.path, "condition": anew[node.path]} for node in whole.node.each()
                                                             if node.path in anew and node.condition != anew[node.path]]})
        else:
            out: dict[str, tuple[Unit, set[str]]] = {}
            for unit, leaf in itertools.chain.from_iterable(there):
                out.setdefault(unit.path, (unit, set()))[1].add(leaf.path)
            taken, fewer = _taken_out(tree, out.values())
            names = nodes.any_of(condition[0]["item"] for condition, _ in waking)
            grows.append(behavior_tree.group([condition for condition, _ in waking], [judgment(names, [one["value"] for alone in every for one in situation.came(alone)], "wakes")],
                                             tree.last.action["before"]))
    return _all_that_grows(tree, grows, again, taken, fewer)


def _all_that_grows(tree: Tree, grows: list[dict[str, Any]], again: Iterable[dict[str, Any]] = (), taken: dict[str, set[str]] | None = None, fewer: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """As `grown` gives it, with the place of each that `grows` in the Selector."""
    taken = taken or {}
    beside = [_name_of(one.path) for one in tree.selector.children]
    there, places = [one.wakes for one in tree.selector.children if _name_of(one.path) not in taken.get(tree.selector.path, ())], []
    for node in grows:
        wakes = node["kind"] != nodes.LEAF
        places.append(behavior_tree.before_the_last(there, wakes))
        there.insert(places[-1], wakes)
    return {"nodes": [{"node": node, "position": place} for node, place in zip(grows, places)], "again": list(again), "under": tree.selector.path, "beside": beside,
            "taken": {path: sorted(names) for path, names in taken.items()}, "fewer": list(fewer)}


def _in_place_of_what_woke(world: World, wake: Wake, tree: Tree, records: Records) -> dict[str, Any] | None:
    """What grows if nothing came and the node that woke the model is not there for the situation any more, as it was removed or rewritten since: a leaf with the condition which that had when it was
    triggered, that does nothing. None if a node handles the situation.

    That condition names nothing that came, so by itself it would hold for whatever comes later too, and the model would not be woken by any of it. Only the clock keeps the situation apart from
    all others. So the leaf holds until a time between this tick and the next recorded situation that the condition holds for, or the end of the wake if there is none; and from a time between the last
    one before and this tick, if there is one.

    CHOICE, REPLACEABLE: that nothing grows if the clock shows the same for two of these."""
    now, node = wake.tick.situation, next((node for node in tree.each() if node.path == wake.node), None)
    if node is not None and (node.rewritten is None or node.rewritten["records"] < int(_name_of(wake.record))) or handler(tree, now) is not None:
        return None
    at, draw = _clock(now), lambda name: world.drawn(f"{wake.record} {name}")
    condition = [judgment | {"threshold": thresholds.inherited(judgment["threshold"], nodes.kind_of(judgment), nodes.kind_of(judgment), draw(place), [
        one["value"] for one in nodes.asked(judgment["item"], now) if nodes.holds_for(judgment, one["value"])])} for place, judgment in enumerate(wake.condition)]
    others = [point.situation() for point in records.covered_by([wake.condition, condition])]
    after = min([world.time(), *(_clock(one) for one in others if _clock(one) > at)])
    if after <= at or any(_clock(one) == at and situation.came(one) for one in others):
        return None
    until = _between(at, after)
    times = [_of_time(thresholds.NOT_ABOVE, until, after - until, draw("until"))]
    if earlier := [_clock(one) for one in others if _clock(one) < at]:
        since = _between(max(earlier), at)
        times.append(_of_time(thresholds.NOT_BELOW, since, at - since, draw("from")))
    return _resting([*condition, *times]) if nodes.holds(times, now) else None


def _name_of(path: str) -> str:
    return path.rpartition("/")[2]


def _resting(condition: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": nodes.LEAF, "condition": condition, "action": {"kind": nodes.NOTHING}}


def _of_time(direction: str, time: float, seconds: float, draw: float) -> dict[str, Any]:
    """The judgment of the clock with a threshold near a time, that comes to be easier by less than so many seconds."""
    return {"item": {"what": situation.CLOCK, "object": None}, "direction": direction, "threshold": thresholds.initial(situation.CLOCK, direction, draw, time, seconds)}


def _since_the_last(points: list[Point]) -> tuple[Point | None, list[Point]]:
    """Of some situations in their order the last in which the model changed an object, or its wake was in vain, and those after that. None and all of them if there is none."""
    for place in range(len(points) - 1, -1, -1):
        if any(one.acted or one.in_vain for one in points[place].by.values()):
            return points[place], points[place + 1:]
    return None, points


def _times(last: Point | None, since: list[Point], ended: float, draw: Callable[[str], float]) -> list[dict[str, Any]] | None:
    """The judgments of the clock that a leaf has which does nothing; `last` and `since` are of what it covers (`_since_the_last`). None if the clock does not keep these apart.

    If there was never anything to do, it has none. Else it holds from a time between that last situation and the one after it on. And it holds
    as long as nothing was to be done until now, when the wake has `ended`, once more: the longer that is, the later the model looks again.

    CHOICE, REPLACEABLE: how long that is. If there is only one situation since, it is counted from the last one before."""
    if last is None:
        return []
    if not since or not (before := _clock(last.situation())) < (first := _clock(since[0].situation())):
        return None
    between, lasted = _between(before, first), ended - (first if first < _clock(since[-1].situation()) else before)
    return [_of_time(thresholds.NOT_BELOW, between, between - before, draw("from")), _of_time(thresholds.NOT_ABOVE, ended + lasted, lasted, draw("until"))]


def _clock(now: dict[str, Any]) -> float:
    return situation.found(now, situation.CLOCK)[0]["value"]


def action_after(world: World, wake: Wake, last: Node, points: Iterable[Point]) -> dict[str, Any]:
    """What a node does that grows from a wake and is for something of which there were these situations.

    What the model did by tools of its own, as an external agent does, counts as calls do: whether it changed something, only read, or failed.

    It does nothing if the model called nothing and ended the wake itself, whatever it was that came: when the same comes of the same object again it is the same situation. The next message is another object, and
    so another situation. Text that is no call reached no object, and makes no difference. If the wake was cut short, the model did not judge that there is nothing to do, and the node wakes it again.

    CHOICE, REPLACEABLE: what follows. If the model called something and nothing changed, this one wake does not show that there is nothing to do. The node wakes the model
    again, and if that goes on to come to nothing its thresholds rise until it is not triggered any more. When the last node is triggered for such
    a situation then, and nothing changes once more, the records show it, and the node that grows does nothing. What was before the last
    situation in which the model changed an object, or a wake was in vain, and that situation itself do not count: the node does not cover it (`_times`). If one takes this for nothing to do at
    once, no wake would ever show that it was wrong; the other way round one does."""
    let_be = wake.ended == DONE and not wake.changed and not any("failed" in one for one in wake.made)
    rests = let_be and (not wake.made or _nothing_to_do(world, _since_the_last(list(points))[1], last.path))
    return {"kind": nodes.NOTHING} if rests else last.action


def _times_now(world: World, wake: Wake, records: Records, condition: list[dict[str, Any]], name: Any) -> list[dict[str, Any]] | None:
    """The judgments of the clock with which a leaf by this condition, which has none, does nothing from now on (`_times`). None if the clock does not keep that apart from when there was something to do."""
    times = _times(*_since_the_last(list(records.covered(condition))), world.time(), lambda which: world.drawn(f"{wake.record} {name} {which}"))
    return times if times is not None and nodes.holds(times, wake.tick.situation) else None


def _nothing_to_do(world: World, points: Iterable[Point], last: str) -> int:
    """How many wakes show that the model has nothing to do in some situations: it ended them itself, no call failed and nothing changed. It is none
    if in any of them an object was changed, or a wake was cut short or had a call that failed. Those that the last node of the Selector began do not
    count, as each situation has one at first, and neither do those of a node that is gone, or was rewritten after that: then it is not its
    thresholds that leave the situation to another."""
    @functools.cache
    def since(node: str) -> float:
        """The number of the record after which those of a node count."""
        try:
            return world.content(world.resolve(node)).get(nodes.REWRITTEN, {"records": -1})["records"]
        except NoSuchObject:
            return math.inf

    every = [(node, one) for point in points for node, one in deciding(point.by).items()]
    return 0 if any(one.changed or one.in_vain for _, one in every) else sum(
        one.let_be for node, one in every if node != last and one.record > since(node))


def there_again(world: World, wake: Wake, tree: Tree, grows: list[dict[str, Any]], records: Records, made: Callable[[], set[str]], alone: list[dict[str, Any]],
                name: Any) -> tuple[str, list[dict[str, Any]]] | None:
    """The leaf of the tree that is determined anew in place of one with the condition `grows`, by its path, with its condition then; the first in the
    order they are walked, None if there is none. `alone` are the situations it is for, each as if nothing else had come. The clock goes on, so a node whose time is over would never
    hold again, and there would be more of them with the time. It is one for which all of this is so:
    - it does nothing, is for something that came, its time is over, and the walk comes to it in these situations;
    - all else that it judges holds in these situations, or it judges the same as `grows`, and then what does not hold gets the threshold of that;
    - by the condition it has then, a node that grew from this wake would do nothing (`action_after`), so not if an object was changed;
    - it grew, or is a part of one that did: its path is in `made()`. What the model added stays as it is, with what that was split into, and so does what was rewritten.
    Its other thresholds stay what triggers, time and wakes have made them. Nothing is removed, and what it does is not changed."""
    given = {_name(judgment): judgment for judgment in grows}
    for node, reach in reaches(tree.root):
        if node.kind != nodes.LEAF or node.rewritten is not None or node.action["kind"] != nodes.NOTHING or all(
                nodes.holds([judgment], wake.tick.situation) for judgment in node.condition if _is_time(judgment)):
            continue
        others = [judgment for judgment in node.condition if not _is_time(judgment)]
        if set(map(_name, others)) == set(given):
            others = [judgment if all(nodes.holds([judgment], now) for now in alone) else given[_name(judgment)] for judgment in others]
        above = _above(node, reach)
        if (_is_of_what_came(others) and all(nodes.holds(others, now) and above.holds(now) for now in alone) and node.path in made()
                and action_after(world, wake, tree.last, records.covered(others))["kind"] == nodes.NOTHING and (times := _times_now(world, wake, records, others, name)) is not None):
            return node.path, [*others, *times]
    return None


def _is_of_what_came(condition: list[dict[str, Any]]) -> bool:
    return any(judgment["item"] == nodes.CAUSE or situation.arrives(judgment["item"]["what"]) for judgment in condition)


def _covers_what_is_in_one(condition: list[dict[str, Any]]) -> bool:
    """Whether a condition names whatever is in an object."""
    return any(judgment["item"] != nodes.CAUSE and any(one.get("in") is not None for one in judgment["item"].get(nodes.ANY, [judgment["item"]])) for judgment in condition)


def too_wide(tree: Tree, made: set[str]) -> dict[str, list[str]]:
    """What is to be `taken` out of nodes, as in `grown`, in a world of an earlier version: each leaf that grew, or is a part of one that did (`made`), does nothing, and covers whatever is in an object. By
    it nothing that came there later would wake the model any more. One that somebody rewrote stays.

    CHOICE, REPLACEABLE: that they are taken out. What they handled comes to the last node again."""
    found = [(unit, {unit.path}) for unit in units(tree) if unit.path in made and unit.node.rewritten is None and unit.node.kind == nodes.LEAF
             and unit.node.action["kind"] == nodes.NOTHING and _covers_what_is_in_one(unit.node.condition)]
    return {path: sorted(names) for path, names in _taken_out(tree, found)[0].items()}


def _above(node: Node, reach: Reach) -> Reach:
    """What has to be so for the walk to come to a node."""
    return replace(reach, condition=reach.condition[:len(reach.condition) - len(node.condition)])


def _is_time(judgment: dict[str, Any]) -> bool:
    return nodes.kind_of(judgment)[0] == situation.CLOCK


def _woken_again(tree: Tree, grows: list[dict[str, Any]], alone: list[dict[str, Any]], made: Callable[[], set[str]]) -> list[tuple[Unit, Node]]:
    """The nodes that woke the model for what the condition `grows` names, and are not triggered by it any more in the situations `alone`, each with the leaf of it that says so.
    One judges the same, whichever way its thresholds are, what else it judges holds, and the walk comes to it. It grew, or is a part of one that did, and nobody rewrote it."""
    same = {_names(judgment) for judgment in grows}
    return [(unit, leaf) for unit in units(tree) if unit.handles.wakes for leaf in unit.covers
            if leaf.condition[0]["item"] == grows[0]["item"] and same <= set(map(_names, judged := [*leaf.condition, *(unit.node.condition if leaf is not unit.node else ())]))
            and all(nodes.holds([judgment], now) for judgment in judged if _names(judgment) not in same for now in alone)
            and all(unit.above.holds(now) for now in alone) and all(node.rewritten is None for node in (unit.node, unit.handles, leaf)) and {unit.path, leaf.path} <= made()]


def _names(judgment: dict[str, Any]) -> str:
    return repr(judgment["item"] != nodes.CAUSE and sorted(judgment["item"].items(), key=str))


def _taken_out(tree: Tree, taken: Iterable[tuple[Unit, set[str]]]) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    """Some of the leaves by which each unit says what it is for are taken out of it. Gives by the path of a node the names of what it contains no longer, and the nodes that
    have another condition by that. A unit that is for nothing then is taken out itself, and so is a Selector that contains nothing any more."""
    without: dict[str, set[str]] = {}
    inside = {node.path: node for node in tree.each()}
    fewer = []

    def take(path: str) -> None:
        above = path.rpartition("/")[0]
        without.setdefault(above, set()).add(_name_of(path))
        if above != tree.selector.path and len(without[above]) == len(inside[above].children):
            take(above)

    for unit, leaves in taken:
        if len(leaves) == len(unit.covers):
            take(unit.path)
            continue
        for path in leaves:
            take(path)
        [judgment] = unit.handles.condition
        names = nodes.any_of(leaf.condition[0]["item"] for leaf in unit.covers if leaf.path not in leaves)
        fewer.append({"node": unit.handles.path, "condition": [judgment | {"item": names}]})
    return without, fewer


def _name(judgment: dict[str, Any]) -> str:
    """What is the same of two judgments that differ by their threshold at most."""
    return repr((nodes.kind_of(judgment), judgment["item"] != nodes.CAUSE and sorted(judgment["item"].items(), key=str)))


def named(created: set[str], path: str | None) -> dict[str, Any]:
    """How the condition names the object that something that came is about. An object that was `created` just before the tick is one of those that come
    anew each time, as the messages of a conversation do; no other situation would be about it. So what contains it is named, and the
    condition covers what is in there. Any other object is named itself, and so is every one for which there is nothing to do (`grown`)."""
    return {"object": path} if path is None or path not in created else {"in": situation.container(path)}


def _just_created(world: World, wake: Wake) -> set[str]:
    """The paths of what was created, by an execution, or as the signal said that arrived because of that: no execution creates a file that a tool of the model writes."""
    tick, created = wake.tick.execution.record, set()
    for execution in world.executions(before=tick.number + 1, latest_first=True):
        if execution.time < tick.time - JUST_CREATED:
            break
        created |= {change.path for change in execution.changed if change.how == "created"}
        if execution.program == TICK and execution.object == tick.object:
            values = [one.get("value") or {} for one in execution.arguments.get("events", ()) if isinstance(one, dict) and one.get("event") == SIGNAL]  # of very many the record has the first
            created |= {one["object"].get("path") for one in values if one.get("created")}
    return created


# Determination.


@dataclass(frozen=True)
class Unit:
    """What a condition is determined of: a leaf, or a Sequence that grew to wake the model (`behavior_tree.group`)."""

    node: Node
    covers: tuple[Node, ...]  # the leaves of which one has to hold: itself, or those that write what came
    handles: Node  # the leaf whose results are the outcomes
    above: Reach  # what has to be so for the walk to come to the node

    @property
    def path(self) -> str:
        return self.node.path

    @property
    def paths(self) -> set[str]:
        return {self.path, self.handles.path, *(leaf.path for leaf in self.covers)}

    @property
    def conditions(self) -> list[list[dict[str, Any]]]:
        """One of these has to hold."""
        return [[*leaf.condition, *([] if leaf is self.node else self.node.condition), *self.above.condition] for leaf in self.covers]

    def holds(self, now: dict[str, Any]) -> bool:
        return any(nodes.holds(condition, now) for condition in self.conditions) and self.above.is_come_to(now)

    def covered(self, records: Records, but: Outcome | None = None) -> Iterator[Point]:
        """The recorded situations it holds for (`Records.covered`)."""
        found = records.covered_by(self.conditions, but)
        return (point for point in found if self.above.is_come_to(point.situation())) if self.above.before else found

    @property
    def nodes(self) -> list[Node]:
        """Those with a condition that says what it covers."""
        return [self.node, *(leaf for leaf in self.covers if leaf is not self.node)]

    def having(self, path: str, condition: list[dict[str, Any]]) -> Unit:
        """With another condition of one of these nodes."""
        if self.handles is self.node:
            node = replace(self.node, condition=condition)
            return replace(self, node=node, covers=(node,), handles=node)
        node = replace(self.node, condition=condition) if path == self.path else self.node
        return replace(self, node=node, covers=tuple(replace(leaf, condition=condition) if leaf.path == path else leaf for leaf in self.covers))


def units(tree: Tree) -> Iterator[Unit]:
    """All of the tree but the last node, in the order they are walked. A leaf that only writes to the context, in a Sequence or a Parallel and so for what another
    does, decides nothing and is none."""
    among = {child.path: node.kind for node in tree.each() for child in node.children}
    in_groups = {inside.path for node in tree.each() if _is_group(node) for inside in node.each() if inside is not node}
    for node, reach in reaches(tree.root):
        above = _above(node, reach)
        if node.path in in_groups:
            continue
        if _is_group(node):
            yield Unit(node, node.children[0].children, node.children[1], above)
        elif node.kind == nodes.LEAF and node is not tree.last and (among.get(node.path) == nodes.SELECTOR or not node.only_writes):
            yield Unit(node, (node,), node, above)


def _is_group(node: Node) -> bool:
    """Whether it is as such a Sequence grows. One that was rewritten and is so no longer is looked at as any other."""
    if node.kind != nodes.SEQUENCE or len(node.children) != 2:
        return False
    first, second = node.children
    return (first.kind == nodes.PARALLEL and first.succeeds == nodes.ONE and not first.condition and all(one.only_writes for one in first.children)
            and second.kind == nodes.LEAF and second.wakes and len(second.condition) == 1 and nodes.kind_of(second.condition[0])[1] == thresholds.NOT_BELOW
            and _items(second.condition[0]["item"]) == [one.condition[0]["item"] for one in first.children])


def _items(item: Any) -> list[Any] | None:
    return item[nodes.ANY] if item != nodes.CAUSE and nodes.ANY in item else None


@dataclass(frozen=True)
class Anew:
    """A node gets another condition."""

    node: str
    condition: list[dict[str, Any]]


@dataclass(frozen=True)
class Parts:
    """A unit is split into these nodes."""

    nodes: list[dict[str, Any]]


Covered = list[tuple[Point, Outcome]]


def determined(world: World, tree: Tree, unit: Unit, records: Records, own: Outcome | None) -> Anew | Parts | None:
    """What comes of a unit as its condition is determined anew; None if it stays. `own` is the outcome that the action
    of the node always has, None if it wakes the model, which can do one thing or another."""
    handles = unit.handles.path

    def result(point: Point) -> Outcome | None:
        return own if own is not None and handles in point.by else point.outcome_for(handles)

    is_old = _is_old(unit.handles.rewritten)
    # That all have the one outcome that the node has itself is found without looking at them.
    if own is not None and all(result(point) in (own, None) or is_old(point) for point in unit.covered(records, but=own)):
        return None
    every = list(unit.covered(records))
    covered = [(point, outcome) for point in every if (outcome := result(point)) is not None and not is_old(point)]
    if len({outcome for _, outcome in covered}) < 2:
        return None

    def is_own(point: Point, outcome: Outcome) -> bool:
        return outcome == own if own is not None else outcome != CHANGED_NOTHING or handles in point.by

    def drops_none(changed: Unit) -> bool:
        """Whether each situation is covered by the unit as it is then, or another node than the last of the Selector handles it, and so each thing that came in it and that
        the unit covers now."""
        then = tree
        for before, after in zip(unit.nodes, changed.nodes):
            if after is not before:
                then = replace(then, root=_with_condition(then.root, after.path, after.condition))
        for now in map(Point.situation, every):  # also if its outcome is not known
            alone = [one for one in (situation.alone(now, came) for came in situation.came(now)) if unit.holds(one)]
            if not all(changed.holds(one) or handler(then, one) is not None for one in alone or [now]):
                return False
        return True

    found = (_moved(unit, covered, is_own, drops_none) or _bounded(world, unit, every, covered, is_own, drops_none) or _by_what_came(world, unit, every, covered, tree.last)
             or _apart(world, unit, every, covered, is_own, drops_none, tree.last))
    if isinstance(found, Parts) and unit.handles.rewritten is not None:  # what is no reason for the whole is none for a part
        return Parts([_as_rewritten(part, unit.handles.rewritten) for part in found.nodes])
    return found


def _is_old(rewritten: dict[str, Any] | None) -> Callable[[Point], bool]:
    """Whether a situation was recorded before a node was rewritten, and covered by it at that moment."""
    if rewritten is None:
        return lambda _point: False
    covered = Reach.read(rewritten["covered"])
    return lambda point: point.last_record <= rewritten["records"] and covered.holds(point.situation())


def _as_rewritten(node: dict[str, Any], rewritten: dict[str, Any]) -> dict[str, Any]:
    if node["kind"] == nodes.LEAF:
        return node | {nodes.REWRITTEN: rewritten}
    return node | {"children": [_as_rewritten(child, rewritten) for child in node["children"]]}


def _moved(unit: Unit, covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool]) -> Anew | None:
    """The unit with one threshold moved. Of several ways it is the one that leaves the fewest different outcomes, and of these the one
    that leaves out the fewest situations."""
    return _best(unit, covered, is_own, drops_none, lambda _node, judgment, number: _with_number(judgment, number), (
        (node, judgment, lambda new, node=node, place=place: [*node.condition[:place], new, *node.condition[place + 1:]])
        for node in unit.nodes for place, judgment in enumerate(node.condition)))


def _bounded(world: World, unit: Unit, every: list[Point], covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool]) -> Anew | None:
    """The unit with one more judgment of an item that one of its nodes judges in one direction, in the other. Which way is chosen as for `_moved`."""
    def beginning(node: Node, judgment: dict[str, Any], number: float) -> dict[str, Any]:
        return _beginning(world, node.path, judgment, number, every, [one["value"] for point in every for one in nodes.asked(judgment["item"], point.situation())])

    other = {thresholds.NOT_BELOW: thresholds.NOT_ABOVE, thresholds.NOT_ABOVE: thresholds.NOT_BELOW}
    return _best(unit, covered, is_own, drops_none, beginning, (
        (node, {"item": one["item"], "direction": other[one["direction"]]}, lambda new, node=node: [*node.condition, new])
        for node in unit.nodes for one in node.condition
        if not any(also["item"] == one["item"] and also["direction"] == other[one["direction"]] for also in node.condition)))


def _best(unit: Unit, covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool],
          at: Callable[[Node, dict[str, Any], float], dict[str, Any]], ways: Iterable[tuple[Node, dict[str, Any], Callable[[dict[str, Any]], list[dict[str, Any]]]]]) -> Anew | None:
    """`ways` are the judgments that can get another threshold, each with its node and what gives the condition of that with the new one. They
    are compared with the threshold in the middle, and `at` gives the judgment of a node that is chosen, for the number there. It judges all that is recorded alike."""
    best, least = None, None
    situations = [(point.situation(), outcome) for point, outcome in covered]
    for node, judgment, condition_with in ways:
        if nodes.kind_of(judgment)[0] == situation.CLOCK:
            continue
        found = [([one["value"] for one in nodes.asked(judgment["item"], now)], outcome) for now, outcome in situations]
        most = max if judgment["direction"] == thresholds.NOT_BELOW else min
        for below, above in _cuts((most(values), outcome) for values, outcome in found if values):
            number = _between(below, above)
            changed = unit.having(node.path, condition_with(_with_number(judgment, number)))
            kept = [one for one, (now, _) in zip(covered, situations) if changed.holds(now)]
            size = len({outcome for _, outcome in kept}), len(covered) - len(kept)
            if len(kept) == len(covered) or least is not None and size >= least or not any(is_own(*one) for one in kept):
                continue
            if drops_none(changed):
                best, least = (node, judgment, number, condition_with), size
    if best is None:
        return None
    node, judgment, number, condition_with = best
    return Anew(node.path, condition_with(at(node, judgment, number)))


def _with_number(judgment: dict[str, Any], number: float) -> dict[str, Any]:
    return judgment | {"threshold": thresholds.set_to(*nodes.kind_of(judgment), number, judgment.get("threshold"))}


def _beginning(world: World, path: str, judgment: dict[str, Any], number: float, points: list[Point], values: list[float]) -> dict[str, Any]:
    """A judgment that a node gets, or a part of it, with a threshold near a number. It judges each of the `values` that are recorded as the number would, also those of which the
    outcome is not known: it is between the two next to the number. What is drawn for it is another one whenever there is another record."""
    is_low = lambda value: value < number or value == number and judgment["direction"] == thresholds.NOT_ABOVE
    below, above = max(filter(is_low, values)), min(value for value in values if not is_low(value))
    draw = world.drawn(f"{path} {_name(judgment)} {max(point.last_record for point in points)}")
    return judgment | {"threshold": thresholds.initial(*nodes.kind_of(judgment), draw, below=below, above=above)}


def _by_what_came(world: World, unit: Unit, every: list[Point], covered: Covered, last: Node) -> Parts | None:
    """The Sequence as two that have some of the things each that can come, so that no outcome is of both. That is seen from the situations in which some came without the others.
    What always came together is not kept apart, as it is not known which of it an outcome is of."""
    if len(unit.covers) < 2:
        return None
    came = {id(point): frozenset(place for place, condition in enumerate(unit.conditions) if nodes.holds(condition, point.situation())) for point in every}
    together: dict[frozenset[int], set[int]] = {}
    for place in range(len(unit.covers)):
        together.setdefault(frozenset(point for point, places in came.items() if place in places), set()).add(place)
    seen: list[tuple[set[int], set[Outcome]]] = []  # what comes together, or has an outcome in common, with the outcomes it had by itself
    for places in together.values():
        if outcomes := {outcome for point, outcome in covered if came[id(point)] == places}:
            same = [one for one in seen if one[1] & outcomes]
            seen = [one for one in seen if not one[1] & outcomes] + [(places.union(*(one[0] for one in same)), outcomes.union(*(one[1] for one in same)))]
    if len(seen) < 2:
        return None
    apart, _ = min(seen, key=lambda one: min(one[0]))
    parts = []
    for name, places in (("first", apart), ("second", set(range(len(unit.covers))) - apart)):
        points = [point for point in every if came[id(point)] & places]
        parts += _part(world, unit, sorted(places), points, [one for one in covered if came[id(one[0])] & places], last, name)
    return Parts(_waking_first(parts))


def _apart(world: World, unit: Unit, every: list[Point], covered: Covered, is_own: Callable[[Point, Outcome], bool],
           drops_none: Callable[[Unit], bool], last: Node) -> Anew | Parts | None:
    """The unit with one more judgment, or two parts with one each, one for either direction. It is of a value that all these situations
    have, and each side has an outcome that was there often enough. Of several it is the one whose values are the farthest apart for the range they are in. `every` has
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
            wide = (above - below) / situation.greatest(name[0])
            if wide <= widest:
                continue
            sides = [[outcome for values, outcome in of if (values[name] <= below) == low] for low in (True, False)]
            if all(max(map(side.count, set(side))) >= ENOUGH for side in sides):
                found, widest = (name, _between(below, above)), wide
    if found is None:
        return None
    name, number = found
    what, object = name
    parts = []
    for direction in (thresholds.NOT_ABOVE, thresholds.NOT_BELOW):
        more = _beginning(world, unit.path, {"item": nodes.CAUSE if what is None else {"what": what, "object": object}, "direction": direction}, number,
                          every, [values[name] for values in having.values()])
        points = [point for point in every if nodes.holds_for(more, having[id(point)][name])]
        side = [(point, outcome) for point, outcome in covered if nodes.holds_for(more, having[id(point)][name])]
        with_it = [*unit.node.condition, more]
        if any(is_own(*one) for one in side) and drops_none(unit.having(unit.path, with_it)):
            return Anew(unit.path, with_it)
        parts += _part(world, unit, range(len(unit.covers)), points, side, last, direction, more)
    return Parts(_waking_first(parts)) if unit.handles.wakes else None


def _part(world: World, unit: Unit, places: Iterable[int], points: list[Point], covered: Covered, last: Node, name: str,
          *more: dict[str, Any]) -> list[dict[str, Any]]:
    """The nodes for a part of a unit: for some of the things that can come, by their `places`, for these situations and with `more` judgments. It does what the unit does;
    or if there was nothing to do in any of the situations since the last in which there was (`_since_the_last`), it is a leaf for each thing that does nothing. But none does nothing for whatever is
    in an object: what comes there later is another situation. The thresholds are inherited."""
    def inherited(node: Node) -> list[dict[str, Any]]:
        return [_inherited(world, judgment, points, f"{node.path} {name} {place}") for place, judgment in enumerate(node.condition)]

    before, since = _since_the_last(points)
    after = set(map(id, since))
    rests = all(outcome == CHANGED_NOTHING for point, outcome in covered if id(point) in after) and _nothing_to_do(world, since, last.path) > 1
    is_leaf = unit.handles is unit.node
    whole = [] if is_leaf else inherited(unit.node)
    covers = [(unit.covers[place], inherited(unit.covers[place])) for place in places]
    conditions = [([*condition, *whole, *more], leaf) for leaf, condition in covers]
    if rests and not any(_covers_what_is_in_one(condition) for condition, _ in conditions):
        times = [_times(before, since, world.time(), lambda which, leaf=leaf: world.drawn(f"{leaf.path} {name} {which}")) for _, leaf in conditions]
        if None not in times:
            return [_resting([*condition, *of_clock]) for (condition, _), of_clock in zip(conditions, times)]
    if is_leaf:
        return [{"kind": nodes.LEAF, "condition": [*condition, *more], "action": unit.node.action} for _, condition in covers]
    names = nodes.any_of(condition[0]["item"] for _, condition in covers)
    waking = [_inherited(world, judgment | {"item": names}, points, f"{unit.handles.path} {name}") for judgment in unit.handles.condition[:1]]
    return [behavior_tree.group([condition for _, condition in covers], waking, last.action["before"], [*whole, *more])]


def _waking_first(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(parts, key=lambda part: part["kind"] == nodes.LEAF and not nodes.wakes(part))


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
    values = [one["value"] for point in points for one in nodes.asked(judgment["item"], point.situation()) if nodes.holds_for(judgment, one["value"])]
    kind = nodes.kind_of(judgment)
    return judgment | {"threshold": thresholds.inherited(judgment["threshold"], kind, kind, world.drawn(name), values)}


def _values(point: Point) -> dict[tuple[str | None, str | None], float]:
    """The values of a situation by what one more judgment can name, what there are several of left out. The clock is none of them."""
    came = [value for what, _, value in point.items if situation.arrives(what)]
    found: dict[tuple[str | None, str | None], float] = {(None, None): came[0]} if len(came) == 1 else {}
    several = set()
    for what, object, value in point.items:
        if (what, object) in found:
            several.add((what, object))
        elif what != situation.CLOCK:
            found[what, object] = value
    return {name: value for name, value in found.items() if name not in several}

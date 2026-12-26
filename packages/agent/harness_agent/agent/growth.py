"""How the behavior tree changes by itself: the node that grows from a wake, and the condition of a node that is determined anew when it no
longer holds for what is recorded.

What is computed here only reads. The changes are made by programs of the behavior tree and of the node (`behavior_tree`).

The last node is here the one that handles what no other does, and the Selector the one that contains it (`tick.Tree`).

Growth. When a wake ends, each thing that came is judged by the tree as it is then, as if it had come alone. For those that another leaf
handles nothing grows (`tick.handler`). For each of the others there is a condition that covers this one situation: the item that came, and which object it is about; several that come to the same
condition are one. What grows is of two forms (`grown`). For what there is nothing to do, a leaf each that does nothing. For all the rest together one Sequence
(`behavior_tree.group`): a node for each that writes what is of it, of which one is enough, and then the node that wakes the model, whose condition is that one of these came. So
when some of them come again the model is woken once, with what is of those.
A leaf that does nothing and holds for clock events holds only until a time (`until`). When that is over, and the situation is one for which it is
still to do nothing, it is determined anew for the time that follows, and no other is added (`there_again`).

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
- what the condition names of the object that something that came is about (`named`);
- that all that wakes the model grows as one Sequence. The price is that the threshold which rises when the model was not due is one for all of it, until it is split;
- that a node grown from a clock event also judges which signal is the strongest (`grown`);
- until when one that does nothing holds for clock events (`until`), and that it is determined anew when that is over (`there_again`);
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
import math
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from harness_agent.agent import behavior_tree, nodes, situation, thresholds
from harness_agent.agent.initial import CLOCK_INTERVAL
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Point, Records, deciding
from harness_agent.agent.tick import Node, Reach, Tree, handler, reaches
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import CLOCK_EVENT, NoSuchObject, World

JUST_CREATED = 600.0  # seconds before the tick
ENOUGH = 4  # situations with the same outcome, on each side of one more judgment
HOLDS_FOR = 1.5  # intervals of the clock events, from the last one there was: it holds for the next one, and not for the one after that


# Growth.


def grown(world: World, wake: Wake, tree: Tree, records: Records, made: Callable[[], set[str]]) -> dict[str, Any] | None:
    """What grows from a wake: the `nodes`, each with its `position` in the Selector, which is at the path `under` and whose nodes are `beside` it now; and the nodes that are
    determined `again` in place of others, each with its `condition`. None if all that came is handled. The thresholds are inherited from the node that woke the model, as they were when it was triggered."""
    now, source = wake.tick.situation, wake.condition[0]
    left = [one for one in situation.came(now) if handler(tree, situation.alone(now, one)) is None]
    if not left:
        return None

    def judgment(item: dict[str, Any], values: Iterable[float], name: Any) -> dict[str, Any]:
        threshold = thresholds.inherited(source["threshold"], nodes.kind_of(source), (item["what"], thresholds.NOT_BELOW), world.drawn(f"{wake.record} {name}"), values)
        return {"item": item, "direction": thresholds.NOT_BELOW, "threshold": threshold}

    created = _just_created(world, wake)
    each: dict[str, tuple[dict[str, Any], list[float]]] = {}  # what names it, and the values it came with
    for one in left:
        item = {"what": one["what"]} | named(created, one["object"])
        each.setdefault(repr(item), (item, []))[1].append(one["value"])
    waking, grows, again = [], [], []
    for number, (item, values) in enumerate(each.values()):
        condition = [judgment(item, values, number)]
        if item["what"] == CLOCK_EVENT:  # it is about no object, and with this alone nothing would be done for any clock event anywhere
            condition += [judgment({"what": one["what"], "object": one["object"]}, [one["value"]], f"{number} strongest")
                          for one in situation.found(now, situation.STRONGEST)]
        rests = action_after(world, wake, tree.last, records, condition)["kind"] == nodes.NOTHING
        if rests and _for_clock_events(condition):
            condition.append(until(_clock(now), world.drawn(f"{wake.record} until")))
        if (same := there_again(world, wake, tree, condition, records, made)) is not None:
            again.append(dict(zip(("node", "condition"), same)))
        elif rests:
            grows.append(_resting(condition))
        else:
            waking.append((condition, values))
    if waking:
        names = nodes.any_of(condition[0]["item"] for condition, _ in waking)
        grows.append(behavior_tree.group([condition for condition, _ in waking], [judgment(names, [value for _, values in waking for value in values], "wakes")],
                                         tree.last.action["before"]))
    there, places = [one.wakes for one in tree.selector.children], []
    for node in grows:
        wakes = node["kind"] != nodes.LEAF
        places.append(behavior_tree.before_the_last(there, wakes))
        there.insert(places[-1], wakes)
    return {"nodes": [{"node": node, "position": place} for node, place in zip(grows, places)], "again": again, "under": tree.selector.path,
            "beside": [one.path.rpartition("/")[2] for one in tree.selector.children]}


def _resting(condition: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": nodes.LEAF, "condition": condition, "action": {"kind": nodes.NOTHING}}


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


def action_after(world: World, wake: Wake, last: Node, records: Records, condition: list[dict[str, Any]]) -> dict[str, Any]:
    """What a node does that grows from a wake.

    What the model did by tools of its own, as an external agent does, counts as calls do: whether it changed something, only read, or failed.

    CHOICE, REPLACEABLE: it does nothing if the model gave nothing at all, neither a call nor text, and ended the wake itself; but not if the model
    changed an object in one of the wakes that are recorded for the situations the node covers. If the model called something and nothing changed,
    or gave text that is no call, which reached no object, this one wake does not show that there is nothing to do. The node wakes the model
    again, and if that goes on to come to nothing its thresholds rise until it is not triggered any more. When the last node is triggered for such
    a situation then, and nothing changes once more, the records show it, and the node that grows does nothing; but not if one of them is of a wake
    that was in vain. If one takes this for nothing to do at once, no wake would ever show that it was wrong; the other way round one does."""
    let_be = wake.ended == DONE and not wake.changed and not any("failed" in one for one in wake.made)
    if not let_be:
        return last.action
    points = records.covered(condition)
    rests = _nothing_to_do(world, points, last.path) if wake.made or wake.said else not any(one.acted for point in points for one in point.by.values())
    return {"kind": nodes.NOTHING} if rests else last.action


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


def there_again(world: World, wake: Wake, tree: Tree, grows: list[dict[str, Any]], records: Records,
                made: Callable[[], set[str]]) -> tuple[str, list[dict[str, Any]]] | None:
    """The leaf of the tree that is determined anew in place of one with the condition `grows`, by its path, with its condition then; the first in the
    order they are walked, None if there is none. The clock goes on, so a node whose time is over (`until`) would never hold again, and there
    would be more of them with the time. It is one for which all of this is so:
    - it does nothing, its time is over, and the walk comes to it in this situation;
    - all else that it judges holds in this situation, or it judges the same as `grows`, and then what does not hold gets the threshold of that;
    - by the condition it has then, a node that grew from this wake would do nothing (`action_after`), so not if an object was changed;
    - it grew, or is a part of one that did: its path is in `made()`. What the model added stays as it is, with what that was split into, and so does what was rewritten.
    Its other thresholds stay what triggers, time and wakes have made them. Nothing is removed, and what it does is not changed."""
    now = wake.tick.situation
    given = {_name(judgment): judgment for judgment in grows if not _is_time(judgment)}
    for node, reach in reaches(tree.root):
        if node.kind != nodes.LEAF or node.rewritten is not None or node.action["kind"] != nodes.NOTHING or not any(
                _is_time(judgment) and not nodes.holds([judgment], now) for judgment in node.condition):
            continue
        same = {_name(judgment) for judgment in node.condition if not _is_time(judgment)} == set(given)
        condition = [until(_clock(now), world.drawn(f"{wake.record} until")) if _is_time(judgment)
                     else given[_name(judgment)] if same and not nodes.holds([judgment], now) else judgment for judgment in node.condition]
        above = replace(reach, condition=reach.condition[:len(reach.condition) - len(node.condition)])
        if nodes.holds(condition, now) and above.holds(now) and action_after(world, wake, tree.last, records, condition)["kind"] == nodes.NOTHING \
                and node.path in made():
            return node.path, condition
    return None


def _is_time(judgment: dict[str, Any]) -> bool:
    return nodes.kind_of(judgment) == (situation.CLOCK, thresholds.NOT_ABOVE)


def _name(judgment: dict[str, Any]) -> str:
    """What is the same of two judgments that differ by their threshold at most."""
    return repr((nodes.kind_of(judgment), judgment["item"] != nodes.CAUSE and sorted(judgment["item"].items(), key=str)))


def named(created: set[str], path: str | None) -> dict[str, Any]:
    """How the condition names the object that something that came is about. An object that was `created` just before the tick is one of those that come
    anew each time, as the messages of a conversation do; no other situation would be about it. So what contains it is named, and the
    condition covers what is in there. Any other object is named itself."""
    return {"object": path} if path is None or path not in created else {"in": situation.container(path)}


def _just_created(world: World, wake: Wake) -> set[str]:
    tick, created = wake.tick.execution.record, set()
    for execution in world.executions(before=tick.number, latest_first=True):
        if execution.time < tick.time - JUST_CREATED:
            break
        created |= {change.path for change in execution.changed if change.how == "created"}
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
        above = replace(reach, condition=reach.condition[:len(reach.condition) - len(node.condition)])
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

    found = (_moved(unit, covered, is_own, drops_none) or _bounded(unit, covered, is_own, drops_none) or _by_what_came(world, unit, every, covered, tree.last)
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
    return _best(unit, covered, is_own, drops_none, (
        (node, judgment, lambda new, node=node, place=place: [*node.condition[:place], new, *node.condition[place + 1:]])
        for node in unit.nodes for place, judgment in enumerate(node.condition)))


def _bounded(unit: Unit, covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool]) -> Anew | None:
    """The unit with one more judgment of an item that one of its nodes judges in one direction, in the other. Which way is chosen as for `_moved`."""
    other = {thresholds.NOT_BELOW: thresholds.NOT_ABOVE, thresholds.NOT_ABOVE: thresholds.NOT_BELOW}
    return _best(unit, covered, is_own, drops_none, (
        (node, {"item": one["item"], "direction": other[one["direction"]]}, lambda new, node=node: [*node.condition, new])
        for node in unit.nodes for one in node.condition
        if not any(also["item"] == one["item"] and also["direction"] == other[one["direction"]] for also in node.condition)))


def _best(unit: Unit, covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool],
          ways: Iterable[tuple[Node, dict[str, Any], Callable[[dict[str, Any]], list[dict[str, Any]]]]]) -> Anew | None:
    """`ways` are the judgments that can get another threshold, each with its node and what gives the condition of that with the new one."""
    best, least = None, None
    situations = [(point.situation(), outcome) for point, outcome in covered]
    for node, judgment, condition_with in ways:
        if nodes.kind_of(judgment)[0] == situation.CLOCK:
            continue
        found = [([one["value"] for one in nodes.asked(judgment["item"], now)], outcome) for now, outcome in situations]
        most = max if judgment["direction"] == thresholds.NOT_BELOW else min
        for below, above in _cuts((most(values), outcome) for values, outcome in found if values):
            condition = condition_with(judgment | {"threshold": thresholds.initial(*nodes.kind_of(judgment), 0.0, _between(below, above))})
            changed = unit.having(node.path, condition)
            kept = [one for one, (now, _) in zip(covered, situations) if changed.holds(now)]
            size = len({outcome for _, outcome in kept}), len(covered) - len(kept)
            if len(kept) == len(covered) or least is not None and size >= least or not any(is_own(*one) for one in kept):
                continue
            if drops_none(changed):
                best, least = Anew(node.path, condition), size
    return best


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
        parts += _part(world, unit, sorted(places), points, [outcome for point, outcome in covered if came[id(point)] & places], last, name, every)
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
        points = [point for point in every if (having[id(point)][name] <= number) == (direction == thresholds.NOT_ABOVE)]
        side = [(point, outcome) for point, outcome in covered if (having[id(point)][name] <= number) == (direction == thresholds.NOT_ABOVE)]
        more = {"item": nodes.CAUSE if what is None else {"what": what, "object": object}, "direction": direction,
                "threshold": thresholds.initial(what, direction, 0.0, number)}
        with_it = [*unit.node.condition, more]
        if any(is_own(*one) for one in side) and drops_none(unit.having(unit.path, with_it)):
            return Anew(unit.path, with_it)
        parts += _part(world, unit, range(len(unit.covers)), points, [outcome for _, outcome in side], last, direction, every, more)
    return Parts(_waking_first(parts)) if unit.handles.wakes else None


def _part(world: World, unit: Unit, places: Iterable[int], points: list[Point], outcomes: list[Outcome], last: Node, name: str, every: list[Point],
          *more: dict[str, Any]) -> list[dict[str, Any]]:
    """The nodes for a part of a unit: for some of the things that can come, by their `places`, for these situations and with `more` judgments. It does what the unit does;
    or if there is nothing to do in any of the situations it is a leaf for each thing that does nothing. The thresholds are inherited."""
    def inherited(node: Node) -> list[dict[str, Any]]:
        return [_inherited(world, judgment, points, f"{node.path} {name} {place}") for place, judgment in enumerate(node.condition)]

    rests = all(outcome == CHANGED_NOTHING for outcome in outcomes) and _nothing_to_do(world, points, last.path) > 1
    is_leaf = unit.handles is unit.node
    whole = [] if is_leaf else inherited(unit.node)
    covers = [(unit.covers[place], inherited(unit.covers[place])) for place in places]
    if rests:
        conditions = [([*condition, *whole, *more], leaf) for leaf, condition in covers]
        return [_resting([*condition, _until_after(every, points, world.drawn(f"{leaf.path} {name} until"))] if _for_clock_events(condition) else condition)
                for condition, leaf in conditions]
    if is_leaf:
        return [{"kind": nodes.LEAF, "condition": [*condition, *more], "action": unit.node.action} for _, condition in covers]
    names = nodes.any_of(condition[0]["item"] for _, condition in covers)
    waking = [_inherited(world, judgment | {"item": names}, points, f"{unit.handles.path} {name}") for judgment in unit.handles.condition[:1]]
    return [behavior_tree.group([condition for _, condition in covers], waking, last.action["before"], [*whole, *more])]


def _waking_first(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(parts, key=lambda part: part["kind"] == nodes.LEAF and not nodes.wakes(part))


def _until_after(every: list[Point], points: list[Point], draw: float) -> dict[str, Any]:
    """The judgment of the time (`until`) for a part of a node, after the last clock event there was, that holds for all situations of the part."""
    times = [_clock(now) for now in map(Point.situation, every) if situation.found(now, CLOCK_EVENT)]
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

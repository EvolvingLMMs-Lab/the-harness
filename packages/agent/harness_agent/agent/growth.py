"""How the behavior tree changes by itself: the node that grows from a wake, and the condition of a node that is determined anew when it no
longer holds for what is recorded.

What is computed here only reads. The changes are made by programs of the behavior tree and of the node (`behavior_tree`).

The last node is here the one that handles what no other does, and the Selector the one that contains it (`tick.Tree`).

Growth. When a wake ends, each thing that came is judged by the tree as it is then, as if it had come alone. For those that another leaf
handles nothing grows (`tick.handler`); a leaf that failed in the tick that began the wake handled nothing. For the others a leaf grows, and none that grows wakes the model: with each there is one kind of
situation less for which it is woken. Its condition is what came, and which object that is about, or that it is about none (`situation.itself`), whatever the leaf does and however new the object is: another object is another situation. What it
does is one of three (`grown`):
- the model ended the wake itself, changed nothing, and no call failed: it does nothing. There is a leaf for each thing that came;
- the model ended it itself, and all that changed did so by programs that it called: it calls these again, as they were called and in the same order (`nodes.repeating`). It is one leaf, for whichever of
  these things comes, as it is not known for which of them the model did it;
- it is not known what the model would have done, or a node cannot do it: it does nothing, and only this time (`_only_then`). The next time the last node has the model look again.
If such a leaf grew before, does the same and is only too hard to trigger by now, that one gets an easier threshold and no other is added (`there_again`). If another outcome is recorded of what a leaf that grows would cover, and no value but
that of the clock keeps it apart, the leaf holds from a time after that on (`_since`).
A leaf that grew and failed leaves the situation to the one that grows now: it holds no longer from a time before this tick on (`_yields`).
If nothing came, the node that woke the model is there for the situation already, and nothing grows; unless that was removed or rewritten in the wake (`_in_place_of_what_woke`).

Determination. What is looked at is a leaf (`Unit`). A condition covers the records of all situations it holds for now, whichever node was triggered then
(`records`), and for which the walk comes to the node (`tick.Reach`). The outcome is that of the node that decided what was done.
What only wrote to the context for another decided nothing, so its own result is no other outcome, and it is not looked at. The condition is in
order if all of the situations have the same outcome. If they do not, it is determined anew with the fewest judgments, in this order:
- the threshold of one of its judgments is put between what has one outcome and what has another (`_moved`);
- else the value of one of its judgments is bounded from the other side as well (`_bounded`);
- else one more judgment, of another value, keeps the outcomes apart, which takes more records. It is added, or if the node itself has to do
  another thing on the other side of it, the node is split in two (`_apart`). Only a node that wakes the model does one thing or another, and that is none that grew.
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
- how a condition says that something is about no object (`nodes`);
- that a leaf which grew without knowing what to do is there only for that time. The price is one more node each time a wake is cut short;
- that all calls by which something changed are made again, in their order, those that change the Agent itself too, and none that only read;
- that what grows for several things that came, of which something changed, is for whichever of them comes, and not only for all of them together;
- that what grows in place of the node which woke the model when nothing came does nothing, and that nothing on the blackboard says that nothing came, so that it
  holds for no later situation (`_in_place_of_what_woke`);
- that many nodes which are for one object each, as for the messages of one conversation, do not become one for all of these. The price is
  a wake and a node for each; the model can add such a node itself;
- that in a world of an earlier version the nodes that grew and wake the model, or cover whatever is in an object, are taken out, and not replaced (`outgrown`);
- that a node that grew and failed yields by the clock, whatever other value could keep the situation apart (`_yields`);
- what the outcome of a trigger is when two are compared (`records.did`), and which judgment keeps them apart;
- that no judgment of the clock is moved or bounded or added to keep outcomes apart when a condition is determined anew: it only goes on, so it keeps what was from what comes and
  not one situation from another. The price is that outcomes which differ only by when they were are not kept apart;
- that a value the node judges already comes before any other;
- that of all others only leaves are looked at: what a Selector, a Sequence or a Parallel leads to is different by its nodes;
- that a node that was rewritten is known by the last record at that moment and what it covered then (`nodes.REWRITTEN`);
- that of a node that is split the part for which something changed does what the node did, so it wakes the model if that did;
- the numbers below, none of which was measured."""

from __future__ import annotations

import functools
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from harness_agent.agent import behavior_tree, nodes, situation, thresholds
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Point, Records
from harness_agent.agent.tick import FAILURE, Node, Reach, Tree, handler, reaches
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import World

ENOUGH = 4  # situations with the same outcome, on each side of one more judgment
MOMENT = 0.001  # seconds that a wake lasts at least, if the clock does not show that it lasted


# Growth.


def grown(world: World, wake: Wake, tree: Tree, records: Records, made: Callable[[], set[str]], calls: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """What grows from a wake: the `nodes`, each with its `position` in the Selector, which is at the path `under` and whose nodes are `beside` it now; the nodes that are
    determined `again` in place of others, each with the `condition` that it has then; and so those of which each `yields` the situation. None if the situation is handled. `calls` are those by which all changed that did in the wake,
    whole, None if it was not only by calls; `made()` gives the paths of the nodes that grew. The thresholds are inherited from the node that woke the model, as they were when it was triggered."""
    now, source = situation.kept(wake.tick.situation), wake.condition[0]  # very many things can have come: where its items are is found once for all of them
    failed = {told["node"] for told in wake.tick.triggered if told["result"] == FAILURE}
    left = [one for one in situation.came(now) if handler(tree, situation.alone(now, one), failed=failed) is None]
    if not left:
        rests = None if situation.came(now) else _in_place_of_what_woke(world, wake, tree, records)
        return None if rests is None else _all_that_grows(tree, [rests])
    made = functools.cache(made)

    def condition_for(ones: list[dict[str, Any]], name: Any) -> list[dict[str, Any]]:
        """For whichever of these things that came."""
        items = list({repr(item): item for item in map(situation.itself, ones)}.values())
        item = items[0] if len(items) == 1 else nodes.any_of(items)
        kind = item["what"], thresholds.NOT_BELOW
        return [{"item": item, "direction": thresholds.NOT_BELOW, "threshold": thresholds.inherited(
            source["threshold"], nodes.kind_of(source), kind, world.drawn(f"{wake.record} {name}"), [one["value"] for one in ones])}]

    grows, again = [], []
    records.together([{"item": situation.itself(one)}] for one in left)  # what is recorded of each is found by going through the records once
    if wake.ended == DONE and (calls if wake.changed else not any("failed" in one for one in wake.made)):
        action = nodes.repeating(calls) if wake.changed else {"kind": nodes.NOTHING}
        own = frozenset((one["path"], one["program"]) for one in calls) if wake.changed else CHANGED_NOTHING
        each: dict[str, list[dict[str, Any]]] = {}
        for one in left:
            each.setdefault("" if wake.changed else repr(situation.itself(one)), []).append(one)
        among = _for_what_came(tree)
        for number, ones in enumerate(each.values()):
            condition, alone = condition_for(ones, number), [situation.alone(now, one) for one in ones]
            if (same := there_again(tree, condition, action, own, records, made, alone, failed, among(ones))) is not None:
                again.append(same)
            else:
                grows.append(_leaf([*condition, *_since(world, wake, tree, records, condition, own, alone, number)], action))
    else:
        condition = condition_for(left, 0)
        grows.append(_leaf([*condition, *_only_then(world, wake, records, [condition], MOMENT)]))
    return _all_that_grows(tree, grows, again, _yields(world, wake, now, tree, records, made, failed, left))


def _all_that_grows(tree: Tree, grows: list[dict[str, Any]], again: Iterable[dict[str, Any]] = (), yields: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """As `grown` gives it, with the place of each that `grows` in the Selector: after all that do not wake the model."""
    first = behavior_tree.before_the_last([one.wakes for one in tree.selector.children], False)
    return {"nodes": [{"node": node, "position": first + place} for place, node in enumerate(grows)], "again": list(again), "yields": list(yields), "under": tree.selector.path,
            "beside": [_name_of(one.path) for one in tree.selector.children]}


def _in_place_of_what_woke(world: World, wake: Wake, tree: Tree, records: Records) -> dict[str, Any] | None:
    """What grows if nothing came and the node that woke the model is not there for the situation any more, as it was removed or rewritten since: a leaf with the condition which that had when it was
    triggered, that does nothing. None if a node handles the situation.

    That condition names nothing that came, so by itself it would hold for whatever comes later too, and the model would not be woken by any of it. Only the clock keeps the situation apart from
    all others (`_only_then`).

    CHOICE, REPLACEABLE: that nothing grows if the clock shows the same for two of these."""
    now, node = wake.tick.situation, next((node for node in tree.each() if node.path == wake.node), None)
    if node is not None and (node.rewritten is None or node.rewritten["records"] < int(_name_of(wake.record))) or handler(tree, now) is not None:
        return None
    condition = [judgment | {"threshold": thresholds.inherited(judgment["threshold"], nodes.kind_of(judgment), nodes.kind_of(judgment), world.drawn(f"{wake.record} {place}"), [
        one["value"] for one in nodes.asked(judgment["item"], now) if nodes.holds_for(judgment, one["value"])])} for place, judgment in enumerate(wake.condition)]
    times = _only_then(world, wake, records, [wake.condition, condition])
    return _leaf([*condition, *times]) if times else None


def _only_then(world: World, wake: Wake, records: Records, conditions: list[list[dict[str, Any]]], least: float = 0.0) -> list[dict[str, Any]]:
    """The judgments of the clock by which a leaf holds for the situation of a wake and for no other that one of these conditions holds for: until a time between this tick and the next of these that is recorded, or the end of the wake if there is none;
    and from a time between the last one before and this tick, if there is one. The wake lasted for the `least` time if the clock shows less. None of them if the clock shows the same for two."""
    now = wake.tick.situation
    at, draw = _clock(now), lambda name: world.drawn(f"{wake.record} {name}")
    others = [point.situation() for point in records.covered_by(conditions)]
    after = min([max(world.time(), at + least), *(_clock(one) for one in others if _clock(one) > at)])
    if after <= at or not least and any(_clock(one) == at and situation.came(one) for one in others):
        return []
    until = _between(at, after)
    times = [_of_time(thresholds.NOT_ABOVE, until, after - until, draw("until"))]
    if earlier := [_clock(one) for one in others if _clock(one) < at]:
        since = _between(max(earlier), at)
        times.append(_of_time(thresholds.NOT_BELOW, since, at - since, draw("from")))
    return times if nodes.holds(times, now) else []


def _name_of(path: str) -> str:
    return path.rpartition("/")[2]


def _leaf(condition: list[dict[str, Any]], action: dict[str, Any] | None = None) -> dict[str, Any]:
    """A leaf, which does nothing if no action is given."""
    return {"kind": nodes.LEAF, "condition": condition, "action": action or {"kind": nodes.NOTHING}}


def _of_time(direction: str, time: float, seconds: float, draw: float) -> dict[str, Any]:
    """The judgment of the clock with a threshold near a time, that comes to be easier by less than so many seconds."""
    return {"item": {"what": situation.CLOCK, "object": None}, "direction": direction, "threshold": thresholds.initial(situation.CLOCK, direction, draw, time, seconds)}


def _clock(now: dict[str, Any]) -> float:
    return situation.found(now, situation.CLOCK)[0]["value"]


def _since(world: World, wake: Wake, tree: Tree, records: Records, condition: list[dict[str, Any]], own: Outcome, alone: list[dict[str, Any]], name: Any) -> list[dict[str, Any]]:
    """The judgment of the clock that a leaf by this condition has besides, if it would cover situations with another outcome than its `own`: it holds from a time between the last of them and what it
    covers after that. None if there are none, if the clock does not keep them apart, or if the values that it judges do and another node handles them: then its condition is determined anew by these
    (`determined`)."""
    points = list(records.covered(condition))
    if all(point.outcome in (own, None) for point in points):  # so it is for most, and their situations are not put together for that: one can be of very many things, and be covered for each of them
        return []
    covered = [(point.situation(), point.outcome) for point in points]
    at = _clock(wake.tick.situation)
    others = [(now, outcome) for now, outcome in covered if outcome not in (own, None) and _clock(now) < at]
    if not others:
        return []
    value = lambda now: max(one["value"] for one in nodes.asked(condition[0]["item"], now))
    cuts = list(_cuts([(value(now), outcome) for now, outcome in covered if outcome is not None] + [(value(now), own) for now in alone]))
    side = lambda now: sum(value(now) >= above for _, above in cuts)  # between which cuts it is
    if all(side(now) != side(alone[0]) and handler(tree, now) is not None for now, _ in others):
        return []
    before = max(_clock(now) for now, _ in others)
    since = _between(before, min([at, *(_clock(now) for now, _ in covered if _clock(now) > before)]))
    return [_of_time(thresholds.NOT_BELOW, since, since - before, world.drawn(f"{wake.record} {name} from"))]


def _yields(world: World, wake: Wake, now: dict[str, Any], tree: Tree, records: Records, made: Callable[[], set[str]], failed: set[str], left: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The leaves that grew and `failed` for what is `left`, each with a condition that holds no longer from a time between the last situation it covers and this tick on. One stays as it is if it covers none before, or one after
    this tick, whose situation is `now`. What the model added or rewrote stays as well: the leaf that grows is walked after it."""
    found, at = [], _clock(now)
    for node, reach in reaches(tree.root) if failed else ():
        if node.path not in failed or node.path not in made() or node.rewritten is not None or not any(nodes.holds(node.condition, situation.alone(now, one)) for one in left):
            continue
        covered = [_clock(point.situation()) for point in Unit(node, _above(node, reach)).covered(records)]
        if max(covered, default=at) > at or not (before := [time for time in covered if time < at]):
            continue
        until = _between(max(before), at)
        found.append({"node": node.path, "condition": [*node.condition, _of_time(thresholds.NOT_ABOVE, until, at - until, world.drawn(f"{wake.record} {node.path} until"))]})
    return found


def _for_what_came(tree: Tree) -> Callable[[list[dict[str, Any]]], list[tuple[Node, Reach]]]:
    """Gives, for some things that came, the leaves among which `there_again` can find one for them, each with how the walk comes to it, in the order they are walked. Left out is a leaf with a judgment that names
    only other things that come: that does not hold when one of these has come alone, and what grows for these does not judge the same. So when there are very many leaves, for one object each, not all of
    them are looked at for each of very many things that came."""
    leaves = [(node, reach) for node, reach in reaches(tree.root) if node.kind == nodes.LEAF]
    for_any: list[int] = []
    by: dict[tuple[str, str | None], list[int]] = {}
    for place, (node, _) in enumerate(leaves):
        only = next((items for items in (_items(judgment["item"]) for judgment in node.condition) if items and all(
            situation.arrives(one["what"]) and one.get("in") is None and (one.get("object") is not None or one.get("no_object")) for one in items)), None)
        if only is None:
            for_any.append(place)
        for name in {(one["what"], one.get("object")) for one in only or ()}:
            by.setdefault(name, []).append(place)

    def among(ones: list[dict[str, Any]]) -> list[tuple[Node, Reach]]:
        return [leaves[place] for place in sorted({*for_any, *(place for one in ones for place in by.get((one["what"], one["object"]), ()))})]

    return among


def there_again(tree: Tree, grows: list[dict[str, Any]], action: dict[str, Any], own: Outcome, records: Records, made: Callable[[], set[str]], alone: list[dict[str, Any]],
                failed: set[str], among: Iterable[tuple[Node, Reach]] | None = None) -> dict[str, Any] | None:
    """The leaf of the tree that is determined anew in place of one with the condition `grows` and this `action`, whose outcome is `own`, by its path as the `node`, with its `condition` then; the first in the
    order they are walked, None if there is none. `alone` are the situations it is for, each as if nothing else had come. It is one for which all of this is so:
    - it does the same, did not fail, and the walk comes to it in these situations;
    - what it judges and does not hold in all of them, `grows` judges too, and it gets the threshold of that. That is none of the clock;
    - by the condition it has then it covers nothing that is recorded with another outcome;
    - it grew: its path is in `made()`. What the model added stays as it is, and so does what was rewritten.
    Its other thresholds stay what triggers, time and wakes have made them. `among` are the leaves that are looked at, as `_for_what_came` gives them for what came in these situations; all of the tree if not given."""
    for node, reach in reaches(tree.root) if among is None else among:
        if node.kind != nodes.LEAF or node.rewritten is not None or node.action != action or node.path in failed:
            continue
        condition = [judgment if all(nodes.holds([judgment], now) for now in alone) else next((one for one in grows if _judge_the_same(judgment, one)), None) for judgment in node.condition]
        if None in condition or not any(situation.arrives(one["what"]) for judgment in condition for one in _items(judgment["item"])):
            continue
        above = _above(node, reach)
        if (all(above.holds(now) for now in alone) and node.path in made()
                and all(point.outcome in (own, None) for point in Unit(node, above).having(condition).covered(records))):
            return {"node": node.path, "condition": condition}
    return None


def _items(item: Any) -> list[dict[str, Any]]:
    """The items that one item of a judgment names, one by one; none if it is whatever came."""
    return [] if item == nodes.CAUSE else item.get(nodes.ANY, [item])


def outgrown(tree: Tree, made: set[str]) -> dict[str, list[str]]:
    """What is to be taken out of nodes in a world of an earlier version, by the path of a node the names of those it contains no longer: all that grew, or is a part of what did (`made`), and wakes the model, or covers whatever
    is in an object. No such node grows now. What somebody rewrote stays.

    CHOICE, REPLACEABLE: that they are taken out. What they handled comes to the last node again."""
    without: dict[str, list[str]] = {}

    def goes(node: Node) -> bool:
        if node.path in made and node.kind != nodes.SELECTOR:
            inside = list(node.each())
            return all(one.path in made and one.rewritten is None for one in inside) and (node.wakes or any(
                item.get("in") is not None for one in inside for judgment in one.condition for item in _items(judgment["item"])))
        gone = [child.path for child in node.children if goes(child)]
        if node.path in made and gone and len(gone) == len(node.children):  # one that was split, of which nothing is left
            return True
        if gone:
            without[node.path] = sorted(map(_name_of, gone))
        return False

    goes(tree.root)
    return without


def about_none(condition: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The condition of a node that grew in a world of an earlier version, with each item of what came that is given without an object as it is now: it grew from what is about none, and that was
    written as if it was for whatever object. None if there is no such item."""
    def now(item: Any) -> Any:
        if item == nodes.CAUSE:
            return item
        if nodes.ANY in item:
            return nodes.any_of(map(now, item[nodes.ANY]))
        is_so = situation.arrives(item["what"]) and all(item.get(name) is None for name in ("object", "in", "no_object"))
        return situation.itself(situation.item(item["what"], None)) if is_so else item

    changed = [judgment | {"item": now(judgment["item"])} for judgment in condition]
    return None if changed == condition else changed


def _above(node: Node, reach: Reach) -> Reach:
    """What has to be so for the walk to come to a node."""
    return replace(reach, condition=reach.condition[:len(reach.condition) - len(node.condition)])


def _name_the_same(one: Any, other: Any) -> bool:
    """Whether two items of judgments name the same. If one has no id, as in a node that grew in an earlier version, the path says which object it is."""
    if nodes.CAUSE in (one, other):
        return one == other
    without = [{name: value for name, value in item.items() if name != "id"} for item in (one, other)]
    return without[0] == without[1] and (one.get("id") == other.get("id") or None in (one.get("id"), other.get("id")))


def _judge_the_same(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two judgments differ by their threshold at most."""
    return one["direction"] == other["direction"] and _name_the_same(one["item"], other["item"])


def _name(judgment: dict[str, Any]) -> str:
    """What is the same of a judgment whatever its threshold is."""
    return repr((nodes.kind_of(judgment), judgment["item"] != nodes.CAUSE and sorted(judgment["item"].items(), key=str)))


# Determination.


@dataclass(frozen=True)
class Unit:
    """What a condition is determined of: a leaf, with what has to be so for the walk to come to it."""

    node: Node
    above: Reach

    @property
    def path(self) -> str:
        return self.node.path

    @property
    def condition(self) -> list[dict[str, Any]]:
        return [*self.node.condition, *self.above.condition]

    def holds(self, now: dict[str, Any]) -> bool:
        return nodes.holds(self.condition, now) and self.above.is_come_to(now)

    def covered(self, records: Records, but: Outcome | None = None) -> Iterator[Point]:
        """The recorded situations it holds for (`Records.covered`)."""
        found = records.covered(self.condition, but)
        return (point for point in found if self.above.is_come_to(point.situation())) if self.above.before else found

    def having(self, condition: list[dict[str, Any]]) -> Unit:
        """With another condition of the node."""
        return replace(self, node=replace(self.node, condition=condition))


def units(tree: Tree) -> Iterator[Unit]:
    """All leaves of the tree but the last node, in the order they are walked. One that only writes to the context, in a Sequence or a Parallel and so for what another
    does, decides nothing and is none."""
    among = {child.path: node.kind for node in tree.each() for child in node.children}
    for node, reach in reaches(tree.root):
        if node.kind == nodes.LEAF and node is not tree.last and (among.get(node.path) == nodes.SELECTOR or not node.only_writes):
            yield Unit(node, _above(node, reach))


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
    path = unit.path

    def result(point: Point) -> Outcome | None:
        return own if own is not None and path in point.by else point.outcome_for(path)

    is_old = _is_old(unit.node.rewritten)
    # That all have the one outcome that the node has itself is found without looking at them.
    if own is not None and all(result(point) in (own, None) or is_old(point) for point in unit.covered(records, but=own)):
        return None
    every = list(unit.covered(records))
    covered = [(point, outcome) for point in every if (outcome := result(point)) is not None and not is_old(point)]
    if len({outcome for _, outcome in covered}) < 2:
        return None

    def is_own(point: Point, outcome: Outcome) -> bool:
        return outcome == own if own is not None else outcome != CHANGED_NOTHING or path in point.by

    def drops_none(changed: Unit) -> bool:
        """Whether each situation is covered by the unit as it is then, or another node than the last of the Selector handles it, and so each thing that came in it and that
        the unit covers now."""
        then = replace(tree, root=_with_condition(tree.root, path, changed.node.condition))
        for now in map(Point.situation, every):  # also if its outcome is not known
            alone = [one for one in (situation.alone(now, came) for came in situation.came(now)) if unit.holds(one)]
            if not all(changed.holds(one) or handler(then, one) is not None for one in alone or [now]):
                return False
        return True

    found = (_moved(unit, covered, is_own, drops_none) or _bounded(world, unit, every, covered, is_own, drops_none)
             or _apart(world, unit, every, covered, is_own, drops_none))
    if isinstance(found, Parts) and unit.node.rewritten is not None:  # what is no reason for the whole is none for a part
        return Parts([part | {nodes.REWRITTEN: unit.node.rewritten} for part in found.nodes])
    return found


def _is_old(rewritten: dict[str, Any] | None) -> Callable[[Point], bool]:
    """Whether a situation was recorded before a node was rewritten, and covered by it at that moment."""
    if rewritten is None:
        return lambda _point: False
    covered = Reach.read(rewritten["covered"])
    return lambda point: point.last_record <= rewritten["records"] and covered.holds(point.situation())


def _moved(unit: Unit, covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool]) -> Anew | None:
    """The unit with one threshold moved. Of several ways it is the one that leaves the fewest different outcomes, and of these the one
    that leaves out the fewest situations."""
    own = unit.node.condition
    return _best(unit, covered, is_own, drops_none, _with_number, (
        (judgment, lambda new, place=place: [*own[:place], new, *own[place + 1:]]) for place, judgment in enumerate(own)))


def _bounded(world: World, unit: Unit, every: list[Point], covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool]) -> Anew | None:
    """The unit with one more judgment of an item that it judges in one direction, in the other. Which way is chosen as for `_moved`."""
    def beginning(judgment: dict[str, Any], number: float) -> dict[str, Any]:
        return _beginning(world, unit.path, judgment, number, every, [one["value"] for point in every for one in nodes.asked(judgment["item"], point.situation())])

    other = {thresholds.NOT_BELOW: thresholds.NOT_ABOVE, thresholds.NOT_ABOVE: thresholds.NOT_BELOW}
    own = unit.node.condition
    return _best(unit, covered, is_own, drops_none, beginning, (
        ({"item": one["item"], "direction": other[one["direction"]]}, lambda new: [*own, new])
        for one in own if not any(also["item"] == one["item"] and also["direction"] == other[one["direction"]] for also in own)))


def _best(unit: Unit, covered: Covered, is_own: Callable[[Point, Outcome], bool], drops_none: Callable[[Unit], bool],
          at: Callable[[dict[str, Any], float], dict[str, Any]], ways: Iterable[tuple[dict[str, Any], Callable[[dict[str, Any]], list[dict[str, Any]]]]]) -> Anew | None:
    """`ways` are the judgments that can get another threshold, each with what gives the condition with the new one. They
    are compared with the threshold in the middle, and `at` gives the judgment that is chosen, for the number there. It judges all that is recorded alike."""
    best, least = None, None
    situations = [(point.situation(), outcome) for point, outcome in covered]
    for judgment, condition_with in ways:
        if nodes.kind_of(judgment)[0] == situation.CLOCK:
            continue
        found = [([one["value"] for one in nodes.asked(judgment["item"], now)], outcome) for now, outcome in situations]
        most = max if judgment["direction"] == thresholds.NOT_BELOW else min
        for below, above in _cuts((most(values), outcome) for values, outcome in found if values):
            number = _between(below, above)
            changed = unit.having(condition_with(_with_number(judgment, number)))
            kept = [one for one, (now, _) in zip(covered, situations) if changed.holds(now)]
            size = len({outcome for _, outcome in kept}), len(covered) - len(kept)
            if len(kept) == len(covered) or least is not None and size >= least or not any(is_own(*one) for one in kept):
                continue
            if drops_none(changed):
                best, least = (judgment, number, condition_with), size
    if best is None:
        return None
    judgment, number, condition_with = best
    return Anew(unit.path, condition_with(at(judgment, number)))


def _with_number(judgment: dict[str, Any], number: float) -> dict[str, Any]:
    return judgment | {"threshold": thresholds.set_to(*nodes.kind_of(judgment), number, judgment.get("threshold"))}


def _beginning(world: World, path: str, judgment: dict[str, Any], number: float, points: list[Point], values: list[float]) -> dict[str, Any]:
    """A judgment that a node gets, or a part of it, with a threshold near a number. It judges each of the `values` that are recorded as the number would, also those of which the
    outcome is not known: it is between the two next to the number. What is drawn for it is another one whenever there is another record."""
    is_low = lambda value: value < number or value == number and judgment["direction"] == thresholds.NOT_ABOVE
    below, above = max(filter(is_low, values)), min(value for value in values if not is_low(value))
    draw = world.drawn(f"{path} {_name(judgment)} {max(point.last_record for point in points)}")
    return judgment | {"threshold": thresholds.initial(*nodes.kind_of(judgment), draw, below=below, above=above)}


def _apart(world: World, unit: Unit, every: list[Point], covered: Covered, is_own: Callable[[Point, Outcome], bool],
           drops_none: Callable[[Unit], bool]) -> Anew | Parts | None:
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
        if any(is_own(*one) for one in side) and drops_none(unit.having(with_it)):
            return Anew(unit.path, with_it)
        parts.append(_part(world, unit, points, side, direction, more))
    return Parts(sorted(parts, key=nodes.wakes)) if unit.node.wakes else None


def _part(world: World, unit: Unit, points: list[Point], covered: Covered, name: str, more: dict[str, Any]) -> dict[str, Any]:
    """The leaf for a part of a unit that wakes the model, for these situations and with one judgment `more`. It does nothing if nothing changed in any of them and no wake was in vain, and else what the unit
    does, as whoever added that said. A part covers no more than the unit. The thresholds are inherited."""
    condition = [*(_inherited(world, judgment, points, f"{unit.path} {name} {place}") for place, judgment in enumerate(unit.node.condition)), more]
    rests = all(outcome == CHANGED_NOTHING for _, outcome in covered) and not any(one.in_vain for point in points for one in point.by.values())
    return _leaf(condition, None if rests else unit.node.action)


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
    came = [value for what, _, value, _ in point.items if situation.arrives(what)]
    found: dict[tuple[str | None, str | None], float] = {(None, None): came[0]} if len(came) == 1 else {}
    several = set()
    for what, object, value, _ in point.items:
        if (what, object) in found:
            several.add((what, object))
        elif what != situation.CLOCK:
            found[what, object] = value
    return {name: value for name, value in found.items() if name not in several}

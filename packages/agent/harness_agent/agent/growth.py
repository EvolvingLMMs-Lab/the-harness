"""How the behavior tree changes by itself: the node that grows from a wake, and the condition of a node that is determined anew when it no
longer holds for what is recorded, or judges an object that is gone.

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
If such a leaf grew before, does the same and does not hold now, as when it has become too hard to trigger, that one is determined anew and no other is added (`there_again`).
A leaf that failed, after which the model made just the calls that this leaf makes, is the one for the situation all the same, and nothing grows.
If nothing came, the node that woke the model is there for the situation already, and nothing grows; unless that was removed or rewritten in the wake (`_in_place_of_what_woke`).

The condition. One way (`_Apart`) finds it for a leaf that grows, for one that is determined anew and for the parts of one that is split. The situations that are recorded are of three kinds for a leaf (`_Does`): in some
what was to be done is what it does, in some another thing was, and of some that is not known. The condition is the fewest judgments that hold for all of the first and for none of the second. Those of the third count
for neither. A judgment is one side of a value: put as near as can be to the first, it leaves out the most of the second there are, so there is one to look at for each value and direction. From one judgment on
as many are tried as it takes. If all together do not do it, one condition cannot, and the first are put into several groups, each with a condition of its own. One judgment stays always: of an
object that came, whichever direction it has. The clock is used only if nothing else keeps them apart, in one condition or in several. If that does not either, nothing changes until there is another record.

Where a threshold is. On one side of it is the last of the values it has to hold for, and on the other the next that is recorded, whether another thing was to be done then or it is not known. What the leaf judges
already stays where it is if it keeps apart what it has to. If not it is put in the middle. That of a new leaf or of a part is inherited, and only if it does not keep them apart it begins between the two, and so does one of what was not judged before (`thresholds`).

Determination. What is looked at is a leaf (`Unit`). A condition covers the records of all situations it holds for now, whichever node was triggered then
(`records`), and for which the walk comes to the node (`tick.Reach`). One in which another thing was to be done is enough for the condition to be determined anew. If it takes several, the leaf becomes a
Selector of as many that do the same. What it covers no longer is left to the leaf that grew from that, or to the last node. If there is no situation in which it was right, as for one that is there only for one time, it stays. The last node of the
Selector is not looked at: it is to handle all that no other does. What the triggers, the time and the wakes do to a threshold is
another thing: by that a node can come to cover less. A Selector, a Sequence or a Parallel with a condition is not looked at itself: what they lead to is
kept apart by the conditions of the nodes in them.

A judgment that was added, as the condition was determined, can name an object that is removed later, such as the signal of a task. It would hold for nothing any more, and what the leaf does would end with that object. So
the condition is determined once more without it, for all it held for in which the leaf was right (`without_what_is_gone`). What came and what somebody wrote into it stay, also if that object is gone. Nor is what
is gone taken into any condition: what is recorded of it keeps nothing apart that is still to come. For a leaf that does nothing before one that wakes the model the time is no way to keep them apart, as
when it grew; if there is no other it stays, and the model is woken.

A leaf that wakes the model is one that somebody added. For that it is right if something changed, whatever it was, and wrong if nothing did (`_with_rests`). It becomes a Selector: before it, with the condition it had, there is a leaf that does nothing for each
object of which nothing came. If it is in such a Selector already these are added there. What they handle is not looked at again for the one that wakes the model. One that judges nothing that came stays: what does nothing in its place would handle all that comes meanwhile.

A node that was rewritten by a program of the tree (`behavior_tree`) got what it is for from whoever did that, and what was recorded before does not show that it is
wrong. So a record that is older, and that the node covered already at that moment, is no reason to determine the condition anew (`_is_old`). One that came
later is, and so is an older one that the node comes to cover only later.

CHOICES, REPLACEABLE, all of them here:
- how a condition says that something is about no object (`nodes`);
- that a leaf which grew without knowing what to do is there only for that time. The price is one more node each time a wake is cut short;
- that all calls by which something changed are made again, in their order, those that change the Agent itself too, and none that only read;
- that what grows for several things that came, of which something changed, is for whichever of them comes, and not only for all of them together;
- that what grows in place of the node which woke the model when nothing came does nothing, and that nothing on the blackboard says that nothing came, so that it
  holds for no later situation (`_in_place_of_what_woke`);
- that many nodes which are for one object each, as for the messages of one conversation, do not become one for all of these. The price is
  a wake and a node for each; the model can add such a node itself;
- what the outcome of a trigger is when two are compared, and that the arguments of a call belong to it (`records.did`);
- which judgments are taken if as many others would do: those that the node has, then others of a value that it judges, then those that keep the two the farthest apart for the range they are in;
- that the clock is used only if no number of other judgments does;
- where a threshold is between two values (`thresholds`), and that the value of a situation of which the result is not known ends the gap;
- that the situations are put into groups in the order they were, each into the first in which it fits;
- that what somebody wrote into a condition is never taken out, only moved or added to;
- that a leaf which wakes the model is not split by when the situations were, neither by the clock nor by the time of day: once nothing was to be done, that would end what somebody meant to be there. It gets harder to trigger by
  the wakes for which the model was not due;
- that it is looked at in each tick, before the tree is used, whether an object is gone that a node judges (`executions`), and not when an object is removed. It is the same for what is done, as nodes are triggered only in ticks;
- that a node that was rewritten is known by the last record at that moment and what it covered then (`nodes.REWRITTEN`)."""

from __future__ import annotations

import functools
import itertools
import json
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from harness_agent.agent import behavior_tree, nodes, situation, thresholds
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Point, Records, may_be, outcome_of
from harness_agent.agent.tick import FAILURE, SUCCESS, Node, Reach, Tree, handler, reaches, walk
from harness_agent.agent.wake import DONE, Wake
from harness_agent.world import Call, Execution, World, WorldError, WorldObject

MOMENT = 0.001  # seconds that a wake lasts at least, if the clock does not show that it lasted
BEYOND = 86400.0  # seconds from a time that a judgment of the clock has to hold for to where it ends, if no other time is recorded there


# Growth.


Situation = dict[str, Any]
Condition = list[dict[str, Any]]


def grown(world: World, wake: Wake, tree: Tree, records: Records, made: Callable[[], set[str]], calls: list[dict[str, Any]] | None,
          determined_by: Callable[[str], tuple[int, Condition] | None]) -> dict[str, Any] | None:
    """What grows from a wake: the `nodes`, each with its `position` in the Selector, which is at the path `under` and whose nodes are `beside` it now; and the nodes that are
    determined `again` in place of others, each with the `condition` that it has then. None if the situation is handled. `calls` are those by which all changed that did in the wake,
    whole, None if it was not only by calls; `made()` gives the paths of the nodes that grew, and `determined_by` is as for `there_again`. The thresholds are inherited from the node that woke the model, as they were when it was triggered."""
    now, source = wake.tick.situation, wake.condition[0]
    failed = {told["node"] for told in wake.tick.triggered if told["result"] == FAILURE}
    left = [one for one in situation.came(now) if handler(tree, situation.alone(now, one), failed=failed) is None]
    if not left:
        rests = None if situation.came(now) else _in_place_of_what_woke(world, wake, tree, records)
        return None if rests is None else _all_that_grows(tree, [rests])
    made, is_there = functools.cache(made), _is_there(world)
    repeats = wake.ended == DONE and bool(calls if wake.changed else not any("failed" in one for one in wake.made))
    if repeats and wake.changed:  # one that failed, and is what was to be done all the same
        same = [reach for node, reach in reaches(tree.root) if node.path in failed and node.action == nodes.repeating(calls)]
        left = [one for one in left if not any(reach.holds(situation.alone(now, one)) for reach in same)]
        if not left:
            return None

    def condition_for(ones: list[dict[str, Any]], name: Any) -> Condition:
        """For whichever of these things that came."""
        items = list({repr(item): item for item in map(situation.itself, ones)}.values())
        item = items[0] if len(items) == 1 else nodes.any_of(items)
        kind = item["what"], thresholds.NOT_BELOW
        return [{"item": item, "direction": thresholds.NOT_BELOW, "threshold": thresholds.inherited(
            source["threshold"], nodes.kind_of(source), kind, world.drawn(f"{wake.record} {name}"), [one["value"] for one in ones])}]

    records.look_up(map(situation.itself, left))
    there = [(node, reach, _what_came(node.condition)) for node, reach in reaches(tree.root) if node.kind == nodes.LEAF and node is not tree.last]

    def again_for(alone: list[Situation], action: dict[str, Any] | None, own: Outcome | None) -> dict[str, Any] | None:
        return there_again(world, wake, tree, there, records, alone, action, own, made, determined_by, failed)

    grows, again = [], []
    if repeats:
        action = nodes.repeating(calls) if wake.changed else {"kind": nodes.NOTHING}
        own = outcome_of(calls) if wake.changed else CHANGED_NOTHING
        does = _Does.of(tree, tree.last.path, own, None)
        each: dict[str, list[dict[str, Any]]] = {}
        for one in left:
            each.setdefault("" if wake.changed else repr(situation.itself(one)), []).append(one)
        ahead = list(each.values())
        for number, ones in enumerate(ahead):
            alone = [situation.alone(now, one) for one in ones]
            if (same := again_for(alone, action, own) or (again_for(alone, None, None) if wake.changed else None)) is not None:
                again.append(same)
                continue
            condition = condition_for(ones, number)
            apart = _Apart.of(records.naming(_what_came(condition)), does, condition, is_there=is_there)
            if (found := apart.condition(alone, _draws(world, f"{wake.record} {number}"))) is None and len({repr(situation.itself(one)) for one in ones}) > 1:
                ahead += [[one] for one in ones]  # not one leaf for whichever of them comes; this goes on with each
                continue
            grows.append(_leaf(found or condition, action))
    elif wake.ended == DONE and wake.changed and (same := again_for([situation.alone(now, one) for one in left], None, None)) is not None:
        again.append(same)
    else:
        condition = condition_for(left, 0)
        grows.append(_leaf([*condition, *_only_then(world, wake, records, [condition], MOMENT)]))
    return _all_that_grows(tree, grows, again)


def _all_that_grows(tree: Tree, grows: list[dict[str, Any]], again: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """As `grown` gives it, with the place of each that `grows` in the Selector: after all that do not wake the model."""
    first = behavior_tree.before_the_last([one.wakes for one in tree.selector.children], False)
    return {"nodes": [{"node": node, "position": first + place} for place, node in enumerate(grows)], "again": list(again), "under": tree.selector.path,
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
    others = [one for one in (point.situation() for point in records.covered_by(conditions)) if situation.found(one, situation.CLOCK)]  # for one without the clock no judgment of that holds
    after = min([max(world.time(), at + least), *(_clock(one) for one in others if _clock(one) > at)])
    if after <= at or not least and any(_clock(one) == at and situation.came(one) for one in others):
        return []
    until = _middle(at, after)
    times = [_of_time(thresholds.NOT_ABOVE, until, after - until, draw("until"))]
    if earlier := [_clock(one) for one in others if _clock(one) < at]:
        since = _middle(max(earlier), at)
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


def there_again(world: World, wake: Wake, tree: Tree, there: list[tuple[Node, Reach, list[Any]]], records: Records, alone: list[Situation], action: dict[str, Any] | None, own: Outcome | None, made: Callable[[], set[str]],
                determined_by: Callable[[str], tuple[int, Condition] | None], failed: Collection[str]) -> dict[str, Any] | None:
    """The leaf of the tree that is determined anew in place of one that would grow, by its path as the `node`, with its `condition` then; the first in the
    order they are walked, None if there is none. `alone` are the situations it is for, each as if nothing else had come. It is one for which all of this is so:
    - it does this `action`, whose outcome is `own`; with None it wakes the model, by which something changed. It did not fail, and the walk comes to it in these situations;
    - it judges what came in each of them, and does not hold;
    - it grew, and not only for one time: its path is in `made()`. Or somebody wrote it so that it held for these situations at that moment;
    - one condition holds for them, for that from which it grew, and for all in which it was triggered and did what it does, and for none in which another thing was to be done.
    `there` are the leaves but the last node, in that order, each with its reach and the items by which it judges what came. `determined_by` gives for the path of a node the last execution by which it got a condition by itself, and that condition. What it held for then is what it grew from."""
    source, came = wake.condition[0], [one for now in alone for one in situation.came(now)]
    for node, reach, items in there:
        if not any(item == nodes.CAUSE or item.get("object") in (None, one["object"]) for item in items for one in came):  # as nearly all are for another object
            continue
        is_so = node.action == action if action is not None else node.wakes and node.rewritten is not None
        if not is_so or node.path in failed or not all(any(nodes.asked(item, now) for item in items) for now in alone):
            continue
        above = _above(node, reach)
        if not all(above.holds(now) for now in alone) or all(nodes.holds(node.condition, now) for now in alone):
            continue
        if not all(map(Reach.read(node.rewritten["covered"]).holds, alone)) if node.rewritten is not None else node.path not in made():
            continue
        points = [point for point in records.naming(items) if above.holds(point.situation())]
        does = _Does.of(tree, node.path, own, node.path)
        number, before = (determined_by(node.path) if node.rewritten is None else None) or (0, [])
        mine = [now for point in points if does.is_right(point) and (point.is_done_by(node.path) or point.tick < number and nodes.holds(before, point.situation())) for now in [point.situation()]]
        if not mine and node.rewritten is None:  # it was there for one time only
            continue
        mine += alone
        draw = _draws(world, f"{wake.record} {node.path}")
        condition, eased = [], set()
        for judgment in node.condition:
            if not all(nodes.holds([judgment], now) for now in mine):
                kind = nodes.kind_of(judgment)
                if kind[0] == situation.CLOCK and node.rewritten is None:
                    continue
                by = source if judgment["item"] in items else judgment
                eased.add(_side(judgment))
                judgment = judgment | {"threshold": thresholds.inherited(by["threshold"], nodes.kind_of(by), kind, draw(f"again {_name(judgment)}"), _nearest(judgment, mine))}
            condition.append(judgment)
        apart = _Apart.of(points, does, condition, node.rewritten, moved=lambda side: side not in eased, is_there=_is_there(world))
        if (found := apart.condition(mine, draw)) is not None:
            return {"node": node.path, "condition": found}
    return None


def _items(item: Any) -> list[dict[str, Any]]:
    """The items that one item of a judgment names, one by one; none if it is whatever came."""
    return [] if item == nodes.CAUSE else item.get(nodes.ANY, [item])


def all_that_grew(world: World, tree: WorldObject) -> set[str]:
    """The paths of all nodes that grew, with those in them, and of the parts that these were split into. `tree` is the behavior tree."""
    inserted: dict[int, list[str]] = {}  # by the execution of `grow` that added them
    for one in world.executions(program="insert"):
        if isinstance(one.cause, Call):
            inserted.setdefault(one.cause.number, []).append(f"{one.path}/{one.result}")
    paths: set[str] = set()
    for one in world.executions(object=tree, program="grow"):  # a part can be split again
        if isinstance(one.cause, Call) and one.cause.program == nodes.CONCLUDE or one.arguments.get("under") in paths:
            paths.update(inserted.get(one.number, ()))
    return paths


def inserted(world: World, path: str) -> Execution | None:
    """The execution that added a node, by its path."""
    container, _, name = path.rpartition("/")
    return next((one for one in world.executions(object=world.resolve(container), program="insert", latest_first=True) if one.result == name), None)


def _above(node: Node, reach: Reach) -> Reach:
    """What has to be so for the walk to come to a node."""
    return replace(reach, condition=reach.condition[:len(reach.condition) - len(node.condition)])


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
    """A leaf is split into these nodes. Or with a `position` the Selector at the path gets these too."""

    node: str
    nodes: list[dict[str, Any]]
    position: int | None = None


@dataclass(frozen=True)
class _Does:
    """What a leaf does. Its outcome is `own`, None if it wakes the model. `path` is where it is, None if it is new. `together` are the nodes beside it in Parallels, and those in which it is, and `steps` so in Sequences."""

    own: Outcome | None
    path: str | None = None
    together: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()

    @staticmethod
    def of(tree: Tree, at: str, own: Outcome | None, path: str | None) -> _Does:
        """For a leaf that is `at` this path, or beside the one that is there if it has no path yet."""
        node, beside = tree.root, {nodes.PARALLEL: [], nodes.SEQUENCE: []}
        while node.path != at:
            on_the_way = next(child for child in node.children if f"{at}/".startswith(f"{child.path}/"))
            beside.get(node.kind, []).extend(child.path for child in node.children if child is not on_the_way)
            node = on_the_way
        return _Does(own, path, tuple(beside[nodes.PARALLEL]), tuple(beside[nodes.SEQUENCE]))

    def is_right(self, point: Point) -> bool | None:
        """Whether what was to be done in a situation is what this leaf does, or it did it then. None if that is not known. To wake the model is right if something changed. What is done beside it, for the same, is not done in place of it, and
        if another step of a Sequence was triggered without this one that was the turn of the other."""
        if self.own is not None and self.path is not None and point.is_done_by(self.path):
            return True
        if self.steps and self.path not in point.by and any(_is_in(node, self.steps) for node in point.by):
            return None
        beside = (*self.together, *self.steps)
        if (outcome := point.outcome_without(lambda node: _is_in(node, beside)) if beside else point.outcome) is None:
            return None
        if self.own is None:
            return outcome != CHANGED_NOTHING
        return True if outcome == self.own else None if may_be(outcome, self.own) else False


def _is_in(path: str, among: tuple[str, ...]) -> bool:
    return any(f"{path}/".startswith(f"{one}/") for one in among)


def determined(world: World, tree: Tree, unit: Unit, records: Records, own: Outcome | None) -> Anew | Parts | None:
    """What comes of a unit as its condition is determined anew; None if it stays. `own` is the outcome that the action
    of the node always has, None if it wakes the model, which can do one thing or another."""
    node = unit.node
    if own is None:
        return _with_rests(world, tree, unit, records)
    is_old, does = _is_old(node.rewritten), _Does.of(tree, unit.path, own, unit.path)
    # That all have the one outcome that the node has itself is found without looking at them.
    if not any(does.is_right(point) is False and not is_old(point) for point in unit.covered(records, but=own)):
        return None
    return _anew(world, unit, records, does)


def judging_what_is_gone(world: World, tree: Tree) -> list[Unit]:
    """The units with a judgment that was added to the condition and names an object that is gone."""
    is_there = _is_there(world)
    with world.reading():
        return [unit for unit in units(tree) if len(_without_what_is_gone(unit.node.condition, unit.node.rewritten, is_there)) < len(unit.node.condition)]


def without_what_is_gone(world: World, tree: Tree, unit: Unit, records: Records, own: Outcome | None) -> Anew | Parts | None:
    """What comes of a unit that judges what is gone, as its condition is determined anew without that; None if it stays, as nothing else keeps apart what it has to. `own` is as for `determined`."""
    return _anew(world, unit, records, _Does.of(tree, unit.path, own, unit.path), in_time=not _is_before_what_wakes(tree, unit.node))


def _anew(world: World, unit: Unit, records: Records, does: _Does, in_time: bool = True) -> Anew | Parts | None:
    """One condition, or as many as it takes, for all situations that a unit covers and in which it was right. None if there is no such situation, or they cannot be kept apart from the others."""
    node, is_there = unit.node, _is_there(world)
    mine = [point for point in unit.covered(records) if does.is_right(point)]
    if not mine:
        return None
    left = _without_what_is_gone(node.condition, node.rewritten, is_there)
    items = _what_came(left)
    points = [point for point in (records.naming(items) if items else unit.having(left).covered(records)) if unit.above.holds(point.situation())]
    apart = _Apart.of(points, does, node.condition, node.rewritten, in_time=in_time, moved=lambda _side: True, is_there=is_there)
    groups = apart.groups(mine_now := [point.situation() for point in mine])
    if groups is None:
        return None
    draw = _draws(world, f"{unit.path} {max(point.last_record for point in mine + points)}")
    if len(groups) == 1:
        found = apart.condition(mine_now, draw)
        return None if found is None else Anew(unit.path, found)
    parts = []
    for number, group in enumerate(groups):
        situations = [mine_now[place] for place in group]
        inherited = [_inherited(world, judgment, situations, f"{unit.path} {number} {place}") for place, judgment in enumerate(node.condition)]
        found = _Apart.of(points, does, inherited, node.rewritten, in_time=in_time, is_there=is_there).condition(situations, _draws(world, f"{unit.path} {number}"))
        if found is None:
            return None
        parts.append(_leaf(found, node.action) | _as_rewritten(node))
    return Parts(unit.path, parts)


def _is_before_what_wakes(tree: Tree, node: Node) -> bool:
    """Whether a leaf that does nothing grew before one that wakes the model (`_with_rests`), or is a part of one that did."""
    return node.action["kind"] == nodes.NOTHING and node.rewritten is None and any(
        one.kind == nodes.SELECTOR and one is not tree.selector and one.children[-1].wakes and _is_in(node.path, tuple(child.path for child in one.children[:-1])) for one in tree.each() if one.children)


def _is_there(world: World) -> Callable[[Any], bool]:
    """Whether there is an object now at each path that an item names."""
    @functools.cache
    def is_at(path: str) -> bool:
        try:
            return world.resolve(path) is not None
        except WorldError:
            return False

    return lambda item: all(is_at(one["object"]) for one in _items(item) if one.get("object") is not None)


def _without_what_is_gone(condition: Condition, rewritten: dict[str, Any] | None, is_there: Callable[[Any], bool]) -> Condition:
    """A condition without the judgments that were added to it and name an object that is gone. Added are all but what somebody wrote, or if it grew but the first for what came, which is what it grew for."""
    if rewritten is not None:
        own = set(map(_side, rewritten["covered"]["condition"]))
    else:
        own = set(map(_side, [judgment for judgment in condition if _what_came([judgment])][:1] or condition))
    return [judgment for judgment in condition if _side(judgment) in own or is_there(judgment["item"])]


def _as_rewritten(node: Node) -> dict[str, Any]:
    """What is no reason for the whole is none for a part."""
    return {} if node.rewritten is None else {nodes.REWRITTEN: node.rewritten}


def _with_rests(world: World, tree: Tree, unit: Unit, records: Records) -> Anew | Parts | None:
    """What comes of a leaf that wakes the model, if nothing changed in a situation that it handles, and something did in another: before it there are leaves that do nothing, each for what came, that hold in none of those in which
    something changed. If there is one for that already, which does not hold now, that is determined anew."""
    came_by = [judgment for judgment in unit.condition if _what_came([judgment])]
    if not came_by:
        return None
    is_old, vain, is_right = _is_old(unit.node.rewritten), {}, False
    wakes, rests_do = _Does.of(tree, unit.path, None, unit.path), _Does.of(tree, unit.path, CHANGED_NOTHING, None)
    for point in unit.covered(records):
        right = wakes.is_right(point)
        if right is None or right and is_right or not right and is_old(point):
            continue
        now = point.situation()
        for one in situation.came(now):
            alone = situation.alone(now, one)
            if unit.holds(alone) and not _handled_before(tree, unit.path, alone):
                if right:
                    is_right = True
                else:
                    vain.setdefault(repr(situation.itself(one)), []).append((point, one, alone))
    if not is_right or not vain:
        return None
    selector = next(node for node in tree.each() if any(child.path == unit.path for child in node.children))
    within = selector.kind == nodes.SELECTOR and selector is not tree.selector and selector.children[-1].path == unit.path
    leaves, is_there = [], _is_there(world)
    for name, found in vain.items():
        item = situation.itself(found[0][1])
        points = [point for point in records.naming([item]) if unit.above.holds(point.situation())]
        alone = [now for *_, now in found]
        draw = _draws(world, f"{unit.path} {name} {max(point.last_record for point, *_ in found)}")
        source = next(judgment for judgment in came_by if nodes.asked(judgment["item"], alone[0]))
        kind = item["what"], thresholds.NOT_BELOW
        begins = [{"item": item, "direction": thresholds.NOT_BELOW, "threshold": thresholds.inherited(source["threshold"], nodes.kind_of(source), kind, draw("begins"), [one["value"] for _, one, _ in found])}]
        for rests in selector.children[:-1] if within else ():
            if rests.kind == nodes.LEAF and rests.action["kind"] == nodes.NOTHING and rests.rewritten is None and item in _what_came(rests.condition):
                mine = [point.situation() for point in records.done_by(rests.path)] + alone
                if (condition := _Apart.of(points, replace(rests_do, path=rests.path), begins, in_time=False, is_there=is_there).condition(mine, draw)) is not None:
                    return Anew(rests.path, condition)
        apart = _Apart.of(points, rests_do, begins, in_time=False, is_there=is_there)
        alone = [now for now in alone if apart.is_apart([now])]
        for number, group in enumerate(apart.groups(alone) or () if alone else ()):
            if (condition := apart.condition([alone[place] for place in group], _draws(world, f"{unit.path} {name} {number}"))) is not None:
                leaves.append(_leaf(condition))
    if not leaves:
        return None
    if within:
        return Parts(selector.path, leaves, len(selector.children) - 1)
    covered = [point.situation() for point in unit.covered(records) if wakes.is_right(point)]
    condition = [_inherited(world, judgment, covered, f"{unit.path} wakes {place}") for place, judgment in enumerate(unit.node.condition)]
    return Parts(unit.path, [*leaves, _leaf(condition, unit.node.action) | _as_rewritten(unit.node)])


def _handled_before(tree: Tree, path: str, now: Situation) -> bool:
    """Whether a node that does not wake the model handles a situation before the walk comes to the one at a path."""
    node = tree.root
    while node.path != path:
        place, child = next((place, child) for place, child in enumerate(node.children) if f"{path}/".startswith(f"{child.path}/"))
        if node.kind == nodes.SELECTOR and any(not one.wakes and walk(one, now, lambda _node, inside: SUCCESS if inside is None else inside()) != FAILURE for one in node.children[:place]):
            return True
        node = child
    return False


def _is_old(rewritten: dict[str, Any] | None) -> Callable[[Point], bool]:
    """Whether a situation was recorded before a node was rewritten, and covered by it at that moment."""
    if rewritten is None:
        return lambda _point: False
    covered = Reach.read(rewritten["covered"])
    return lambda point: point.last_record <= rewritten["records"] and covered.holds(point.situation())


# The fewest judgments.


Side = tuple[str, str]  # an item, by its name, and a direction
Box = dict[Side, float]  # of some situations, for each side of what all of them have, the value that is the hardest to hold for: a judgment that holds for that holds for all of them


@dataclass
class _Apart:
    """What keeps some situations apart from others. `others` are those in which another thing was to be done, and `unknown` those of which that is not known. `had` is the condition that there is, or that is inherited; `came` are the items of which one has to be judged;
    if `keeps`, all that there is stays. `is_there` says of an item whether the object it names is there now; else nothing is kept apart by it. `in_time` is whether they can be kept apart by when they were, by the clock or the time of day. `moved` says of a judgment there is that it is put in the middle if it has to be somewhere else; any other begins there."""

    others: list[Situation]
    unknown: list[Situation]
    had: Condition
    came: list[Any]
    keeps: bool
    in_time: bool
    moved: Callable[[Side], bool]
    is_there: Callable[[Any], bool] = lambda _item: True

    @staticmethod
    def of(points: Iterable[Point], does: _Does, had: Condition, rewritten: dict[str, Any] | None = None, *, in_time: bool = True,
           moved: Callable[[Side], bool] = lambda _side: False, is_there: Callable[[Any], bool] = lambda _item: True) -> _Apart:
        """For a leaf that `does` this, from all that is recorded of what it is for. Of the condition there is, what was added and names what is gone is left out."""
        is_old, others, unknown = _is_old(rewritten), [], []
        for point in points:
            if not (right := does.is_right(point)):
                (unknown if right is None or is_old(point) else others).append(point.situation())
        had = _without_what_is_gone(had, rewritten, is_there)
        came = _what_came(had)
        return _Apart(others, unknown, had, came, rewritten is not None or not came, in_time, moved, is_there)

    def __post_init__(self) -> None:
        self._items = {_item_name(item): item for item in [*(judgment["item"] for judgment in self.had), *self.came]}
        self._first = list(self._items)
        self._there = {_side(judgment): judgment for judgment in self.had}
        self._judged = {name for name, _ in self._there}
        self._all = (1 << len(self.others)) - 1

    def groups(self, mine: list[Situation]) -> list[list[int]] | None:
        """The situations by their places, in as many groups as it takes to have a condition for each. None if that cannot be."""
        boxes = [self._box(now) for now in mine]
        for clock in (False, True) if self.in_time else (False,):
            if self._can(functools.reduce(_both, boxes), clock):
                return [list(range(len(mine)))]
            if not all(self._can(box, clock) for box in boxes):
                continue
            groups: list[tuple[Box, list[int]]] = []
            for place, box in enumerate(boxes):
                for number, (whole, places) in enumerate(groups):
                    if self._can(both := _both(whole, box), clock):
                        groups[number] = both, [*places, place]
                        break
                else:
                    groups.append((box, [place]))
            return [places for _, places in groups]
        return None

    def is_apart(self, mine: list[Situation]) -> bool:
        """Whether there is one condition."""
        box = functools.reduce(_both, map(self._box, mine))
        return self._can(box, False) or self.in_time and self._can(box, True)

    def condition(self, mine: list[Situation], draw: Callable[[str], float]) -> Condition | None:
        """The fewest judgments that hold for all of these situations and for none of the others, None if there are none."""
        box = functools.reduce(_both, map(self._box, mine))
        clock = not self._can(box, False)
        if clock and not (self.in_time and self._can(box, True)):
            return None
        found = self._placed(self._fewest(box, clock), box, mine, draw)
        holds = lambda now: nodes.holds(found, now)
        return found if all(map(holds, mine)) and not any(map(holds, self.others)) else None

    def _box(self, now: Situation) -> Box:
        values = {name: [one["value"] for one in nodes.asked(self._items[name], now)] for name in self._first}
        for one in now["items"] if self.others else ():  # else nothing is to be kept apart, and no other judgment is needed
            item = situation.itself(one) if situation.arrives(one["what"]) else {"what": one["what"], "object": one["object"]}
            if one["value"] is not None and (name := _item_name(item)) not in self._first and self.is_there(item):
                self._items.setdefault(name, item)
                values.setdefault(name, []).append(one["value"])
        return {(name, direction): _hardest(direction)(found) for name, found in values.items() if found for direction in thresholds.DIRECTIONS}

    @functools.cached_property
    def _boxes(self) -> list[Box]:
        """Of each of the others. There can be very many items in one, and as many judgments to look at, so each is gone through only once."""
        return list(map(self._box, self.others))

    def _reached(self, side: Side) -> list[float | None]:
        """The value by which a judgment of this side holds for each of the others, None if there is none."""
        return [box.get(side) for box in self._boxes]

    def _leaves_out(self, side: Side, holds: Callable[[float], bool]) -> int:
        """Which of the others a judgment leaves out, a bit for each."""
        return sum(1 << place for place, value in enumerate(self._reached(side)) if value is None or not holds(value))

    def _sides(self, box: Box, clock: bool) -> dict[Side, int]:
        """What each judgment can leave out that holds for a box."""
        return {side: self._leaves_out(side, lambda value, side=side, most=most: value >= most if side[1] == thresholds.NOT_BELOW else value <= most) for side, most in box.items()
                if self._what(side) not in ({situation.CLOCK, situation.TIME_OF_DAY} if not self.in_time else {situation.CLOCK} if not clock else ()) or self.keeps and side in self._there}

    def _what(self, side: Side) -> str | None:
        return nodes.kind_of({"item": self._items[side[0]], "direction": side[1]})[0]

    def _begins(self, box: Collection[Side]) -> list[frozenset[Side]]:
        """What is in every condition, one of these."""
        if self.keeps:
            return [frozenset(self._there)] if set(self._there) <= set(box) else []
        names = set(map(_item_name, self.came))
        return [frozenset([side]) for side in box if side[0] in names]

    def _can(self, box: Box, clock: bool) -> bool:
        left = self._all
        for bits in self._sides(box, clock).values() if left else ():
            left &= ~bits
        return not left and bool(self._begins(box))

    def _fewest(self, box: Box, clock: bool) -> list[Side]:
        sides = self._sides(box, clock)

        def width(side: Side) -> float:
            """How far apart it keeps them, as a share of the range of the value."""
            beyond = [value for value in self._reached(side) if value is not None and (value < box[side] if side[1] == thresholds.NOT_BELOW else value > box[side])]
            whole = situation.greatest(self._what(side))
            return min((abs(box[side] - value) for value in beyond), default=whole) / whole

        rank = {side: (side in self._there, side[0] in self._judged, width(side)) for side in sides}
        best: dict[int, Side] = {}  # of those that leave out the same, the first
        for side in sorted(sides, key=rank.get, reverse=True):
            if sides[side]:
                best.setdefault(sides[side], side)

        def covers(taken: frozenset[Side], left: int, more: int) -> Iterator[frozenset[Side]]:
            if not left:
                yield taken
            elif more:
                for bits, side in best.items():
                    if bits & left & -left:  # each has one for the first that is left
                        yield from covers(taken | {side}, left & ~bits, more - 1)

        begins = []
        for taken in self._begins(sides):
            left = self._all
            for side in taken:
                left &= ~sides[side]
            begins.append((taken, left))
        for more in itertools.count():
            if found := {cover for taken, left in begins for cover in covers(taken, left, more)}:
                chosen = max(found, key=lambda cover: (sum(rank[side][0] for side in cover), sum(rank[side][1] for side in cover), min((rank[side][2] for side in cover if side not in self._there), default=1.0), sorted(cover)))
                names, places = set(map(_item_name, self.came)), {side: place for place, side in enumerate(self._there)}
                return sorted(chosen, key=lambda side: (side[0] not in names, places.get(side, len(places)), side))

    def _placed(self, sides: list[Side], box: Box, mine: list[Situation], draw: Callable[[str], float]) -> Condition:
        """The judgments with their thresholds."""
        stay = {side: self._there[side] for side in sides if side in self._there and all(nodes.holds([self._there[side]], now) for now in mine)}
        can, left = self._sides(box, True), self._all
        does = {side: self._leaves_out(side, functools.partial(nodes.holds_for, judgment)) for side, judgment in stay.items()}
        for side in sides:
            left &= ~(does[side] if side in stay else can[side])

        def is_enough(moved: tuple[Side, ...]) -> bool:
            return not left & ~functools.reduce(int.__or__, (can[side] for side in moved), 0)

        moved = next(some for count in range(len(stay) + 1) for some in itertools.combinations(stay, count) if is_enough(some))
        return [stay[side] if side in stay and side not in moved else self._between(side, box[side], draw) for side in sides]

    def _between(self, side: Side, last: float, draw: Callable[[str], float]) -> dict[str, Any]:
        """A judgment that holds for the last value it has to and not for the next that is recorded beyond."""
        name, direction = side
        judgment = {"item": self._items[name], "direction": direction}
        kind, is_low = nodes.kind_of(judgment), direction == thresholds.NOT_BELOW
        found = [*self._reached(side), *_nearest(judgment, self.unknown)]
        beyond = [value for value in found if value is not None and (value < last if is_low else value > last)]
        next_one = (max if is_low else min)(beyond) if beyond else None
        number = draw(_name(judgment))
        if kind[0] == situation.CLOCK:
            if next_one is None:
                next_one = last - BEYOND if is_low else last + BEYOND
            judgment |= _of_time(direction, _middle(last, next_one), abs(last - next_one) / 2, number)
        elif next_one is None:
            judgment |= {"threshold": thresholds.inherited(thresholds.initial(*kind, number), kind, kind, number, [last])}
        elif side in self._there and self.moved(side):
            judgment |= {"threshold": thresholds.set_to(*kind, _middle(last, next_one), self._there[side]["threshold"])}
        else:
            judgment |= {"threshold": thresholds.initial(*kind, number, below=min(last, next_one), above=max(last, next_one))}
        if not nodes.holds_for(judgment, last) or next_one is not None and nodes.holds_for(judgment, next_one):  # they are too near each other for a number between them
            judgment |= {"threshold": thresholds.set_to(*kind, last)}
        return judgment


def _both(one: Box, other: Box) -> Box:
    """For the situations of both."""
    return {side: (min if side[1] == thresholds.NOT_BELOW else max)(value, other[side]) for side, value in one.items() if side in other}


def _hardest(direction: str) -> Callable[[list[float]], float]:
    """Which of several values of one situation a judgment holds for if it does for any."""
    return max if direction == thresholds.NOT_BELOW else min


def _nearest(judgment: dict[str, Any], mine: list[Situation]) -> list[float]:
    """The value in each of these situations for which a judgment has to hold, so that it does in all of them."""
    values = ([one["value"] for one in nodes.asked(judgment["item"], now)] for now in mine)
    return [_hardest(judgment["direction"])(found) for found in values if found]


def _what_came(condition: Condition) -> list[Any]:
    """The items of a condition that something which came is judged by; of one for several each of these too."""
    found = [judgment["item"] for judgment in condition if judgment["item"] == nodes.CAUSE or any(situation.arrives(one["what"]) for one in _items(judgment["item"]))]
    return [*found, *(one for item in found if item != nodes.CAUSE and nodes.ANY in item for one in _items(item))]


def _item_name(item: Any) -> str:
    """The same for items that are the same."""
    if item != nodes.CAUSE and item.keys() <= {"what", "object", "id"}:  # as nearly all are
        return f"{item['what']}\n{item.get('object')}\n{item.get('id')}"
    return json.dumps(item, sort_keys=True)


def _side(judgment: dict[str, Any]) -> Side:
    return _item_name(judgment["item"]), judgment["direction"]


def _draws(world: World, name: str) -> Callable[[str], float]:
    return lambda more: world.drawn(f"{name} {more}")


def _middle(one: float, other: float) -> float:
    return (one + other) / 2


def _inherited(world: World, judgment: dict[str, Any], mine: list[Situation], name: str) -> dict[str, Any]:
    """The same judgment of a part, which holds for these situations."""
    kind = nodes.kind_of(judgment)
    return judgment | {"threshold": thresholds.inherited(judgment["threshold"], kind, kind, world.drawn(name), _nearest(judgment, mine))}

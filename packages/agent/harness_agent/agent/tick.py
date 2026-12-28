"""One tick: the behavior tree is walked once from its root, by the rules of every behavior tree.

A node whose condition does not hold fails. A leaf whose condition holds is triggered: its action is done, and what comes of it is what the
leaf returns. A Selector goes through its nodes in their order and returns what the first returns that does not fail; if all fail, so does
it. A Sequence returns what the first returns that does not succeed; if all succeed, so does it. A Parallel walks all of its nodes: it fails
if one of them does, else it is running if one of them is, and else it succeeds. One that needs only one to succeed does if one does, else it is running if
one of them is, and else it fails.

The action of a leaf can go on after the tick that began it. The leaf is running then, and the Agent keeps which execution of a program that is (`GOING_ON`, `Awaited`). In a later tick the leaf is not
triggered again when the walk comes to it: it returns that it is running, and once, in the first tick after the execution has ended, whether that succeeded or failed. After that it is
as before. That is of the leaf: another one with the same call has an execution of its own. A Sequence goes on with the node in which there is such a leaf, and of those before it only looks at the condition of
each: if one does not hold any more it fails. A leaf that is running and does not return that in a tick, since the walk did not come to it or its condition does not hold, is stopped: nobody waits for what its action
comes to. The execution itself goes on, as it is of another object.

CHOICES, REPLACEABLE: the nodes of a Sequence that succeeded are not walked again, and no condition inside of them is looked at. If the walk comes to a leaf that was stopped while its execution still goes on, it waits
for that one again; if that ended meanwhile, the leaf begins anew. What is running in a Parallel that succeeded or failed is not stopped by that.

What no other node handles comes to one that wakes the model. It is not a certain node, but known by how it is and how the walk comes to it
(`nodes.way_to_the_rest`), and the Selector that contains it is the one in which nodes grow (`Tree`). A node handles something that came if it is, in a Selector on the way
from the root to that node, before that way, and would not fail if nothing else had come (`handler`). What is beside the way in a Parallel handles nothing.

What a leaf is triggered for is more than its own condition says (`Reach`): that of each node that contains it has to hold too, and in a Sequence what comes
before has to succeed. What comes before it in a Selector is not counted.

All conditions of a tick are judged by one situation, which is measured when it begins, and by the tree as it is then, with the thresholds as they were for the first tick
for what came by the same change (`executions`). What the tick does to the thresholds is there for the next change, and what is done to the tree meanwhile for the
next tick: CHOICE, REPLACEABLE, this one is walked to its end as it began. Only a node that is gone when the walk comes to it is not triggered, and counts as one that failed.

A tick for the clock is one in which nothing came. It is walked by the same rules, with what is there all the time. Whether any node would be triggered in it is found by reading alone (`begins`), and if
none would nothing else is done (`initial`)."""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from harness_agent.agent import nodes
from harness_agent.agent.situation import RECEIVED, arrives, came
from harness_agent.world import UnfinishedExecution, World, WorldObject

SUCCESS = "success"
FAILURE = "failure"
RUNNING = "running"

# In the content of the Agent: what is running, by the path of the node, `{"record": path, "action": action, "execution": number, "stopped": bool}`: the record of its trigger, its action then, and
# the execution that this began. Of a Selector, a Sequence or a Parallel that was triggered there is only the record, with None as the action. It is no value of the blackboard, and no condition judges it.
GOING_ON = "going_on"


@dataclass(frozen=True)
class Node:
    """A node as the tick found it."""

    path: str
    kind: str
    condition: list[dict[str, Any]]  # with the thresholds as they were then
    action: dict[str, Any] | None
    children: tuple[Node, ...]
    succeeds: str | None = None  # of a Parallel
    rewritten: dict[str, Any] | None = None  # `nodes.REWRITTEN`

    def each(self) -> Iterator[Node]:
        yield self
        for child in self.children:
            yield from child.each()

    @property
    def wakes(self) -> bool:
        """Whether it, or a node in it, wakes the model."""
        return any(node.kind == nodes.LEAF and node.action["kind"] == nodes.WAKE_MODEL for node in self.each())

    @property
    def only_writes(self) -> bool:
        return nodes.only_writes({"kind": self.kind, "action": self.action})


@dataclass(frozen=True)
class Tree:
    root: Node
    rewrites: int = 0  # how often the tree was rewritten (`behavior_tree`)

    def each(self) -> Iterator[Node]:
        return self.root.each()

    @functools.cached_property
    def way(self) -> list[Node]:
        """The nodes from the root to the one that handles what no other does; none if there is no such node."""
        return nodes.way_to_the_rest(self.root, lambda node: {"kind": node.kind, "condition": node.condition, "action": node.action}, lambda node, _: node.children) or []

    @property
    def last(self) -> Node:
        """The node that handles what no other does."""
        return self.way[-1]

    @property
    def selector(self) -> Node:
        """The Selector that contains it."""
        return self.way[-2]

    def before(self) -> Iterator[Node]:
        """What comes before the way in the Selectors on it, in the order in which that is walked."""
        return iter(self._before)

    @functools.cached_property
    def _before(self) -> tuple[Node, ...]:
        return tuple(child for node, on_the_way in zip(self.way, self.way[1:]) if node.kind == nodes.SELECTOR
                     for child in node.children[:next(place for place, one in enumerate(node.children) if one is on_the_way)])

    def judged_as(self, earlier: Tree) -> Tree:
        """This tree with the thresholds that its nodes had in an earlier one, but for nodes that were rewritten since, or judge something else."""
        there = {node.path: node for node in earlier.each()}

        def judged(node: Node) -> Node:
            was, condition = there.get(node.path), node.condition
            if was is not None and was.rewritten == node.rewritten and _judges(was) == _judges(node):
                condition = was.condition
            return replace(node, condition=condition, children=tuple(map(judged, node.children)))

        return replace(self, root=judged(self.root))


def _judges(node: Node) -> list[tuple[Any, str]]:
    return [(judgment["item"], judgment["direction"]) for judgment in node.condition]


@dataclass(frozen=True)
class Reach:
    """What a node is triggered for: a situation for which the `condition` holds, its own with those of all that contain it, and in which each of the nodes
    `before` it in a Sequence succeeds, if all that is done does."""

    condition: list[dict[str, Any]]
    before: tuple[Node, ...] = ()

    def holds(self, situation: dict[str, Any]) -> bool:
        return nodes.holds(self.condition, situation) and self.is_come_to(situation)

    def is_come_to(self, situation: dict[str, Any]) -> bool:
        return all(walk(node, situation, _succeeds) == SUCCESS for node in self.before)

    def written(self) -> dict[str, Any]:
        def shape(node: Node) -> dict[str, Any]:
            return {"kind": node.kind, "condition": node.condition, "children": [shape(child) for child in node.children], nodes.SUCCEEDS: node.succeeds}

        return {"condition": self.condition, "before": [shape(node) for node in self.before]}

    @staticmethod
    def read(written: dict[str, Any]) -> Reach:
        def node(shape: dict[str, Any]) -> Node:
            return Node("", shape["kind"], shape["condition"], None, tuple(map(node, shape["children"])), shape[nodes.SUCCEEDS])

        return Reach(written["condition"], tuple(map(node, written["before"])))


@dataclass(frozen=True)
class Awaited:
    """What a node is known to be running with when a tick begins (`GOING_ON`). A leaf `returns` that without being triggered. It is `stopped` if nobody waited for it since."""

    returns: str
    leaf: bool
    stopped: bool = False
    failed: str | None = None  # why, if it returns that it failed


Waited = Mapping[str, Awaited]  # by the paths of the nodes
NOTHING_AWAITED: Waited = {}


def awaited(world: World, going_on: Mapping[str, dict[str, Any]], tree: Tree) -> Waited:
    """What the nodes are running with. What is left out is of no node any more: that is gone, or has another action, or it was stopped and has ended."""
    there = {node.path: node.action for node in tree.each()} if going_on else {}
    found = {}
    for path, one in going_on.items():
        if path not in there or there[path] != one["action"]:
            continue
        if one["action"] is None:
            found[path] = Awaited(RUNNING, leaf=False)
            continue
        [begun] = world.executions(one["execution"] - 1, limit=1)
        if begun.ended is None:
            found[path] = Awaited(RUNNING, leaf=True, stopped=one["stopped"])
        elif not one["stopped"]:
            found[path] = Awaited(SUCCESS if begun.failed_later is None else FAILURE, leaf=True, failed=begun.failed_later)
    return found


def _succeeds(_node: Node, inside: Callable[[], str] | None) -> str:
    return SUCCESS if inside is None else inside()


def reaches(root: Node) -> Iterator[tuple[Node, Reach]]:
    """Each node, in the order they are walked, with its reach."""
    def within(node: Node, above: Reach) -> Iterator[tuple[Node, Reach]]:
        own = replace(above, condition=[*above.condition, *node.condition])
        yield node, own
        for place, child in enumerate(node.children):
            yield from within(child, replace(own, before=(*own.before, *node.children[:place])) if node.kind == nodes.SEQUENCE else own)

    return within(root, Reach([]))


@dataclass
class Tick:
    """A tick and what it did. `triggered` has each leaf that was, in this order: `{"node": path, "result": what it returned}`, with the
    `reason` why it failed, the number of the `wake` it began, and that of the `execution` it began if that goes on. `records` has the paths of the records of all that was triggered."""

    execution: UnfinishedExecution
    situation: dict[str, Any] | None = None
    triggered: list[dict[str, Any]] = field(default_factory=list)
    records: list[str] = field(default_factory=list)
    concluded: list[str] = field(default_factory=list)  # the paths of the records that have the result now of what went on after an earlier tick
    returned: dict[str, str] = field(default_factory=dict)  # by each node that was walked, by its path
    rest: int | None = None  # the number of the tick for what came by the same change and is not handled yet
    result: str | None = None
    over: threading.Event = field(default_factory=threading.Event)

    @property
    def number(self) -> int:
        return self.execution.number

    def told(self) -> dict[str, Any]:
        """The result of the execution. It stays in its record, but of a situation with very many items only the beginning."""
        return {"result": self.result, "triggered": self.triggered, "situation": self.situation} | ({} if self.rest is None else {"rest": self.rest})


def read_tree(world: World, tree: WorldObject) -> Tree:
    """The nodes as they are now, with their thresholds computed up to now. Reading executes nothing."""
    return written_tree(world, tree).at(world.time())


@dataclass(frozen=True)
class Written:
    """The tree as it is written in the world, with the time up to which the thresholds of each node are computed there, by its path."""

    tree: Tree
    computed_until: dict[str, float]

    def at(self, time: float) -> Tree:
        """The tree with its thresholds as they are at a time."""
        def now(node: Node) -> Node:
            until = self.computed_until.get(node.path, time)
            return replace(node, condition=nodes.up_to(node.condition, time - until), children=tuple(map(now, node.children)))

        return replace(self.tree, root=now(self.tree.root))


def written_tree(world: World, tree: WorldObject) -> Written:
    computed_until = {}

    def read(obj: WorldObject, path: str) -> Node:
        node = world.content(obj)
        computed_until[path] = node["computed_until"]
        return Node(path, node["kind"], node["condition"], node.get("action"),
                    within(obj, path, node.get("children", ())), node.get(nodes.SUCCEEDS), node.get(nodes.REWRITTEN))

    def within(obj: WorldObject, path: str, names: Iterable[str]) -> tuple[Node, ...]:
        return tuple(read(world.resolve(name, obj), f"{path}/{name}") for name in names)

    with world.reading():
        own, path = world.content(tree), world.path(tree)
        if "children" not in own:
            [root] = within(tree, path, [name for name, _ in world.components(tree)])
        else:
            root = Node(path, own["kind"], own["condition"], None, within(tree, path, own["children"]), own.get(nodes.SUCCEEDS))
        return Written(Tree(root, own.get("rewrites", 0)), computed_until)


def signals_asked_for(tree: Tree) -> list[str]:
    """The paths of the objects whose signals, as received at the current location, a condition of the tree judges."""
    asked = [each for node in tree.each() for judgment in node.condition if (item := judgment["item"]) != nodes.CAUSE for each in item.get(nodes.ANY, [item])]
    return list(dict.fromkeys(item["object"] for item in asked if item["what"] == RECEIVED))


def walk(node: Node, situation: dict[str, Any], trigger: Callable[[Node, Callable[[], str] | None], str], returned: dict[str, str] | None = None,
         waited: Waited = NOTHING_AWAITED) -> str:
    """What a node returns. `trigger` is given each node whose condition holds, and gives what comes of it: of a leaf it does the action, or gives what it is `waited` for; for
    another it is also given what walks the nodes in it. One of these without a condition is not triggered, it is only gone through. What each node that
    is walked returns is put into `returned` by its path."""
    result = FAILURE
    if nodes.holds(node.condition, situation):
        if node.kind == nodes.LEAF:
            result = trigger(node, None)
        else:
            inside = functools.partial(_walk_inside, node, situation, trigger, returned, waited)
            result = trigger(node, inside) if node.condition else inside()
    if returned is not None:
        returned[node.path] = result
    return result


def _walk_inside(node: Node, situation: dict[str, Any], trigger: Callable[[Node, Callable[[], str] | None], str], returned: dict[str, str] | None, waited: Waited) -> str:
    if node.kind == nodes.PARALLEL:
        results = [walk(child, situation, trigger, returned, waited) for child in node.children]
        decides, else_ = (SUCCESS, FAILURE) if node.succeeds == nodes.ONE else (FAILURE, SUCCESS)
        return next((result for result in (decides, RUNNING) if result in results), else_)
    goes_on = FAILURE if node.kind == nodes.SELECTOR else SUCCESS
    children = node.children
    if node.kind == nodes.SEQUENCE and (place := _goes_on_at(node, waited)):
        for child in children[:place]:  # these have succeeded
            result = SUCCESS if nodes.holds(child.condition, situation) else FAILURE
            if returned is not None:
                returned[child.path] = result
            if result == FAILURE:
                return FAILURE
        children = children[place:]
    for child in children:
        if (result := walk(child, situation, trigger, returned, waited)) != goes_on:
            return result
    return goes_on


def _goes_on_at(sequence: Node, waited: Waited) -> int:
    """With which of its nodes a Sequence goes on: the last in which there is a leaf that is waited for, else the first."""
    if not waited:
        return 0
    return max((place for place, child in enumerate(sequence.children) if any((one := waited.get(node.path)) is not None and one.leaf and not one.stopped for node in child.each())), default=0)


class _Begins(Exception):
    """A leaf is triggered."""


def begins(node: Node, situation: dict[str, Any], in_progress: Callable[[Node], bool], waited: Waited, returned: dict[str, str] | None = None) -> bool:
    """Whether the walk of a node comes to a leaf that is triggered, so that something is done. One that is `waited` for is not, and neither is one of which `in_progress` says that the wake it
    began goes on. Nothing is done, and nothing changes. If there is none, `returned` has what each node returns, as for `walk`."""
    def trigger(node: Node, inside: Callable[[], str] | None) -> str:
        if inside is not None:
            return inside()
        if node.path in waited:
            return waited[node.path].returns
        if in_progress(node):
            return RUNNING
        raise _Begins

    try:
        walk(node, situation, trigger, returned, waited)
    except _Begins:
        return True
    return False


def in_progress(world: World, agent: WorldObject, node: Node, nothing_came: bool) -> bool:
    """Whether a leaf wakes the model and a wake that it began goes on, so that it is running and does not begin another. To wake is to have the model begin, so this action succeeds once
    that has: the leaf is not one that is waited for (`GOING_ON`), and a Sequence does not go on with it.

    CHOICE, REPLACEABLE: it is running only if nothing came. For what comes several wakes can go on at a time."""
    return node.action["kind"] == nodes.WAKE_MODEL and nothing_came and any(
        one.object == agent and one.record.program == nodes.WAKE and one.value["node"] == node.path for one in world.unfinished())


def handler(tree: Tree, situation: dict[str, Any], waited: Waited = NOTHING_AWAITED, failed: Collection[str] = ()) -> str | None:
    """Which leaf handles a situation, by its path, None if it comes to the node that handles the rest: the one with which the walk would end if all that
    is done succeeded. `waited` is for one tick what goes on then; without it, nothing does. The leaves at the paths `failed` are known to have
    failed. Nothing is done, and nothing changes."""
    triggered = [""]  # for a node without a leaf, which there is none of

    def trigger(node: Node, inside: Callable[[], str] | None) -> str:
        if inside is not None:
            return inside()
        triggered.append(node.path)
        return FAILURE if node.path in failed else waited[node.path].returns if node.path in waited else SUCCESS

    return next((triggered[-1] for node in tree.before() if walk(node, situation, trigger, waited=waited) != FAILURE), None)


def handled_in(tree: Tree, situation: dict[str, Any], returned: dict[str, str]) -> list[dict[str, Any]]:
    """What of all that came a tick has handled, from what each node `returned`. If the walk came to the last node it is all of it. Else it is what the
    conditions looked at of the node that did not fail, whether its action is over or goes on: the items that they name, or without such a name whatever they hold for.
    If they looked at nothing that came it is all of it."""
    every = came(situation)
    done = next((node for node in tree.before() if returned.get(node.path, FAILURE) != FAILURE), None)
    if done is None:
        return every
    named: list[dict[str, Any]] = []
    whichever: list[dict[str, Any]] = []
    ahead = [done]
    while ahead:
        node = ahead.pop()
        if returned.get(node.path, FAILURE) == FAILURE:
            continue
        ahead += node.children
        for judgment in node.condition:
            item = judgment["item"]
            (whichever if item == nodes.CAUSE or nodes.ANY in item else named).extend(
                one for one in nodes.asked(item, situation) if arrives(one["what"]) and nodes.holds_for(judgment, one["value"]))
    looked_at = named or whichever or every
    return [one for one in every if one in looked_at]

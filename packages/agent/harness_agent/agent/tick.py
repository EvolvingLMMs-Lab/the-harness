"""One tick: the behavior tree is walked once from its root, by the rules of every behavior tree.

A node whose condition does not hold fails. A leaf whose condition holds is triggered: its action is done, and what comes of it is what the
leaf returns. A Selector goes through its nodes in their order and returns what the first returns that does not fail; if all fail, so does
it. A Sequence returns what the first returns that does not succeed; if all succeed, so does it. A Parallel walks all of its nodes: it fails
if one of them does, else it is running if one of them is, and else it succeeds. One that needs only one to succeed does if one does, else it is running if
one of them is, and else it fails.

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
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from harness_agent.agent import nodes
from harness_agent.agent.situation import RECEIVED, arrives, came
from harness_agent.world import Call, UnfinishedExecution, World, WorldError, WorldObject
from harness_agent.world.programs import shortened

SUCCESS = "success"
FAILURE = "failure"
RUNNING = "running"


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
        for node, on_the_way in zip(self.way, self.way[1:]):
            if node.kind == nodes.SELECTOR:
                yield from node.children[:node.children.index(on_the_way)]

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
    `reason` why it failed and the number of the `wake` it began. `records` has the paths of the records of all that was triggered."""

    execution: UnfinishedExecution
    situation: dict[str, Any] | None = None
    triggered: list[dict[str, Any]] = field(default_factory=list)
    records: list[str] = field(default_factory=list)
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


def walk(node: Node, situation: dict[str, Any], trigger: Callable[[Node, Callable[[], str] | None], str], returned: dict[str, str] | None = None) -> str:
    """What a node returns. `trigger` is given each node whose condition holds, and gives what comes of it: of a leaf it does the action; for
    another it is also given what walks the nodes in it. One of these without a condition is not triggered, it is only gone through. What each node that
    is walked returns is put into `returned` by its path."""
    result = FAILURE
    if nodes.holds(node.condition, situation):
        if node.kind == nodes.LEAF:
            result = trigger(node, None)
        else:
            inside = functools.partial(_walk_inside, node, situation, trigger, returned)
            result = trigger(node, inside) if node.condition else inside()
    if returned is not None:
        returned[node.path] = result
    return result


def _walk_inside(node: Node, situation: dict[str, Any], trigger: Callable[[Node, Callable[[], str] | None], str], returned: dict[str, str] | None) -> str:
    if node.kind == nodes.PARALLEL:
        results = [walk(child, situation, trigger, returned) for child in node.children]
        decides, else_ = (SUCCESS, FAILURE) if node.succeeds == nodes.ONE else (FAILURE, SUCCESS)
        return next((result for result in (decides, RUNNING) if result in results), else_)
    goes_on = FAILURE if node.kind == nodes.SELECTOR else SUCCESS
    for child in node.children:
        if (result := walk(child, situation, trigger, returned)) != goes_on:
            return result
    return goes_on


class _Begins(Exception):
    """A leaf is triggered."""


def begins(node: Node, situation: dict[str, Any], in_progress: Callable[[Node], bool]) -> bool:
    """Whether the walk of a node comes to a leaf that is triggered, so that something is done. `in_progress` says of a leaf that it is not, since what it did before goes on.
    Nothing is done, and nothing changes."""
    def trigger(node: Node, inside: Callable[[], str] | None) -> str:
        if inside is not None:
            return inside()
        if in_progress(node):
            return RUNNING
        raise _Begins

    try:
        walk(node, situation, trigger)
    except _Begins:
        return True
    return False


def in_progress(world: World, agent: WorldObject, node: Node, nothing_came: bool) -> bool:
    """Whether what a leaf did when it was triggered before goes on, so that it is running and is not triggered.

    CHOICE, REPLACEABLE: a leaf that wakes the model is only if nothing came. For what comes several wakes can go on at a time."""
    if node.action["kind"] == nodes.WAKE_MODEL:
        return nothing_came and any(one.object == agent and one.record.program == nodes.WAKE and one.value["node"] == node.path for one in world.unfinished())
    return node.action["kind"] == nodes.CALL and not node.only_writes and call_goes_on(world, agent, node.action)


def call_goes_on(world: World, agent: WorldObject, call: Mapping[str, Any]) -> bool:
    """Whether an execution goes on that the same call of a node began."""
    try:
        called = world.resolve(call["path"], world.location(agent))
    except WorldError:
        return False
    arguments = shortened(call["arguments"])
    return any(one.object == called and (one.record.program, one.record.arguments) == (call["program"], arguments) and isinstance(one.record.cause, Call)
               and (one.record.cause.object, one.record.cause.program) == (agent, nodes.TICK) for one in world.unfinished())


def handler(tree: Tree, situation: dict[str, Any]) -> str | None:
    """Which leaf handles a situation, by its path, None if it comes to the node that handles the rest: the one with which the walk would end if all that
    is done succeeded. Nothing is done, and nothing changes."""
    triggered = [""]  # for a node without a leaf, which there is none of

    def trigger(node: Node, inside: Callable[[], str] | None) -> str:
        if inside is not None:
            return inside()
        triggered.append(node.path)
        return SUCCESS

    return next((triggered[-1] for node in tree.before() if walk(node, situation, trigger) != FAILURE), None)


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

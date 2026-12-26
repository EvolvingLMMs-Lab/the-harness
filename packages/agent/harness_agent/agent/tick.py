"""One tick: the behavior tree is walked once from its root, by the rules of every behavior tree.

A node whose condition does not hold fails. A leaf whose condition holds is triggered: its action is done, and what comes of it is what the
leaf returns. A Selector goes through its nodes in their order and returns what the first returns that does not fail; if all fail, so does
it. A Sequence returns what the first returns that does not succeed; if all succeed, so does it. A Parallel walks all of its nodes: it fails
if one of them does, else it is running if one of them is, and else it succeeds. One that needs only one to succeed does if one does, else it is running if
one of them is, and else it fails.

The Selector that all situations come to is the one that the tree began with (`Tree`): what the others in it do not handle comes to its last node, which
wakes the model. A node handles something that came if the walk of this Selector would end before its last node if nothing else had come (`handler`). What
is not in this Selector handles nothing.

All conditions of a tick are judged by one situation, which is measured when it begins, and with the thresholds as they are then, or as they were for the first tick
for what came by the same change (`executions`). What the tick does to the thresholds, and a node that is added meanwhile, is there for the next change."""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from harness_agent.agent import nodes
from harness_agent.agent.situation import RECEIVED, arrives, came
from harness_agent.world import UnfinishedExecution, World, WorldObject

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
    selector: Node  # the root, or a node of the root

    def each(self) -> Iterator[Node]:
        return self.root.each()

    @property
    def last(self) -> Node:
        """The node that handles what no other does."""
        return self.selector.children[-1]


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
    now = world.time()

    def read(obj: WorldObject, path: str) -> Node:
        node = world.content(obj)
        return Node(path, node["kind"], nodes.up_to(node["condition"], now - node["computed_until"]), node.get("action"),
                    within(obj, path, node.get("children", ())), node.get(nodes.SUCCEEDS))

    def within(obj: WorldObject, path: str, names: Iterable[str]) -> tuple[Node, ...]:
        return tuple(read(world.resolve(name, obj), f"{path}/{name}") for name in names)

    with world.reading():
        own, path = world.content(tree), world.path(tree)
        if "children" not in own:
            [root] = within(tree, path, [name for name, _ in world.components(tree)])
            return Tree(root, root)
        root = Node(path, own["kind"], own["condition"], None, within(tree, path, own["children"]))
        return Tree(root, next(one for one in root.children if one.path == f"{path}/{nodes.FIRST}"))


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


def handler(selector: Node, situation: dict[str, Any]) -> str | None:
    """Which leaf before the last node of the Selector handles a situation, by its path, None if none does: the one with which the walk would end if all that
    is done succeeded. Nothing is done, and nothing changes."""
    triggered = [""]  # for a node without a leaf, which there is none of

    def trigger(node: Node, inside: Callable[[], str] | None) -> str:
        if inside is not None:
            return inside()
        triggered.append(node.path)
        return SUCCESS

    others = replace(selector, children=selector.children[:-1])
    return triggered[-1] if walk(others, situation, trigger) != FAILURE else None


def handled_in(tree: Tree, situation: dict[str, Any], returned: dict[str, str]) -> list[dict[str, Any]]:
    """What of all that came a tick has handled, from what each node `returned`. If the walk came to the last node it is all of it. Else it is what the
    conditions looked at of the node that did not fail, whether its action is over or goes on: the items that they name, or without such a name whatever they hold for.
    If they looked at nothing that came it is all of it."""
    every = came(situation)
    done = next((node for node in tree.selector.children[:-1] if returned.get(node.path, FAILURE) != FAILURE), None)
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

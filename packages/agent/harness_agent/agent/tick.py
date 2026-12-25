"""One tick: the behavior tree is walked once from its root, by the rules of every behavior tree.

A node whose condition does not hold fails. A leaf whose condition holds is triggered: its action is done, and what comes of it is what the
leaf returns. A Selector goes through its nodes in their order and returns what the first returns that does not fail; if all fail, so does
it. A Sequence returns what the first returns that does not succeed; if all succeed, so does it. A Parallel walks all of its nodes: it fails
if one of them does, else it is running if one of them is, and else it succeeds.

All conditions of a tick are judged by one situation, which is measured when it begins, and with the thresholds as they are then. What
the tick does to the thresholds, and a node that is added meanwhile, is there for the next one."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from harness_agent.agent import nodes
from harness_agent.agent.situation import RECEIVED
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

    def each(self) -> Iterator[Node]:
        yield self
        for child in self.children:
            yield from child.each()


@dataclass
class Tick:
    """A tick and what it did. `triggered` has each leaf that was, in this order: `{"node": path, "result": what it returned}`, with the
    `reason` why it failed and the number of the `wake` it began. `records` has the paths of the records of all that was triggered."""

    execution: UnfinishedExecution
    situation: dict[str, Any] | None = None
    triggered: list[dict[str, Any]] = field(default_factory=list)
    records: list[str] = field(default_factory=list)
    result: str | None = None
    over: threading.Event = field(default_factory=threading.Event)

    @property
    def number(self) -> int:
        return self.execution.number

    def told(self) -> dict[str, Any]:
        """The result of the execution. It stays in its record, but of a situation with very many items only the beginning."""
        return {"result": self.result, "triggered": self.triggered, "situation": self.situation}


def read_tree(world: World, tree: WorldObject) -> Node:
    """The nodes as they are now, with their thresholds computed up to now. Reading executes nothing."""
    now = world.time()

    def read(obj: WorldObject, path: str) -> Node:
        node = world.content(obj)
        return Node(path, node["kind"], nodes.up_to(node["condition"], now - node["computed_until"]), node.get("action"),
                    tuple(read(world.resolve(name, obj), f"{path}/{name}") for name in node.get("children", ())))

    [(_, root)] = world.components(tree)
    return read(root, world.path(root))


def signals_asked_for(root: Node) -> list[str]:
    """The paths of the objects whose signals, as received at the current location, a condition of the tree judges."""
    asked = [judgment["item"] for node in root.each() for judgment in node.condition]
    return list(dict.fromkeys(item["object"] for item in asked if item != nodes.CAUSE and item["what"] == RECEIVED))


def walk(node: Node, situation: dict[str, Any], trigger: Callable[[Node, Callable[[], str] | None], str]) -> str:
    """What a node returns. `trigger` is given each node whose condition holds, and gives what comes of it: of a leaf it does the action; for
    another it is also given what walks the nodes in it. One of these without a condition is not triggered, it is only gone through."""
    if not nodes.holds(node.condition, situation):
        return FAILURE
    if node.kind == nodes.LEAF:
        return trigger(node, None)
    return trigger(node, lambda: _walk_inside(node, situation, trigger)) if node.condition else _walk_inside(node, situation, trigger)


def _walk_inside(node: Node, situation: dict[str, Any], trigger: Callable[[Node, Callable[[], str] | None], str]) -> str:
    if node.kind == nodes.PARALLEL:
        results = [walk(child, situation, trigger) for child in node.children]
        return next((result for result in (FAILURE, RUNNING) if result in results), SUCCESS)
    goes_on = FAILURE if node.kind == nodes.SELECTOR else SUCCESS
    for child in node.children:
        if (result := walk(child, situation, trigger)) != goes_on:
            return result
    return goes_on

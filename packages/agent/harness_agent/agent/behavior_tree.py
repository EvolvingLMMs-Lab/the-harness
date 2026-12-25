"""The behavior tree: an object that the Agent contains. It contains one node, the root, and each Selector, Sequence and Parallel contains
its nodes. A node is named by a number that says nothing about the order.

The tree has programs to `add` a node and to `read` the nodes. None removes a node or changes one. How the tree is walked is in `tick`."""

from __future__ import annotations

from collections import deque
from typing import Any

from harness_agent.agent import nodes, thresholds
from harness_agent.app.component import having, native, only, takes

NAME = "behavior_tree"

_NODE = {
    "condition": 'a list of judgments that all have to hold, each {"item", "direction", "threshold"}: the item is "cause", what caused the '
                 'tick, or {"what", "object"} with what "signal received", "signal that arrived", "external event <component>/<kind>", '
                 '"clock event", "clock" or "remaining quota" and the path of the object it is about; the direction is "not below" or "not '
                 'above"; the threshold is a number, from 0 to 100 but for the clock',
    "action": 'of a leaf: {"kind": "call", "path", "program", "arguments"}, {"kind": "wake", "before": [{"path", "program", "arguments"}, '
              '...]} or {"kind": "nothing"}',
    "children": "of the others: the nodes it contains, each with its kind, condition, and action or children",
    "under": "the path of the Selector, Sequence or Parallel to add it to; the root if not given",
    "position": "how many nodes there are to come before it; if not given it is the last, in a Selector before those that wake the model",
}


def content(agent: str) -> dict[str, Any]:
    """The content of the tree, from the id of the Agent."""
    return having(add=(native("Agent.behavior_tree.add"), only(agent)), read=(native("Agent.behavior_tree.read"), only(agent)))


def initial() -> dict[str, Any]:
    """The root at the beginning, with whole nodes as its children: a Selector with one node, which wakes the model for whatever caused
    the tick."""
    threshold = thresholds.initial(None, thresholds.NOT_BELOW)
    writes = [{"path": "/Agent", "program": program, "arguments": {}} for program in ("write_facts", "write_cause")]
    return {"kind": nodes.SELECTOR, "condition": [], "children": [
        {"kind": nodes.LEAF, "condition": [{"item": nodes.CAUSE, "direction": thresholds.NOT_BELOW, "threshold": threshold}],
         "action": {"kind": nodes.WAKE_MODEL, "before": writes}}]}


# Programs of the tree.


@takes({"kind": '"leaf", "Selector", "Sequence" or "Parallel"'}, _NODE)
def _add(me: Any, arguments: dict[str, Any]) -> str:
    """Add a node, with those it contains. Gives its path."""
    given = dict(arguments)
    under, position = given.pop("under", None), given.pop("position", None)
    here = me.path()
    under = f"{here}/{me.components()[0]}" if under is None else me.path(under)
    if under is None or not under.startswith(here + "/"):
        raise ValueError("the behavior tree contains no such node")
    depth = under.count("/") - here.count("/")
    node = nodes.checked(given, me.path, me.path(".."), depth + 1)
    place = me.call(under, "read")
    if place["kind"] == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    waking = [nodes.wakes(me.call(f"{under}/{name}", "read")) for name in place["children"]]
    selects, wakes = place["kind"] == nodes.SELECTOR, nodes.wakes(node)
    if position is None:
        position = waking.index(True) if selects and not wakes and True in waking else len(waking)
    if type(position) is not int or not 0 <= position <= len(waking):
        raise ValueError(f"the position is a number from 0 to {len(waking)}")
    if selects and not nodes.in_order([*waking[:position], wakes, *waking[position:]]):
        raise ValueError(nodes.LAST)
    added = None
    ahead = deque([(under, node, position)])
    while ahead:
        under, node, position = ahead.popleft()
        children = node.get("children", [])
        kept = node | {"children": []} if "children" in node else node
        path = f"{under}/{me.call(under, 'insert', {'content': nodes.content(kept, me.id()), 'position': position})}"
        added = added or path
        ahead += [(path, child, number) for number, child in enumerate(children)]
    return added


@takes(optional={"node": "the path of a node, for only this one and those it contains"})
def _read(me: Any, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """The nodes in the order they are walked, each with its path as `node` and its fields; `children` are names."""
    here = me.path()
    start = me.path(arguments["node"]) if "node" in arguments else f"{here}/{me.components()[0]}"
    if start is None or not start.startswith(here + "/"):
        raise ValueError("the behavior tree contains no such node")
    found, ahead = [], [start]
    while ahead:
        path = ahead.pop()
        node = me.call(path, "read")
        found.append({"node": path} | node)
        ahead += [f"{path}/{name}" for name in reversed(node.get("children", []))]
    return found


# Programs of a node.


def _insert(me: Any, arguments: dict[str, Any]) -> str:
    """Create a node in this one. Gives its name."""
    own = me.content()
    name = str(max(map(int, own["children"]), default=0) + 1)
    children = list(own["children"])
    children.insert(arguments["position"], name)
    me.change(own | {"children": children})
    me.create(name, arguments["content"])
    return name


@takes()
def _read_node(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return nodes.fields(me.content())


NATIVES = {
    "Agent.behavior_tree.add": _add,
    "Agent.behavior_tree.read": _read,
    "Agent.behavior_tree.node.insert": _insert,
    "Agent.behavior_tree.node.read": _read_node,
}

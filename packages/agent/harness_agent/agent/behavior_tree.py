"""The behavior tree: an object that the Agent contains. It contains one node, the root, and each Selector, Sequence and Parallel contains
its nodes. A node is named by a number that says nothing about the order.

The tree has programs to `add` a node and to `read` the nodes; by `plant` the Agent gives a tree without nodes its root, and by `grow` a node is
added at the end of a wake, or one that is there gets another condition in place of that (`growth`). None removes a node. A
node has programs that change its own thresholds, one by which its condition is determined anew and one by which it splits, all steps of the
Agent. How the tree is walked is in `tick`."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from itertools import count
from typing import Any

from harness_agent.agent import nodes, thresholds
from harness_agent.agent.callers import only_in
from harness_agent.app.component import having, native, only, takes
from harness_agent.world import signals

NAME = "behavior_tree"

_NODE = {
    "condition": 'a list of judgments that all have to hold, each {"item", "direction", "threshold"}: the item is "cause", what caused the '
                 'tick, or {"what", "object"} with what "signal received", "signal that arrived", "external event <component>/<kind>", '
                 '"strongest signal received", "clock event", "clock" or "remaining quota" and the path of the object it is about, or {"what", "in"} with '
                 'the path of the object that contains it, and "cause": true if it has to be what caused the tick; the direction is "not below" or "not '
                 'above"; the threshold is a number, from 0 to 100 but for the clock',
    "action": 'of a leaf: {"kind": "call", "path", "program", "arguments"}, {"kind": "wake", "before": [{"path", "program", "arguments"}, '
              '...]} or {"kind": "nothing"}',
    "children": "of the others: the nodes it contains, each with its kind, condition, and action or children",
    "under": "the path of the Selector, Sequence or Parallel to add it to; the root if not given",
    "position": "how many nodes there are to come before it; if not given it is the last, but in a Selector whose last node wakes the model it is "
                "before that one, and before all that do so if it does not",
}


def content(agent: str) -> dict[str, Any]:
    """The content of the tree, from the id of the Agent."""
    return having(add=(native("Agent.behavior_tree.add"), only(agent)), read=(native("Agent.behavior_tree.read"), only(agent)),
                  grow=(native("Agent.behavior_tree.grow"), only(agent)), plant=(native("Agent.behavior_tree.plant"), only(agent)))


def initial(drawn: Callable[[str], float], record: str | None = None) -> dict[str, Any]:
    """The root at the beginning, with whole nodes as its children: a Selector with one node, which wakes the model for whatever caused the
    tick. `drawn` gives the number of the world for a name. If there is a `record` at the beginning, given by its path, the node writes that
    to the context too."""
    threshold = thresholds.initial(None, thresholds.NOT_BELOW, drawn(f"{NAME}/1/1"))
    calls = [("write_facts", {}), *([] if record is None else [("write_record", {"record": record})]), ("write_cause", {})]
    writes = with_every_step([{"path": "/Agent", "program": program, "arguments": arguments} for program, arguments in calls])
    return {"kind": nodes.SELECTOR, "condition": [], "children": [
        {"kind": nodes.LEAF, "condition": [{"item": nodes.CAUSE, "direction": thresholds.NOT_BELOW, "threshold": threshold}],
         "action": {"kind": nodes.WAKE_MODEL, "before": writes}}]}


STEPS = ("write_programs", "write_container", "write_records", "write_wakes")  # what the first node calls just before `write_cause`


def with_every_step(before: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """What a node calls before it wakes the model, with all the `STEPS` there are now. None if it has them, or does not write to the context as the
    first node does."""
    programs = [call["program"] for call in before]
    if set(STEPS) <= set(programs) or "write_cause" not in programs:
        return None
    others = [call for call in before if call["program"] not in STEPS]
    place = [call["program"] for call in others].index("write_cause")
    return [*others[:place], *({"path": "/Agent", "program": program, "arguments": {}} for program in STEPS), *others[place:]]


def begun_anew(condition: list[dict[str, Any]], drawn: Callable[[int], float]) -> list[dict[str, Any]] | None:
    """A condition with the judgments of whatever came as they would begin now. None if each of them holds for the weakest there can be, which
    is what a node that the tree began with is there for. `drawn` gives the number of the world for the place of a judgment."""
    def is_low(judgment: dict[str, Any]) -> bool:
        return judgment["item"] != nodes.CAUSE or thresholds.holds(judgment["threshold"], *nodes.kind_of(judgment), signals.LEAST_RECEIVED)

    if all(map(is_low, condition)):
        return None
    return [judgment if is_low(judgment) else judgment | {"threshold": thresholds.initial(*nodes.kind_of(judgment), drawn(place))}
            for place, judgment in enumerate(condition)]


# Programs of the tree.


def _plant(me: Any, arguments: dict[str, Any]) -> None:
    """Create the root with the nodes there are at the beginning (`initial`)."""
    if me.components():
        raise ValueError("the behavior tree has a root")
    root = initial(me.drawn, arguments.get("record"))
    me.create("1", nodes.content(root | {"children": []}, me.id(), me.id(".."), me.time()))
    for number, child in enumerate(root["children"]):
        _put_in(me, f"{me.path()}/1", child, number)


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
    number, numbers = me.execution()["number"], count()
    node = nodes.checked(given, me.path, me.path(".."), lambda: me.drawn(f"{number} {next(numbers)}"), depth + 1)
    place = me.call(under, "read")
    if place["kind"] == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    children = [me.call(f"{under}/{name}", "read") for name in place["children"]]
    selects = place["kind"] == nodes.SELECTOR
    if position is None:
        position = before_the_last(children, node) if selects else len(children)
    if type(position) is not int or not 0 <= position <= len(children):
        raise ValueError(f"the position is a number from 0 to {len(children)}")
    # The two parts of a split have their own order (`growth`), and a Selector that has it already keeps it.
    in_order = not nodes.in_order(children) or nodes.in_order([*children[:position], node, *children[position:]])
    if selects and not (in_order and (position < len(children) or not nodes.wakes(children[-1]))):
        raise ValueError(nodes.LAST)
    return _put_in(me, under, node, position)


def _put_in(me: Any, under: str, node: dict[str, Any], position: int) -> str:
    """Create a node, with those it contains, in the one at a path. Gives its path."""
    added = None
    ahead = deque([(under, node, position)])
    while ahead:
        under, node, position = ahead.popleft()
        children = node.get("children", [])
        kept = node | {"children": []} if "children" in node else node
        path = _insert_in(me, under, kept, position)
        added = added or path
        ahead += [(path, child, number) for number, child in enumerate(children)]
    return added


def before_the_last(children: list[dict[str, Any]], node: dict[str, Any]) -> int:
    """Where in a Selector a node comes, if nothing else is said: the last node that wakes the model stays the last, and a node that does not
    wake it comes before all that do."""
    waking = [nodes.wakes(child) for child in children]
    if not waking or not waking[-1]:
        return len(waking)
    return len(waking) - 1 if nodes.wakes(node) else waking.index(True)


def _insert_in(me: Any, under: str, node: dict[str, Any], position: int) -> str:
    content = nodes.content(node, me.id(), me.id(".."), me.time())
    return f"{under}/{me.call(under, 'insert', {'content': content, 'position': position})}"


def _grow(me: Any, arguments: dict[str, Any]) -> str | None:
    """Add a leaf to the root before the last node, and give its path. `beside` has the names of the nodes there were when it was found that
    none handles the situation. If there are others now, this adds nothing and gives None."""
    only_in(me, me.id(".."), nodes.CONCLUDE)
    root = me.components()[0]
    names = me.call(root, "read")["children"]
    if names != arguments["beside"]:
        return None
    children = [me.call(f"{root}/{name}", "read") for name in names]
    return _insert_in(me, me.path(root), arguments["node"], before_the_last(children, arguments["node"]))


@takes(optional={"node": "the path of a node, for only this one and those it contains"})
def _read(me: Any, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """The nodes in the order they are walked, each with its path as `node` and its fields; `children` are names. The conditions are as they are
    now: they change by themselves."""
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
    if own["kind"] == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    name = str(max(map(int, own["children"]), default=0) + 1)
    children = list(own["children"])
    children.insert(arguments["position"], name)
    me.change(own | {"children": children})
    me.create(name, arguments["content"])
    return name


@takes()
def _read_node(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    own = me.content()
    return nodes.fields(own | {"condition": nodes.up_to(own["condition"], me.time() - own["computed_until"])})


def _agent(me: Any) -> str:
    """The id of the Agent that contains this node. It is an object of the top level."""
    return me.id("/" + me.path().split("/")[1])


def _change_thresholds(me: Any, change: Callable[..., Any]) -> list[dict[str, Any]]:
    """Have an operation of `thresholds` applied to each threshold of this node, after they are computed up to now. Reading, computing and
    writing are one step. Gives the condition as it was."""
    own, now = me.content(), me.time()
    before = nodes.up_to(own["condition"], now - own["computed_until"])
    condition = [judgment | {"threshold": change(judgment["threshold"], *nodes.kind_of(judgment))} for judgment in before]
    me.change(own | {"condition": condition, "computed_until": max(now, own["computed_until"])})
    return before


def _trigger(me: Any, _arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """This node is triggered. Gives its condition as it was then. By the argument, the path of the `record`, the records of this node are
    found (`memory`)."""
    only_in(me, _agent(me), nodes.TRIGGER)
    return _change_thresholds(me, thresholds.triggered)


def _settle(me: Any, arguments: dict[str, Any]) -> None:
    """A wake that this node began has ended, and the model was `due` to be woken or was not."""
    only_in(me, _agent(me), nodes.CONCLUDE)
    _change_thresholds(me, lambda threshold, what, direction: thresholds.after_wake(threshold, what, direction, arguments["due"]))


def _determine(me: Any, arguments: dict[str, Any]) -> None:
    """The `condition` of this leaf is determined anew, as it no longer held for what is recorded, or for the situation of a wake that ends."""
    only_in(me, _agent(me), nodes.DETERMINE, nodes.CONCLUDE)
    own = me.content()
    if "before" in arguments:  # what it calls before it wakes the model, in a world that began with an earlier version
        if nodes.wakes(own):
            me.change(own | {"action": own["action"] | {"before": arguments["before"]}})
        return
    if own["kind"] == nodes.LEAF:
        me.change(own | {"condition": arguments["condition"], "computed_until": max(me.time(), own["computed_until"])})


def _split(me: Any, arguments: dict[str, Any]) -> None:
    """This leaf becomes a Selector that contains the given leaves, two of them, in its place and with its path."""
    only_in(me, _agent(me), nodes.SPLIT)
    own = me.content()
    if own["kind"] != nodes.LEAF:
        return
    kept = {"programs": own["programs"], "permissions": own["permissions"], "computed_until": max(me.time(), own["computed_until"])}
    children = {str(number): child for number, child in enumerate(arguments["children"], 1)}
    me.change({name: value for name, value in own.items() if name != "action"} | {"kind": nodes.SELECTOR, "condition": [], "children": list(children)})
    for name, child in children.items():
        me.create(name, child | kept)


NATIVES = {
    "Agent.behavior_tree.add": _add,
    "Agent.behavior_tree.read": _read,
    "Agent.behavior_tree.grow": _grow,
    "Agent.behavior_tree.plant": _plant,
    "Agent.behavior_tree.node.insert": _insert,
    "Agent.behavior_tree.node.read": _read_node,
    "Agent.behavior_tree.node.trigger": _trigger,
    "Agent.behavior_tree.node.settle": _settle,
    "Agent.behavior_tree.node.determine": _determine,
    "Agent.behavior_tree.node.split": _split,
}

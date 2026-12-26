"""The behavior tree: an object that the Agent contains. It contains the Selector that all situations come to (`tick.Tree`), and each Selector, Sequence and
Parallel contains its nodes. A node is named by a number that says nothing about the order.

If the Agent had a record at the beginning there is another node that writes it to the context in every tick, and as every node it has a threshold that changes.
Then the behavior tree itself is the root, a Parallel of this node and the Selector, and has the fields of one in its content. CHOICE, REPLACEABLE: that it is
the behavior tree itself. So the Selector has the same path in every world, also in one that began before there was this node, and its nodes stay the
same objects, which the records name.

A node that wakes the model and grew is a Sequence of two (`group`): a Parallel with a node for each thing that came, which writes what is of that, and then a
node that writes the rest and wakes the model.

The tree has programs to `add` a node and to `read` the nodes; by `plant` the Agent gives a tree its first nodes, and by `grow` nodes are
added at the end of a wake, or where one was split (`growth`). None removes a node: what a node contained that was split stays in it, as the records name it,
but is not among its `children` and is not walked any more. A node has programs that change its own thresholds, one by which its condition is determined anew and one by which it splits, all steps of the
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
    "condition": 'a list of judgments that all have to hold, each {"item", "direction", "threshold"}: the item is "cause", whatever caused the '
                 'tick, or {"what", "object"} with what "signal received", "signal that arrived", "external event <component>/<kind>", '
                 '"strongest signal received", "clock event", "clock" or "remaining quota" and the path of the object it is about, or {"what", "in"} with '
                 'the path of the object that contains it, or {"any": [...]} for any of several of these; the direction is "not below" or "not '
                 'above"; the threshold is a number, from 0 to 100 but for the clock',
    "action": 'of a leaf: {"kind": "call", "path", "program", "arguments"}, {"kind": "wake", "before": [{"path", "program", "arguments"}, '
              '...]} or {"kind": "nothing"}',
    "children": "of the others: the nodes it contains, each with its kind, condition, and action or children",
    "succeeds": 'of a Parallel: "one" if it succeeds when one of its nodes does; when all do if not given',
    "under": "the path of the Selector, Sequence or Parallel to add it to; if not given the Selector whose last node handles what no other does",
    "position": "how many nodes there are to come before it; if not given it is the last, but in a Selector whose last node wakes the model it is "
                "before that one, and before all that do so if it does not",
}


def content(agent: str) -> dict[str, Any]:
    """The content of the tree, from the id of the Agent."""
    return having(add=(native("Agent.behavior_tree.add"), only(agent)), read=(native("Agent.behavior_tree.read"), only(agent)),
                  grow=(native("Agent.behavior_tree.grow"), only(agent)), plant=(native("Agent.behavior_tree.plant"), only(agent)))


def initial(drawn: Callable[[str], float]) -> dict[str, Any]:
    """The Selector at the beginning, with whole nodes as its children: one node, which wakes the model for whatever came and no other node handles, and
    writes all there is to the context. `drawn` gives the number of the world for a name."""
    writes = with_every_step([_call("write_facts"), _call("write_cause")])
    return {"kind": nodes.SELECTOR, "condition": [], "children": [
        {"kind": nodes.LEAF, "condition": [_whatever_came(drawn(f"{NAME}/1/1"))], "action": {"kind": nodes.WAKE_MODEL, "before": writes}}]}


def writer_of(record: str, drawn: Callable[[str], float]) -> dict[str, Any]:
    """The node that writes a record to the context of every wake, given by its path."""
    return {"kind": nodes.LEAF, "condition": [_whatever_came(drawn(f"{NAME}/2"))], "action": {"kind": nodes.CALL} | _call("write_record", record=record)}


def _whatever_came(draw: float) -> dict[str, Any]:
    return {"item": nodes.CAUSE, "direction": thresholds.NOT_BELOW, "threshold": thresholds.initial(None, thresholds.NOT_BELOW, draw)}


def _call(program: str, **arguments: Any) -> dict[str, Any]:
    return {"path": nodes.AGENT, "program": program, "arguments": arguments}


def group(writers: list[list[dict[str, Any]]], waking: list[dict[str, Any]], last: list[dict[str, Any]], condition: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A node that wakes the model for some things that can come. `writers` are the conditions of the nodes that write what is of each, the first judgment of one
    names it; `waking` is that of the node that then wakes the model, and that writes of what the `last` node of the tree writes the rest."""
    writes = [{"kind": nodes.LEAF, "condition": one, "action": {"kind": nodes.CALL} | _call("write_came", **one[0]["item"])} for one in writers]
    before = [call | ({"arguments": {"came": False}} if call["program"] == "write_programs" else {}) for call in last if call["program"] not in OF_WHAT_CAME]
    return {"kind": nodes.SEQUENCE, "condition": condition or [], "children": [
        {"kind": nodes.PARALLEL, "condition": [], nodes.SUCCEEDS: nodes.ONE, "children": writes},
        {"kind": nodes.LEAF, "condition": waking, "action": {"kind": nodes.WAKE_MODEL, "before": before}}]}


OF_WHAT_CAME = ("write_container", "write_cause")  # what `write_came` does for one thing, besides the programs of that
STEPS = ("write_programs", "write_container", "write_records", "write_wakes")  # what the first node calls just before `write_cause`


def with_every_step(before: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """What a node calls before it wakes the model, with all the `STEPS` there are now. None if it has them, or does not write to the context as the
    first node does."""
    programs = [call["program"] for call in before]
    if set(STEPS) <= set(programs) or "write_cause" not in programs:
        return None
    others = [call for call in before if call["program"] not in STEPS]
    place = [call["program"] for call in others].index("write_cause")
    return [*others[:place], *map(_call, STEPS), *others[place:]]


def condition_as_now(condition: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The condition of a node of an earlier version as it is now, None if it is so already. There a judgment could say of an item that it had to be the only one
    that caused the tick. Now all that came did."""
    if not any("cause" in judgment["item"] for judgment in condition if judgment["item"] != nodes.CAUSE):
        return None
    return [judgment if judgment["item"] == nodes.CAUSE else judgment | {"item": {name: value for name, value in judgment["item"].items() if name != "cause"}}
            for judgment in condition]


def before_as_now(before: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """What a node that the tree began with or that grew calls before it wakes the model, as it is now: with every step, and without the record that now a node of its
    own writes. None if it is so already."""
    now = [call for call in with_every_step(before) or before if call["program"] != "write_record"]
    return None if now == before else now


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
    """Create the nodes there are at the beginning: the Selector (`initial`), and if there is a `record` the node that writes it (`writer_of`), also in a tree of an
    earlier version, in which that was a step of others."""
    own, record = me.content(), arguments.get("record")
    if "children" in own or me.components() and record is None:
        raise ValueError("the behavior tree has these nodes")
    if not me.components():
        first = initial(me.drawn)
        me.create(nodes.FIRST, nodes.content(first | {"children": []}, me.id(), me.id(".."), me.time()))
        for number, child in enumerate(first["children"]):
            _put_in(me, f"{me.path()}/{nodes.FIRST}", child, number)
    if record is not None:
        me.change(own | {"kind": nodes.PARALLEL, "condition": [], "children": [nodes.FIRST]})
        _put_in(me, me.path(), writer_of(record, me.drawn), 0)


@takes({"kind": '"leaf", "Selector", "Sequence" or "Parallel"'}, _NODE)
def _add(me: Any, arguments: dict[str, Any]) -> str:
    """Add a node, with those it contains. Gives its path."""
    given = dict(arguments)
    under, position = given.pop("under", None), given.pop("position", None)
    here = me.path()
    under = f"{here}/{nodes.FIRST}" if under is None else me.path(under)
    if under is None or not (under.startswith(here + "/") or under == here and "children" in me.content()):
        raise ValueError("the behavior tree contains no such node")
    depth = under.count("/") - here.count("/")
    number, numbers = me.execution()["number"], count()
    node = nodes.checked(given, me.path, me.path(".."), lambda: me.drawn(f"{number} {next(numbers)}"), depth + 1)
    place = _fields_of(me, under)
    if place["kind"] == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    children = [me.call(f"{under}/{name}", "read") for name in place["children"]]
    selects = place["kind"] == nodes.SELECTOR
    if position is None:
        position = before_the_last([_wakes(me, f"{under}/{name}", child) for name, child in zip(place["children"], children)], nodes.wakes(node)) \
            if selects else len(children)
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


def _fields_of(me: Any, path: str) -> dict[str, Any]:
    """The fields of a node, also of the root if that is the behavior tree itself."""
    return nodes.fields(me.content()) if path == me.path() else me.call(path, "read")


def _wakes(me: Any, path: str, node: dict[str, Any]) -> bool:
    """Whether a node, or one that it contains, wakes the model."""
    return nodes.wakes(node) or any(_wakes(me, f"{path}/{name}", me.reads(f"{path}/{name}", "read")) for name in node.get("children", ()))


def before_the_last(waking: list[bool], wakes: bool) -> int:
    """Where in a Selector a node comes, if nothing else is said: the last node that wakes the model stays the last, and a node that does not
    wake it comes before all that do. `waking` says of each node there is whether it does, or a node in it."""
    if not waking or not waking[-1]:
        return len(waking)
    return len(waking) - 1 if wakes else waking.index(True)


def _insert_in(me: Any, under: str, node: dict[str, Any], position: int) -> str:
    given = {"content": nodes.content(node, me.id(), me.id(".."), me.time()), "position": position}
    return f"{under}/{_insert(me, given) if under == me.path() else me.call(under, 'insert', given)}"


def _grow(me: Any, arguments: dict[str, Any]) -> list[str]:
    """Add `nodes`, each {"node", "position"}, to the Selector, or `under` the node that was split into them. Gives their paths."""
    only_in(me, me.id(".."), nodes.CONCLUDE, nodes.SPLIT)
    under = arguments.get("under", f"{me.path()}/{nodes.FIRST}")
    return [_put_in(me, under, one["node"], one["position"]) for one in arguments["nodes"]]


@takes(optional={"node": "the path of a node, for only this one and those it contains"})
def _read(me: Any, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """The nodes in the order they are walked, each with its path as `node` and its fields; `children` are names. The conditions are as they are
    now: they change by themselves."""
    here = me.path()
    start = me.path(arguments["node"]) if "node" in arguments else here if "children" in me.content() else f"{here}/{nodes.FIRST}"
    if start is None or not (start.startswith(here + "/") or start == here and "children" in me.content()):
        raise ValueError("the behavior tree contains no such node")
    found, ahead = [], [start]
    while ahead:
        path = ahead.pop()
        node = _fields_of(me, path)
        found.append({"node": path} | node)
        ahead += [f"{path}/{name}" for name in reversed(node.get("children", []))]
    return found


# Programs of a node.


def _insert(me: Any, arguments: dict[str, Any]) -> str:
    """Create a node in this one. Gives its name."""
    own = me.content()
    if own["kind"] == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    name = str(max(map(int, me.components()), default=0) + 1)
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
    """The `condition` of this node is determined anew, as it no longer held for what is recorded, or for the situation of a wake that ends."""
    only_in(me, _agent(me), nodes.DETERMINE, nodes.CONCLUDE)
    own = me.content()
    if "before" in arguments:  # what it calls before it wakes the model, in a world that began with an earlier version
        if nodes.wakes(own):
            me.change(own | {"action": own["action"] | {"before": arguments["before"]}})
        return
    me.change(own | {"condition": arguments["condition"], "computed_until": max(me.time(), own["computed_until"])})


def _split(me: Any, _arguments: dict[str, Any]) -> None:
    """This node becomes a Selector in its place and with its path. It is without nodes until the parts that it is split into are added (`grow`)."""
    only_in(me, _agent(me), nodes.SPLIT)
    own = {name: value for name, value in me.content().items() if name not in ("action", nodes.SUCCEEDS)}
    me.change(own | {"kind": nodes.SELECTOR, "condition": [], "children": [], "computed_until": max(me.time(), own["computed_until"])})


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

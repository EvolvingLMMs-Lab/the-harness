"""The nodes of the behavior tree: what one is, and what a new one has to be like.

There is one kind of object. Its content says how it is walked, `kind`: a `LEAF` has a `condition` and an `action`; a Selector, a
Sequence and a Parallel have `children`, the names of the nodes they contain in the order they are walked, and can have a `condition`.
There is nothing else in it but its programs. In particular no number of a node changes.

A condition is a list of judgments, and holds if each of them does. A judgment is `{"item": item, "direction": direction, "threshold":
threshold}`: the item is on the blackboard, and its value is `NOT_BELOW` or `NOT_ABOVE` the threshold (`thresholds`). `item` names it,
`{"what": what, "object": path}`, without an object for whatever object it is about, or is `CAUSE`, the item that caused the tick. If the
item is not on the blackboard, the judgment does not hold, whatever the threshold.

An action is one of three: `{"kind": "call", "path", "program", "arguments"}` calls a program; `{"kind": "wake", "before": [{"path",
"program", "arguments"}, ...]}` calls programs one after another and then wakes the model; `{"kind": "nothing"}`. The calls before a wake
are where a node writes to the context (`context`): CHOICE, REPLACEABLE, a Sequence of several nodes could do the same. What is
written in an action that then does not wake the model is dropped with the end of that action.

A path in an action that does not begin with `/` goes from the current location of the Agent."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from harness_agent.agent import situation, thresholds
from harness_agent.app.component import ANYONE, having, native, only

LEAF = "leaf"
SELECTOR = "Selector"
SEQUENCE = "Sequence"
PARALLEL = "Parallel"
COMPOSITES = (SELECTOR, SEQUENCE, PARALLEL)

CALL = "call"
WAKE_MODEL = "wake"
NOTHING = "nothing"

CAUSE = "cause"

# Programs of the Agent that are steps of a tick. The walk calls them itself, and no action names them.
MEASURE = "measure"
WAKE = "wake"
STEPS = (MEASURE, WAKE)

DEPTH = 64  # nodes inside one another


def content(node: dict[str, Any], tree: str) -> dict[str, Any]:
    """The content of a node object from its fields, and the id of the behavior tree."""
    programs = {"read": (native("Agent.behavior_tree.node.read"), ANYONE)}
    if node["kind"] != LEAF:
        programs["insert"] = native("Agent.behavior_tree.node.insert"), only(tree)
    return node | having(**programs)


def fields(content: dict[str, Any]) -> dict[str, Any]:
    return {name: content[name] for name in ("kind", "condition", "action", "children") if name in content}


def wakes(node: dict[str, Any]) -> bool:
    return node["kind"] == LEAF and node["action"]["kind"] == WAKE_MODEL


def in_order(waking: Iterable[bool]) -> bool:
    """Whether the nodes of a Selector, each given as whether it wakes the model, are in an order in which that is left to the last: one
    that wakes it handles only what no other does."""
    waking = list(waking)
    return waking == sorted(waking)


def holds(condition: list[dict[str, Any]], now: dict[str, Any]) -> bool:
    """Whether a condition holds in a situation."""
    return all(any(thresholds.holds(judgment["threshold"], judgment["direction"], one["value"], one["what"])
                   for one in _asked(judgment["item"], now)) for judgment in condition)


def _asked(item: Any, now: dict[str, Any]) -> list[dict[str, Any]]:
    return [situation.cause(now)] if item == CAUSE else situation.found(now, item["what"], item["object"])


# A node that is to be added.


def checked(given: Any, path: Callable[[str], str | None], agent: str, depth: int = 1) -> dict[str, Any]:
    """The fields of a new node as they are kept, with whole nodes as its `children`. `path` gives the path from the top level of what a
    path names, None if there is nothing, and `agent` is the path of the Agent."""
    if depth > DEPTH:
        raise ValueError(f"more than {DEPTH} nodes inside one another")
    kind = given.get("kind") if isinstance(given, dict) else None
    if kind != LEAF and kind not in COMPOSITES:
        raise ValueError(f"the kind of a node is {LEAF}, {', '.join(COMPOSITES)}, not {kind!r}")
    _only(given, {"kind", "condition", "action" if kind == LEAF else "children"}, "a node of this kind")
    condition = given.get("condition", [])
    if not isinstance(condition, list) or kind == LEAF and not condition:
        raise ValueError("a condition is a list of judgments, and that of a leaf has one at least")
    node = {"kind": kind, "condition": [_judgment(one, path) for one in condition]}
    if kind == LEAF:
        return node | {"action": _action(given.get("action"), path, agent)}
    children = given.get("children")
    if not isinstance(children, list) or not children:
        raise ValueError(f"a {kind} is added with the nodes it contains, one at least")
    children = [checked(one, path, agent, depth + 1) for one in children]
    if kind == SELECTOR and not in_order(map(wakes, children)):
        raise ValueError(LAST)
    return node | {"children": children}


LAST = "in a Selector a node that wakes the model has none to the right of it that does not"


def _judgment(given: Any, path: Callable[[str], str | None]) -> dict[str, Any]:
    _only(given, {"item", "direction", "threshold"}, "a judgment")
    item, direction = given.get("item"), given.get("direction")
    if direction not in thresholds.DIRECTIONS:
        raise ValueError(f"a direction is {' or '.join(map(repr, thresholds.DIRECTIONS))}, not {direction!r}")
    if item != CAUSE:
        _only(item, {"what", "object"}, "an item")
        what, object = item.get("what"), item.get("object")
        if not situation.known(what):
            raise ValueError(f"nothing on the blackboard is {what!r}")
        if object is not None:
            if what in situation.WITHOUT_OBJECT:
                raise ValueError(f"the {what} is about no object")
            if not isinstance(object, str) or not object.startswith("/"):
                raise ValueError("an object is named by its path from the top level")
            object = path(object) or object
        elif what == situation.RECEIVED:
            raise ValueError("which object the signal is of has to be said")
        item = {"what": what, "object": object}
    threshold = thresholds.initial(None if item == CAUSE else item["what"], direction, given.get("threshold"))
    return {"item": item, "direction": direction, "threshold": threshold}


def _action(given: Any, path: Callable[[str], str | None], agent: str) -> dict[str, Any]:
    kind = given.get("kind") if isinstance(given, dict) else None
    if kind == CALL:
        return {"kind": CALL} | _call({name: value for name, value in given.items() if name != "kind"}, path, agent)
    if kind == WAKE_MODEL:
        _only(given, {"kind", "before"}, "an action that wakes the model")
        before = given.get("before", [])
        if not isinstance(before, list):
            raise ValueError("what is called before the model is woken is a list of calls")
        return {"kind": WAKE_MODEL, "before": [_call(one, path, agent) for one in before]}
    if kind == NOTHING:
        _only(given, {"kind"}, "an action that does nothing")
        return {"kind": NOTHING}
    raise ValueError(f"the kind of an action is {CALL}, {WAKE_MODEL} or {NOTHING}, not {kind!r}")


def _call(given: Any, path: Callable[[str], str | None], agent: str) -> dict[str, Any]:
    _only(given, {"path", "program", "arguments"}, "a call")
    arguments = given.get("arguments", {})
    if not isinstance(given.get("path"), str) or not given["path"] or not isinstance(given.get("program"), str) \
            or not isinstance(arguments, dict):
        raise ValueError("a call has a `path`, the name of a `program`, and `arguments` by their names")
    if given["program"] in STEPS and given["path"].startswith("/") and path(given["path"]) == agent:
        raise ValueError(f"{given['program']!r} of the Agent is no action")
    return {"path": given["path"], "program": given["program"], "arguments": arguments}


def _only(given: Any, names: set[str], what: str) -> None:
    if not isinstance(given, dict) or not set(given) <= names:
        unknown = f", not {', '.join(sorted(map(str, set(given) - names)))}" if isinstance(given, dict) else ""
        raise ValueError(f"{what} has the fields {', '.join(sorted(names))}{unknown}")

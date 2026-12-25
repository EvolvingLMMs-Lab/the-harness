"""The nodes of the behavior tree: what one is, and what a new one has to be like.

There is one kind of object. Its content says how it is walked, `kind`: a `LEAF` has a `condition` and an `action`; a Selector, a
Sequence and a Parallel have `children`, the names of the nodes they contain in the order they are walked, and can have a `condition`.
Besides its programs there is one more field in it, `computed_until`: the time up to which its thresholds have been computed. What the time
since then does to them is computed whenever they are needed (`up_to`), and is written when they change for another reason. What changes in a
leaf is its condition, with that time, each time by a program of its own; and it can become a Selector (`split`).

A condition is a list of judgments, and holds if each of them does. A judgment is `{"item": item, "direction": direction, "threshold":
threshold}`: the item is on the blackboard, and its value is `NOT_BELOW` or `NOT_ABOVE` the threshold (`thresholds`). `item` names it,
`{"what": what, "object": path}`, without an object for whatever object it is about, or `{"what": what, "in": path}`, for any object that the
one at the path contains. With `"cause": true` it is that item only if it caused the tick. `CAUSE` in place of all this is whatever caused the
tick. If the item is not on the blackboard, the judgment does not hold, whatever the threshold.

An action is one of three: `{"kind": "call", "path", "program", "arguments"}` calls a program; `{"kind": "wake", "before": [{"path",
"program", "arguments"}, ...]}` calls programs one after another and then wakes the model; `{"kind": "nothing"}`. The calls before a wake
are where a node writes to the context (`context`): CHOICE, REPLACEABLE, a Sequence of several nodes does the same, as what is written stays until
the end of the tick and is there for a node that wakes the model later in it. If none does, it is dropped then.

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

# Programs of the Agent that are steps of a tick or of a wake. They are called by the code that carries these out, and neither an action
# nor the model can call them.
MEASURE = "measure"
TRIGGER = "trigger"
WAKE = "wake"
CONCLUDE = "conclude"
DETERMINE = "determine"
SPLIT = "split"
STEPS = (MEASURE, TRIGGER, WAKE, CONCLUDE, DETERMINE, SPLIT)

DEPTH = 64  # nodes inside one another


def content(node: dict[str, Any], tree: str, agent: str, time: float) -> dict[str, Any]:
    """The content of a node object from its fields, the ids of the behavior tree and of the Agent, and the time it is created."""
    who = {"read": ANYONE, "insert": only(tree)} | dict.fromkeys(("trigger", "settle", "determine", "split"), only(agent))
    return node | {"computed_until": time} | having(**{name: (native(f"Agent.behavior_tree.node.{name}"), may) for name, may in who.items()})


def fields(content: dict[str, Any]) -> dict[str, Any]:
    return {name: content[name] for name in ("kind", "condition", "action", "children") if name in content}


def wakes(node: dict[str, Any]) -> bool:
    return node["kind"] == LEAF and node["action"]["kind"] == WAKE_MODEL


def in_order(children: Iterable[dict[str, Any]]) -> bool:
    """Whether the leaves of a Selector are in an order in which waking the model is left to the last: one that does handles only what no
    other does. What a Selector, a Sequence or a Parallel among them does is not looked at."""
    waking = [wakes(child) for child in children if child["kind"] == LEAF]
    return waking == sorted(waking)


def kind_of(judgment: dict[str, Any]) -> tuple[str | None, str]:
    """What the operations on its threshold have to know: what the value is of, None for whatever caused the tick, and the direction."""
    return None if judgment["item"] == CAUSE else judgment["item"]["what"], judgment["direction"]


def up_to(condition: list[dict[str, Any]], seconds: float) -> list[dict[str, Any]]:
    """A condition as it is so many seconds after its thresholds were computed."""
    if seconds <= 0:
        return condition
    return [judgment | {"threshold": thresholds.passed(judgment["threshold"], *kind_of(judgment), seconds)} for judgment in condition]


def holds(condition: list[dict[str, Any]], now: dict[str, Any]) -> bool:
    """Whether a condition holds in a situation."""
    return all(value_that_holds(judgment, now) is not None for judgment in condition)


def value_that_holds(judgment: dict[str, Any], now: dict[str, Any]) -> float | None:
    """The first value in a situation for which a judgment holds, None if it does not hold."""
    return next((one["value"] for one in asked(judgment["item"], now) if thresholds.holds(judgment["threshold"], *kind_of(judgment), one["value"])), None)


def asked(item: Any, now: dict[str, Any]) -> list[dict[str, Any]]:
    """The items of a situation that the item of a judgment names."""
    if item == CAUSE:
        return [situation.cause(now)]
    return situation.found(now, item["what"], item.get("object"), item.get("in"), item.get("cause", False))


# A node that is to be added.


def checked(given: Any, path: Callable[[str], str | None], agent: str, draw: Callable[[], float], depth: int = 1) -> dict[str, Any]:
    """The fields of a new node as they are kept, with whole nodes as its `children`. `path` gives the path from the top level of what a
    path names, None if there is nothing, `agent` is the path of the Agent, and `draw` gives another number of the world each time."""
    if depth > DEPTH:
        raise ValueError(f"more than {DEPTH} nodes inside one another")
    kind = given.get("kind") if isinstance(given, dict) else None
    if kind != LEAF and kind not in COMPOSITES:
        raise ValueError(f"the kind of a node is {LEAF}, {', '.join(COMPOSITES)}, not {kind!r}")
    _only(given, {"kind", "condition", "action" if kind == LEAF else "children"}, "a node of this kind")
    condition = given.get("condition", [])
    if not isinstance(condition, list) or kind == LEAF and not condition:
        raise ValueError("a condition is a list of judgments, and that of a leaf has one at least")
    node = {"kind": kind, "condition": [_judgment(one, path, draw) for one in condition]}
    if kind == LEAF:
        return node | {"action": _action(given.get("action"), path, agent)}
    children = given.get("children")
    if not isinstance(children, list) or not children:
        raise ValueError(f"a {kind} is added with the nodes it contains, one at least")
    children = [checked(one, path, agent, draw, depth + 1) for one in children]
    if kind == SELECTOR and not in_order(children):
        raise ValueError(LAST)
    return node | {"children": children}


LAST = "in a Selector a node that wakes the model has none to the right of it that does not"


def _judgment(given: Any, path: Callable[[str], str | None], draw: Callable[[], float]) -> dict[str, Any]:
    _only(given, {"item", "direction", "threshold"}, "a judgment")
    item, direction = given.get("item"), given.get("direction")
    if direction not in thresholds.DIRECTIONS:
        raise ValueError(f"a direction is {' or '.join(map(repr, thresholds.DIRECTIONS))}, not {direction!r}")
    if item != CAUSE:
        _only(item, {"what", "object", "in", "cause"}, "an item")
        what, field, caused = item.get("what"), "in" if item.get("in") is not None else "object", item.get("cause", False)
        object = item.get(field)
        if field == "in" and item.get("object") is not None or type(caused) is not bool:
            raise ValueError("an item is about an `object` or about what is `in` one, and `cause` is true or false")
        if not situation.known(what):
            raise ValueError(f"nothing on the blackboard is {what!r}")
        if object is not None:
            if what in situation.WITHOUT_OBJECT:
                raise ValueError(f"the {what} is about no object")
            if not isinstance(object, str) or not object.startswith("/"):
                raise ValueError("an object is named by its path from the top level")
            object = path(object) or object
        if what == situation.RECEIVED and (object is None or field == "in"):
            raise ValueError("which object the signal is of has to be said")
        item = {"what": what, field: object} | ({"cause": True} if caused else {})
    threshold = thresholds.initial(None if item == CAUSE else item["what"], direction, draw(), given.get("threshold"))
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

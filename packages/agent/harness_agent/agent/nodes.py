"""The nodes of the behavior tree: what one is, and what a new one has to be like.

There is one kind of object. Its content says how it is walked, `kind`: a `LEAF` has a `condition` and an `action`; a Selector, a
Sequence and a Parallel have `children`, the names of the nodes they contain in the order they are walked, and can have a `condition`.
Besides its programs there is one more field in it, `computed_until`: the time up to which its thresholds have been computed. What the time
since then does to them is computed whenever they are needed (`up_to`), and is written when they change for another reason. What changes in a
leaf by itself is its condition, with that time, each time by a program of its own; and it can become a Selector (`split`). All of a node can change when the
tree is rewritten (`behavior_tree`), and then `REWRITTEN` says what it covered at that moment. A Parallel can have `succeeds`:
`ONE` if it succeeds as soon as one of its nodes does; else all have to. In the one that handles what no other does (`way_to_the_rest`) there is `HANDLES_REST`. That follows from where
it is in the tree, and is written in it whenever that is another one (`behavior_tree`): so whoever computes its thresholds knows that they have to hold for whatever comes.

A condition is a list of judgments, and holds if each of them does. A judgment is `{"item": item, "direction": direction, "threshold":
threshold}`: the item is on the blackboard, and its value is `NOT_BELOW` or `NOT_ABOVE` the threshold (`thresholds`). `item` names it,
`{"what": what, "object": path}`, without an object for whatever it is about, also if that is no object, or `{"what": what, "in": path}`, for any object that the
one at the path contains. With the `id` of the object beside its path it is that one and no other that is at the path later (`situation.item`): so what grows names it. `{"what": what, "no_object": True}` is only
what is about no object. `{"what": what, "any": [item, ...]}` is each of some items that are named so, and `what` says of what these are. `CAUSE` in
place of all this is whatever came, each item of that (`situation.arrives`). In a tick for the clock nothing did. The judgment holds if it does for one of the items that it
names. If none is on the blackboard, it does not hold, whatever the threshold.

A condition without an item that came can hold in every tick, and what one change of the world brings can be for several (`executions`).

An action is one of three: `{"kind": "call", "path", "program", "arguments"}` calls a program; `{"kind": "wake", "before": [{"path",
"program", "arguments"}, ...]}` calls programs one after another and then wakes the model; `{"kind": "nothing"}`. The calls before a wake
are where a node writes to the context (`context`): CHOICE, REPLACEABLE, a Sequence of several nodes does the same, as what is written stays until
the end of the tick and is there for a node that wakes the model later in it. If none does, it is dropped then.

An action is a call that the Agent makes each time the node is triggered. So its path and its arguments are kept as they are given, and a path in either that does not begin
with `/` goes from the current location that the Agent has then. An object in a condition is named when the condition is given, and is kept by its path from the top level."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from harness_agent.agent import situation, thresholds
from harness_agent.app.component import ANYONE, having, native, only
from harness_agent.world import signals
from harness_agent.world.parameters import check

LEAF = "leaf"
SELECTOR = "Selector"
SEQUENCE = "Sequence"
PARALLEL = "Parallel"
COMPOSITES = (SELECTOR, SEQUENCE, PARALLEL)

CALL = "call"
WAKE_MODEL = "wake"
NOTHING = "nothing"

CAUSE = "cause"
ANY = "any"

SUCCEEDS = "succeeds"
ONE = "one"
FIELDS = ("kind", "condition", "action", SUCCEEDS, "children")
REWRITTEN = "rewritten"  # {"records": the number of the last record then, "covered": what it was triggered for then (`tick.Reach`)}
HANDLES_REST = "handles_rest"  # true in the node that handles what no other does, and in no other
LAST_NAME = "last_name"  # the greatest number that named a node in this one, if one was removed: none is used again

AGENT = "/Agent"
WRITES = "write"  # what the names of the programs of the Agent begin with that write to a context
TICK = "tick"  # the program of the Agent that is executed for a tick
IN_ORDER = "call_in_order"  # the program of the Agent that calls programs of objects one after another

# Programs of the Agent that are steps of a tick or of a wake. They are called by the code that carries these out, and neither an action
# nor the model can call them.
MEASURE = "measure"
TRIGGER = "trigger"
WAKE = "wake"
CONCLUDE = "conclude"
DETERMINE = "determine"
SPLIT = "split"
STEPS = (TICK, MEASURE, TRIGGER, WAKE, CONCLUDE, DETERMINE, SPLIT)

DEPTH = 64  # nodes inside one another
FIRST = "1"  # the name of the Selector that a tree begins with, in the behavior tree


def content(node: dict[str, Any], tree: str, agent: str, time: float) -> dict[str, Any]:
    """The content of a node object from its fields, the ids of the behavior tree and of the Agent, and the time it is created."""
    return node | {"computed_until": time} | programs(tree, agent)


def programs(tree: str, agent: str) -> dict[str, Any]:
    who = {"read": ANYONE} | dict.fromkeys(("insert", "change", "remove"), only(tree)) | dict.fromkeys(("trigger", "settle", "determine", "split"), only(agent))
    return having(**{name: (native(f"Agent.behavior_tree.node.{name}"), may) for name, may in who.items()})


def fields(content: dict[str, Any]) -> dict[str, Any]:
    return {name: content[name] for name in FIELDS if name in content}


def wakes(node: dict[str, Any]) -> bool:
    return node["kind"] == LEAF and node["action"]["kind"] == WAKE_MODEL


def only_writes(node: dict[str, Any]) -> bool:
    """Whether all that a node does is to write to the context (`context`)."""
    return node["kind"] == LEAF and node["action"]["kind"] == CALL and node["action"]["path"] == AGENT and node["action"]["program"].startswith(WRITES)


def repeating(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """The action that makes these calls, each `{"path", "program", "arguments"}`, in their order. One leaf calls one program, so several are made by one of the Agent.

    CHOICE, REPLACEABLE: that it is no Sequence with a leaf for each. That goes on only while its condition holds, and what came is there in one tick: if one of the calls goes on, those after it would not be made."""
    return {"kind": CALL} | (calls[0] if len(calls) == 1 else {"path": AGENT, "program": IN_ORDER, "arguments": {"calls": calls}})


def calls_of(action: dict[str, Any]) -> list[dict[str, Any]]:
    """The calls that an action which calls makes."""
    if (action["path"], action["program"]) != (AGENT, IN_ORDER):
        return [action]
    calls = action["arguments"].get("calls")
    return [one for one in calls if isinstance(one, dict)] if isinstance(calls, list) else []


def way_to_the_rest(start: Any, look: Callable[[Any], dict[str, Any]], inside: Callable[[Any, dict[str, Any]], Iterable[Any]]) -> list[Any] | None:
    """From the root to the node that handles what no other does, each node on the way; None if there is no such node. It is known by how it is and
    how the walk comes to it: a leaf that wakes the model and has one judgment only, of whatever came and not below a threshold; it is the last of a
    Selector, which contains it; and what else contains it are Selectors, of which the way is the last, and Parallels, all without a condition. If there
    are several it is the first that the walk comes to. `look` gives the fields of a node, and `inside` those that it contains, in their order."""
    def find(node: Any, container: str | None) -> list[Any] | None:
        own = look(node)
        if own["kind"] == LEAF:
            condition = own["condition"]
            handles = wakes(own) and len(condition) == 1 and (condition[0]["item"], condition[0]["direction"]) == (CAUSE, thresholds.NOT_BELOW)
            return [node] if handles and container == SELECTOR else None
        if own["condition"] or own["kind"] == SEQUENCE:
            return None
        ahead = list(inside(node, own))
        for child in ahead[-1:] if own["kind"] == SELECTOR else ahead:
            if (found := find(child, own["kind"])) is not None:
                return [node, *found]
        return None

    return find(start, None)


def kind_of(judgment: dict[str, Any]) -> tuple[str | None, str]:
    """What the operations on its threshold have to know: what the value is of, None for whatever caused the tick, and the direction."""
    return None if judgment["item"] == CAUSE else judgment["item"]["what"], judgment["direction"]


def up_to(content: dict[str, Any], time: float) -> list[dict[str, Any]]:
    """The condition of a node as it is at a time, from the content of the node."""
    condition, seconds = content["condition"], time - content["computed_until"]
    if seconds <= 0:
        return condition
    return [judgment | {"threshold": thresholds.passed(judgment["threshold"], *kind_of(judgment), seconds, for_the_least=content.get(HANDLES_REST, False))} for judgment in condition]


def holds_for_the_least(condition: list[dict[str, Any]]) -> bool:
    """Whether a condition of whatever came holds for the least that can come."""
    return all(holds_for(judgment, signals.LEAST_RECEIVED) for judgment in condition)


def holds(condition: list[dict[str, Any]], now: dict[str, Any]) -> bool:
    """Whether a condition holds in a situation."""
    return all(any(holds_for(judgment, one["value"]) for one in asked(judgment["item"], now)) for judgment in condition)


def holds_for(judgment: dict[str, Any], value: float) -> bool:
    return thresholds.holds(judgment["threshold"], *kind_of(judgment), value)


def asked(item: Any, now: dict[str, Any]) -> list[dict[str, Any]]:
    """The items of a situation that the item of a judgment names."""
    if item == CAUSE:
        return situation.came(now)
    if ANY in item:
        return [one for each in item[ANY] for one in asked(each, now)]
    return situation.found(now, item["what"], item.get("object"), item.get("in"), item.get("id"), bool(item.get("no_object")))


def any_of(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """What names each of some items, for a judgment."""
    items = list(items)
    return {"what": situation.together(one["what"] for one in items), ANY: items}


# A node that is to be added or changed.

Takes = Callable[[str, str], dict[str, Any] | None]  # what a program takes, by the path of the object and its name (`harness_agent.world.parameters`); None if that is not known


def checked(given: Any, path: Callable[[str], str | None], agent: str, takes: Takes, draw: Callable[[], float], depth: int = 1, was: dict[str, Any] | None = None,
            child: Callable[[Any, int], dict[str, Any]] | None = None) -> dict[str, Any]:
    """The fields of a node as they are kept, with whole nodes as its `children`. `path` gives the path from the top level of what a
    path in what is given names, None if there is nothing, `agent` is the path of the Agent, `takes` gives what a program takes, and `draw` gives another number of the world each time. Of a node that is
    there already `was` has the fields, and what is not given stays as it was. `child` gives a node that this one contains, if that can be one that is
    there already."""
    if depth > DEPTH:
        raise ValueError(f"more than {DEPTH} nodes inside one another")
    was = was or {}
    kind = given.get("kind", was.get("kind")) if isinstance(given, dict) else None
    if kind != LEAF and kind not in COMPOSITES:
        raise ValueError(f"the kind of a node is {LEAF}, {', '.join(COMPOSITES)}, not {kind!r}")
    _only(given, {"kind", "condition", "action" if kind == LEAF else "children", *([SUCCEEDS] if kind == PARALLEL else [])}, "a node of this kind")
    before = was.get("condition", [])
    condition = given.get("condition", before)
    if not isinstance(condition, list) or kind == LEAF and not condition:
        raise ValueError("a condition is a list of judgments, and that of a leaf has one at least")
    node = {"kind": kind, "condition": _condition(condition, path, draw, before) if "condition" in given else before}
    if kind == LEAF:
        return node | {"action": _action(given["action"], path, agent, takes) if "action" in given or "action" not in was else was["action"]}
    if kind == PARALLEL and SUCCEEDS in (given | was):
        node[SUCCEEDS] = given.get(SUCCEEDS, was.get(SUCCEEDS))
        if node[SUCCEEDS] not in (ONE, "all"):
            raise ValueError(f"a {PARALLEL} succeeds when {ONE} or all of its nodes do")
    children = given.get("children", was.get("children"))
    if not isinstance(children, list) or not children:
        raise ValueError(f"a {kind} has the nodes it contains, one at least")
    return node | {"children": [child(one, depth + 1) if child else checked(one, path, agent, takes, draw, depth + 1) for one in children]}


def _condition(given: list[Any], path: Callable[[str], str | None], draw: Callable[[], float], before: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The judgments of a condition. One that was there `before` has the number that is given for it now, or if there is none the threshold it had. Any other
    begins, near the number that is given for it (`thresholds.initial`)."""
    judged = [_judged(one, path) for one in given]
    found = []
    for one, (item, direction) in zip(given, judged):
        number, what = one.get("threshold"), None if item == CAUSE else item["what"]
        same = next((had for had in before if (had["item"], had["direction"]) == (item, direction)), None)
        if same is None:
            paired = any(also == item and other != direction for also, other in judged)
            threshold = thresholds.initial(what, direction, draw(), number, paired=paired)
        else:
            threshold = same["threshold"] if number is None else thresholds.set_to(what, direction, number, same["threshold"])
        found.append({"item": item, "direction": direction, "threshold": threshold})
    return found


def _judged(given: Any, path: Callable[[str], str | None]) -> tuple[Any, str]:
    """The item and the direction of a judgment."""
    _only(given, {"item", "direction", "threshold"}, "a judgment")
    item, direction = given.get("item"), given.get("direction")
    if direction not in thresholds.DIRECTIONS:
        raise ValueError(f"a direction is {' or '.join(map(repr, thresholds.DIRECTIONS))}, not {direction!r}")
    if item != CAUSE:
        item = _item(item, path)
    return item, direction


def _item(item: Any, path: Callable[[str], str | None]) -> dict[str, Any]:
    if isinstance(item, dict) and ANY in item:
        _only(item, {"what", ANY}, "an item for several")
        if not isinstance(item[ANY], list) or not item[ANY]:
            raise ValueError("the items for several are a list of them, one at least")
        if any(isinstance(each, dict) and (ANY in each or each.get("what") in (situation.CLOCK, *situation.RANGES)) for each in item[ANY]):
            raise ValueError("among the items for several there is neither the clock, nor the time of day, nor the remaining quota, nor another one for several")
        return any_of(_item(each, path) for each in item[ANY])
    _only(item, {"what", "object", "id", "in", "no_object"}, "an item")
    what, field = item.get("what"), "in" if item.get("in") is not None else "object"
    object = item.get(field)
    if field == "in" and item.get("object") is not None:
        raise ValueError("an item is about an `object` or about what is `in` one")
    if not situation.known(what):
        raise ValueError(f"nothing on the blackboard is {what!r}")
    if item.get("no_object"):
        if item["no_object"] is not True or object is not None or item.get("id") is not None or not what.startswith(situation.EXTERNAL):
            raise ValueError("`no_object` is true, for an external event that is about no object")
        return {"what": what, "no_object": True}
    if (id := item.get("id")) is not None and (not isinstance(id, str) or object is None or field == "in" or not situation.arrives(what)):
        raise ValueError("an `id` is that of the `object` that something which came is about")
    if object is not None:
        if what in situation.WITHOUT_OBJECT:
            raise ValueError(f"the {what} is about no object")
        object = there_or_gone(path, object)
    if what == situation.RECEIVED and (object is None or field == "in"):
        raise ValueError("which object the signal is of has to be said")
    return {"what": what, field: object} | ({} if id is None else {"id": id})


def there_or_gone(path: Callable[[str], str | None], given: Any) -> str:
    """The path from the top level of an object that is named by its path. One that begins with `/` can also be of an object that is gone, or that is not there yet. `path` is as for
    `checked`."""
    if not isinstance(given, str) or not given:
        raise ValueError("an object is named by its path")
    if (found := path(given)) is None and not given.startswith("/"):
        raise ValueError(f"there is no object {given!r}")
    return found or given


def _action(given: Any, path: Callable[[str], str | None], agent: str, takes: Takes) -> dict[str, Any]:
    kind = given.get("kind") if isinstance(given, dict) else None
    if kind == CALL:
        return {"kind": CALL} | _call({name: value for name, value in given.items() if name != "kind"}, path, agent, takes)
    if kind == WAKE_MODEL:
        _only(given, {"kind", "before"}, "an action that wakes the model")
        before = given.get("before", [])
        if not isinstance(before, list):
            raise ValueError("what is called before the model is woken is a list of calls")
        return {"kind": WAKE_MODEL, "before": [_call(one, path, agent, takes) for one in before]}
    if kind == NOTHING:
        _only(given, {"kind"}, "an action that does nothing")
        return {"kind": NOTHING}
    raise ValueError(f"the kind of an action is {CALL}, {WAKE_MODEL} or {NOTHING}, not {kind!r}")


def _call(given: Any, path: Callable[[str], str | None], agent: str, takes: Takes) -> dict[str, Any]:
    """A call as it is kept. Its arguments are refused if they are not such as the program says that it takes: it is made later, and then nobody is there to be told.

    That is as the program is now. Nothing is known of the arguments if there is no such object or program yet, or it does not say it; nor if the path of the object goes from where the Agent is
    then."""
    _only(given, {"path", "program", "arguments"}, "a call")
    arguments = given.get("arguments", {})
    if not isinstance(given.get("path"), str) or not given["path"] or not isinstance(given.get("program"), str) \
            or not isinstance(arguments, dict):
        raise ValueError("a call has a `path`, the name of a `program`, and `arguments` by their names")
    if given["program"] in STEPS and given["path"].startswith("/") and path(given["path"]) == agent:
        raise ValueError(f"{given['program']!r} of the Agent is no action")
    call = {"path": given["path"], "program": given["program"], "arguments": arguments}
    if call["path"].startswith("/") and (said := takes(call["path"], call["program"])) is not None:
        try:
            check(call["program"], said, arguments)
        except ValueError as err:
            raise ValueError(f"the call of {call['path']}: {err}") from None
        for one in calls_of(call) if (call["path"], call["program"]) == (AGENT, IN_ORDER) else ():
            _call(one, path, agent, takes)
    return call


def _only(given: Any, names: set[str], what: str) -> None:
    if not isinstance(given, dict) or not set(given) <= names:
        unknown = f", not {', '.join(sorted(map(str, set(given) - names)))}" if isinstance(given, dict) else ""
        raise ValueError(f"{what} has the fields {', '.join(sorted(names))}{unknown}")

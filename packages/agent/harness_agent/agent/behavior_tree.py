"""The behavior tree: an object that the Agent contains. It contains the root, and each Selector, Sequence and
Parallel contains its nodes. A node is named by a number that says nothing about the order, and that names no other node when this one is gone.

If the Agent had a record at the beginning there is another node that writes it to the context in every tick, and as every node it has a threshold that changes.
Then the behavior tree itself is the root, a Parallel of this node and the Selector, and has the fields of one in its content. CHOICE, REPLACEABLE: that it is
the behavior tree itself. So the Selector that a tree begins with has the same path in every world, also in one that began before there was this node, and its nodes stay the
same objects, which the records name.

The tree has programs to `add`, `change` and `remove` a node, for the model, for the actions of nodes and for every other object, and one to `read` the nodes. A participant has it rewritten
by an external event for the App, `BEHAVIOR_TREE` (`harness_agent.app.installing`), which calls one of the three and says for whom. Which objects may call them, and for which participants,
is for the Agent to say by `permit` (`permission`); at first all may, as whatever is created can be called by all if nothing else is said of it. Whoever calls them, the tree is rewritten:
all of a node can change, the number of a threshold too, in one call that takes effect as a whole or not at all. Any node can be changed or removed. What has to be so is only how the tree is
then (`_rewritten`): there is a node that handles what no other does, whatever comes, and no Selector, Sequence or Parallel is without nodes. The tree changes its nodes by programs that they
have for that (`insert`, `change`, `remove`), and nobody else can call these.
CHOICE, REPLACEABLE: to say where a new node is to be, or to give one another place among the same, whoever calls names the one that it comes before (`before`), and not a number or all that are to be there:
the tree may have got or lost nodes since they read it, and the node is where it was meant to be all the same. For a new one a number can be given too (`position`).
CHOICE, REPLACEABLE: a node that comes to be in another Selector, Sequence or Parallel is a new one, with the condition, the thresholds and the action that it had; one that only gets
another place among the same, or becomes what contains it as it was, stays the same.

By `plant` the Agent gives a tree its first nodes, and by `grow` nodes are
added at the end of a wake, or where one was split (`growth`). That is not to rewrite it. A node has programs that change its own thresholds, one by which its condition is determined anew and one by which it splits, all steps of the
Agent. How the tree is walked is in `tick`."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Iterator
from itertools import count
from typing import Any

from harness_agent.agent import nodes, situation, thresholds
from harness_agent.agent.callers import agent_of, only_in
from harness_agent.agent.permission import PERMIT, for_whom, permitting
from harness_agent.agent.tick import Node, Tree, reaches
from harness_agent.app.component import ANYONE, having, mine, native, only, takes
from harness_agent.world import signals
from harness_agent.world.parameters import A_PATH, A_TIME, COUNTED, SOME_FIELDS, YES_OR_NO, list_of, one_of, or_null

NAME = "behavior_tree"
REWRITES = "rewrites"  # how often the tree was rewritten
BY_PERMISSION = ("add", "change", "remove")
STEPS = ("write_programs", "write_container", "write_records", "write_wakes")  # what the first node calls between what is so all the time and what came

_KIND = one_of(nodes.LEAF, *nodes.COMPOSITES)
_NODE = {
    "condition": ('a list of judgments that all have to hold, each {"item", "direction", "threshold"}: the item is "cause", whatever came, '
                 'or {"what", "object"} with what "signal received", "signal that arrived", "done in a wake that goes on", "external event <component>/<kind>", '
                 '"strongest signal received", "clock", "time of day" or "remaining quota" and the path of the object it is about, or {"what", "in"} with '
                 'the path of the object that contains it, or {"what", "no_object": true} for an external event that is about no object, or {"any": [...]} for any of several of these; beside "object" there can be the "id" of the object, by which it is no other one that is at that path later; the direction is "not below" or "not '
                 f'above"; the threshold is a number, from 0 to {signals.MOST:g} but for the remaining quota, from 0 to {situation.greatest(situation.QUOTA):g}, for the clock '
                 'and for the time of day, which is the hours since midnight, from 0 to 24', list_of(SOME_FIELDS)),
    "action": ('of a leaf: {"kind": "call", "path", "program", "arguments"}, {"kind": "wake", "before": [{"path", "program", "arguments"}, '
              '...]} or {"kind": "nothing"}', SOME_FIELDS | {"properties": {"kind": one_of(nodes.CALL, nodes.WAKE_MODEL, nodes.NOTHING)}, "required": ["kind"]}),
    "children": ("of the others: the nodes it contains, each with its kind, condition, and action or children", list_of(SOME_FIELDS) | {"minItems": 1}),
    "succeeds": ('of a Parallel: "one" if it succeeds when one of its nodes does; when all do if not given', one_of(nodes.ONE, "all")),
    "under": ("the path of the Selector, Sequence or Parallel to add it to; if not given the one that contains `before`, or else the Selector whose last node handles what no other does", A_PATH),
    "before": ("the path of the node there that it comes directly before, null for the last place", or_null(A_PATH)),
    "position": ("in place of `before`, how many nodes there are to come before it; if neither is given it is the last, but in a Selector whose last node wakes the model it is "
                 "before that one, and before all that do so if it does not", COUNTED),
}


def content(agent: str) -> dict[str, Any]:
    """The content of the tree, from the id of the Agent."""
    who = dict.fromkeys(BY_PERMISSION, ANYONE | {agent: True}) | dict.fromkeys(("read", PERMIT, "grow", "plant"), only(agent))
    return having(**{name: (native(f"Agent.behavior_tree.{name}"), may) for name, may in who.items()})


def initial(drawn: Callable[[str], float]) -> dict[str, Any]:
    """The Selector at the beginning, with whole nodes as its children: one that does nothing for what the Agent itself does in a wake in progress (`of_own_doings`), and one which wakes
    the model for whatever came and no other node handles, and writes all there is to the context. `drawn` gives the number of the world for a name."""
    writes = [_call(name) for name in ("write_facts", *STEPS, "write_cause")]
    return {"kind": nodes.SELECTOR, "condition": [], "children": [of_own_doings(drawn),
        {"kind": nodes.LEAF, "condition": for_the_rest(drawn), "action": {"kind": nodes.WAKE_MODEL, "before": writes}, nodes.HANDLES_REST: True}]}


def for_the_rest(drawn: Callable[[str], float]) -> list[dict[str, Any]]:
    """The condition with which the node that handles what no other does begins."""
    return [_whatever_came(drawn(f"{NAME}/1/1"))]


def of_own_doings(drawn: Callable[[str], float]) -> dict[str, Any]:
    """The node that does nothing for what a call of a wake in progress brought about (`situation.OWN`): the model has what the call returned there, and can go on with it.

    CHOICE, REPLACEABLE: that a tree begins with it. It is a node as every other, and can be changed or removed."""
    threshold = thresholds.initial(situation.OWN, thresholds.NOT_BELOW, drawn(f"{NAME}/1/2"))
    return {"kind": nodes.LEAF, "condition": [{"item": {"what": situation.OWN, "object": None}, "direction": thresholds.NOT_BELOW, "threshold": threshold}],
            "action": {"kind": nodes.NOTHING}}


def writer_of(record: str, drawn: Callable[[str], float]) -> dict[str, Any]:
    """The node that writes a record to the context of every wake, given by its path."""
    return {"kind": nodes.LEAF, "condition": [_whatever_came(drawn(f"{NAME}/2"))], "action": {"kind": nodes.CALL} | _call("write_record", record=record)}


FIRST_NODES = ("", *(f"/{nodes.FIRST}{rest}" for rest in ("", "/1", "/2")), "/2")  # those that a tree begins with (`_plant`), from its path on; every other was added


def _whatever_came(draw: float) -> dict[str, Any]:
    return {"item": nodes.CAUSE, "direction": thresholds.NOT_BELOW, "threshold": thresholds.initial(None, thresholds.NOT_BELOW, draw)}


def _call(program: str, **arguments: Any) -> dict[str, Any]:
    return {"path": nodes.AGENT, "program": program, "arguments": arguments}


# Programs of the tree.


def _plant(me: Any, arguments: dict[str, Any]) -> None:
    """Create the nodes there are at the beginning: the Selector (`initial`), and if there is a `record` the node that writes it (`writer_of`)."""
    own, record = me.content(), arguments.get("record")
    if me.components():
        raise ValueError("the behavior tree has these nodes")
    first = initial(me.drawn)
    me.create(nodes.FIRST, nodes.content(first | {"children": []}, me.id(), me.id(mine(me, "..")), me.time()))
    for child in reversed(first["children"]):  # the one that every tree has is named first
        _put_in(me, f"{me.path()}/{nodes.FIRST}", child, 0)
    if record is not None:
        me.change(own | {"kind": nodes.PARALLEL, "condition": [], "children": [nodes.FIRST]})
        _put_in(me, me.path(), writer_of(record, me.drawn), 0)


# To rewrite the tree.

GROWS = "At the end of a wake a node grows for what caused it, unless a node handles that then; so if the one that does is removed in the wake, there is another at its end"


@for_whom("add")
@takes({"kind": ('"leaf", "Selector", "Sequence" or "Parallel"', _KIND)}, _NODE)
def _add(me: Any, arguments: dict[str, Any]) -> str:
    """Add a node, with those it contains. Gives its path."""
    given = dict(arguments)
    under, position, following = given.pop("under", None), given.pop("position", None), given.pop("before", None)
    here, before, time = me.path(), *_as_it_is(me)
    there = {node.path: node for node in before.each()}
    if "before" in arguments and position is not None:
        raise ValueError("where it is to be is said by `before` or by `position`, not by both")
    if following is not None:
        said, following = following, me.given_path(following)
        if following not in there:
            raise ValueError(f"{said!r}, which it is to come before, is no node of the behavior tree")
        if following == before.root.path:
            raise ValueError(NONE_BESIDE.format(path=following))
    if under is None:
        under = before.selector.path if following is None else _apart(following)[0]
    else:
        under = me.given_path(under)
    if under not in there:
        raise ValueError(NO_SUCH_NODE)
    if following is not None and _apart(following)[0] != under:
        raise ValueError(f"{following}, which it is to come before, is not in {under}")
    depth = under.count("/") - here.count("/")
    node = nodes.checked(given, me.given_path, me.path(mine(me, "..")), _taken_by(me), _draws(me), depth + 1)
    place = there[under]
    if place.kind == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    if "before" in arguments:
        position = len(place.children) if following is None else [child.path for child in place.children].index(following)
    elif position is None:
        position = before_the_last([child.wakes for child in place.children], nodes.wakes(node)) if place.kind == nodes.SELECTOR else len(place.children)
    if type(position) is not int or not 0 <= position <= len(place.children):
        raise ValueError(f"the position is a number from 0 to {len(place.children)}")
    path = _put_in(me, under, node, position)
    _rewritten(me, before, time)
    return path


@for_whom("change")
@takes({"node": (f"the path of the node to change; what is not given of it stays as it is. {GROWS}", A_PATH)},
       {name: _NODE[name] for name in ("condition", "action", "succeeds")} | {
           "before": ("to give it another place: the path of the node beside it that it comes directly before from now on, null for the last place. All others stay, in their order", or_null(A_PATH)),
           "kind": ('"leaf", "Selector", "Sequence" or "Parallel"; a leaf becomes one of the others if this and `children` are given, and stays the same node', _KIND),
           "children": ('of the others: the nodes it contains from now on, in their order. Each is a whole new node; or {"node": the path of one that is there}, which can also '
                       'have the parts of that one that change. If that is in this one already it stays the same node. If it is elsewhere in the tree it moves here, as a new node. If it is this '
                       'node itself, a new one is as this one was, with thresholds near those if none are given. A node that is not among them is removed; to move only one of them, change that one with `before`', _NODE["children"][1])})
def _change(me: Any, arguments: dict[str, Any]) -> list[str]:
    """Change a node. The threshold of a judgment that is given without one stays as it is, if the node had the same judgment. Gives the paths of the nodes that are new."""
    before, time = _as_it_is(me)
    there = {node.path: node for node in before.each()}
    path = me.given_path(arguments["node"])
    if path not in there:
        raise ValueError(NO_SUCH_NODE)
    given = {name: value for name, value in arguments.items() if name not in ("node", "before")}
    following = None if arguments.get("before") is None else me.given_path(arguments["before"])
    change = _Change(me, there, before.last.path, path, given)
    created = _have(me, there, path, change.node, time)
    for moved in sorted(change.moved, key=lambda one: one.count("/"), reverse=True):
        if me.path(moved) is not None:
            _remove_in(me, *_apart(moved))
    if "before" in arguments:
        if arguments["before"] is not None and following is None:
            raise ValueError(f"{arguments['before']!r} {NOT_BESIDE} {path}")
        _place(me, path, following)
    only_order = set(given) <= {"children"} and not created and not change.with_parts and len(given.get("children", there[path].children)) == len(there[path].children)
    _rewritten(me, before, time, only_order=only_order)
    return created


@for_whom("remove")
@takes({"node": (f"the path of the node to remove, with all it contains. {GROWS}", A_PATH)})
def _remove(me: Any, arguments: dict[str, Any]) -> None:
    """Remove a node. Its records stay."""
    before, time = _as_it_is(me)
    path = me.given_path(arguments["node"])
    if path not in {node.path for node in before.each()}:
        raise ValueError(NO_SUCH_NODE)
    if path == before.root.path:
        raise ValueError(NO_REST)
    _remove_in(me, *_apart(path))
    _rewritten(me, before, time)


NO_SUCH_NODE = "the behavior tree contains no such node"
NOT_BESIDE = "is no node beside"
NONE_BESIDE = "there is no node beside {path}, which contains all others"
NO_REST = ("there would be no node that handles what no other does: a leaf that wakes the model, whose only judgment is that the cause is not below a threshold; it is the last node of a "
           "Selector, and what contains that is only Selectors in which it is the last and Parallels, all without a condition")


def _not_for_all(node: Node) -> str:
    return (f"{node.path} would be the node that handles what no other does, and would not be triggered by the weakest signal that can come: its threshold would be "
            f"{node.condition[0]['threshold']:g}, and can be {signals.LEAST_RECEIVED:g} at most")


def _as_it_is(me: Any, time: float | None = None) -> tuple[Tree, float]:
    """The tree with its thresholds as they are at a time, now if none is given, and that time."""
    time = me.time() if time is None else time

    def read(path: str) -> Node:
        own = nodes.fields(me.content()) if path == me.path() else me.call(path, "read", {"time": time})
        return Node(path, own["kind"], own["condition"], own.get("action"), tuple(read(f"{path}/{name}") for name in own.get("children", ())), own.get(nodes.SUCCEEDS))

    return Tree(read(_root(me))), time


def _root(me: Any) -> str:
    return me.path() if "children" in me.content() else f"{me.path()}/{nodes.FIRST}"


def _rewritten(me: Any, before: Tree, time: float, only_order: bool = False) -> None:
    """The tree was rewritten, from what it was `before`. It is refused if it is not as it has to be. If another node handles now what no other does, it is written in both. In each node that is triggered for something else now, or does something
    else, it is written what it covers at this moment, and which record is the last (`growth`); not if only the order of nodes changed."""
    after, _ = _as_it_is(me, time)
    if empty := [node.path for node in after.each() if node.kind != nodes.LEAF and not node.children]:
        raise ValueError(f"there would be no node in {empty[0]}: that one can be removed, or changed")
    if not after.way:
        raise ValueError(NO_REST)
    if not nodes.holds_for_the_least(after.last.condition):  # CHOICE, REPLACEABLE: that this is refused, and the threshold not made another
        raise ValueError(_not_for_all(after.last))
    if (last := after.last.path) != before.last.path:
        for path in {before.last.path} & {node.path for node in after.each()} | {last}:
            me.call(path, "change", {nodes.HANDLES_REST: path == last, "time": time})
    own = me.content()
    me.change(own | {REWRITES: own.get(REWRITES, 0) + 1})
    if only_order:
        return
    was = {node.path: (node.kind, node.action, reach.written()) for node, reach in reaches(before.root)}
    changed = [(node, reach) for node, reach in reaches(after.root) if was.get(node.path) != (node.kind, node.action, reach.written()) and node.path != me.path()]
    records = max(map(int, me.components(mine(me, "../memory"))), default=0) if changed else 0
    for node, reach in changed:
        me.call(node.path, "change", {nodes.REWRITTEN: {"records": records, "covered": reach.written()}})


class _Change:
    """A change of the node at a path that is `given`, found from the nodes that are `there`. `node` is what there is to be at that path: its fields, with whole nodes as its `children`, of which one that
    stays has its path as `at`. `last` is the path of the one that handles what no other does. `moved` has the paths of the nodes that are elsewhere now. `with_parts` is whether a node that was there is given with parts that change."""

    def __init__(self, me: Any, there: dict[str, Node], last: str, path: str, given: dict[str, Any]) -> None:
        self._me, self._there, self._path, self._draw = me, there, path, _draws(me)
        self._named = set(self._names(given.get("children")))  # what is said of a node by name counts, and not where it would stay
        self._taken: set[str] = set()
        self._agent = me.path(mine(me, ".."))
        self._last = last
        self.moved: list[str] = []
        self.with_parts = False
        depth = path.count("/") - me.path().count("/")
        self.node = self._whole(given, there[path], path, depth)
        if path in self._taken and "condition" not in given:  # that is in the node which is as this one was
            self.node["condition"] = []

    def _names(self, children: Any) -> Iterator[str]:
        for child in children if isinstance(children, list) else ():
            if isinstance(child, dict):
                if "node" in child:
                    yield self._me.given_path(child["node"])
                yield from self._names(child.get("children"))

    def _whole(self, given: Any, was: Node | None, at: str | None, depth: int) -> dict[str, Any]:
        """The node that is given, or changed from what it `was`. `at` is where it is and stays, None if it is new."""
        fields = None if was is None else {"kind": was.kind, "condition": was.condition, "children": [
            {"node": child.path} for child in was.children if child.path not in self._named]} | {
                name: value for name, value in (("action", was.action), (nodes.SUCCEEDS, was.succeeds)) if value is not None}
        return nodes.checked(given, self._me.given_path, self._agent, _taken_by(self._me), self._draw, depth, fields, lambda child, depth: self._child(child, at, depth))

    def _child(self, given: Any, container: str | None, depth: int) -> dict[str, Any]:
        if not isinstance(given, dict) or "node" not in given:
            return self._whole(given, None, None, depth)
        path, given = self._me.given_path(given["node"]), {name: value for name, value in given.items() if name != "node"}
        if path not in self._there:
            raise ValueError(NO_SUCH_NODE)
        if path in self._taken or f"{self._path}/".startswith(f"{path}/") and path != self._path:
            raise ValueError(f"{path} cannot be in two places, nor in itself")
        self._taken.add(path)
        was = self._there[path]
        if path == self._path:
            kind, values = nodes.kind_of, [signals.LEAST_RECEIVED] if path == self._last else []  # the new one has to hold for this too, whatever is drawn
            was = Node(path, was.kind, [one | {"threshold": thresholds.inherited(one["threshold"], kind(one), kind(one), self._draw(), values)} for one in was.condition],
                       was.action, was.children, was.succeeds)
            return self._whole(given, was, None, depth)
        self.with_parts = self.with_parts or bool(given)
        if container is not None and _apart(path)[0] == container:
            return self._whole(given, was, path, depth) | {"at": path}
        self.moved.append(path)
        return self._whole(given, was, None, depth)


def _apart(path: str) -> tuple[str, str]:
    """The path of what contains a node, and the name of the node."""
    container, _, name = path.rpartition("/")
    return container, name


def _have(me: Any, there: dict[str, Node], path: str, node: dict[str, Any], time: float) -> list[str]:
    """Have a node be as it is given (`_Change.node`). Gives the paths of the nodes that are new."""
    was, children, created = there[path], node.get("children", ()), []
    stay = [_apart(child["at"])[1] for child in children if "at" in child]
    fields = {name: value for name, value in node.items() if name in nodes.FIELDS} | ({"children": stay} if "children" in node else {})
    before = {"kind": was.kind, "condition": was.condition, "action": was.action, nodes.SUCCEEDS: was.succeeds, "children": [_apart(child.path)[1] for child in was.children]}
    if any(fields.get(name, [] if name == "children" else None) != before[name] for name in nodes.FIELDS):
        own = {"fields": fields, "time": time}
        _change_node(me, own) if path == me.path() else me.call(path, "change", own)
    for position, child in enumerate(children):
        created += _have(me, there, child["at"], child, time) if "at" in child else [_put_in(me, path, child, position)]
    for child in was.children:
        if (name := _apart(child.path)[1]) not in stay:
            _remove_in(me, path, name)
    return created


def _place(me: Any, path: str, following: str | None) -> None:
    """Have the node at a path come directly before the one `following`, or last, in what contains both. The others stay in their order."""
    under, name = _apart(path)
    if path == _root(me):
        raise ValueError(NONE_BESIDE.format(path=path))
    own = me.content() if under == me.path() else me.call(under, "read")
    others = [one for one in own["children"] if one != name]
    if following is not None and (_apart(following)[0] != under or _apart(following)[1] not in others):
        raise ValueError(f"{following} {NOT_BESIDE} {path}")
    place = len(others) if following is None else others.index(_apart(following)[1])
    order = {"children": [*others[:place], name, *others[place:]]}
    _change_node(me, order) if under == me.path() else me.call(under, "change", order)


def _taken_by(me: Any) -> Callable[[str, str], dict[str, Any] | None]:
    """What the program of the object at a path takes, None if nothing says it or there is no such program."""
    return lambda path, program: None if me.path(path) in (None, "/") else me.programs(path, parameters=True).get(program)


def _draws(me: Any) -> Callable[[], float]:
    number, numbers = me.execution()["number"], count()
    return lambda: me.drawn(f"{number} {next(numbers)}")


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


def _remove_in(me: Any, under: str, name: str) -> None:
    _remove_node(me, {"name": name}) if under == me.path() else me.call(under, "remove", {"name": name})


def before_the_last(waking: list[bool], wakes: bool) -> int:
    """Where in a Selector a node comes, if nothing else is said: the last node that wakes the model stays the last, and a node that does not
    wake it comes before all that do. `waking` says of each node there is whether it does, or a node in it."""
    if not waking or not waking[-1]:
        return len(waking)
    return len(waking) - 1 if wakes else waking.index(True)


def _insert_in(me: Any, under: str, node: dict[str, Any], position: int) -> str:
    given = {"content": nodes.content(node, me.id(), me.id(mine(me, "..")), me.time()), "position": position}
    return f"{under}/{_insert(me, given) if under == me.path() else me.call(under, 'insert', given)}"


def _grow(me: Any, arguments: dict[str, Any]) -> list[str] | None:
    """Add `nodes`, each {"node", "position"}, `under` the Selector that they grow in, or the node that was split into them. Gives their paths; or None, and adds none, if the
    tree was rewritten since it was read, when that had been done as many times as `rewrites` says."""
    only_in(me, me.id(mine(me, "..")), nodes.CONCLUDE, nodes.DETERMINE, nodes.SPLIT)
    if arguments.get(REWRITES) not in (None, me.content().get(REWRITES, 0)):
        return None
    under = arguments.get("under")
    return [_put_in(me, under, one["node"], one["position"]) for one in arguments["nodes"]]


@takes(optional={"node": ("the path of a node, for only this one and those it contains", A_PATH), "only": ("true for none of those that it contains", YES_OR_NO)})
def _read(me: Any, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """The nodes in the order they are walked, each with its path as `node` and its fields; `children` are names. The conditions are as they are
    now: they change by themselves."""
    here = me.path()
    start = me.given_path(arguments["node"]) if "node" in arguments else _root(me)
    if start is None or not (start.startswith(here + "/") or start == here and "children" in me.content()):
        raise ValueError(NO_SUCH_NODE)
    found, ahead = [], [start]
    while ahead:
        path = ahead.pop()
        node = nodes.fields(me.content()) if path == here else me.call(path, "read")
        found.append({"node": path} | node)
        ahead += [] if arguments.get("only") else [f"{path}/{name}" for name in reversed(node.get("children", []))]
    return found


# Programs of a node.


def _insert(me: Any, arguments: dict[str, Any]) -> str:
    """Create a node in this one. Gives its name."""
    own = me.content()
    if own["kind"] == nodes.LEAF:
        raise ValueError("a leaf contains no nodes")
    name = str(last_name(own, me.components()) + 1)
    children = list(own["children"])
    children.insert(arguments["position"], name)
    me.change(own | {"children": children})
    me.create(name, arguments["content"])
    return name


def last_name(own: dict[str, Any], inside: Iterable[str]) -> int:
    """The greatest number that ever named a node in one, from its content and the names of those that are in it."""
    return max(own.get(nodes.LAST_NAME, 0), *map(int, inside), 0)


def _change_node(me: Any, arguments: dict[str, Any]) -> None:
    """Have these `fields` in place of all there were, with the thresholds as they are at a `time`. Or have it written what was so when the tree was rewritten (`nodes.REWRITTEN`), or whether this
    is the node that handles what no other does (`nodes.HANDLES_REST`) from a `time` on: until then its thresholds changed as those of what it was. Or have only its `children` in another order."""
    own = me.content()
    if "fields" in arguments:
        own = {name: value for name, value in own.items() if name not in nodes.FIELDS} | arguments["fields"]
        if "computed_until" in own:
            own["computed_until"] = max(arguments["time"], own["computed_until"])
    if nodes.HANDLES_REST in arguments:
        own |= {"condition": nodes.up_to(own, arguments["time"]), "computed_until": max(arguments["time"], own["computed_until"])}
        own = {name: value for name, value in own.items() if name != nodes.HANDLES_REST} | ({nodes.HANDLES_REST: True} if arguments[nodes.HANDLES_REST] else {})
    me.change(own | {name: arguments[name] for name in (nodes.REWRITTEN, "children") if name in arguments})


def _remove_node(me: Any, arguments: dict[str, Any]) -> None:
    """Remove the node with a `name` from this one."""
    own, name = me.content(), arguments["name"]
    others = {"children": [one for one in own["children"] if one != name]} if "children" in own else {}
    me.change(own | others | {nodes.LAST_NAME: last_name(own, me.components())})
    me.remove(name)


@takes(optional={"time": ("to have the thresholds as they are then, in seconds since the epoch; now if not given", A_TIME)})
def _read_node(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    own = me.content()
    return nodes.fields(own | {"condition": nodes.up_to(own, arguments.get("time", me.time()))})


def _change_thresholds(me: Any, change: Callable[[int, dict[str, Any]], Any]) -> list[dict[str, Any]]:
    """Have each threshold of this node be what `change` gives for the place of its judgment and the judgment, after they are computed up to now. Reading, computing and
    writing are one step. Gives the condition as it was."""
    own, now = me.content(), me.time()
    before = nodes.up_to(own, now)
    condition = [judgment | {"threshold": change(place, judgment)} for place, judgment in enumerate(before)]
    me.change(own | {"condition": condition, "computed_until": max(now, own["computed_until"])})
    return before


def _trigger(me: Any, _arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """This node is triggered. Gives its condition as it was then. By the argument, the path of the `record`, the records of this node are
    found (`memory`)."""
    only_in(me, agent_of(me), nodes.TRIGGER)
    return _change_thresholds(me, lambda _place, judgment: thresholds.triggered(judgment["threshold"], *nodes.kind_of(judgment)))


def _settle(me: Any, arguments: dict[str, Any]) -> None:
    """A wake that this node began has ended, and the model was `due` to be woken or was not. `condition` is that of this node when it was triggered. If it was
    determined anew or rewritten since, what a judgment was then is known only if the one at its place judges the same."""
    only_in(me, agent_of(me), nodes.CONCLUDE)
    then, last = arguments["condition"], me.content().get(nodes.HANDLES_REST, False)

    def changed(place: int, judgment: dict[str, Any]) -> Any:
        same = place < len(then) and all(then[place][name] == judgment[name] for name in ("item", "direction"))
        return thresholds.after_wake(judgment["threshold"], *nodes.kind_of(judgment), arguments["due"], then[place]["threshold"] if same else None, for_the_least=last)

    _change_thresholds(me, changed)


def _determine(me: Any, arguments: dict[str, Any]) -> None:
    """The `condition` of this node is determined anew, as it no longer held for what is recorded, or for the situation of a wake that ends."""
    only_in(me, agent_of(me), nodes.DETERMINE, nodes.CONCLUDE)
    own = me.content()
    me.change(own | {"condition": arguments["condition"], "computed_until": max(me.time(), own["computed_until"])})


def _split(me: Any, _arguments: dict[str, Any]) -> None:
    """This node becomes a Selector in its place and with its path. It is without nodes until the parts that it is split into are added (`grow`)."""
    only_in(me, agent_of(me), nodes.SPLIT)
    own = {name: value for name, value in me.content().items() if name not in ("action", nodes.SUCCEEDS)}
    me.change(own | {"kind": nodes.SELECTOR, "condition": [], "children": [], "computed_until": max(me.time(), own["computed_until"])})


NATIVES = {
    "Agent.behavior_tree.add": _add,
    "Agent.behavior_tree.change": _change,
    "Agent.behavior_tree.remove": _remove,
    "Agent.behavior_tree.permit": permitting(BY_PERMISSION, BY_PERMISSION),
    "Agent.behavior_tree.read": _read,
    "Agent.behavior_tree.grow": _grow,
    "Agent.behavior_tree.plant": _plant,
    "Agent.behavior_tree.node.insert": _insert,
    "Agent.behavior_tree.node.change": _change_node,
    "Agent.behavior_tree.node.remove": _remove_node,
    "Agent.behavior_tree.node.read": _read_node,
    "Agent.behavior_tree.node.trigger": _trigger,
    "Agent.behavior_tree.node.settle": _settle,
    "Agent.behavior_tree.node.determine": _determine,
    "Agent.behavior_tree.node.split": _split,
}

"""The Agent as a world begins with it: its content, its own programs, and the three objects it contains, the behavior tree, the blackboard
and the memory.

Its programs are for itself, whether a node calls them or the model does, and no other object may call them. `tick` is executed for the
events the Agent waits for: an external event, a clock event, and a signal that arrives at its current location, but for those of the
Agent itself and of what it contains. What comes by one change of the world has it executed once
(`situation`). It only says that it goes on; the walk is done by whoever is handed the execution
(`executions`). `measure` and `wake` are steps of that."""

from __future__ import annotations

from typing import Any

from harness_agent.agent import behavior_tree, blackboard, context, memory, nodes, situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.context import CONTEXTS, TICK
from harness_agent.agent.nodes import MEASURE, WAKE
from harness_agent.app.component import NOBODY, InitialAgent, having, native, takes
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL
from harness_agent.world.objects import InitialState, WorldObject

START = "start"

# CHOICE, REPLACEABLE: seconds from one clock event the Agent waits for to the next. Not measured.
CLOCK_INTERVAL = 3600.0

LISTED = 50  # objects at once, if the caller does not say
LISTED_AT_MOST = 200


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    own = me.content()
    permissions = {name: rule if name in (START, TICK) else rule | {me.id(): True} for name, rule in own["permissions"].items()}
    me.change(own | {"permissions": permissions})
    me.wait(EXTERNAL_EVENT, TICK, together=True)
    me.wait(SIGNAL, TICK, without=".", together=True)
    me.wait(CLOCK_EVENT, TICK, time=me.time() + CLOCK_INTERVAL, together=True)


def _tick(me: Any, arguments: dict[str, Any]) -> None:
    for one in arguments["events"]:
        if one["event"] == CLOCK_EVENT:
            me.wait(CLOCK_EVENT, TICK, time=one["value"] + CLOCK_INTERVAL, together=True)
    me.go_on([situation.of_event(one["event"], one["value"]) for one in arguments["events"]])


def _measure(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Measure, and write all of it to the blackboard: all that `came` and led to the tick, the clock, the remaining
    quota, and the signals that are asked for by the paths of their objects, those of them that are received at the current location. Gives what is on the blackboard."""
    only_in(me, me.id(), TICK)
    items = [*arguments["came"], situation.item(situation.CLOCK, me.time())]
    if (left := me.remaining()) is not None:
        items.append(situation.item(situation.QUOTA, left))
    here = me.location()
    for path in arguments["signals"]:
        if me.path(path) is not None and (strength := me.received(path, here)) > 0:
            items.append(situation.item(situation.RECEIVED, strength, path))
    found = {"items": items, "cause": situation.caused(arguments["came"])}
    me.call(blackboard.NAME, "write", found)
    return found


def _wake(me: Any, arguments: dict[str, Any]) -> None:
    """Begin a wake, with the context that the node has written."""
    tick = only_in(me, me.id(), TICK)
    me.change(context.take(me.content(), tick, me.execution()["number"]))
    me.go_on({"tick": tick, "node": arguments["node"]})


@takes({"step": "the name of an object at the current location, or `..` for what contains the current location"})
def _move(me: Any, arguments: dict[str, Any]) -> str:
    """Move the Agent by one step. Gives its current location."""
    return me.move(arguments["step"])


@takes(optional={"path": "of another location, to list what is there",
                 "offset": "how many objects to leave out, counted from the first",
                 "limit": f"how many at most, up to {LISTED_AT_MOST}; {LISTED} if not given"})
def _adjacent_objects(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The objects at the current location by their names, with their programs, each as `name(argument, argument?)`, `?` after one that can
    be left out, and a line on each argument. What was said of a program before in the same list is not said again. `next` is the offset
    for those that follow, None if none do."""
    if unknown := set(arguments) - set(_adjacent_objects.parameters):
        raise ValueError(f"adjacent objects are not listed by {', '.join(sorted(unknown))}")
    offset, limit = arguments.get("offset", 0), arguments.get("limit", LISTED)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= LISTED_AT_MOST:
        raise ValueError(f"the offset is 0 or more, and the limit a number from 1 to {LISTED_AT_MOST}")
    location = me.location()
    listed = me.path(arguments.get("path", location))
    if listed is None:
        raise ValueError(f"there is no object {arguments['path']!r}")
    names = me.components(listed)
    objects, said = [], set()
    for name in names[offset:offset + limit]:
        path = f"{listed.rstrip('/')}/{name}"
        if me.path(path) is None:
            continue  # a file that another program removed just now
        programs = {}
        for program, given in me.programs(path, parameters=True).items():
            if given is None:
                programs[program] = None
                continue
            call = f"{program}({', '.join(one if about['required'] else f'{one}?' for one, about in given.items())})"
            whole = "\n".join([call, *(f"{one}: {about['about']}" for one, about in given.items())])
            programs[program] = call if whole in said else whole
            said.add(whole)
        objects.append({"name": name, "programs": programs})
    return {"location": location, "path": listed, "objects": objects, "next": offset + limit if offset + limit < len(names) else None}


_PROGRAMS = {START: _start, TICK: _tick, MEASURE: _measure, WAKE: _wake, "move": _move, "adjacent_objects": _adjacent_objects} | context.PROGRAMS


def _content(_app: str) -> dict[str, Any]:
    # The Agent has no id yet by which the permissions could name it: `start` adds it.
    return {"startup": START, CONTEXTS: {}} | having(**{name: (native(f"Agent.{name}"), NOBODY) for name in _PROGRAMS})


def _contain(state: InitialState, agent: WorldObject) -> None:
    tree = state.create(agent, behavior_tree.NAME, behavior_tree.content(agent.id))
    state.create(agent, blackboard.NAME, blackboard.content(agent.id))
    state.create(agent, memory.NAME, memory.content(agent.id))
    ahead = [(tree, "1", behavior_tree.initial())]
    while ahead:
        container, name, node = ahead.pop()
        children = {str(number): child for number, child in enumerate(node.get("children", []), 1)}
        made = state.create(container, name, nodes.content(node | {"children": list(children)} if "children" in node else node, tree.id))
        ahead += [(made, *child) for child in children.items()]


INITIAL_AGENT = InitialAgent(_content, {f"Agent.{name}": program for name, program in _PROGRAMS.items()}
                             | behavior_tree.NATIVES | blackboard.NATIVES | memory.NATIVES, _contain)

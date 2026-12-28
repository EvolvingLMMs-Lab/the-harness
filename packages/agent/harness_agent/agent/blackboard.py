"""The blackboard: an object that the Agent contains, with the measured values of the tick that was the last to begin (`situation`).

Each tick writes all of it anew, by the program `measure` of the Agent and by nothing else. Anything the Agent does can `read` it."""

from __future__ import annotations

from typing import Any

from harness_agent.agent import situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import MEASURE
from harness_agent.app.component import having, mine, native, only, takes

NAME = "blackboard"


def content(agent: str) -> dict[str, Any]:
    return {"items": []} | having(write=(native("Agent.blackboard.write"), only(agent)),
                                                 read=(native("Agent.blackboard.read"), only(agent)))


def _write(me: Any, arguments: dict[str, Any]) -> None:
    only_in(me, me.id(mine(me, "..")), MEASURE)
    me.change({name: value for name, value in me.content().items() if name != "cause"} | {"items": arguments["items"]})


@takes()
def _read(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return situation.read(me.content())


# What there is besides what came. `me` is the Agent, while it executes a program or as an execution of it that goes on.


def quantities(me: Any, received: dict[str, float]) -> list[dict[str, Any]]:
    """The clock, the time of day, the remaining quota, and the signals that are `received` at one location."""
    return always(me) + signals(me, received)


def always(me: Any) -> list[dict[str, Any]]:
    """What can be another one though the world is the same: the clock, the time of day and the remaining quota."""
    clock = me.time()
    items = [situation.item(situation.CLOCK, clock), situation.item(situation.TIME_OF_DAY, situation.time_of_day(clock))]
    if (quota := me.quota()) is not None:
        items.append(situation.item(situation.QUOTA, quota["left"]))
    return items


def received(me: Any, asked: list[str], location: str) -> dict[str, float]:
    """The strength of each signal that is received at a location, by the path of its object, the strongest first. Those of the Agent itself and of what it contains are there only if they
    are `asked` for by a condition, after the others.

    CHOICE, REPLACEABLE: that these have to be asked for. Each trigger creates a record, which emits one, and so would change what is on the next blackboard."""
    own, found = me.path(), {}
    for obj, strength in me.world.signals(me.world.resolve(location)):
        if not _is_in(path := me.world.path(obj), own):
            found[path] = strength
    return found | {path: strength for path in asked if _is_in(path, own) and me.path(path) is not None and (strength := me.received(path, location)) > 0}


def signals(me: Any, received: dict[str, float]) -> list[dict[str, Any]]:
    """The items for the signals that are received at one location: the strongest that is not of the Agent itself or of what it contains, and each."""
    own = me.path()
    strongest = max((path for path in received if not _is_in(path, own)), key=received.__getitem__, default=None)
    return [*([] if strongest is None else [situation.item(situation.STRONGEST, received[strongest], strongest)]),
            *(situation.item(situation.RECEIVED, strength, path) for path, strength in received.items())]


def _is_in(path: str, container: str) -> bool:
    return f"{path}/".startswith(f"{container}/")


NATIVES = {"Agent.blackboard.write": _write, "Agent.blackboard.read": _read}

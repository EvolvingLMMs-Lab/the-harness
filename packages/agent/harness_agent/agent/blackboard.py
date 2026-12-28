"""The blackboard: an object that the Agent contains, with the measured values of the tick that was the last to begin (`situation`).

Each tick writes all of it anew, by the program `measure` of the Agent and by nothing else. Anything the Agent does can `read` it."""

from __future__ import annotations

from typing import Any

from harness_agent.agent import situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import MEASURE
from harness_agent.app.component import having, mine, native, only, takes

NAME = "blackboard"
AT_FIRST = 4  # signals that are looked at for the strongest that is not of the Agent itself; if there is none among them, twice as many next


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


def quantities(me: Any, asked: list[str], received: dict[str, float], elsewhere: bool = False) -> list[dict[str, Any]]:
    """The clock, the time of day, the remaining quota, the strongest signal at the current location that is not of the Agent itself or of what it contains, the signals that are
    `asked` for by the paths of their objects, those of them that are received there, and those that were `received` there when they were measured.

    With `elsewhere` the Agent was at another location when these arrived. Then all signals are as they were received there, and there are no others: what is received here is not
    what was there."""
    items = always(me)
    if elsewhere:
        strongest = max(received, key=received.__getitem__)
        return [*items, situation.item(situation.STRONGEST, received[strongest], strongest), *(situation.item(situation.RECEIVED, strength, path) for path, strength in received.items())]
    return items + signals(me, asked, received)


def always(me: Any) -> list[dict[str, Any]]:
    """What can be another one though the world is the same: the clock, the time of day and the remaining quota."""
    clock = me.time()
    items = [situation.item(situation.CLOCK, clock), situation.item(situation.TIME_OF_DAY, situation.time_of_day(clock))]
    if (quota := me.quota()) is not None:
        items.append(situation.item(situation.QUOTA, quota["left"]))
    return items


def signals(me: Any, asked: list[str], received: dict[str, float]) -> list[dict[str, Any]]:
    """The signals at the current location, as `quantities` has them."""
    items, here, own, offset, limit = [], me.location(), me.path(), 0, AT_FIRST
    while page := me.signals(limit=limit, offset=offset):
        if one := next((one for one in page if not f"{one['object']['path']}/".startswith(f"{own}/")), None):
            items.append(situation.item(situation.STRONGEST, one["strength"], one["object"]["path"]))
            break
        offset, limit = offset + len(page), 2 * limit
    received = received | {path: me.received(path, here) for path in asked if me.path(path) is not None}
    return items + [situation.item(situation.RECEIVED, strength, path) for path, strength in received.items() if strength > 0]


NATIVES = {"Agent.blackboard.write": _write, "Agent.blackboard.read": _read}

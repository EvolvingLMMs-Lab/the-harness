"""The blackboard: an object that the Agent contains, with the measured values of the tick that was the last to begin (`situation`).

Each tick writes all of it anew, by the program `measure` of the Agent and by nothing else. Anything the Agent does can `read` it."""

from __future__ import annotations

from typing import Any

from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import MEASURE
from harness_agent.app.component import having, native, only, takes

NAME = "blackboard"


def content(agent: str) -> dict[str, Any]:
    return {"items": [], "cause": None} | having(write=(native("Agent.blackboard.write"), only(agent)),
                                                 read=(native("Agent.blackboard.read"), only(agent)))


def _write(me: Any, arguments: dict[str, Any]) -> None:
    only_in(me, me.id(".."), MEASURE)
    me.change(me.content() | {"items": arguments["items"], "cause": arguments["cause"]})


@takes()
def _read(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    own = me.content()
    return {"items": own["items"], "cause": own["cause"]}


NATIVES = {"Agent.blackboard.write": _write, "Agent.blackboard.read": _read}

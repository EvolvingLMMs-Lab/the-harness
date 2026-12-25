"""The Agent of an agent's world: the content it begins with, and its own programs.

`start` is executed once, when the world begins. It has the Agent wait for external events, and its execution goes on: that is
the one execution that lasts as long as the agent does, over every restart, and all the agent does in its world it does
by it (`life_world`). `receive` is executed with what the App gives for each external event, `{"component", "kind", "object", ...}`.
"""

from __future__ import annotations

from typing import Any

from harness_agent.app import AGENT, NOBODY, InitialAgent, having, native
from harness_agent.world import EXTERNAL_EVENT

START = "start"
RECEIVE = "receive"


def _agent(_app: str) -> dict[str, Any]:
    return {"startup": START} | having(start=(native("Agent.start"), NOBODY), receive=(native("Agent.receive"), NOBODY))


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    me.wait(EXTERNAL_EVENT, RECEIVE)
    me.go_on()


def _receive(me: Any, _arguments: dict[str, Any]) -> None:
    """Take an external event. The record of this execution holds it. The execution goes on so that the code outside is told of
    it once this has taken effect, and not while the world is held."""
    me.go_on()


INITIAL_AGENT = InitialAgent(_agent, {f"{AGENT}.{START}": _start, f"{AGENT}.{RECEIVE}": _receive})

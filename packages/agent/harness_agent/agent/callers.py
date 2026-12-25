"""Which program of the Agent a program is a step of.

The permissions of an object say which object may call, and the Agent is one object, whether a node has it call or the model. A program
that is only for a step of a tick therefore also asks which program of the Agent called it."""

from __future__ import annotations

from typing import Any


def only_in(me: Any, agent: str, program: str) -> int:
    """Refuse whoever calls but this program of the Agent, which is given by its id. Gives the number of the execution that called."""
    cause = me.execution()["cause"]
    if cause["kind"] != "call" or (cause["object"], cause["program"]) != (agent, program):
        raise ValueError(f"only {program!r} of the Agent calls this")
    return cause["number"]

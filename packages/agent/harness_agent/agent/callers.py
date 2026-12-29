"""Which program of the Agent a program is a step of.

The permissions of an object say which object may call, and the Agent is one object, whether a node has it call or the model. A program
that is only for a step of a tick therefore also asks which program of the Agent called it."""

from __future__ import annotations

from typing import Any


def agent_of(me: Any) -> str:
    """The id of the Agent that an object is, or that contains it. It is an object of the top level."""
    return me.id("/" + me.path().split("/")[1])


def only_in(me: Any, agent: str, *programs: str) -> int:
    """Refuse whoever calls but one of these programs of the Agent, which is given by its id. Gives the number of the execution that called."""
    cause = me.execution()["cause"]
    if cause["kind"] != "call" or cause["object"] != agent or cause["program"] not in programs:
        raise ValueError(f"only {' or '.join(map(repr, programs))} of the Agent calls this")
    return cause["number"]

"""An object that is there for whoever wants it, as a gift is or what comes with a task: at the top level, contained in nothing, with programs by which it is read, passed on whole, and removed.
So another object can create the same in itself and have this one remove itself (`harness_agent.agent.accessories`).

The programs are source, as those of any object that a program creates, and are the same wherever the object is. `READ` gives the fields but for those that say how the object works, and
`WHOLE` gives these, too. One that has a `READ` or a `REMOVE` of its own keeps it. Who may call them is as the world has it for every object, unless the content says it.

CHOICES, REPLACEABLE: that what is given is at the top level, and the names of the programs."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

READ = "read"
WHOLE = "whole"
REMOVE = "remove"
NOT_WORN = "not_worn"  # the field that `harness_agent.agent.accessories` has in what is worn

PROGRAMS = {
    READ: f"""
def run(me, arguments):
    return {{name: value for name, value in me.content().items() if name not in ("programs", "parameters", "permissions", "location", "waits", {NOT_WORN!r})}}
""",
    WHOLE: """
def run(me, arguments):
    return {name: value for name, value in me.content().items() if name not in ("location", "waits")}
""",
    REMOVE: """
def run(me, arguments):
    me.remove()
"""}


def to_give(content: Mapping[str, Any]) -> dict[str, Any]:
    """The content with these programs."""
    return dict(content) | {"programs": PROGRAMS | (content.get("programs") or {}) | {WHOLE: PROGRAMS[WHOLE]}}


def give(me: Any, name: str, content: Mapping[str, Any]) -> str:
    """Create such an object. Gives its path. Its name gets a number if there is one of that name."""
    free = unused(lambda one: me.path(f"/{one}") is not None, name)
    me.create_at_top_level(free, to_give(content))
    return f"/{free}"


def unused(taken: Any, name: str) -> str:
    """This name, with a number if it is `taken`: one of these, or one of which this says so."""
    there = taken.__contains__ if isinstance(taken, Collection) else taken
    free, number = name, 1
    while there(free):
        number += 1
        free = f"{name}-{number}"
    return free


__all__ = ["NOT_WORN", "PROGRAMS", "READ", "REMOVE", "WHOLE", "give", "to_give", "unused"]

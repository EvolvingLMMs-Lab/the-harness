"""Which participant an object of the App is of, the same way for all of them.

It is the participant who made it, whatever the object calls that in its content (`MADE_BY`). If it was made by an object of the world, as what the
Agent sends is, or says nothing of that, it is the participant of the object that contains it, and so on outwards: of a message that was sent to
somebody it is the one the conversation is with. If none of them has one there is none.

Who brought something in from outside, as a workspace, did not make what goes on there. Such an object is of nobody by what its content says of who
that was; a component names the `read` of the objects it has of this kind (`Component.brought_in`). That it was brought in is an event, of who did that.

`natives` of the App puts these around the programs that the components bring, so no component does anything for it:
- `read` of every object also gives it, as `participant`. The names that the components have for it stay as they are, and if one of them is
  `participant` itself that is what is given. What contains the object and has it read to list it gets no more than before.
- What a component gives for an external event also has it: the participant the event is from, or if it is from none, that of the object.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from harness_agent.app.component import mine
from harness_agent.app.exchange import is_participant
from harness_agent.world.backends import Native

MADE_BY = ("participant", "sender", "publisher", "commenter", "creator")
ONLY = "only_participant"  # with this alone as argument `read` gives the participant and reads nothing else


def participant_of(me: Any, path: str) -> dict[str, str] | None:
    """The participant that the object of the App at a path is of. It is asked by a call that only reads; None if it does not say."""
    found = me.reads(path, "read", {ONLY: True})
    return found if is_participant(found) else None


def reading(function: Native, brought_in: bool = False) -> Native:
    """A program that is the `read` of an object, with its participant. `brought_in`: the object stands for something outside."""
    @functools.wraps(function)
    def read(me: Any, arguments: dict[str, Any]) -> Any:
        if arguments == {ONLY: True}:
            return own(me)
        found = function(me, arguments)
        by = me.caller()
        if isinstance(found, dict) and "participant" not in found and (by is None or by["id"] != me.id(mine(me, ".."))) and (of := own(me)) is not None:
            return {"participant": of} | found
        return found

    def own(me: Any) -> dict[str, str] | None:
        content = {} if brought_in else me.content()
        return next((content[name] for name in MADE_BY if is_participant(content.get(name))), None) or participant_of(me, mine(me, ".."))

    return read


def receiving(function: Callable[[Any, dict[str, Any]], Any]) -> Native:
    """The program by which a component takes an external event, with the participant of what happened."""
    @functools.wraps(function)
    def receive(me: Any, value: dict[str, Any]) -> Any:
        by, happened = value.get("participant"), function(me, value)
        if not isinstance(happened, dict):
            return happened
        of = by if is_participant(by) else None if happened["object"] is None else participant_of(me, happened["object"])
        return happened if of is None else happened | {"participant": of}

    return receive

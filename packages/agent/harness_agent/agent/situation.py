"""What is on the blackboard: items, each a measured value. A situation is all of them at the time of a trigger, and which of them
caused the tick.

An item is `{"what": text, "object": path or None, "value": number}`. What it is of is one of three: a signal, an event that came
into the world through the App, or a quantity of the world itself. An event is there only in the tick it causes, and so is a signal
that arrived. That signal can also be there as one that is received at the current location, which is another item.

A situation is `{"items": [item, ...], "cause": the number of one of them}`, as the content of the blackboard is."""

from __future__ import annotations

from typing import Any

from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL
from harness_agent.world.signals import MOST

ARRIVED = "signal that arrived"
RECEIVED = "signal received"  # at the current location of the Agent
CLOCK = "clock"  # seconds since the epoch
QUOTA = "remaining quota"  # 0 to 100
EXTERNAL = EXTERNAL_EVENT + " "  # followed by the component of the App, `/` and the kind, as in "external event chat/message"
WITHOUT_OBJECT = (CLOCK_EVENT, CLOCK, QUOTA)

# CHOICE, REPLACEABLE: an event is not measured. It has the value of the strongest signal there can be.
EVENT = MOST


def item(what: str, value: float, object: str | None = None) -> dict[str, Any]:
    return {"what": what, "object": object, "value": value}


def of_event(event: str, value: Any) -> dict[str, Any]:
    """The item for the event that causes a tick, from what the program that waits for it is given."""
    if event == SIGNAL:
        return item(ARRIVED, value["strength"], value["object"]["path"])
    if event == CLOCK_EVENT:
        return item(CLOCK_EVENT, EVENT)
    return item(f"{EXTERNAL}{value['component']}/{value['kind']}", EVENT, value["object"])


def known(what: Any) -> bool:
    """Whether there can be an item of this."""
    if not isinstance(what, str):
        return False
    component, separate, kind = what.removeprefix(EXTERNAL).partition("/")
    return what in (ARRIVED, RECEIVED, *WITHOUT_OBJECT) or what.startswith(EXTERNAL) and bool(component and separate and kind)


def found(situation: dict[str, Any], what: str, object: str | None) -> list[dict[str, Any]]:
    """The items of this about an object, or about any if none is given."""
    return [one for one in situation["items"] if one["what"] == what and object in (None, one["object"])]


def cause(situation: dict[str, Any]) -> dict[str, Any]:
    return situation["items"][situation["cause"]]

"""What is on the blackboard: items, each a measured value. A situation is all of them at the time of a trigger, and which of them
caused the tick.

An item is `{"what": text, "object": path or None, "value": number}`. What it is of is one of three: a signal, an event that came
into the world through the App, or a quantity of the world itself. What one change of the world has come to the Agent is in one
tick: an external event with the signals of what it had the App create, or all signals that arrive by one step to another location. Each is
an item, and is there only in that tick. A signal that arrived can also be there as one that is received at the current location, which is
another item. The strongest signal received there, but for those of the Agent itself and of what it contains, is always one more item.

CHOICE, REPLACEABLE: that all this is one tick and not one for each, and which of it `caused` the tick.

A situation is `{"items": [item, ...], "cause": the number of one of them}`, as the content of the blackboard is."""

from __future__ import annotations

from typing import Any

from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL
from harness_agent.world.signals import MOST

ARRIVED = "signal that arrived"
RECEIVED = "signal received"  # at the current location of the Agent
STRONGEST = "strongest signal received"  # at the same place; there is one at most, about the object that emits it
CLOCK = "clock"  # seconds since the epoch
QUOTA = "remaining quota"  # 0 to 100
EXTERNAL = EXTERNAL_EVENT + " "  # followed by the component of the App, `/` and the kind, as in "external event chat/message"
WITHOUT_OBJECT = (CLOCK_EVENT, CLOCK, QUOTA)

# CHOICE, REPLACEABLE: an event is not measured. It has the value of the strongest signal there can be.
EVENT = MOST


def item(what: str, value: float, object: str | None = None) -> dict[str, Any]:
    return {"what": what, "object": object, "value": value}


def of_event(event: str, value: Any) -> dict[str, Any]:
    """The item for an event, from what the program that waits for it is given."""
    if event == SIGNAL:
        return item(ARRIVED, value["strength"], value["object"]["path"])
    if event == CLOCK_EVENT:
        return item(CLOCK_EVENT, EVENT)
    return item(f"{EXTERNAL}{value['component']}/{value['kind']}", EVENT, value["object"])


def caused(came: list[dict[str, Any]]) -> int:
    """Which of the items that came together caused the tick, by its number: the external event if there is one, else the clock event if
    there is one, and else the signal that is received the strongest, of several that are the one whose object was created first. They
    are given in the order the world gives them, in which that is the first."""
    def rank(number: int) -> tuple[int, float]:
        what = came[number]["what"]
        return 2 if what.startswith(EXTERNAL) else 1 if what == CLOCK_EVENT else 0, came[number]["value"]

    return max(range(len(came)), key=rank)


def known(what: Any) -> bool:
    """Whether there can be an item of this."""
    if not isinstance(what, str):
        return False
    component, separate, kind = what.removeprefix(EXTERNAL).partition("/")
    return what in (ARRIVED, RECEIVED, STRONGEST, *WITHOUT_OBJECT) or what.startswith(EXTERNAL) and bool(component and separate and kind)


def found(situation: dict[str, Any], what: str, object: str | None = None, inside: str | None = None, caused: bool = False) -> list[dict[str, Any]]:
    """The items of this about an object, about any that is contained `inside` one, or about whatever object if neither is given. With
    `caused`, only the one that caused the tick."""
    return [one for one in ([cause(situation)] if caused else situation["items"]) if one["what"] == what and object in (None, one["object"])
            and (inside is None or one["object"] is not None and container(one["object"]) == inside)]


def container(path: str) -> str:
    """The path of what contains the object at a path."""
    return path.rpartition("/")[0] or "/"


def cause(situation: dict[str, Any]) -> dict[str, Any]:
    return situation["items"][situation["cause"]]

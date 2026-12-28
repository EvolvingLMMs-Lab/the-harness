"""What is on the blackboard: items, each a measured value. A situation is all of them at the time of a trigger.

An item is `{"what": text, "object": path or None, "value": number}`. One that came has also the `id` of the object that it is about, which no other object ever has, also not one that is
created at the same path later. In a record of an earlier version there is none. What it is of is one of three: a signal, an event that came
into the world through the App, or a quantity of the world itself. What came to the Agent and has the tick walked is an external event
or a signal that arrived (`arrives`). A clock event has it walked too, but is no item: it is no measured value, and in such a tick nothing came. What came by what the Agent does in a wake that is still in progress is an item of a kind of its own, `OWN`. Each of these is an item of its own, and is there only in the ticks that it is for: what one change of the
world brings can be for several ticks (`executions`). A signal that arrived by the same change and is for another tick is there as one that is
received, which is another item. All signals are of one location and as they are received there (`blackboard.received`). The strongest of them, but for those of the Agent itself and of what
it contains, is always one more item.

A situation is `{"items": [item, ...]}`, as the content of the blackboard is. In one of an earlier version there is also `cause`, the number of the only
item that a condition could judge as what came. It is read as if nothing else had come then (`read`). And there the clock event was an item. It is still read, but is nothing that came.

One change of the world can bring very many things, each of which is judged alone, by every node, beside all signals that are received (`executions`). So that this does not take
as long as the square of what came, a situation can keep where its items are (`Kept`). What is found in it is the same."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL
from harness_agent.world.signals import MOST

ARRIVED = "signal that arrived"
# What a call of a wake that is in progress brought about: the signal of an object that it created, which arrives because that was created, or the event that says that the call was done
# and gives nothing besides (`executions`). The value is that of the signal or of the event.
OWN = "done in a wake that goes on"
RECEIVED = "signal received"  # at the current location of the Agent, or where it was when that arrived which the tick is for
STRONGEST = "strongest signal received"  # at the same place; there is one at most, about the object that emits it
CLOCK = "clock"  # seconds since the epoch
TIME_OF_DAY = "time of day"  # hours since midnight, 0 to 24
QUOTA = "remaining quota"  # 0 to 100, whatever the strengths are
EXTERNAL = EXTERNAL_EVENT + " "  # followed by the component of the App, `/` and the kind, as in "external event chat/message"
WITHOUT_OBJECT = (CLOCK, TIME_OF_DAY, QUOTA)

# The quantities of the world that have a range of their own, from 0 to this. They are no strengths, and are compared with none.
RANGES = {TIME_OF_DAY: 24.0, QUOTA: 100.0}

# CHOICE, REPLACEABLE: an event is not measured. It has the value of the strongest signal there can be.
EVENT = MOST


class Kept(dict):
    """A situation that keeps by what its items are found (`found`), which of them came (`came`), and what there is besides (`alone`), each from when that is asked for first. Nothing
    of it changes after that. It is the same dict as without this, and a copy of it is a plain one."""

    def __init__(self, situation: dict[str, Any], only: dict[str, Any] | None = None, besides: Kept | None = None) -> None:
        super().__init__(situation)
        self._only, self._besides = only, besides  # as `alone` makes it: the one thing that came, and the situation without anything that came
        self._by: dict[Any, list[dict[str, Any]]] | None = None
        self._came: list[dict[str, Any]] | None = None

    def __reduce__(self) -> tuple[Any, ...]:
        return dict, (dict(self),)

    def named(self, what: str, object: str | None) -> list[dict[str, Any]]:
        """The items of this, in their order: those about an object if one is given, else whatever they are about."""
        if self._only is not None:
            rest = self._besides.named(what, object)
            return [self._only, *rest] if self._only["what"] == what and object in (None, self._only["object"]) else rest
        if self._by is None:
            by: dict[Any, list[dict[str, Any]]] = {}
            for one in self["items"]:
                by.setdefault(one["what"], []).append(one)
                by.setdefault((one["what"], one.get("object")), []).append(one)
            self._by = by
        return self._by.get(what if object is None else (what, object), [])

    def came(self) -> list[dict[str, Any]]:
        if self._came is None:
            self._came = [one for one in ([self._only] if self._only is not None else read(self)["items"]) if arrives(one["what"])]
        return self._came

    def besides(self) -> Kept:
        """This without anything that came."""
        if self._besides is None:
            besides = Kept({"items": [one for one in self["items"] if not arrives(one["what"])]})
            self._besides = besides._besides = besides
        return self._besides


def kept(situation: dict[str, Any]) -> Kept:
    """A situation as one that keeps where its items are. It is not to change from then on."""
    return situation if isinstance(situation, Kept) else Kept(situation)


def item(what: str, value: float | None, object: str | None = None, id: str | None = None) -> dict[str, Any]:
    return {"what": what, "object": object, "value": value} | ({} if id is None else {"id": id})


def greatest(what: str | None) -> float:
    """The end of the range that a value of this is in, which begins at 0. The clock has none."""
    return RANGES.get(what, MOST)


def time_of_day(clock: float) -> float:
    """From what the clock shows. CHOICE, REPLACEABLE: in the time zone of the computer that the world is on."""
    there = datetime.fromtimestamp(clock)
    return there.hour + there.minute / 60 + (there.second + there.microsecond / 1e6) / 3600


def of_event(event: str, value: Any, id: str | None = None) -> dict[str, Any]:
    """The item for an event, from what the program that waits for it is given. An external event says only the path of the object it is about; `id` is the id of that."""
    if event == OWN:
        return item(OWN, value["value"], value["object"], value.get("id"))
    if event == SIGNAL:
        return item(ARRIVED, value["strength"], value["object"]["path"], value["object"].get("id"))
    return item(f"{EXTERNAL}{value['component']}/{value['kind']}", EVENT, value["object"], id)


def as_event(item: dict[str, Any], event: Any) -> dict[str, Any]:
    """What a program that waits for it is given, from an item that came (`of_event`), and all that the App gave of an external `event`."""
    if item["what"] == ARRIVED:
        return {"event": SIGNAL, "value": {"object": {"path": item["object"], "id": item.get("id")}, "strength": item["value"]}}
    if item["what"] == OWN:  # that it was so when it came stays, however long it is until its tick
        return {"event": OWN, "value": {"object": item["object"], "value": item["value"], "id": item.get("id")}}
    return {"event": EXTERNAL_EVENT, "value": event, "id": item.get("id")}


def arrives(what: str) -> bool:
    """Whether an item of this came to the Agent, and is not a quantity that is there all the time."""
    return what in (ARRIVED, OWN) or what.startswith(EXTERNAL)


def read(situation: dict[str, Any]) -> dict[str, Any]:
    """A situation as it was recorded, in the way they are now. In one of an earlier version the clock says what the time of day was."""
    items = situation["items"]
    if situation.get("cause") is not None:
        items = [one for number, one in enumerate(items) if number == situation["cause"] or not arrives(one["what"])]
    if not any(one["what"] == TIME_OF_DAY for one in items):
        items = [also for one in items for also in ([one, item(TIME_OF_DAY, time_of_day(one["value"]))] if one["what"] == CLOCK else [one])]
    return {"items": items}


def came(situation: dict[str, Any]) -> list[dict[str, Any]]:
    """The items that came, in the order they came."""
    return list(situation.came()) if isinstance(situation, Kept) else [one for one in read(situation)["items"] if arrives(one["what"])]


def causes(situation: dict[str, Any]) -> list[dict[str, Any]]:
    """What had the tick walked: the items that came, or if nothing did the clock event, which has no value."""
    return came(situation) or [next((one for one in situation["items"] if one["what"] == CLOCK_EVENT), item(CLOCK_EVENT, None))]


def alone(situation: dict[str, Any], came: dict[str, Any]) -> dict[str, Any]:
    """The situation as if nothing but this had come."""
    if isinstance(situation, Kept):
        besides = situation.besides()
        return Kept({"items": [came, *besides["items"]]}, came, besides)
    return {"items": [came, *(one for one in situation["items"] if not arrives(one["what"]))]}


def cause(situation: dict[str, Any]) -> dict[str, Any]:
    """What had the tick walked (`causes`), in short: the item, or if there are several one for all of them, with the greatest value there is, and `each` of them. The ids are left out."""
    every = [item(one["what"], one["value"], one["object"]) for one in causes(situation)]
    return every[0] if len(every) == 1 else item(together(one["what"] for one in every), max(one["value"] for one in every)) | {"each": every}


def together(whats: Any) -> str:
    """What several items are of, each once."""
    return " or ".join(dict.fromkeys(whats))


def known(what: Any) -> bool:
    """Whether there can be an item of this."""
    if not isinstance(what, str):
        return False
    component, separate, kind = what.removeprefix(EXTERNAL).partition("/")
    return what in (ARRIVED, OWN, RECEIVED, STRONGEST, *WITHOUT_OBJECT) or what.startswith(EXTERNAL) and bool(component and separate and kind)


def found(situation: dict[str, Any], what: str, object: str | None = None, inside: str | None = None, id: str | None = None, no_object: bool = False) -> list[dict[str, Any]]:
    """The items of this about an object, about any that is contained `inside` one, about none with `no_object`, or whatever they are about if nothing of that is given. With an `id`
    the object has to have that one; of an item without one that is not known, and then the path says which it is."""
    among = situation.named(what, object) if isinstance(situation, Kept) else situation["items"]
    return [one for one in among if one["what"] == what and object in (None, one["object"]) and (id is None or one.get("id") in (None, id))
            and (not no_object or one["object"] is None) and (inside is None or one["object"] is not None and container(one["object"]) == inside)]


def itself(item: dict[str, Any]) -> dict[str, Any]:
    """How a condition names what came, and nothing else: what it is, and which object it is about, or that it is about none."""
    if item["object"] is None:
        return {"what": item["what"], "no_object": True}
    return {"what": item["what"], "object": item["object"]} | ({"id": item["id"]} if item.get("id") is not None else {})


def container(path: str) -> str:
    """The path of what contains the object at a path."""
    return path.rpartition("/")[0] or "/"

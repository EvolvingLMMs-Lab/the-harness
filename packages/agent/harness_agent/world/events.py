"""Why a program is executed, and the events it can wait for.

After the startup of a world's initial objects a program is executed for one of two reasons: a program that
is being executed calls it, or an event it waits for occurs. What an object waits for is a part of its
content, the field `waits`: a list of `{"event": kind, "program": name}`, for a clock event with `"time"`. If it also has `"every"`, a
number of seconds, it is for that time and all that follow it at this interval: the wait stays as it is, whatever becomes of an execution, and
the world keeps up to which time it has looked for it (`next_time`). Times that went by while nobody looked are one event. Without it the wait is over then. For a signal
it can have `"object"`, the id of the only object whose signal is waited for, `"without"`, the id of an object whose signal and
those of all it contains are not waited for, and `"strength"`, the least that it has to be received with; that number belongs
to the wait and not to the signal. A wait with `"together": true` has the program executed once for all that one change of the
world has occur for it, with `{"events": [{"event": kind, "value": value}, ...]}` (`World.event_occurred`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from harness_agent.world.backends import Refused

if TYPE_CHECKING:
    from harness_agent.world.objects import WorldObject

EXTERNAL_EVENT = "external event"  # enters the world at one object, `InitialState.external_events_enter_at`
CLOCK_EVENT = "clock event"  # the clock of the world reaches a time
SIGNAL = "signal"  # of an object, arrives at the current location of the object that waits; the world finds it itself (`arrivals`)
EVENTS = (EXTERNAL_EVENT, CLOCK_EVENT, SIGNAL)


def check_event(event: Any) -> None:
    if event not in EVENTS:
        raise Refused(f"there is no event {event!r}; the events are {', '.join(EVENTS)}")


def check_time(time: Any, what: str = "time") -> None:
    try:
        if type(time) in (int, float) and math.isfinite(time):
            return
    except OverflowError:  # an int beyond every float
        pass
    raise Refused(f"a {what} is a finite number, not {time!r}")


def waiting_for(event: Any, program: Any, time: Any = None, object: str | None = None, strength: Any = None,
                without: str | None = None, together: Any = False, every: Any = None) -> dict[str, Any]:
    """One wait as it is written in a content. `object` and `without` are ids."""
    check_event(event)
    if type(together) is not bool:
        raise Refused("together is true or false")
    wait = {"event": event, "program": program} | ({"together": True} if together else {})
    if event != CLOCK_EVENT and (time is not None or every is not None):
        raise Refused(f"only a {CLOCK_EVENT} is waited for with a time or an interval")
    if event == SIGNAL:
        if object is not None:
            wait["object"] = object
        if without is not None:
            wait["without"] = without
        if strength is not None:
            check_time(strength, "strength")
            wait["strength"] = strength
        return wait
    if object is not None or strength is not None or without is not None:
        raise Refused(f"only a {SIGNAL} is waited for with an object, without one, or with a strength")
    if event == CLOCK_EVENT:
        check_time(time)
        if every is None:
            return wait | {"time": time}
        check_time(every, "interval")
        if every <= 0:
            raise Refused(f"an interval is more than 0 seconds, not {every!r}")
        return wait | {"time": time, "every": every}
    return wait


def next_time(wait: dict[str, Any], reached: float | None) -> float:
    """The next time that a wait for the clock is for, when all up to the one that is `reached` are past; None if none is."""
    if reached is None or reached < wait["time"]:
        return wait["time"]
    following = wait["time"] + (math.floor((reached - wait["time"]) / wait["every"]) + 1) * wait["every"]
    return following if following > reached else math.nextafter(reached, math.inf)  # the interval is less than what the numbers can tell apart


@dataclass(frozen=True)
class Startup:
    """The cause of an execution: the world began with the object."""


@dataclass(frozen=True)
class Event:
    """The cause of an execution: an event the object waited for. The arguments hold what came with it."""

    kind: str


@dataclass(frozen=True)
class Call:
    """The cause of an execution: the execution that called the program."""

    number: int
    object: WorldObject
    path: str
    program: str


Cause = Startup | Event | Call


@dataclass(frozen=True)
class Occurred:
    """What became of an event. An external event enters the world, or `reason` says why it did not and it changed
    nothing; the others always enter. `executions` are the numbers of all executions it caused, calls included, and of those that failed, also if
    it did not enter."""

    entered: bool
    reason: str | None = None
    executions: tuple[int, ...] = ()

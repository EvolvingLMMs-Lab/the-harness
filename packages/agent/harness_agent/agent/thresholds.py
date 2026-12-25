"""The thresholds of conditions: how one is kept, and how a value is compared with it.

CHOICE, REPLACEABLE: a threshold is a number on the scale of the value it is compared with. A strength, an event and the remaining quota
are from 0 to 100, the clock shows seconds since the epoch. Whoever is not in this file takes a threshold as a value that only the two
operations here can read:

    initial(what, direction, number)       the threshold that a new condition begins with
    holds(threshold, direction, value, what)  whether the condition holds for a value

None of the numbers was measured. Those here make a condition as easy to hold as the scale allows."""

from __future__ import annotations

import math
from typing import Any

from harness_agent.agent.situation import CLOCK

NOT_BELOW = "not below"
NOT_ABOVE = "not above"
DIRECTIONS = (NOT_BELOW, NOT_ABOVE)

# What can be tuned, all of it here.
EASY = {NOT_BELOW: 0.0, NOT_ABOVE: 100.0}


def initial(what: str | None, direction: str, number: Any = None) -> Any:
    """The threshold for values of a kind (`situation`), None for whatever caused the tick: the given number, or without one a threshold
    that is easy to hold."""
    if number is None:
        if what == CLOCK:
            raise ValueError("a threshold for the clock is a time, and has to be given")
        return EASY[direction]
    if type(number) not in (int, float) or not math.isfinite(number):
        raise ValueError(f"a threshold is a finite number, not {number!r}")
    return number


def holds(threshold: Any, direction: str, value: float, what: str) -> bool:
    return value >= threshold if direction == NOT_BELOW else value <= threshold

"""The thresholds of conditions: how one is kept, how a value is compared with it, and how it changes.

CHOICE, REPLACEABLE: all of this file. Whoever is not in it takes a threshold as a value that only the six operations here can read, and has
neither a formula nor a number of them. Each only computes. `what` is what the value is of (`situation`), None for whatever caused the tick.

    initial(what, direction, draw, number)          the threshold that a new condition begins with
    holds(threshold, what, direction, value)        whether the condition holds for a value
    triggered(threshold, what, direction)           after the node was triggered
    after_wake(threshold, what, direction, due)     after a wake that the node began, whether or not the model was due to be woken
    passed(threshold, what, direction, seconds)     after a time
    inherited(threshold, source, target, draw, values)  of a node that another produced. `source` and `target` are `(what, direction)` of
                                                    the old and the new condition; the new one holds for each of the `values`

A `draw` is a number at least 0 and below 1, from the world.

A threshold is a number on the scale of the value it is compared with. A strength, an event and the remaining quota are from 0 to 100. The
clock shows seconds since the epoch, which have no scale: a threshold for it is `{"at": time, "given": time}`, and its scale is a stretch of
`CLOCK_RANGE` around the time that was given.

How it changes is one rule for every value and both directions. Its hardness is how far it is on the scale from where every value holds:
for "not below" the threshold, for "not above" 100 less that. Every change goes a share of the way that is left to one of two ends, to
`EASIEST`, where it is easy to hold, or to `HARDEST`, which is never reached: the greatest value there can be always holds. That
time passes goes on all the while, so a node that is triggered often stays near the easy end, and one that is not
gets harder to trigger; nothing counts how often or how long ago that was."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from harness_agent.agent.situation import CLOCK

NOT_BELOW = "not below"
NOT_ABOVE = "not above"
DIRECTIONS = (NOT_BELOW, NOT_ABOVE)

# What can be tuned, all of it here. None of the numbers was measured.
EASIEST = 5.0  # hardness
HARDEST = 100.0
INITIAL = 22.0  # hardness, before the random perturbation
TRIGGERED = 0.10  # share of the way to the easy end, for each trigger
DUE = 0.10  # and once more, when the model was due to be woken
NOT_DUE = 0.03  # share of the way to the hard end when it was not, after what the trigger did is taken back
HALF_WAY = 60 * 86400.0  # seconds in which half of the way to the hard end is gone
INITIAL_PERTURBATION = 0.20  # at most, up or down, as a share of the way from the easy end
INHERITED_PERTURBATION = 0.10
CLOCK_RANGE = 7 * 86400.0  # seconds


def initial(what: str | None, direction: str, draw: float, number: Any = None) -> Any:
    """With a number, that one, as whoever adds a condition gives it."""
    if number is None:
        if what == CLOCK:
            raise ValueError("a threshold for the clock is a time, and has to be given")
        return _threshold(_perturbed(INITIAL, INITIAL_PERTURBATION, draw), None, direction)
    if type(number) not in (int, float) or not math.isfinite(number):
        raise ValueError(f"a threshold is a finite number, not {number!r}")
    if what == CLOCK:
        return {"at": number, "given": number}
    return number if _hardness(number, what, direction) < HARDEST else _threshold(HARDEST, None, direction)


def holds(threshold: Any, what: str | None, direction: str, value: float) -> bool:
    at = threshold["at"] if what == CLOCK else threshold
    return value >= at if direction == NOT_BELOW else value <= at


def triggered(threshold: Any, what: str | None, direction: str) -> Any:
    return _moved(threshold, what, direction, lambda hardness: _easier(hardness, TRIGGERED))


def after_wake(threshold: Any, what: str | None, direction: str, due: bool) -> Any:
    def moved(hardness: float) -> float:
        if due:
            return _easier(hardness, DUE)
        return _harder(max(hardness, EASIEST + (hardness - EASIEST) / (1 - TRIGGERED)), 1 - NOT_DUE)

    return _moved(threshold, what, direction, moved)


def passed(threshold: Any, what: str | None, direction: str, seconds: float) -> Any:
    return _moved(threshold, what, direction, lambda hardness: _harder(hardness, 2.0 ** (-max(0.0, seconds) / HALF_WAY)))


def inherited(threshold: Any, source: tuple[str | None, str], target: tuple[str | None, str], draw: float, values: Iterable[float] = ()) -> Any:
    what, direction = target
    if what == CLOCK and source[0] != CLOCK:
        raise ValueError("a threshold for the clock is inherited only from one for the clock")
    given = threshold["given"] if what == CLOCK else None
    new = _threshold(_perturbed(_hardness(threshold, *source), INHERITED_PERTURBATION, draw), given, direction)
    for value in values:
        if not holds(new, what, direction, value):
            new = value if given is None else {"at": value, "given": given}
    return new


def _easier(hardness: float, share: float) -> float:
    return min(hardness, EASIEST + (hardness - EASIEST) * (1 - share))


def _harder(hardness: float, left: float) -> float:
    return HARDEST - (HARDEST - hardness) * left


def _perturbed(hardness: float, most: float, draw: float) -> float:
    return EASIEST + (hardness - EASIEST) * (1 + most * (2 * draw - 1))


def _scale(given: float | None, direction: str) -> tuple[float, float]:
    """Where the hardness is 0, and what one more of it adds to the threshold."""
    sign = 1.0 if direction == NOT_BELOW else -1.0
    if given is None:
        return (0.0 if direction == NOT_BELOW else 100.0), sign
    one = sign * CLOCK_RANGE / 100
    return given - INITIAL * one, one


def _hardness(threshold: Any, what: str | None, direction: str) -> float:
    at, given = (threshold["at"], threshold["given"]) if what == CLOCK else (threshold, None)
    zero, one = _scale(given, direction)
    return (at - zero) / one


def _threshold(hardness: float, given: float | None, direction: str) -> Any:
    zero, one = _scale(given, direction)
    at = zero + min(hardness, math.nextafter(HARDEST, 0)) * one
    return at if given is None else {"at": at, "given": given}


def _moved(threshold: Any, what: str | None, direction: str, move: Any) -> Any:
    hardness = _hardness(threshold, what, direction)
    if (moved := move(hardness)) == hardness:
        return threshold
    return _threshold(moved, threshold["given"] if what == CLOCK else None, direction)

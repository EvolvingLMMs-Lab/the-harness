"""The thresholds of conditions: how one is kept, how a value is compared with it, and how it changes.

CHOICE, REPLACEABLE: all of this file. Whoever is not in it takes a threshold as a value that only the seven operations here can read, and has
neither a formula nor a number of them. Each only computes. `what` is what the value is of (`situation`), None if the judgment does not say of
what: it is of whatever came. That is all they are told of a judgment; which node it is of they do not know. What the others rely on: one of
whatever came holds for all that can come when it begins without a number. After that it changes as every other does, and holds for all that can
come as long as each change of it that makes it harder is told that it is to be `for_the_least`.

    initial(what, direction, draw, number, ...)     the threshold that a new judgment begins with, perturbed whether or not a number is given
        seconds                                     for the clock only: neither the perturbation nor all triggers and wakes there can be make it
                                                    easier than the number by as much as that
        paired                                      the same condition has a judgment of the same item in the other direction. Then it is only
                                                    made easier, so that all that the two were given for holds, also if that is one value
        below, above                                in place of a number: between these two, and neither of them
    set_to(what, direction, number, was)            the threshold of a judgment that is there already, by the number it is given: that one. `was`
                                                    is the one it had; what was read of it can be given back, also of the clock
    holds(threshold, what, direction, value)        whether the condition holds for a value
    triggered(threshold, what, direction)           after the node was triggered
    after_wake(threshold, what, direction, due, was, for_the_least)  after a wake that the node began, whether or not the model was due to be woken. `was` is the
                                                    threshold when that wake's trigger came, before it changed by that; None if it is not known
    passed(threshold, what, direction, seconds, for_the_least)  after a time
    inherited(threshold, source, target, draw, values)  of a node that another produced. `source` and `target` are `(what, direction)` of
                                                    the old and the new condition; the new one holds for each of the `values`

A `draw` is a number at least 0 and below 1, from the world. `for_the_least` is whether one that holds for the least strength there is has to go on doing so, however hard it gets.

A threshold is a number on the scale of the value it is compared with, which goes from 0 to the greatest value there is of that (`situation.greatest`). All hardness is a
share of that scale, from 0 to 1 on it. So nothing here depends on how large the greatest strength is: a strength is only ever compared as a share of it.
The clock shows seconds since the epoch, which have no scale: a threshold for it is `{"at": time, "given": time}`, and its scale is a stretch of
`CLOCK_RANGE` around the time that was given, or of the `seconds` that were given with it, which are then in it too. The easiest end of a scale
is the share `CLOCK_INITIAL` of it away from the time that was given, so the threshold stays within these seconds.

How it changes is one rule for both directions. Its hardness is how far it is on the scale from where every value holds: for "not below" the
threshold, for "not above" the greatest value less that, as a share of the scale. A new one is below the least strength there is, `signals.LEAST_RECEIVED`, so a node
that judges whatever came by it is triggered by everything. Every change goes a share of the way that is left to one of two ends: to 0, where
it is easy to hold, or to a hard one. It never gets to an end, so each trigger makes a difference, and so does what is drawn. That time passes
goes on all the while, so a node that is triggered often stays near the easy end, and one that is not gets harder to trigger; nothing counts how
often or how long ago that was.

The hard end is `HARDEST` whatever is judged, whatever came as well as what a judgment names: beyond every value. A node that wakes the model for nothing again and
again, or that is not triggered for very long, holds for nothing in the end. What it handled is then left to others. One that is `for_the_least` has another end, the least strength
there is, and goes there in the same way: it gets harder too, and stays short of that. CHOICE, REPLACEABLE: that it can come as near to it as to any other end.
Nothing else keeps a node easy but that it is triggered. Only as the time passes one of the clock or of the time of day goes to another end, `WITHIN_HARDEST`, and what is beyond that stays. So neither a
trigger nor the time takes the time of day out of its range.

After a trigger the threshold is always easier to hold, and after a wake for which the model was due easier once more. After one for which it was
not due, what its own trigger took away is given back, and then it gets harder. How much that was follows from where the threshold was at the trigger, not from where it is when the wake
ends: when several wakes go on at the same time others changed it in between. So as many at the same time do about what they do one after another.
CHOICE, REPLACEABLE: that just this is given back. The exceptions: a hardness of 0 or less, as one of a pair can have that was given
so, for which every value holds already and nothing is easier until the time has made it harder; and where there is no way left to the hard end."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from harness_agent.agent.situation import CLOCK, TIME_OF_DAY, greatest
from harness_agent.world import signals

NOT_BELOW = "not below"
NOT_ABOVE = "not above"
DIRECTIONS = (NOT_BELOW, NOT_ABOVE)

# What can be tuned, all of it here. `DUE` and `NOT_DUE` were chosen by replaying what came in a real run of three hours; none of the others was measured.
INITIAL = 0.5  # hardness, before the random perturbation, as a share of that of the least strength there is
HARDEST = 1.2  # hardness; more than 1, so that no value holds
TRIGGERED = 0.10  # share of the hardness that each trigger takes away
DUE = 0.50  # and once more, when the model was due to be woken
NOT_DUE = 0.05  # share of the way to the hard end when it was not, after what the trigger did is taken back
HALF_WAY = 60 * 86400.0  # seconds in which half of the way to the hard end is gone
INITIAL_PERTURBATION = 0.20  # at most, up or down, as a share of the hardness
INHERITED_PERTURBATION = 0.10
GIVEN_PERTURBATION = 0.02  # at most, up or down, of one that begins with a number, as a share of the scale; and no more than `INITIAL_PERTURBATION`
TIME_PERTURBATION = 900.0  # seconds, in place of that for the clock and the time of day
GAP_PERTURBATION = 0.25  # and no more than this share of the distance, of one that begins between two values
CLOCK_RANGE = 7 * 86400.0  # seconds
CLOCK_INITIAL = 0.22  # hardness of the time that is given for a threshold for the clock
WITHIN_HARDEST = 1.0  # as the time passes, of the clock and the time of day

DAY = 86400.0  # seconds
ROUNDING = 1e-9  # share of a number; more than all errors of computing with it


def initial(what: str | None, direction: str, draw: float, number: Any = None, seconds: float | None = None, *, paired: bool = False,
            below: float | None = None, above: float | None = None) -> Any:
    """Where it can be is determined first, and then it is drawn from there, so that two that are drawn differently are different."""
    if below is not None and above is not None:
        number = (below + above) / 2
    if number is None:
        if what == CLOCK:
            raise ValueError("a threshold for the clock is a time, and has to be given")
        return _threshold(_perturbed(INITIAL * _least(), INITIAL_PERTURBATION, draw), what, None, direction)
    _check(number)
    if what == CLOCK:
        if seconds is not None:
            return _threshold(_perturbed(CLOCK_INITIAL, INITIAL_PERTURBATION, draw), what, {"given": number, "seconds": seconds}, direction)
        harder = _drawn(-TIME_PERTURBATION, 0.0 if paired else TIME_PERTURBATION, draw)
        return {"at": number + (harder if direction == NOT_BELOW else -harder), "given": number}
    hardness = min(max(_hardness(number, what, direction), 0.0), 1.0)
    if hardness == 0:  # a share of it would be nothing
        if not paired:
            return initial(what, direction, draw)
        return _threshold(_drawn(-INITIAL_PERTURBATION * INITIAL * _least(), 0.0, draw), what, None, direction)
    most = min(INITIAL_PERTURBATION * hardness, TIME_PERTURBATION / DAY if what == TIME_OF_DAY else GIVEN_PERTURBATION)
    if below is not None and above is not None:
        most = min(most, GAP_PERTURBATION * (above - below) / greatest(what))
    hardest = hardness if paired else min(hardness + most, 1.0)
    if what is None and hardness < _least():  # it begins below that, whatever is drawn
        hardest = min(hardest, _short_of(_least()))
    return _threshold(_drawn(hardness - most, hardest, draw), what, None, direction)


def set_to(what: str | None, direction: str, number: Any, was: Any = None) -> Any:
    """One that is harder than the scale goes is as hard as that, or as the one that it had if that is harder. And so for one that is easier."""
    if what == CLOCK:
        if isinstance(number, dict) and isinstance(was, dict) and number | {"at": was["at"]} == was:  # as it was read, a while ago
            _check(number.get("at"))
            return number
        _check(number)
        return {"at": number, "given": number}
    _check(number)
    hardness, had = _hardness(number, what, direction), 0.0 if was is None else _hardness(was, what, direction)
    least, most = min(0.0, had), max(1.0, had)
    return number if least <= hardness <= most else _threshold(min(max(hardness, least), most), what, None, direction)


def holds(threshold: Any, what: str | None, direction: str, value: float) -> bool:
    at = threshold["at"] if what == CLOCK else threshold
    return value >= at if direction == NOT_BELOW else value <= at


def triggered(threshold: Any, what: str | None, direction: str) -> Any:
    return _moved(threshold, what, direction, lambda hardness: _easier(hardness, TRIGGERED))


def after_wake(threshold: Any, what: str | None, direction: str, due: bool, was: Any = None, *, for_the_least: bool = False) -> Any:
    def moved(hardness: float) -> float:
        if due:
            return _easier(hardness, DUE)
        # What the trigger did is taken back.
        taken = hardness / (1 - TRIGGERED) - hardness if was is None else _hardness(was, what, direction) * TRIGGERED
        return _harder(hardness, hardness + max(taken, 0), NOT_DUE, _hard_end(for_the_least))

    return _moved(threshold, what, direction, moved)


def passed(threshold: Any, what: str | None, direction: str, seconds: float, *, for_the_least: bool = False) -> Any:
    def moved(hardness: float) -> float:
        end = WITHIN_HARDEST if what in (CLOCK, TIME_OF_DAY) else _hard_end(for_the_least)
        return hardness if seconds <= 0 else _harder(hardness, hardness, 1 - 2.0 ** (-seconds / HALF_WAY), end)

    return _moved(threshold, what, direction, moved)


def inherited(threshold: Any, source: tuple[str | None, str], target: tuple[str | None, str], draw: float, values: Iterable[float] = ()) -> Any:
    """It is made easy enough for each of the values before it is perturbed, so that two that are drawn differently are different."""
    what, direction = target
    if what == CLOCK and source[0] != CLOCK:
        raise ValueError("a threshold for the clock is inherited only from one for the clock")
    given = threshold if what == CLOCK else None
    values = list(values)
    as_thresholds = [value if given is None else given | {"at": value} for value in values]
    hardness = _hardness(threshold, *source)
    most = [_hardness(value, what, direction) for value in as_thresholds]
    hardness = min([hardness, *(one / (1 + INHERITED_PERTURBATION) for one in most)])
    new = _threshold(_perturbed(hardness, INHERITED_PERTURBATION, draw), what, given, direction)
    for value, exactly in zip(values, as_thresholds):
        if not holds(new, what, direction, value):
            new = exactly
    return new


def _check(number: Any) -> None:
    if type(number) not in (int, float) or not math.isfinite(number):
        raise ValueError(f"a threshold is a finite number, not {number!r}")


def _least() -> float:
    """The hardness of the least strength there is."""
    return signals.LEAST_RECEIVED / signals.MOST


def _hard_end(for_the_least: bool) -> float:
    return _least() if for_the_least else HARDEST


def _harder(hardness: float, before: float, share: float, end: float) -> float:
    """The hardness that is a share of the way from `before` to an end, and short of that; what is beyond the end stays."""
    return max(hardness, min(before + (end - before) * share, _short_of(end))) if hardness < end else hardness


def _short_of(end: float) -> float:
    return end * (1 - ROUNDING)


def _easier(hardness: float, share: float) -> float:
    return min(hardness, hardness * (1 - share))


def _perturbed(hardness: float, most: float, draw: float) -> float:
    return hardness * (1 + most * (2 * draw - 1))


def _drawn(low: float, high: float, draw: float) -> float:
    return low + (high - low) * draw


def _scale(what: str | None, given: dict[str, float] | None, direction: str) -> tuple[float, float]:
    """Where the hardness is 0, and what is added to the threshold from there to a hardness of 1. Of the clock a threshold is `given` that has the same scale."""
    sign = 1.0 if direction == NOT_BELOW else -1.0
    if given is None:
        most = greatest(what)
        return (0.0 if direction == NOT_BELOW else most), sign * most
    whole = sign * given.get("seconds", CLOCK_RANGE)
    return given["given"] - CLOCK_INITIAL * whole, whole


def _hardness(threshold: Any, what: str | None, direction: str) -> float:
    at, given = (threshold["at"], threshold) if what == CLOCK else (threshold, None)
    zero, whole = _scale(what, given, direction)
    return (at - zero) / whole


def _threshold(hardness: float, what: str | None, given: dict[str, float] | None, direction: str) -> Any:
    zero, whole = _scale(what, given, direction)
    at = zero + hardness * whole
    return at if given is None else given | {"at": at}


def _moved(threshold: Any, what: str | None, direction: str, move: Any) -> Any:
    hardness = _hardness(threshold, what, direction)
    if (moved := move(hardness)) == hardness:
        return threshold
    return _threshold(moved, what, threshold if what == CLOCK else None, direction)

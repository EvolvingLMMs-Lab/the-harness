"""How strong the signal of an object is, and how strong it still is some steps away.

CHOICE, REPLACEABLE: that every object emits a signal, that its strength is determined when it is created and stays, and
that the signal gets weaker with the distance are rules of the world. How the numbers are computed is not one of
them. All of that is in this file and in no other: another way to compute them is another file with the same three
operations and the same two numbers.

    strengths(creations, seed, noted)  the strengths of objects that are being created together in one place
    received(strength, distance)       what is left of a strength so many steps away
    listed(places)                     the signals that are received at a location, the strongest first
    MOST                               no strength is more than this number, and so none is received stronger
    LEAST_RECEIVED                     no signal that is received is weaker than this number

What the rest of the world can rely on: a strength is a number; more is stronger; 0 or less received is not received; a
stronger signal is not received weaker than another from the same distance, and none is received stronger from farther away.
It cannot rely on how much a step takes, or on what a strength was computed from.

How it is computed now, on a scale from 0 to 100. A strength is `START`, less `LAYER` for each object that contains the new one, less
`CROWD` times the binary logarithm of 1 + c / `CROWD_SCALE`, and a drawn number between -`DRAW` and +`DRAW`, kept between `LEAST` and
`MOST`. c is how many objects were created just before in the same place, each counting half after every `CROWD_HALF_LIFE`; those
created together count for each other. The number is drawn by the seed of the world from the name of the creation, which nobody
chooses. Each step takes `STEP`.

None of the numbers was measured. They keep three relations:
    LEAST > 4 * STEP                                                    every signal is received four steps away
    2 * LAYER - CROWD * log2(1 + 7 / CROWD_SCALE) > 2 * DRAW            what the App contains is stronger than any message
    DRAW < STEP / 2                                                     one step makes more of a difference than what is drawn
"""

from __future__ import annotations

import hashlib
import heapq
import hmac
import math
from collections.abc import Iterable, Iterator, Sequence
from itertools import count
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from harness_agent.world.arrivals import Creation

# What can be tuned, all of it here.
START = 94.0
LAYER = 6.0
CROWD = 6.0
CROWD_SCALE = 8.0
CROWD_HALF_LIFE = 1800.0  # seconds
DRAW = 3.0
LEAST = 45.0
MOST = 100.0
STEP = 10.0
DECIMALS = 1  # of every strength, emitted or received

LEAST_RECEIVED = 10.0 ** -DECIMALS


def strengths(creations: Sequence[Creation], seed: bytes, noted: Any) -> tuple[list[float], Any]:
    """The strength of each of some objects that are created together in the same place. `noted` is what this function
    returned with the strengths the last time objects were created in that place, None the first time; the world
    keeps it, as JSON, and does not read it. Of a creation at a time that is not known, nothing is noted."""
    times = [creation.time for creation in creations if creation.time is not None]
    crowd = 0.0
    if times:
        now = max(times)
        if noted is not None:
            before, then = noted
            crowd = before * 2.0 ** (-max(0.0, now - then) / CROWD_HALF_LIFE)
        noted, crowd = [crowd + len(times), now], crowd + len(times) - 1
    return [_strength(creation, seed, 0.0 if creation.time is None else crowd) for creation in creations], noted


def _strength(creation: Creation, seed: bytes, crowd: float) -> float:
    found = START - LAYER * len(creation.containers) - CROWD * math.log2(1 + crowd / CROWD_SCALE) + _drawn(seed, creation.name)
    return round(min(MOST, max(LEAST, found)), DECIMALS)


def _drawn(seed: bytes, name: str) -> float:
    digest = hmac.new(seed, name.encode("utf-8", "surrogatepass"), hashlib.sha256).digest()
    return DRAW * (2 * int.from_bytes(digest[:4], "big") / 2 ** 32 - 1)


def received(strength: float, distance: int) -> float:
    """The strength that a signal is received with, so many steps from the current location of the object that emits it. 0: it
    is not received."""
    return max(0.0, round(strength - STEP * distance, DECIMALS))


class Place(Protocol):
    """A location, as `listed` is given it."""

    distance: int  # the least number of steps from it to where the signals are received
    strongest: float  # no signal emitted at it, or in one of its `places`, is stronger; infinite if that is not known

    def signals(self) -> Iterator[tuple[float, Any]]:
        """The strength and the object of each signal that is emitted at this location, the strongest first."""

    def places(self) -> Iterator[Place]:
        """More locations, one step farther away, those with the highest `strongest` first."""


def listed(places: Iterable[Place]) -> Iterator[tuple[Any, float]]:
    """Each object whose signal is received, with the strength it is received with, the strongest first. It opens a place only
    when no signal found so far is as strong as one in there could be, so the first few are found without the others."""
    order, ahead = count(), []

    def put(stream: Iterator[Any], distance: int | None) -> None:
        """What a stream gives next waits for its turn. With a distance it gives signals from there, and else places."""
        found = next(stream, None)
        if found is None:
            return
        strongest, distance_of = (found.strongest, found.distance) if distance is None else (found[0], distance)
        if (bound := received(min(strongest, MOST), distance_of)) > 0:  # and else nothing after it is received either
            heapq.heappush(ahead, (-bound, next(order), found, stream, distance))

    for place in places:
        put(iter([place]), None)
    while ahead:
        bound, _, found, stream, distance = heapq.heappop(ahead)
        if distance is None:
            put(iter(found.signals()), found.distance)
            put(iter(found.places()), None)
        else:
            yield found[1], -bound
        put(stream, distance)

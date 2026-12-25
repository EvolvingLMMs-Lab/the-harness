"""Whether each use of the model was 爽, settled afterwards from the records alone (Ghost Bot v2).

One use of the model is one 想 (a ``Thought``). When it happens nobody knows whether it was 爽
(``SHUANG``): it stays ``PENDING`` until the records tell.

* 爽 = it was needed (none of the ways of acting without the model handled the situation) and
  something its burst wrote has a follow-up. It is settled at the record with which the first of those
  writes went from no follow-up to followed, and never changes afterwards.
* 不爽 (``NOT_SHUANG``) = it was not needed; or its burst is over and left no write; or its burst is
  over and every write it left has been given up. The last two turn 爽 if a follow-up still arrives.

What a write is, who made it, in which burst, and since which record it has a follow-up is the world
kernel's judgement (``world_writes``); this module only adds the waiting. A write is given up once it
has waited longer than any write in its place ever waited for its follow-up. Its place is where it
declared it was written, or the object it was written on. While its place has no such history, the
longest wait in the whole record stands in; while the whole record has none, nothing is given up. No
length of time is written down here.

``settle`` and ``settlement_changes`` are functions of (thoughts, event record, now). They follow the
event record in its own order. A record is there from its own time on, but never before the records
ahead of it, so one that carries an old time does not rewrite what was already settled when it arrived.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from harness.sdk import file_lock
from harness_agent.memory.thought_states import NOT_SHUANG, PENDING, SHUANG
from harness_agent.places.world_substrate import WorldEvent, WorldWrite, world_writes

# What a change of state was decided by.
BY_EVENT = "event"  # the event record ``ref_id``
BY_THOUGHT = "thought"  # the thought ``ref_id``: itself when it was not needed, or the one that began a later burst
BY_WAITING = "waiting"  # no record: time ran out for the write whose record is ``ref_id``


def _require_id(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{name} must be a non-empty string without surrounding whitespace")


def _require_time(value: Any, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")


@dataclass(frozen=True)
class Thought:
    """One use of the model, recorded when it happens.

    ``burst`` is the id of the activation it happened in, the same id that activation's actions trace
    back to in the event record. ``needed`` says that the ways of acting without the model were tried
    and none handled the situation; the caller knows it at that moment and states it.
    """

    thought_id: str
    agent: str
    ts: float
    burst: str
    needed: bool

    def __post_init__(self) -> None:
        for name in ("thought_id", "agent", "burst"):
            _require_id(getattr(self, name), f"Thought.{name}")
        _require_time(self.ts, "Thought.ts")
        if not isinstance(self.needed, bool):
            raise ValueError("Thought.needed must be a bool")


@dataclass(frozen=True)
class SettlementChange:
    """One change of a thought's state: when, and the record (or the waiting) that decided it."""

    thought_id: str
    before: str
    after: str
    ts: float
    by: str
    ref_id: str


@dataclass(frozen=True)
class Settlement:
    """The state of a thought, with the change that brought it there (``None`` while pending)."""

    state: str
    decided: SettlementChange | None


# A point in the course of the record: an event is at (its moment, 0, its index), and what is no event, a thought
# or a time running out, comes after every event of that moment, at (the time, 1, 0).
_Point = tuple[float, int, int]
# A point and what happened there: (point, by, ref_id).
_Mark = tuple[_Point, str, str]


def _after(ts: float) -> _Point:
    return ts, 1, 0


def _place(write: WorldWrite) -> str:
    return write.wrote_in or write.event.source_id


class _Course:
    """The event record as it stood at ``now``, and when each of its writes was given up."""

    def __init__(self, thoughts: Sequence[Thought], events: Iterable[WorldEvent], now: float) -> None:
        self.now = now
        self.events: list[WorldEvent] = []
        self.moments: list[float] = []  # when each event was there; never decreasing
        for ev in sorted(events, key=lambda e: e.seq):
            moment = max(ev.ts, self.moments[-1]) if self.moments else ev.ts
            if moment > now:
                break
            self.events.append(ev)
            self.moments.append(moment)
        self.index = {ev.event_id: i for i, ev in enumerate(self.events)}

        self.writes: dict[tuple[str, str], list[WorldWrite]] = {}  # (agent, burst) -> what it wrote
        all_writes = world_writes(self.events)
        for write in all_writes:
            if write.burst is not None:
                self.writes.setdefault((write.writer, write.burst), []).append(write)
        self._measure_waits(all_writes)
        self._find_beginnings(thoughts)

    def at_event(self, ev: WorldEvent) -> _Mark:
        i = self.index[ev.event_id]
        return (self.moments[i], 0, i), BY_EVENT, ev.event_id

    def _measure_waits(self, all_writes: Iterable[WorldWrite]) -> None:
        """The longest wait so far, per place and overall, as (event index, longest) at each event that changed it."""
        self.longest_in: dict[str, list[tuple[int, float]]] = {}
        self.longest_anywhere: list[tuple[int, float]] = []
        followed = [w for w in all_writes if w.followed_since is not None]
        for write in sorted(followed, key=lambda w: w.followed_since.seq):
            since = write.followed_since
            waited = since.ts - write.event.ts
            for longest in (self.longest_in.setdefault(_place(write), []), self.longest_anywhere):
                if not longest or waited > longest[-1][1]:
                    longest.append((self.index[since.event_id], waited))

    def _find_beginnings(self, thoughts: Iterable[Thought]) -> None:
        """Where each burst of each agent begins: its first event or its first thought.

        A thought shows it only after its own time, when no event of that same time can still come before it.
        """
        self.beginnings: dict[str, dict[str, _Mark]] = {}
        # A burst enters the event record only with an action of the agent whose cause is that wake.
        marks = [(ev.actor_id, str(ev.caused_by["ref_id"]), self.at_event(ev)) for ev in self.events
                 if ev.actor_id and ev.caused_by is not None and ev.caused_by["kind"] == "wake"]
        marks += [(t.agent, t.burst, (_after(t.ts), BY_THOUGHT, t.thought_id)) for t in thoughts
                  if t.ts < self.now]
        for agent, burst, mark in marks:
            bursts = self.beginnings.setdefault(agent, {})
            bursts[burst] = min(bursts.get(burst, mark), mark)

    def burst_over(self, thought: Thought) -> _Mark | None:
        """The beginning of the agent's first burst to begin after the thought, or ``None``."""
        point = _after(thought.ts)
        # Its own burst began no later than the thought itself.
        later = [mark for mark in self.beginnings.get(thought.agent, {}).values() if mark[0] > point]
        return min(later, default=None)

    def given_up(self, write: WorldWrite) -> _Mark | None:
        """Where the write, not followed until then, had first waited longer than the longest wait known, or ``None``."""
        made = self.index[write.event.event_id]
        in_place = self.longest_in.get(_place(write), [])
        # The whole record stands in only until the place has a history of its own.
        steps = [step for step in self.longest_anywhere if not in_place or step[0] < in_place[0][0]] + in_place
        ends = [(i, self.moments[i]) for i, _ in steps[1:]] + [(len(self.events), self.now)]
        for (i, longest), (until, end) in zip(steps, ends):
            start = max(i, made)
            if until <= start:
                continue  # replaced before the write was made
            runs_out = write.event.ts + longest
            if runs_out < self.moments[start]:  # what became known here is shorter than it has already waited
                return self.at_event(self.events[start])
            if runs_out < end:
                return _after(runs_out), BY_WAITING, write.event.event_id
        return None

    def not_followed(self, thought: Thought) -> _Mark | None:
        """Where its burst was over and everything the burst had written by then was given up, or ``None``."""
        here = self.burst_over(thought)
        if here is None:
            return None
        for write in self.writes.get((thought.agent, thought.burst), ()):  # in record order
            if self.at_event(write.event)[0] > here[0]:
                break  # it was settled before this one was made
            given_up = self.given_up(write)
            if given_up is None:
                return None
            here = max(here, given_up)
        return here

    def followed(self, thought: Thought) -> _Mark | None:
        """Where the first of the burst's writes got its follow-up, or ``None``."""
        since = [w.followed_since for w in self.writes.get((thought.agent, thought.burst), ())
                 if w.followed_since is not None]
        if not since:
            return None
        point, by, ref_id = self.at_event(min(since, key=lambda e: e.seq))
        return max(point, _after(thought.ts)), by, ref_id

    def changes(self, thought: Thought) -> list[SettlementChange]:
        if thought.ts > self.now:
            return []
        if not thought.needed:
            return [SettlementChange(thought.thought_id, PENDING, NOT_SHUANG, thought.ts, BY_THOUGHT,
                                     thought.thought_id)]
        followed, not_followed = self.followed(thought), self.not_followed(thought)
        reached: list[tuple[str, _Mark]] = []
        if not_followed is not None and (followed is None or not_followed[0] < followed[0]):
            reached.append((NOT_SHUANG, not_followed))
        if followed is not None:
            reached.append((SHUANG, followed))
        out, before = [], PENDING
        for after, (point, by, ref_id) in reached:
            out.append(SettlementChange(thought.thought_id, before, after, point[0], by, ref_id))
            before = after
        return out


def _changes_by_thought(
    thoughts: Iterable[Thought], events: Iterable[WorldEvent], now: float
) -> dict[str, list[SettlementChange]]:
    _require_time(now, "now")
    listed = list(thoughts)
    if len({t.thought_id for t in listed}) != len(listed):
        raise ValueError("two thoughts have the same id")
    course = _Course(listed, events, now)
    return {t.thought_id: course.changes(t) for t in listed}


def _in_order(changes: Iterable[SettlementChange]) -> list[SettlementChange]:
    # A thought is pending only once, and 爽 is always its last state.
    return sorted(changes, key=lambda c: (c.ts, c.thought_id, c.before != PENDING))


def settle(thoughts: Iterable[Thought], events: Iterable[WorldEvent], now: float) -> dict[str, Settlement]:
    """The state of every thought at ``now``, by thought id. What is recorded later than ``now`` is not there yet."""
    return {
        thought_id: Settlement(changes[-1].after, changes[-1]) if changes else Settlement(PENDING, None)
        for thought_id, changes in _changes_by_thought(thoughts, events, now).items()
    }


def settlement_changes(thoughts: Iterable[Thought], events: Iterable[WorldEvent], now: float) -> list[SettlementChange]:
    """Every change of state up to ``now``, in order of time."""
    return _in_order(c for changes in _changes_by_thought(thoughts, events, now).values() for c in changes)


# -- the two append-only files -----------------------------------------------------------


def _read_rows(path: Path) -> list[dict[str, Any]]:
    """The complete lines; a last line cut off by a crash was never recorded."""
    if not path.is_file():
        return []
    whole, _, _ = path.read_bytes().rpartition(b"\n")
    return [json.loads(line) for line in whole.split(b"\n") if line]


def _append_rows(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    lines = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows)
    with open(path, "a+b") as fh:
        fh.seek(0)
        fh.truncate(fh.read().rfind(b"\n") + 1)
        fh.write(lines.encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())


class _Log:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_name(self.path.name + ".lock")


class ThoughtLog(_Log):
    """The thoughts, one line each, appended when the model is used and never changed."""

    def append(self, thought: Thought) -> None:
        with file_lock(self._lock_path):
            if any(row["thought_id"] == thought.thought_id for row in _read_rows(self.path)):
                raise ValueError(f"thought {thought.thought_id!r} is already recorded")
            _append_rows(self.path, [asdict(thought)])

    def thoughts(self) -> list[Thought]:
        with file_lock(self._lock_path):
            return [Thought(**row) for row in _read_rows(self.path)]


class SettlementLog(_Log):
    """Every change of state, one line each, appended and never changed.

    It is written up to the time of the last event recorded, not beyond: until the next event is there,
    one carrying an earlier time can still arrive, and a line written meanwhile could not be reproduced
    from the records. ``settle`` answers for any later ``now``.
    """

    def changes(self) -> list[SettlementChange]:
        """The logged changes in order of time: ``settlement_changes`` of the same records up to the same time."""
        with file_lock(self._lock_path):
            return _in_order(SettlementChange(**row) for row in _read_rows(self.path))

    def update(self, thoughts: Iterable[Thought], events: Iterable[WorldEvent]) -> list[SettlementChange]:
        """Append what the records settle and the log does not hold yet; return what was appended."""
        recorded = list(events)
        if not recorded:
            return []
        replayed = _changes_by_thought(thoughts, recorded, max(ev.ts for ev in recorded))
        with file_lock(self._lock_path):
            logged: dict[str, list[SettlementChange]] = {}
            for row in _read_rows(self.path):
                logged.setdefault(row["thought_id"], []).append(SettlementChange(**row))
            for thought_id, changes in logged.items():
                if replayed.get(thought_id, [])[: len(changes)] != changes:
                    raise ValueError(f"the records do not reproduce the logged settlement of thought {thought_id!r}")
            new = _in_order(c for thought_id, changes in replayed.items()
                            for c in changes[len(logged.get(thought_id, ())):])
            if new:
                _append_rows(self.path, [asdict(c) for c in new])
            return new


__all__ = [
    "BY_EVENT",
    "BY_THOUGHT",
    "BY_WAITING",
    "NOT_SHUANG",
    "PENDING",
    "SHUANG",
    "Settlement",
    "SettlementChange",
    "SettlementLog",
    "Thought",
    "ThoughtLog",
    "settle",
    "settlement_changes",
]

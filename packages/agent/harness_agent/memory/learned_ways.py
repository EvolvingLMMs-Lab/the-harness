"""Ways of acting without the model, kept from uses of the model that turned out 爽 (Ghost Bot v2).

Once a use of the model is settled 爽 (``SHUANG``), the situation it was in and the actions its burst
then performed are stored as one ``Way``. When exactly the same situation comes again, ``lookup``
returns that way and the model is not needed. When a burst that replayed a way is settled 不爽
(``NOT_SHUANG``) the way is retired, and its situation needs thought again.

A ``Situation`` is three things, compared for equality and nothing else (``situation_of``):

* ``thing``: the thing the burst went to, the ``source_id`` of its look at it or its first action there;
* ``trigger``: the kind of record that set the burst off, that record's ``action_kind`` (its ``kind``,
  with its ``action`` when it has one). Which record it was, what it said and whom it came from are
  not part of it;
* ``look``: the look of the thing at that moment, the ``prev_state_key`` of that same record,
  which the substrate computes from everything the thing showed the agent just before it. The
  ``prev_state_key`` of the trigger is not used: on a record an object emits itself it is whatever the
  object chose to write there, not a look.

A burst that no record set off is in no such situation: nothing is stored for it and nothing found.

This module performs nothing, calls no model and settles nothing; it is told how a use or a replay was
settled. It keeps no rule about where to go or not to go: a situation without a way only means that the
model is needed there.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock
from harness_agent.memory.thought_states import NOT_SHUANG, PENDING, SHUANG
from harness_agent.places.world_substrate import LOOKED, WorldEvent

SCHEMA = "learned-ways-v1"

# How a use of the model, or a replay of a way, stands.
_STATES = frozenset({PENDING, SHUANG, NOT_SHUANG})

# What a row of the log says happened to a way.
STORED = "stored"
RETIRED = "retired"


def _require_id(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{name} must be a non-empty string without surrounding whitespace")
    _require_writable(value, name)


def _require_writable(text: str, name: str) -> None:
    """The files are UTF-8, which has no form for a surrogate character."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{name} holds a surrogate character, which cannot be written as UTF-8") from exc


def _require_state(state: Any) -> None:
    if state not in _STATES:
        raise ValueError(f"state must be one of {sorted(_STATES)}")


@dataclass(frozen=True)
class Situation:
    """The same thing, the same kind of record that set the burst off, the same look of the thing."""

    thing: str
    trigger: str
    look: str

    def __post_init__(self) -> None:
        for name in ("thing", "trigger", "look"):
            _require_id(getattr(self, name), f"Situation.{name}")


def situation_of(agent: str, trigger: WorldEvent, first: WorldEvent) -> Situation:
    """The situation of a burst of ``agent``: the record that set it off, and that of its look at the thing or first action on it."""
    if first.kind not in ("object.invoked", LOOKED) or first.actor_id != agent:
        raise ValueError(f"record {first.event_id!r} is not a look or an action of {agent!r} on an object")
    if trigger.seq >= first.seq:
        raise ValueError(f"record {trigger.event_id!r} is not earlier than the action it is said to have set off")
    return Situation(first.source_id, trigger.action_kind, first.prev_state_key)


@dataclass(frozen=True)
class WayAction:
    """One action as it was asked of an object: the arguments and the references given with it, unchanged."""

    object_id: str
    action: str
    args: dict[str, Any] = field(default_factory=dict)
    target_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_id(self.object_id, "WayAction.object_id")
        _require_id(self.action, "WayAction.action")
        if not isinstance(self.args, Mapping):
            raise ValueError("WayAction.args must be a mapping")
        if isinstance(self.target_ids, str):
            raise ValueError("WayAction.target_ids must be a sequence of identifiers")
        object.__setattr__(self, "target_ids", tuple(self.target_ids))  # first: it may be readable only once
        for target in self.target_ids:
            _require_id(target, "WayAction.target_ids entries")
        # A copy of its own, exactly as a reload would give it back.
        args = json.dumps(dict(self.args), ensure_ascii=False, allow_nan=False)
        _require_writable(args, "WayAction.args")
        object.__setattr__(self, "args", json.loads(args))


@dataclass(frozen=True)
class Way:
    """What was done in a situation, and the use of the model it came from, which also identifies it.

    ``retired_by`` is the id of the burst whose replay of it was settled 不爽; ``""`` while it is active.
    """

    thought_id: str
    situation: Situation
    actions: tuple[WayAction, ...]
    retired_by: str = ""

    def __post_init__(self) -> None:
        _require_id(self.thought_id, "Way.thought_id")
        object.__setattr__(self, "actions", tuple(self.actions))
        if not self.actions:
            raise ValueError("a way has at least one action")

    @property
    def active(self) -> bool:
        return not self.retired_by

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Way:
        return cls(raw["thought_id"], Situation(**raw["situation"]),
                   tuple(WayAction(**action) for action in raw["actions"]), raw["retired_by"])


class LearnedWays:
    """The ways of one agent, in a directory of its own.

    ``ways_log.jsonl`` gets one row for every change and is only ever appended to; ``ways.json`` holds
    the ways as they stand and is replaced whole. The row is written first, so a change is there once
    its row is; opening the store applies the rows a stop kept from reaching ``ways.json``.

    When writing a row fails, how much of it reached the log is not known here. This object then refuses
    every further change and keeps showing the ways as they were before that one. Opening the store again
    settles it as after a crash: a whole row is a change that happened, a cut off one never did.

    One object owns the directory, from its opening until ``close`` or the end of its process; opening a
    second one meanwhile raises ``BlockingIOError``.
    """

    def __init__(self, directory: str | Path, agent: str, *, clock: Callable[[], float] = time.time) -> None:
        _require_id(agent, "agent")
        self.agent = agent
        self._clock = clock
        self._path = Path(directory) / "ways.json"
        self._log_path = Path(directory) / "ways_log.jsonl"
        self._lock = threading.RLock()
        self._ways: dict[str, Way] = {}  # by thought_id, in the order stored
        self._active: dict[Situation, str] = {}
        self._seq = 0  # of the last row applied
        self._refusal = ""  # why this object takes no more changes
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.ExitStack() as held:  # released here only if the store cannot be opened
            held.enter_context(file_lock(self._path.with_name(self._path.name + ".lock"), blocking=False))
            self._load()
            self._held = held.pop_all()

    def close(self) -> None:
        """Give the directory up, so that it can be opened again; this object takes no more changes."""
        with self._lock:
            self._refusal = "it is closed"
            self._held.close()

    def lookup(self, situation: Situation) -> Way | None:
        """The active way for exactly this situation, or ``None``: the situation needs thought."""
        with self._lock:
            thought_id = self._active.get(situation)
            return None if thought_id is None else copy.deepcopy(self._ways[thought_id])

    def store(self, thought_id: str, state: str, situation: Situation, actions: Iterable[WayAction]) -> Way | None:
        """Keep what the burst of a use of the model did, if that use was settled 爽; the way it left, if any.

        ``actions`` are those the burst performed after its situation was there, in order. One use leaves
        at most one way: telling of it again changes nothing, also after that way was retired. A
        situation has at most one active way: while it has one, another use's is not kept.
        """
        _require_state(state)
        if state != SHUANG:
            return None
        way = Way(thought_id, situation, tuple(actions))
        with self._lock:
            known = self._ways.get(thought_id)
            if known is None:
                if situation in self._active:
                    return None
                self._commit({"op": STORED, "way": asdict(way)})
                known = self._ways[thought_id]
            elif replace(known, retired_by="") != way:
                raise ValueError(f"the way of {thought_id!r} is already stored with other contents")
            return copy.deepcopy(known)

    def replay_settled(self, thought_id: str, burst: str, state: str) -> bool:
        """Told how a burst that replayed the way of ``thought_id`` was settled; whether that retired the way.

        The rule its caller must follow: a replay is judged only on whether what it left was given up
        after waiting to the end. ``NOT_SHUANG`` is told then and only then; until then the replay is
        ``PENDING``. A replay is not a use of the model, so it is never settled as a use that "was not
        needed": that no model was needed is what a way is for. A way retired after its replay was given
        up stays retired, also if a follow-up on what the replay left arrives later.
        """
        _require_state(state)
        _require_id(burst, "burst")
        with self._lock:
            way = self._ways[thought_id]
            if state != NOT_SHUANG or not way.active:
                return False
            self._commit({"op": RETIRED, "thought_id": thought_id, "burst": burst})
            return True

    def ways(self) -> list[Way]:
        """Every way, active or retired, in the order stored."""
        with self._lock:
            return copy.deepcopy(list(self._ways.values()))

    # -- the two files -----------------------------------------------------------------

    def _apply(self, row: Mapping[str, Any]) -> None:
        if row["op"] == STORED:
            way = Way.from_dict(row["way"])
        elif row["op"] == RETIRED:
            way = replace(self._ways[row["thought_id"]], retired_by=row["burst"])
        else:
            raise ValueError(f"unknown change {row['op']!r} in {self._log_path}")
        self._put(way)
        self._seq = row["seq"]

    def _put(self, way: Way) -> None:
        self._ways[way.thought_id] = way
        if way.active:
            self._active[way.situation] = way.thought_id
        elif self._active.get(way.situation) == way.thought_id:
            del self._active[way.situation]

    def _commit(self, change: Mapping[str, Any]) -> None:
        if self._refusal:
            raise RuntimeError(f"the store in {self._path.parent} takes no more changes: {self._refusal}")
        row = {"seq": self._seq + 1, "ts": self._clock(), "agent": self.agent, **change}
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        data = line.encode("utf-8")  # whatever cannot be written is refused before the log is touched
        self._refusal = "writing a row of its log failed; open it again"  # unless the row gets there
        with open(self._log_path, "ab") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        self._refusal = ""
        self._apply(row)
        self._save()

    def _save(self) -> None:
        doc = {"schema": SCHEMA, "agent": self.agent, "seq": self._seq,
               "ways": [asdict(way) for way in self._ways.values()]}
        atomic_write(self._path, json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n")

    def _load(self) -> None:
        if self._path.exists():
            doc = json.loads(atomic_read_text(self._path))
            if doc["schema"] != SCHEMA:
                raise ValueError(f"{self._path} has schema {doc['schema']!r}, not {SCHEMA!r}")
            self._require_own(doc["agent"])
            for raw in doc["ways"]:
                self._put(Way.from_dict(raw))
            self._seq = doc["seq"]
        if not self._log_path.exists():
            return
        content = self._log_path.read_bytes()
        whole = content[: content.rfind(b"\n") + 1]
        behind = [row for row in map(json.loads, whole.splitlines()) if row["seq"] > self._seq]
        for row in behind:
            self._require_own(row["agent"])
            self._apply(row)
        if len(whole) < len(content):  # a row cut off while it was written: that change never happened
            with open(self._log_path, "r+b") as fh:
                fh.truncate(len(whole))
        if behind:
            self._save()

    def _require_own(self, agent: str) -> None:
        if agent != self.agent:
            raise ValueError(f"{self._path.parent} holds the ways of {agent!r}, not of {self.agent!r}")


__all__ = [
    "NOT_SHUANG",
    "PENDING",
    "SHUANG",
    "LearnedWays",
    "Situation",
    "Way",
    "WayAction",
    "situation_of",
]

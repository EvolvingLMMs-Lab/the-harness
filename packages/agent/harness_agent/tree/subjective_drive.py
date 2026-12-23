"""Ghost Bot v2 stage 3: how much an agent wants to go to each thing, when it goes, and when it looks again.

The design (WHITEPAPER-ghost-bot-v2.md 7.4) states it as one product, straight from the definition of 爽
(a use of the model that was needed and whose result got used):

    want = P(there is something there that needs thought) * P(what is thought there gets used)

* ``P(need) = 1 - (1 - changed) * (1 - acts) * (1 - pending)``, three sources of the unseen:
  ``changed`` is 1 for a thing never looked at, else ``1 - g^a`` with ``a`` the changes recorded at the
  thing since the agent last looked and ``g = (n 2^(-h) + 1) / (n + 2)`` the chance of guessing one change,
  ``n`` the changes recorded at the thing in all and ``h`` the field's ``h_exo`` reading there; ``acts`` is
  ``(1 - 2^(-E)) * est(needed, visits)`` with ``E`` the field's ``empowerment`` reading; ``pending`` is 1
  while a thought of the agent that acted on the thing is not settled.
* ``P(used) = est(shuang, shuang + not_shuang + pending)`` over the agent's own needed thoughts that acted
  on the thing, started from ``est(followed, writes)`` over everyone's writes on the thing.
* ``est(s, n) = (s + 1) / (n + 2)``; with a starting point ``p0``, ``(s + 2 p0) / (n + 2)``.

The agent goes to the thing it wants most when that want is above the price of one use of the model.
The price comes from the real quota (a period ``[start, t1)`` and a limit of uses in it, given by the
caller) and the agent's own record of uses only. The quality of an opportunity is the best want of its
evaluation; with ``N`` this period's uses at that quality or better, ``R`` the uses left and ``s`` the later
of the period's start and the agent's first evaluation, it goes iff ``N (t1 - t) < R (t - s)``: spending at
the pace so far, the quota lasts to the end of the period. The price is the highest quality that fails
this, so "want above the price" is the same rule. With the limit used up nothing passes, so uses never
exceed it. When the agent does not go it looks again on the next record, when the quota changes, or at
``(R s + N t1) / (R + N)``, the instant the test turns true.

Nothing here reads a clock: the only time-dependent quantity is the price, at the ``now`` the caller
gives. This module names no concrete world object, and no world-side module imports it.
"""

from __future__ import annotations

import json
import math
import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from harness.sdk import atomic_read_text, atomic_write
from harness_agent.places.objective_broadcast import CHANNELS

# The three states of a thought (design 7.3), spelled as the settlement spells them.
PENDING = "pending"
SHUANG = "shuang"
NOT_SHUANG = "not_shuang"
THOUGHT_STATES = (PENDING, SHUANG, NOT_SHUANG)
# A pending thought is settled once; one that came out 不爽 may still turn 爽; 爽 never changes.
_ALLOWED_CHANGES = {(PENDING, SHUANG), (PENDING, NOT_SHUANG), (NOT_SHUANG, SHUANG)}

# The field's readings this computation consumes, by the field's own channel names.
H_EXO = "h_exo"
EMPOWERMENT = "empowerment"
if not {H_EXO, EMPOWERMENT} <= set(CHANNELS):
    raise ImportError("the objective broadcast field no longer carries h_exo and empowerment")

STATE_SCHEMA = "subjective-drive-state-v1"
RECORD_SCHEMA = "subjective-drive-record-v1"
STATE_FILENAME = "drive-state.json"
RECORD_FILENAME = "drive-record.json"
LOG_FILENAME = "drive-evaluations.jsonl"

GO = "go"
NOTHING = "nothing"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"{what} must be a non-empty string")
    return value


def _count(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{what} must be an integer >= 0")
    return value


def _reading(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{what} must be a finite number >= 0")
    return float(value)


def _instant(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what} must be a finite number")
    return float(value)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


# ---------------------------------------------------------------------------
# A. The agent's own state per thing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ThingHistory:
    """What one agent's own records say about one thing, and only what 7.4 uses.

    ``last_look`` is the position in the event record of the agent's last look at the thing (``None``:
    never looked). ``visits`` counts its looks there, ``needed`` the visits on which no way of acting
    without the model caught what it found. ``shuang`` / ``not_shuang`` / ``pending`` count the agent's
    needed thoughts that acted on the thing, by their current state.
    """

    last_look: int | None = None
    visits: int = 0
    needed: int = 0
    shuang: int = 0
    not_shuang: int = 0
    pending: int = 0

    @property
    def thoughts(self) -> int:
        return self.shuang + self.not_shuang + self.pending


class _Thing:
    __slots__ = ("last_look", "needed", "needed_on", "not_shuang", "pending", "shuang", "visits")

    def __init__(self) -> None:
        self.last_look: int | None = None
        self.needed_on: int | None = None  # the look whose visit has already counted as needed
        self.visits = 0
        self.needed = 0
        self.shuang = 0
        self.not_shuang = 0
        self.pending = 0

    def add(self, state: str, delta: int) -> None:
        setattr(self, state, getattr(self, state) + delta)

    def history(self) -> ThingHistory:
        return ThingHistory(self.last_look, self.visits, self.needed, self.shuang, self.not_shuang, self.pending)

    def to_dict(self) -> dict[str, Any]:
        return {"last_look": self.last_look, "needed_on": self.needed_on, "visits": self.visits,
                "needed": self.needed, SHUANG: self.shuang, NOT_SHUANG: self.not_shuang, PENDING: self.pending}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> _Thing:
        out = cls()
        out.last_look = None if raw["last_look"] is None else _count(raw["last_look"], "last_look")
        out.needed_on = None if raw["needed_on"] is None else _count(raw["needed_on"], "needed_on")
        out.visits, out.needed = _count(raw["visits"], "visits"), _count(raw["needed"], "needed")
        out.shuang, out.not_shuang = _count(raw[SHUANG], SHUANG), _count(raw[NOT_SHUANG], NOT_SHUANG)
        out.pending = _count(raw[PENDING], PENDING)
        return out


class DriveState:
    """One agent's per-thing state (A), persisted atomically after every update.

    Fed by plain calls, so that the settlement of thoughts can drive it without this module importing it:
    ``record_look`` (a look happened), ``record_thought_needed`` (on this visit a thought was needed),
    ``record_thought_touched`` (that thought also acted on another thing), ``record_thought_state``
    (a thought's state changed). Every update is idempotent where repeating it could happen by accident:
    a look at a position already recorded, a thing a thought already touched, a state it already has.
    """

    def __init__(self, path: str | os.PathLike[str] | None, *, agent_id: str) -> None:
        self.agent_id = _name(agent_id, "agent_id")
        self.path = Path(path) if path is not None else None
        self._things: dict[str, _Thing] = {}
        self._thoughts: dict[str, dict[str, Any]] = {}  # id -> {"state": ..., "things": [...]}
        self._lock = threading.RLock()
        if self.path is not None and self.path.is_file():
            self._load(json.loads(atomic_read_text(self.path)))

    # -- reading -----------------------------------------------------------

    def history(self, thing: str) -> ThingHistory:
        with self._lock:
            st = self._things.get(_name(thing, "thing"))
            return st.history() if st else ThingHistory()

    def things(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._things))

    def thought_state(self, thought_id: str) -> str | None:
        with self._lock:
            t = self._thoughts.get(thought_id)
            return t["state"] if t else None

    # -- updates -----------------------------------------------------------

    def record_look(self, thing: str, *, position: int) -> bool:
        """The agent looked at ``thing``; ``position`` is that look's place in the event record."""
        thing, position = _name(thing, "thing"), _count(position, "position")
        with self._lock:
            st = self._things.setdefault(thing, _Thing())
            if st.last_look is not None:
                if position == st.last_look:
                    return False
                if position < st.last_look:
                    raise ValueError(f"a look at {thing!r} at position {position} is older than the last one")
            st.last_look = position
            st.visits += 1
            self._persist()
            return True

    def record_thought_needed(self, thought_id: str, thing: str) -> bool:
        """On the current visit to ``thing`` nothing that runs without the model caught it: a thought began."""
        thought_id, thing = _name(thought_id, "thought_id"), _name(thing, "thing")
        with self._lock:
            known = self._thoughts.get(thought_id)
            if known is not None:
                if known["things"][0] != thing:
                    raise ValueError(f"thought {thought_id!r} was needed at {known['things'][0]!r}, not {thing!r}")
                return False
            st = self._things.get(thing)
            if st is None or st.last_look is None:
                raise ValueError(f"a thought is needed on a visit, and {thing!r} has not been looked at")
            if st.needed_on != st.last_look:  # one visit counts as needed once, however many thoughts it took
                st.needed_on = st.last_look
                st.needed += 1
            st.pending += 1
            self._thoughts[thought_id] = {"state": PENDING, "things": [thing]}
            self._persist()
            return True

    def record_thought_touched(self, thought_id: str, thing: str) -> bool:
        """The thought's burst also acted on ``thing``: its state counts there too (design U3)."""
        thought_id, thing = _name(thought_id, "thought_id"), _name(thing, "thing")
        with self._lock:
            known = self._require_thought(thought_id)
            if thing in known["things"]:
                return False
            known["things"].append(thing)
            self._things.setdefault(thing, _Thing()).add(known["state"], 1)
            self._persist()
            return True

    def record_thought_state(self, thought_id: str, state: str) -> bool:
        """The thought's state is now ``state``; the counts move on every thing it acted on."""
        thought_id = _name(thought_id, "thought_id")
        if state not in THOUGHT_STATES:
            raise ValueError(f"state must be one of {THOUGHT_STATES}")
        with self._lock:
            known = self._require_thought(thought_id)
            before = known["state"]
            if before == state:
                return False
            if (before, state) not in _ALLOWED_CHANGES:
                raise ValueError(f"thought {thought_id!r} cannot go from {before!r} to {state!r}")
            for thing in known["things"]:
                st = self._things[thing]
                st.add(before, -1)
                st.add(state, 1)
            known["state"] = state
            self._persist()
            return True

    def _require_thought(self, thought_id: str) -> dict[str, Any]:
        known = self._thoughts.get(thought_id)
        if known is None:
            raise ValueError(f"thought {thought_id!r} was never recorded as needed")
        return known

    # -- persistence -------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": STATE_SCHEMA,
                "agent": self.agent_id,
                "things": {k: self._things[k].to_dict() for k in sorted(self._things)},
                "thoughts": {k: {"state": v["state"], "things": list(v["things"])} for k, v in sorted(self._thoughts.items())},
            }

    def _load(self, raw: Mapping[str, Any]) -> None:
        if raw.get("schema") != STATE_SCHEMA:
            raise ValueError(f"drive state must have schema {STATE_SCHEMA!r}")
        if raw.get("agent") != self.agent_id:
            raise ValueError(f"drive state at {self.path} belongs to {raw.get('agent')!r}, not {self.agent_id!r}")
        self._things = {_name(k, "thing"): _Thing.from_dict(v) for k, v in raw["things"].items()}
        self._thoughts = {}
        for k, v in raw["thoughts"].items():
            if v["state"] not in THOUGHT_STATES or not v["things"]:
                raise ValueError(f"thought {k!r} in {self.path} is malformed")
            self._thoughts[_name(k, "thought_id")] = {"state": v["state"], "things": [_name(t, "thing") for t in v["things"]]}

    def _persist(self) -> None:
        if self.path is not None:
            atomic_write(self.path, _canonical(self.to_dict()) + "\n")


# ---------------------------------------------------------------------------
# B. How much the agent wants to go to one thing (a pure function)
# ---------------------------------------------------------------------------


def estimate(successes: int, total: int, start: float | None = None) -> float:
    """The chance of success after ``successes`` out of ``total``: add 1, divide by total plus 2.

    With a starting point ``start`` in ``[0, 1]``, add twice the start instead of 1: the start is worth two
    of the agent's own experiences. `want` counts the start itself by the same rule.
    """
    s, n = _count(successes, "successes"), _count(total, "total")
    if s > n:
        raise ValueError("successes must not exceed total")
    if start is None:
        return (s + 1) / (n + 2)
    if not 0.0 <= start <= 1.0:
        raise ValueError("start must lie in [0, 1]")
    return (s + 2.0 * start) / (n + 2)


def _one_minus_two_to_minus(bits: float) -> float:
    """``1 - 2^(-bits)``, exact near zero."""
    return -math.expm1(-bits * math.log(2.0))


@dataclass(frozen=True)
class Candidate:
    """One thing the agent knows of, as the world reports it at this evaluation.

    ``readings`` are the field's readings at the thing (``ObjectiveBroadcastField.broadcast_of``);
    ``changes`` the changes recorded at the thing since the agent's last look there (any number when it
    never looked); ``all_changes`` the changes recorded at the thing in all so far, so never fewer than
    ``changes``; ``writes`` / ``followed`` everyone's writes on the thing and how many got a follow-up
    (``write_follow_up_counts``).
    """

    thing: str
    readings: Mapping[str, float]
    changes: int = 0
    writes: int = 0
    followed: int = 0
    all_changes: int = 0


@dataclass(frozen=True)
class Want:
    """One row of the table: every factor of one thing's want, as computed."""

    thing: str
    h_exo: float
    empowerment: float
    changes: int
    all_changes: int
    writes: int
    followed: int
    last_look: int | None
    visits: int
    needed: int
    shuang: int
    not_shuang: int
    pending: int
    guess: float
    p_changed: float
    p_acts: float
    p_pending: float
    p_need: float
    start: float
    p_used: float
    want: float


def want(candidate: Candidate, history: ThingHistory) -> Want:
    """7.4's want of one agent for one thing. No clock, no constant beyond those 7.4 states."""
    thing = _name(candidate.thing, "thing")
    try:
        h = _reading(candidate.readings[H_EXO], H_EXO)
        e = _reading(candidate.readings[EMPOWERMENT], EMPOWERMENT)
    except KeyError as missing:
        raise ValueError(f"the readings at {thing!r} lack {missing}") from None
    a, n = _count(candidate.changes, "changes"), _count(candidate.all_changes, "all_changes")
    if a > n:
        raise ValueError(f"{thing!r} cannot have changed more since the last look than in all")
    writes, followed = _count(candidate.writes, "writes"), _count(candidate.followed, "followed")
    if followed > writes:
        raise ValueError("followed must not exceed writes")
    if history.needed > history.visits:
        raise ValueError("needed visits must not exceed visits")

    # Something there needs thought: it changed unseen, acting on it can turn out differently, or a
    # thought of mine that acted on it is not settled.
    # The chance of guessing one change, counted like every chance here: h bits estimated from n changes.
    guess = (n * 2.0 ** -h + 1) / (n + 2)
    p_changed = 1.0 if history.last_look is None else -math.expm1(a * math.log(guess))
    p_acts = _one_minus_two_to_minus(e) * estimate(history.needed, history.visits)
    p_pending = 1.0 if history.pending else 0.0
    p_need = 1.0 - (1.0 - p_changed) * (1.0 - p_acts) * (1.0 - p_pending)

    # What is thought there gets used: my own needed thoughts there, started from everyone's writes there.
    start = estimate(followed, writes)
    p_used = estimate(history.shuang, history.thoughts, start)

    return Want(thing, h, e, a, n, writes, followed, history.last_look, history.visits, history.needed,
                history.shuang, history.not_shuang, history.pending,
                guess, p_changed, p_acts, p_pending, p_need, start, p_used, p_need * p_used)


def rank(rows: Iterable[Want]) -> list[Want]:
    """Most wanted first; equal wants in the order of the things' names."""
    return sorted(rows, key=lambda r: (-r.want, r.thing))


# ---------------------------------------------------------------------------
# C and D. The quota, the price, the decision, and when to look again
# ---------------------------------------------------------------------------

NO_CANDIDATE = "no thing is known"
NOTHING_WANTED = "nothing is wanted"
USED_UP = "the limit of this period is used up"
OUTSIDE_PERIOD = "now is outside the quota period given"


@dataclass(frozen=True)
class Quota:
    """The outside facts of the real quota at an evaluation: the current period and its limit of uses."""

    start: float
    end: float
    limit: int

    def __post_init__(self) -> None:
        start, end = _instant(self.start, "quota start"), _instant(self.end, "quota end")
        if not start < end:
            raise ValueError("a quota period must end after it starts")
        _count(self.limit, "quota limit")

    def to_dict(self) -> dict[str, Any]:
        return {"start": float(self.start), "end": float(self.end), "limit": self.limit}


@dataclass(frozen=True)
class Use:
    """One use of the model: the evaluation that led to it, its quality (that evaluation's best want), when."""

    evaluation: int
    quality: float
    at: float
    use_id: str | None = None


def _require_quota(quota: Any) -> Quota:
    if not isinstance(quota, Quota):
        raise ValueError("no quota given: an evaluation needs the current period and its finite limit of uses")
    return quota


@dataclass(frozen=True)
class Standing:
    """Where the quota stands for one agent at ``now``: ``since`` (s), ``end`` (t1), ``remaining`` (R), and the
    qualities of this period's recorded uses. ``open`` is false when nothing can go at any want."""

    now: float
    since: float
    end: float
    remaining: int
    qualities: tuple[float, ...]
    why_closed: str | None

    @property
    def open(self) -> bool:
        return self.why_closed is None

    def at_least(self, want_: float) -> int:
        """N: this period's recorded uses whose quality is not below ``want_``."""
        return sum(q >= want_ for q in self.qualities)

    def passes(self, n: int) -> bool:
        """The test of 7.4 for an opportunity with ``n`` uses at its quality or better: ``N (t1 - t) < R (t - s)``.

        With no such use there is no spending to project, so it passes whatever time has gone by.
        """
        return n == 0 or n * (self.end - self.now) < self.remaining * (self.now - self.since)


def standing(quota: Quota, uses: Iterable[Use], *, now: float, first_evaluation: float) -> Standing:
    """The standing of the quota at ``now`` from the outside facts and the agent's own record of uses."""
    quota, now = _require_quota(quota), _instant(now, "now")
    in_period = tuple(u.quality for u in uses if quota.start <= u.at < quota.end)
    remaining = max(0, quota.limit - len(in_period))
    since = max(float(quota.start), _instant(first_evaluation, "first evaluation"))
    why = None
    if not quota.start <= now < quota.end:
        why = OUTSIDE_PERIOD
    elif remaining == 0:
        why = USED_UP
    return Standing(now, since, float(quota.end), remaining, in_period, why)


def goes(want_: float, st: Standing) -> bool:
    """Whether an opportunity of quality ``want_`` goes now (7.4): it is wanted, and passes the quota's test."""
    return st.open and want_ > 0 and st.passes(st.at_least(want_))


def price(st: Standing) -> float | None:
    """The highest quality that does not pass the test now, in the unit of the want; ``None`` when nothing can go.

    It is the highest quality among this period's recorded uses that fails the test, 0 when none fails: an
    opportunity goes exactly when its want is above it.
    """
    if not st.open:
        return None
    return max((q for q in set(st.qualities) if not st.passes(st.at_least(q))), default=0.0)


def decide(rows: Iterable[Want], current_price: float | None) -> tuple[list[Want], Want | None, str]:
    """``(ranked table, winner, decision)``: go to the most wanted thing if its want is above the price."""
    table = rank(rows)
    winner = table[0] if table else None
    go = winner is not None and current_price is not None and winner.want > current_price
    return table, winner, GO if go else NOTHING


def moment(want_: float, st: Standing) -> tuple[float | None, str | None]:
    """``(moment, None)``: the instant at which an opportunity of quality ``want_`` passes, with nothing else
    changed; or ``(None, why)`` when there is none in this period.

    The test ``N (t1 - t) < R (t - s)`` turns true after ``(R s + N t1) / (R + N)``. The returned instant is the
    first representable one at which the test, as computed, holds: one instant earlier it does not. The
    quotient splits ``[s, t1]``, where the test fails at ``s`` and holds at ``t1``, and the side holding the
    boundary is halved down to two adjacent instants.
    """
    if not st.open:
        return None, st.why_closed
    if want_ <= 0:
        return None, NOTHING_WANTED
    n, r = st.at_least(want_), st.remaining
    if n == 0:
        return st.now, None
    if not st.since < st.end:
        return None, OUTSIDE_PERIOD  # its first evaluation came after this period: no time of it is left

    def holds(t: float) -> bool:
        return n * (st.end - t) < r * (t - st.since)

    at = (r * st.since + n * st.end) / (r + n)
    fails, passes = (st.since, at) if holds(at) else (at, st.end)
    mid = fails + (passes - fails) / 2
    while fails < mid < passes:  # ends when the two are adjacent instants
        if holds(mid):
            passes = mid
        else:
            fails = mid
        mid = fails + (passes - fails) / 2
    return passes, None


# ---------------------------------------------------------------------------
# E. Triggers, evaluations, the record of uses and the log
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordTrigger:
    """A new record arrived; ``position`` is its place in the event record."""

    position: int


@dataclass(frozen=True)
class PriceTrigger:
    """The moment the last evaluation left has come."""


@dataclass(frozen=True)
class QuotaTrigger:
    """The quota itself changed (a new period, a changed limit): the moment computed before is void."""


@dataclass(frozen=True)
class Evaluation:
    """One evaluation: what triggered it, the quota as given, the table, the price, the winner, the decision,
    the next look.

    ``price`` is ``None`` when nothing can go at any want; ``no_moment`` then, and whenever the agent does
    nothing and there is no next look, says why: only a record or a change of the quota brings the next
    evaluation. ``since``, ``remaining`` and ``at_least`` are s, R and N for the winner.
    """

    number: int
    agent: str
    now: float
    trigger: dict[str, Any]
    quota: dict[str, Any]
    since: float
    remaining: int
    at_least: int
    price: float | None
    table: tuple[Want, ...]
    winner: str | None
    decision: str
    next_look: float | None
    no_moment: str | None

    def to_dict(self) -> dict[str, Any]:
        out = {k: getattr(self, k) for k in ("number", "agent", "now", "since", "remaining", "at_least", "price",
                                              "winner", "decision", "next_look", "no_moment")}
        out.update(trigger=dict(self.trigger), quota=dict(self.quota), table=[asdict(r) for r in self.table])
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Evaluation:
        return cls(int(raw["number"]), str(raw["agent"]), float(raw["now"]), dict(raw["trigger"]), dict(raw["quota"]),
                   float(raw["since"]), int(raw["remaining"]), int(raw["at_least"]),
                   None if raw["price"] is None else float(raw["price"]), tuple(Want(**r) for r in raw["table"]),
                   raw["winner"], str(raw["decision"]), None if raw["next_look"] is None else float(raw["next_look"]),
                   raw["no_moment"])


class SubjectiveDrive:
    """Decides, for one agent, whether to go somewhere and when to look again (C, D), keeps its record of uses
    of the model, and logs every evaluation (E).

    An evaluation happens once per moment. A record is a moment once: a ``RecordTrigger`` at a position
    already decided is not decided again. The price moment is the one ``moment(quota)`` gives for the last
    evaluation: a ``PriceTrigger`` before it, or when there is none, is not a moment. Either way ``evaluate``
    returns ``None`` and writes nothing. A ``QuotaTrigger`` is accepted at any time.

    Every evaluation and every use is committed by an atomic write of ``drive-record.json`` (the last
    evaluation and its watermark, the time of the first evaluation, the uses); the log
    ``drive-evaluations.jsonl`` is append-only, and an evaluation committed but not yet appended when the
    process stopped is appended on the next start.
    """

    def __init__(self, state: DriveState, directory: str | os.PathLike[str]) -> None:
        self.state = state
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.record_path = self.directory / RECORD_FILENAME
        self.log_path = self.directory / LOG_FILENAME
        self._lock = threading.RLock()
        self._last: Evaluation | None = None
        self._last_position: int | None = None
        self._first: float | None = None
        self._uses: list[Use] = []
        if self.record_path.is_file():
            raw = json.loads(atomic_read_text(self.record_path))
            if raw.get("schema") != RECORD_SCHEMA or raw.get("agent") != state.agent_id:
                raise ValueError(f"{self.record_path} is not this agent's drive record")
            self._last = None if raw["last"] is None else Evaluation.from_dict(raw["last"])
            self._last_position = raw["last_position"]
            self._first = raw["first_evaluation"]
            self._uses = [Use(int(u["evaluation"]), float(u["quality"]), float(u["at"]), u["use_id"]) for u in raw["uses"]]
        self._complete_log()

    # -- reading -------------------------------------------------------------------------------

    @property
    def last(self) -> Evaluation | None:
        return self._last

    @property
    def decided(self) -> int:
        """The place in the event record up to which records have been decided on; 0 before the first."""
        return self._last_position or 0

    @property
    def next_look(self) -> float | None:
        """The moment the last evaluation computed, for the quota as it was given then."""
        return self._last.next_look if self._last else None

    def uses(self) -> tuple[Use, ...]:
        with self._lock:
            return tuple(self._uses)

    def standing(self, quota: Quota, now: float) -> Standing:
        with self._lock:
            first = self._first if self._first is not None else _instant(now, "now")
            return standing(quota, self._uses, now=now, first_evaluation=first)

    def moment(self, quota: Quota) -> float | None:
        """The moment to look again at, if no record comes first, for the quota as it stands now.

        It is solved again for the last evaluation's best want with the uses recorded since and the quota
        given, so a raised limit moves it. ``None`` when the last evaluation went, had nothing to want, or
        nothing can pass in this period.
        """
        with self._lock:
            last = self._last
            if last is None or last.decision == GO or not last.table:
                return None
            st = self.standing(quota, last.now)
            return moment(last.table[0].want, st)[0] if st.why_closed != OUTSIDE_PERIOD else None

    # -- updates -------------------------------------------------------------------------------

    def record_use(self, evaluation: Evaluation, *, at: float, use_id: str | None = None) -> bool:
        """The model was used (or a call to it failed) on the visit ``evaluation`` decided. A replay of a stored
        way is no use and is not recorded. With ``use_id``, recording the same use again changes nothing."""
        at = _instant(at, "at")
        if evaluation.agent != self.state.agent_id or evaluation.decision != GO or not evaluation.table:
            raise ValueError("a use follows an evaluation of this agent that decided to go")
        with self._lock:
            if use_id is not None and any(u.use_id == _name(use_id, "use_id") for u in self._uses):
                return False
            self._uses.append(Use(evaluation.number, evaluation.table[0].want, at, use_id))
            self._commit()
            return True

    def evaluate(self, *, now: float, trigger: RecordTrigger | PriceTrigger | QuotaTrigger,
                 candidates: Iterable[Candidate], quota: Quota) -> Evaluation | None:
        now, quota = _instant(now, "now"), _require_quota(quota)
        with self._lock:
            if isinstance(trigger, RecordTrigger):
                position = _count(trigger.position, "position")
                if self._last_position is not None and position <= self._last_position:
                    return None
                cause: dict[str, Any] = {"kind": "record", "position": position}
            elif isinstance(trigger, PriceTrigger):
                position = self._last_position
                due = self.moment(quota)
                if due is None or now < due:
                    return None
                cause = {"kind": "price", "moment": due}
            elif isinstance(trigger, QuotaTrigger):
                position = self._last_position
                cause = {"kind": "quota"}
            else:
                raise TypeError("trigger must be a RecordTrigger, a PriceTrigger or a QuotaTrigger")
            items = list(candidates)
            if len({c.thing for c in items}) != len(items):
                raise ValueError("each thing is a candidate once")
            if self._first is None:
                self._first = now
            st = self.standing(quota, now)
            table = rank(want(c, self.state.history(c.thing)) for c in items)
            winner = table[0] if table else None
            best = winner.want if winner else 0.0
            decision = GO if winner is not None and goes(best, st) else NOTHING
            next_look, why = None, None
            if decision == NOTHING:
                next_look, why = moment(best, st) if winner else (None, NO_CANDIDATE)
            evaluation = Evaluation(
                number=(self._last.number + 1) if self._last else 1, agent=self.state.agent_id, now=now,
                trigger=cause, quota=quota.to_dict(), since=st.since, remaining=st.remaining,
                at_least=st.at_least(best), price=price(st), table=tuple(table),
                winner=winner.thing if winner else None, decision=decision, next_look=next_look, no_moment=why)
            self._last, self._last_position = evaluation, position
            self._commit()
            self._append(evaluation)
            return evaluation

    def evaluations(self) -> list[Evaluation]:
        """Every logged evaluation, in order."""
        if not self.log_path.is_file():
            return []
        return [Evaluation.from_dict(json.loads(line)) for line in atomic_read_text(self.log_path).splitlines() if line]

    # -- persistence ---------------------------------------------------------------------------

    def _commit(self) -> None:
        atomic_write(self.record_path, _canonical({
            "schema": RECORD_SCHEMA, "agent": self.state.agent_id, "first_evaluation": self._first,
            "last": self._last.to_dict() if self._last else None, "last_position": self._last_position,
            "uses": [asdict(u) for u in self._uses],
        }) + "\n")

    def _append(self, evaluation: Evaluation) -> None:
        with open(self.log_path, "ab") as fh:
            fh.write((_canonical(evaluation.to_dict()) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())

    def _complete_log(self) -> None:
        """Drop a line torn by a stop mid-append, then append the committed evaluation if it is missing."""
        logged = 0
        if self.log_path.is_file():
            data = self.log_path.read_bytes()
            end = data.rfind(b"\n") + 1
            if end != len(data):
                with open(self.log_path, "r+b") as fh:
                    fh.truncate(end)
                    fh.flush()
                    os.fsync(fh.fileno())
                data = data[:end]
            lines = [line for line in data.decode("utf-8").splitlines() if line]
            logged = json.loads(lines[-1])["number"] if lines else 0
        if self._last is not None and self._last.number > logged:
            if self._last.number != logged + 1:
                raise ValueError(f"{self.log_path} is missing evaluations before number {self._last.number}")
            self._append(self._last)

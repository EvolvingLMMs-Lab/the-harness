"""Ghost Bot v2 Wave 3B: Subjective Drive and Homeostat (SDH).

One agent's private reading of the shared objective broadcast field. The world field
`S_t` (5 channels per node, `objective_broadcast.CHANNELS`) is the same for every agent; this
module turns it into *this* agent's drive per node and decides whether the agent should wake:

    s~_c(v) = max(0, s_c(v)) / Z_c,          Z_c = max(1, max_u s_c(u))  over the candidates
    D(v, t) = w_slow(v, t) * sum_c w_c s~_c(v) + tension(v, t) - beta_f * f(v, t)
    wake the model  iff  max_v D(v, t) >= gamma(t) = gamma_0 + mu(t)

* `w_c` is the agent's personality projection (`PersonalityProfile`); the world is never mutated.
* `w_slow` is the per-source slow reliability weight in `[0.1, 2.0]`, kept by a private
  `tree.dynamics.CognitiveDynamics`: valuable outcomes reinforce it, wasted wakes depress it.
* `tension` comes from a duck-typed open-loop port (`node_tension(node_id, t)`).
* `f` is per-node satiation: a visit adds `fatigue_gain`, then it decays with `tau_fatigue_s`.
* `gamma(t)` is the KKT primal-dual wake-rate homeostat of the same `CognitiveDynamics`
  (`d mu / dt = kappa * (lambda - lambda_cap)`). By default the shadow price may climb above
  any drive the profile can produce, so the long-run wake rate settles at `lambda_cap` under any
  load; satiation then bounds the bursts on the way there and keeps one source from taking
  every wake. A smaller `max_shadow_price` hands the excess above it to satiation alone.

There is no timer, sleep, or polling loop here. The next autonomous wake is the earliest
future time the drive reaches the moving threshold, solved from the closed-form trajectories
(`next_wakeup_time`). Every evaluation appends one row to `wakes.jsonl`.

Deliberate placement: the satiation boost and the homeostat's wake count are applied at the
visit (in `evaluate_candidates`, when the decision is `wake_model`), not when the outcome is
reported. A wake costs capacity whether or not its outcome ever arrives, and the row's
`next_wakeup_time` then already reflects the visit. `record_outcome` settles the slow weight.

Low-signal sources (those a learned filter absorbs) never take the wake from a real source that is
also at or above the threshold, and they are left out of `next_wakeup_time`: a filtered source that
stays loud is absorbed when something arrives, not rescheduled.

`wakes.jsonl` is the journal. A row is written before any state changes, carries its `seq`, and on
reopen the rows newer than the saved state are replayed, so a failed state write loses nothing and
never reuses a `wake_id`. The state file keeps the exact slow weights and homeostat state, so a
restart does not move a decision that sits on the threshold.

With the default ceiling, the shadow price can always climb above the strongest drive seen so far
(open-loop tension can stack beyond any fixed bound); an explicit `max_shadow_price` stays fixed.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock
from harness_agent.places.objective_broadcast import CHANNELS
from harness_agent.tree.dynamics import CognitiveDynamics, NodeDynamicsState

SCHEMA = "subjective-drive-v1"
WAKES_FILENAME = "wakes.jsonl"
STATE_FILENAME = "sdh_state.json"
DYNAMICS_FILENAME = "sdh-dynamics.json"

DEFAULT_LAMBDA_CAP = 0.002  # wakes per second (7.2 per hour)
DEFAULT_TAU_WAKE_RATE = 3600.0
DEFAULT_THRESHOLD_GAIN = 0.1
# Default shadow-price ceiling: above every drive the profile can produce with the slow weight on
# its upper clip and one open loop at full tension, so the homeostat alone bounds the long-run rate.
SLOW_WEIGHT_CEILING = 2.0
LOOP_TENSION_HEADROOM = 1.5
DEFAULT_SLOW_LEARNING_RATE = 0.25
# A depressed source drifts back toward w_slow = 1 with this time constant (the tree's own default
# is 6 h; a chronically noisy source should stay discounted for days, not hours).
DEFAULT_WEIGHT_RECOVERY_S = 48 * 3600.0
DEFAULT_HORIZON_S = 86400.0

DECISIONS = ("wake_model", "zero_llm_reflex", "silent", "react", "set_presence")
SCHEDULE_CREATORS = ("owner", "agent", "host", "scenario")
TRIGGER_KINDS = ("event", "threshold_crossing", "schedule")

# Crossing search: log-spaced probes from 1 s to the horizon, never further apart than a quarter of
# the fastest time constant, then bisection to this tolerance. Between two probes below the threshold,
# a candidate whose slope turns from rising to falling is maximized there, so a short excursion above
# the threshold is not stepped over.
_PROBES = 240
_MAX_GAP_FRACTION = 0.25
_SLOPE_H_S = 0.5
_BISECT_TOL_S = 1e-3
_PEAK_ITERS = 48


def _finite(x: Any, name: str) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
        raise ValueError(f"{name} must be a finite number")
    return float(x)


@dataclass(frozen=True)
class PersonalityProfile:
    """An agent's private preference over the five broadcast channels, plus its satiation and
    base wake threshold. `weights` is a mapping keyed by `CHANNELS` (missing keys are 0) or a
    sequence in `CHANNELS` order."""

    agent_id: str
    weights: Mapping[str, float] | Sequence[float]
    beta_fatigue: float = 0.55
    tau_fatigue_s: float = 1800.0
    fatigue_gain: float = 0.60
    base_threshold: float = 0.85
    vector: tuple[float, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.agent_id, str) or not self.agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        raw = self.weights
        if isinstance(raw, Mapping):
            unknown = sorted(set(map(str, raw)) - set(CHANNELS))
            if unknown:
                raise ValueError(f"unknown channels {unknown}; expected a subset of {list(CHANNELS)}")
            vec = tuple(_finite(raw.get(c, 0.0), f"weights[{c!r}]") for c in CHANNELS)
        elif isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise ValueError("weights must be a mapping keyed by CHANNELS or a sequence in CHANNELS order")
        else:
            if len(raw) != len(CHANNELS):
                raise ValueError(f"weights must have {len(CHANNELS)} entries in CHANNELS order")
            vec = tuple(_finite(w, f"weights[{i}]") for i, w in enumerate(raw))
        if any(w < 0.0 for w in vec):
            raise ValueError("weights must be non-negative")
        if _finite(self.beta_fatigue, "beta_fatigue") < 0.0:
            raise ValueError("beta_fatigue must be >= 0")
        if _finite(self.tau_fatigue_s, "tau_fatigue_s") <= 0.0:
            raise ValueError("tau_fatigue_s must be > 0")
        if _finite(self.fatigue_gain, "fatigue_gain") < 0.0:
            raise ValueError("fatigue_gain must be >= 0")
        _finite(self.base_threshold, "base_threshold")
        object.__setattr__(self, "vector", vec)

    def weight_map(self) -> dict[str, float]:
        return dict(zip(CHANNELS, self.vector))

    def to_dict(self) -> dict[str, Any]:
        return {"agent_id": self.agent_id, "weights": self.weight_map(), "beta_fatigue": self.beta_fatigue,
                "tau_fatigue_s": self.tau_fatigue_s, "fatigue_gain": self.fatigue_gain,
                "base_threshold": self.base_threshold}


@dataclass(frozen=True)
class WakeDecision:
    """One evaluation: the winner, the decision, the homeostat state and the per-candidate breakdown."""

    wake_id: str
    ts: float
    agent_id: str
    eval_trigger: dict[str, Any]
    schedule_creator: str
    gamma_t: float
    lambda_t: float
    mu_t: float
    lambda_cap: float
    winner_node: str | None
    winner_drive: float | None
    decision: str
    next_wakeup_time: float | None
    channel_scales: dict[str, float]
    candidates: dict[str, dict[str, Any]]
    seq: int = 0
    field_hash: str | None = None  # the objective field's snapshot_hash() the caller evaluated, if given

    @property
    def woke(self) -> bool:
        return self.decision == "wake_model"

    def choice_distribution(self) -> dict[str, float]:
        """The agent's preference over the candidates: positive drive, normalized to sum 1
        (uniform when no candidate has positive drive)."""
        pos = {v: max(0.0, float(c["drive"])) for v, c in self.candidates.items()}
        total = sum(pos.values())
        if not pos:
            return {}
        if total <= 0.0:
            return {v: 1.0 / len(pos) for v in pos}
        return {v: d / total for v, d in pos.items()}

    def to_record(self) -> dict[str, Any]:
        return {
            "wake_id": self.wake_id, "ts": self.ts, "agent_id": self.agent_id,
            "eval_trigger": self.eval_trigger, "schedule_creator": self.schedule_creator,
            "gamma_t": self.gamma_t, "lambda_t": self.lambda_t, "mu_t": self.mu_t,
            "lambda_cap": self.lambda_cap, "winner_node": self.winner_node,
            "winner_drive": self.winner_drive, "decision": self.decision,
            "next_wakeup_time": self.next_wakeup_time, "channel_scales": self.channel_scales,
            "candidates": self.candidates, "seq": self.seq,
            **({} if self.field_hash is None else {"field_hash": self.field_hash}),
        }


def validate_eval_trigger(trigger: Any) -> dict[str, Any]:
    """The strict `eval_trigger` schema: what made the agent evaluate right now."""
    if not isinstance(trigger, Mapping):
        raise ValueError("eval_trigger is required: {'kind': 'event' | 'threshold_crossing' | 'schedule', ...}")
    kind = trigger.get("kind")
    if kind not in TRIGGER_KINDS:
        raise ValueError(f"eval_trigger.kind must be one of {list(TRIGGER_KINDS)}, got {kind!r}")

    def text(key: str) -> str:
        val = trigger.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"eval_trigger[{key!r}] must be a non-empty string for kind {kind!r}")
        return val

    if kind == "event":
        return {"kind": kind, "event_id": text("event_id")}
    if kind == "threshold_crossing":
        return {"kind": kind, "from_wake_id": text("from_wake_id"),
                "scheduled_at": _finite(trigger.get("scheduled_at"), "eval_trigger['scheduled_at']")}
    creator = text("schedule_creator")
    if creator not in SCHEDULE_CREATORS:
        raise ValueError(f"eval_trigger['schedule_creator'] must be one of {list(SCHEDULE_CREATORS)}")
    return {"kind": kind, "schedule_id": text("schedule_id"), "schedule_creator": creator}


def normalize_field(broadcast_field: Mapping[str, Mapping[str, float]]) -> tuple[dict[str, float], dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Floor-bounded per-channel normalization over the candidate set.

    Returns `(channel_scales Z_c, s_raw, s_norm)`; `Z_c = max(1, max_u s_c(u))`, so a lone
    near-zero candidate keeps its value and no channel's scale drowns another."""
    if not isinstance(broadcast_field, Mapping):
        raise ValueError("broadcast_field must map node_id -> {channel: value}")
    raw: dict[str, dict[str, float]] = {}
    for node, vec in broadcast_field.items():
        if not isinstance(node, str) or not node:
            raise ValueError("broadcast_field keys must be non-empty node ids")
        if not isinstance(vec, Mapping):
            raise ValueError(f"broadcast_field[{node!r}] must map channel -> value")
        raw[node] = {c: _finite(vec.get(c, 0.0), f"broadcast_field[{node!r}][{c!r}]") for c in CHANNELS}
    scales = {c: max(1.0, max((raw[v][c] for v in raw), default=0.0)) for c in CHANNELS}
    norm = {v: {c: max(0.0, raw[v][c]) / scales[c] for c in CHANNELS} for v in raw}
    return scales, raw, norm


def _port_tension(open_loops: Any, node: str, t: float) -> float:
    if open_loops is None:
        return 0.0
    fn = getattr(open_loops, "node_tension", None)
    if not callable(fn):
        raise ValueError("open_loops must provide node_tension(node_id, t)")
    return max(0.0, _finite(fn(node, t), "node_tension"))


class SubjectiveDriveAndHomeostat:
    """The W3B kernel module. One instance per agent; state under `state_dir`."""

    def __init__(
        self,
        profile: PersonalityProfile,
        state_dir: str | Path,
        *,
        lambda_cap: float = DEFAULT_LAMBDA_CAP,
        tau_wake_rate: float = DEFAULT_TAU_WAKE_RATE,
        threshold_gain: float = DEFAULT_THRESHOLD_GAIN,
        max_shadow_price: float | None = None,
        slow_learning_rate: float = DEFAULT_SLOW_LEARNING_RATE,
        weight_recovery_s: float = DEFAULT_WEIGHT_RECOVERY_S,
        homeostasis: bool = True,
    ) -> None:
        if not isinstance(profile, PersonalityProfile):
            raise TypeError("profile must be a PersonalityProfile")
        self.profile = profile
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.wakes_path = self.state_dir / WAKES_FILENAME
        self.state_path = self.state_dir / STATE_FILENAME
        if _finite(lambda_cap, "lambda_cap") <= 0.0:
            raise ValueError("lambda_cap must be > 0")
        self._adaptive_ceiling = max_shadow_price is None
        if max_shadow_price is None:
            max_shadow_price = math.fsum(profile.vector) * SLOW_WEIGHT_CEILING + LOOP_TENSION_HEADROOM
        if _finite(max_shadow_price, "max_shadow_price") < 0.0:
            raise ValueError("max_shadow_price must be >= 0")
        self.slow_learning_rate = _finite(slow_learning_rate, "slow_learning_rate")
        self.homeostasis = bool(homeostasis)
        gamma_0 = float(profile.base_threshold)
        self.dynamics = CognitiveDynamics(
            self.state_dir / DYNAMICS_FILENAME,
            capacity_rate=float(lambda_cap),
            tau_wake_rate=_finite(tau_wake_rate, "tau_wake_rate"),
            threshold_gain=_finite(threshold_gain, "threshold_gain") if self.homeostasis else 0.0,
            threshold_min=gamma_0,
            threshold_initial=gamma_0,
            threshold_max=gamma_0 + float(max_shadow_price),
        )
        if _finite(weight_recovery_s, "weight_recovery_s") <= 0.0:
            raise ValueError("weight_recovery_s must be > 0")
        self.dynamics.tau_weight_recovery = float(weight_recovery_s)
        fastest = min(self.profile.tau_fatigue_s, self.dynamics.tau_wake_rate, float(weight_recovery_s))
        self._max_probe_gap = _MAX_GAP_FRACTION * fastest
        self._lock = threading.RLock()
        self._fatigue: dict[str, tuple[float, float]] = {}  # node -> (f at t0, t0)
        self._seq = 0
        self._last_ts = 0.0
        # One writer at a time per state directory, across processes and instances: every evaluation
        # first applies the rows another writer appended, so each seq (and wake_id) is used once.
        self.lock_path = self.state_dir / "wakes.lock"
        self._journal_offset = 0
        self._replayed: list[int] = []  # rows applied from the journal, not by this instance's evaluation
        self.load()

    # -- the drive ---------------------------------------------------------------

    def _fatigue_in(self, table: Mapping[str, tuple[float, float]], node: str, t: float) -> float:
        f0, t0 = table.get(node, (0.0, float(t)))
        return f0 * math.exp(-max(0.0, float(t) - t0) / self.profile.tau_fatigue_s)

    def fatigue(self, node: str, t: float) -> float:
        with self._lock:
            return self._fatigue_in(self._fatigue, node, t)

    def slow_weight(self, node: str, t: float) -> float:
        return self.dynamics.current_weight(node, now=float(t))

    def _breakdown(self, node: str, s_norm: Mapping[str, float], t: float, open_loops: Any, *,
                   dyn: CognitiveDynamics | None = None,
                   fatigue: Mapping[str, tuple[float, float]] | None = None) -> dict[str, float]:
        dyn = self.dynamics if dyn is None else dyn
        dot = math.fsum(w * s_norm[c] for w, c in zip(self.profile.vector, CHANNELS))
        w_slow = dyn.current_weight(node, now=float(t))
        tension = _port_tension(open_loops, node, t)
        fat = self._fatigue_in(self._fatigue if fatigue is None else fatigue, node, t)
        drive = w_slow * dot + tension - self.profile.beta_fatigue * fat
        return {"dot": dot, "w_slow": w_slow, "tension": tension, "fatigue": fat, "drive": drive}

    def _lift_ceiling(self, drive: float | None) -> None:
        """Keep the default price ceiling above the strongest drive seen, so the homeostat can always
        overtake it. Stacked open-loop tension has no fixed bound. An explicit ceiling is left alone."""
        if not self._adaptive_ceiling or drive is None:
            return
        self.dynamics.threshold_max = max(self.dynamics.threshold_max, float(drive) + LOOP_TENSION_HEADROOM)

    def drive(self, node: str, broadcast_field: Mapping[str, Mapping[str, float]], t: float, *,
              open_loops: Any | None = None) -> float:
        """`D(node, t)` over the candidate set `broadcast_field`."""
        _, _, norm = normalize_field(broadcast_field)
        if node not in norm:
            raise KeyError(node)
        return self._breakdown(node, norm[node], float(t), open_loops)["drive"]

    def threshold(self, t: float) -> float:
        return self.dynamics.wake_threshold(float(t))

    # -- evaluation ----------------------------------------------------------------

    def evaluate_candidates(
        self,
        broadcast_field: Mapping[str, Mapping[str, float]],
        now: float,
        *,
        eval_trigger: Mapping[str, Any],
        open_loops: Any | None = None,
        low_signal_nodes: set[str] | None = None,
        schedule_creator: str = "none",
        field_hash: str | None = None,
    ) -> WakeDecision:
        trigger = validate_eval_trigger(eval_trigger)
        if schedule_creator not in (*SCHEDULE_CREATORS, "none"):
            raise ValueError(f"schedule_creator must be one of {[*SCHEDULE_CREATORS, 'none']}")
        if trigger["kind"] == "schedule":
            schedule_creator = trigger["schedule_creator"]
        t = _finite(now, "now")
        scales, raw, norm = normalize_field(broadcast_field)
        low = set(low_signal_nodes or ())
        with self._lock, file_lock(self.lock_path):
            self._replay_journal()
            if t < self._last_ts:
                raise ValueError(f"now={t} is earlier than the last evaluation at {self._last_ts}")
            self.dynamics.record_wake(t, woke=False, persist=False)  # advance (lambda, gamma) to now
            eq = self.dynamics.equilibrium_state(t)
            gamma = float(eq["gamma"])
            cands: dict[str, dict[str, Any]] = {}
            for node in sorted(raw):
                parts = self._breakdown(node, norm[node], t, open_loops)
                cands[node] = {"s_raw": raw[node], "s_norm": norm[node], **parts}
            # Highest drive wins; ties go to the lowest node id, so replays are deterministic. A filtered
            # source never takes the wake from a real source that is also at or above the threshold.
            ranked = sorted(cands, key=lambda v: (-cands[v]["drive"], v))
            winner = ranked[0] if ranked else None
            if winner in low:
                real = next((v for v in ranked if v not in low and cands[v]["drive"] >= gamma), None)
                winner = real or winner
            winner_drive = cands[winner]["drive"] if winner is not None else None
            if winner is None or winner_drive < gamma:
                decision = "silent"
            elif winner in low:
                decision = "zero_llm_reflex"
            else:
                decision = "wake_model"
            seq = self._seq + 1
            wake_id = "wake-" + hashlib.sha256(
                f"{self.profile.agent_id}|{t!r}|{seq}".encode()).hexdigest()[:16]
            self._lift_ceiling(max((c["drive"] for c in cands.values()), default=None))
            # Work on copies: nothing changes until the row is on disk (the log is the journal).
            fatigue = dict(self._fatigue)
            dyn = self.dynamics
            if decision == "wake_model":
                dyn = self.dynamics.clone_memory()
                self._visit_in(fatigue, winner, t)
                dyn.record_wake(t, woke=True, node_name=winner, persist=False)
            nxt = self._next_wakeup_unlocked(norm, t, open_loops, DEFAULT_HORIZON_S, strictly_after=True,
                                             dyn=dyn, fatigue=fatigue, exclude=low)
            decision_obj = WakeDecision(
                wake_id=wake_id, ts=t, agent_id=self.profile.agent_id, eval_trigger=trigger,
                schedule_creator=schedule_creator, gamma_t=gamma, lambda_t=float(eq["lambda"]),
                mu_t=float(eq["mu"]), lambda_cap=float(eq["lambda_cap"]), winner_node=winner,
                winner_drive=winner_drive, decision=decision, next_wakeup_time=nxt,
                channel_scales=scales, candidates=cands, seq=seq,
                field_hash=None if field_hash is None else str(field_hash),
            )
            self._append_wake(decision_obj.to_record())
            self._apply_row(seq, t, decision, winner, fatigue)
            self._save_unlocked(t)
        return decision_obj

    def _apply_row(self, seq: int, t: float, decision: str, winner: str | None,
                   fatigue: dict[str, tuple[float, float]] | None = None) -> None:
        """Commit one journaled evaluation to the live state (also used to replay the log on reopen)."""
        if decision == "wake_model":
            if fatigue is None:
                self._visit_in(self._fatigue, winner, t)
            self.dynamics.record_wake(t, woke=True, node_name=winner, persist=False)
        if fatigue is not None:
            self._fatigue = fatigue
        self._seq, self._last_ts = seq, t

    def _visit_in(self, table: dict[str, tuple[float, float]], node: str, t: float) -> None:
        table[node] = (self._fatigue_in(table, node, t) + self.profile.fatigue_gain, t)

    def record_outcome(self, node_id: str, now: float, *, valuable: bool, wake_id: str = "",
                       cost_override: float | None = None) -> dict[str, Any]:
        """Settle a wake's outcome on the node's slow weight: `r = y - c`, with `c` the homeostat's
        marginal cost at `now` (or `cost_override`). A valuable wake raises `w_slow`, a wasted one
        lowers it; repeated waste drives a noisy source toward `w_slow = 0.1`."""
        if not isinstance(node_id, str) or not node_id:
            raise ValueError("node_id must be a non-empty string")
        t = _finite(now, "now")
        with self._lock, file_lock(self.lock_path):
            self._replay_journal()
            cost = self.dynamics.marginal_cost(t) if cost_override is None else _finite(cost_override, "cost_override")
            reward = float(bool(valuable)) - cost
            w = self.dynamics.reinforce(node_id, reward=reward, now=t, learning_rate=self.slow_learning_rate,
                                        persist=False)
            self._save_unlocked(t)
        return {"node_id": node_id, "wake_id": wake_id, "valuable": bool(valuable), "cost": cost,
                "reward": reward, "w_slow": w}

    # -- the next autonomous wake ---------------------------------------------------

    def next_wakeup_time(self, broadcast_field: Mapping[str, Mapping[str, float]], now: float, *,
                         open_loops: Any | None = None, horizon_s: float = DEFAULT_HORIZON_S) -> float | None:
        """Earliest `t` in `[now, now + horizon_s]` where some candidate's drive reaches the moving
        threshold, assuming nothing else happens; `None` if none does. Solved from the closed-form
        trajectories of fatigue, slow-weight recovery, loop tension and `gamma(t)`: log-spaced
        probes bracket the first crossing and bisection refines it. Reads only."""
        _, _, norm = normalize_field(broadcast_field)
        with self._lock:
            return self._next_wakeup_unlocked(norm, _finite(now, "now"), open_loops,
                                              _finite(horizon_s, "horizon_s"), strictly_after=False)

    def _probe_offsets(self, horizon: float) -> list[float]:
        if horizon < 1.0:
            return [horizon]
        logs = [horizon ** (k / _PROBES) for k in range(_PROBES + 1)]  # 1 s .. horizon
        out = [logs[0]]
        for off in logs[1:]:
            prev = out[-1]
            steps = math.ceil((off - prev) / self._max_probe_gap) if off - prev > self._max_probe_gap else 1
            out.extend(prev + (off - prev) * k / steps for k in range(1, steps + 1))
        return out

    def _next_wakeup_unlocked(self, norm: Mapping[str, Mapping[str, float]], now: float, open_loops: Any,
                              horizon: float, *, strictly_after: bool, dyn: CognitiveDynamics | None = None,
                              fatigue: Mapping[str, tuple[float, float]] | None = None,
                              exclude: set[str] | frozenset[str] = frozenset()) -> float | None:
        nodes = [v for v in sorted(norm) if v not in exclude]
        if not nodes or horizon <= 0.0:
            return None
        dyn = self.dynamics if dyn is None else dyn

        def margins(x: float) -> dict[str, float]:
            thr = dyn.wake_threshold(now + x)
            return {v: self._breakdown(v, norm[v], now + x, open_loops, dyn=dyn, fatigue=fatigue)["drive"] - thr
                    for v in nodes}

        def overall(x: float) -> float:
            return max(margins(x).values())

        def bisect(lo: float, hi: float) -> float:
            while hi - lo > _BISECT_TOL_S:
                mid = 0.5 * (lo + hi)
                if overall(mid) >= 0.0:
                    hi = mid
                else:
                    lo = mid
            return now + hi

        def slopes(x: float, at: dict[str, float]) -> dict[str, float]:
            ahead = margins(x + _SLOPE_H_S)
            return {v: ahead[v] - at[v] for v in nodes}

        def peak(v: str, lo: float, hi: float) -> tuple[float, float]:
            """Golden-section maximum of one candidate's margin on [lo, hi]."""
            r = (math.sqrt(5.0) - 1.0) / 2.0
            a, b = lo, hi
            c, d = b - r * (b - a), a + r * (b - a)
            fc, fd = margins(c)[v], margins(d)[v]
            for _ in range(_PEAK_ITERS):
                if fc < fd:
                    a, c, fc = c, d, fd
                    d = a + r * (b - a)
                    fd = margins(d)[v]
                else:
                    b, d, fd = d, c, fc
                    c = b - r * (b - a)
                    fc = margins(c)[v]
            return (c, fc) if fc >= fd else (d, fd)

        start = margins(0.0)
        if not strictly_after and max(start.values()) >= 0.0:
            return now
        prev = 0.0
        prev_s = slopes(0.0, start)
        for off in self._probe_offsets(horizon):
            cur = margins(off)
            if max(cur.values()) >= 0.0:
                return bisect(prev, off)
            cur_s = slopes(off, cur)
            # Both ends below the threshold: a candidate rising at `prev` and falling at `off` has an
            # interior maximum that may clear it.
            tops = [peak(v, prev, off) for v in nodes if prev_s[v] > 0.0 and cur_s[v] < 0.0]
            hits = [x for x, value in tops if value >= 0.0]
            if hits:
                return bisect(prev, min(hits))
            prev, prev_s = off, cur_s
        return None

    # -- persistence -----------------------------------------------------------------

    def _append_wake(self, record: Mapping[str, Any]) -> None:
        data = (json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        with self.wakes_path.open("ab") as fh:
            fh.write(data)
            fh.flush()
        self._journal_offset += len(data)

    def read_wakes(self) -> list[dict[str, Any]]:
        if not self.wakes_path.is_file():
            return []
        return [json.loads(x) for x in self.wakes_path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def _save_unlocked(self, t: float) -> None:
        # The exact slow weights and homeostat state live here, not only in the dynamics file (which
        # rounds to 5 decimals), so a reopened agent decides exactly as the running one would have.
        dyn = self.dynamics
        with dyn._lock:
            weights = {v: [st.slow_weight, st.updated_at] for v, st in sorted(dyn._states.items())}
            eq = {"wake_rate": dyn._eq.wake_rate, "threshold": dyn._eq.threshold,
                  "updated_at": dyn._eq.updated_at, "wake_count": dyn._eq.wake_count}
        payload = {"schema": SCHEMA, "profile": self.profile.to_dict(), "seq": self._seq,
                   "last_ts": self._last_ts,
                   "fatigue": {v: [f0, t0] for v, (f0, t0) in sorted(self._fatigue.items())},
                   "slow_weights": weights, "equilibrium": eq, "threshold_max": dyn.threshold_max,
                   "journal_replayed": self._replayed[-100:]}
        atomic_write(self.state_path, json.dumps(payload, sort_keys=True, allow_nan=False))
        self.dynamics.persist(now=t)

    def save(self) -> None:
        with self._lock:
            self._save_unlocked(self._last_ts)

    def load(self) -> None:
        with self._lock, file_lock(self.lock_path):
            self._journal_offset = 0
            if self.state_path.is_file():
                self._restore(json.loads(atomic_read_text(self.state_path)))
            self._replay_journal()

    def _restore(self, data: Mapping[str, Any]) -> None:
        if data.get("schema") != SCHEMA:
            raise ValueError(f"{self.state_path} is not a {SCHEMA} state file")
        if data.get("profile", {}).get("agent_id") != self.profile.agent_id:
            raise ValueError("state file belongs to a different agent")
        self._seq = int(data.get("seq") or 0)
        self._last_ts = float(data.get("last_ts") or 0.0)
        self._fatigue = {str(v): (float(p[0]), float(p[1])) for v, p in (data.get("fatigue") or {}).items()}
        self._replayed = [int(s) for s in data.get("journal_replayed") or ()]
        dyn = self.dynamics
        with dyn._lock:
            for v, (w, at) in (data.get("slow_weights") or {}).items():
                st = dyn._states.get(v) or NodeDynamicsState()
                st.slow_weight, st.updated_at = float(w), float(at)
                dyn._states[v] = st
            eq = data.get("equilibrium")
            if eq:
                dyn._eq.wake_rate, dyn._eq.threshold = float(eq["wake_rate"]), float(eq["threshold"])
                dyn._eq.updated_at, dyn._eq.wake_count = float(eq["updated_at"]), int(eq["wake_count"])
            if self._adaptive_ceiling and data.get("threshold_max") is not None:
                dyn.threshold_max = max(dyn.threshold_max, float(data["threshold_max"]))

    def _replay_journal(self) -> None:
        """Apply the journal rows this instance has not applied: on open, those a failed state write left
        out; while running, those another writer of the same directory appended. Call under the lock."""
        if not self.wakes_path.is_file():
            self._journal_offset = 0
            return
        with self.wakes_path.open("rb") as fh:
            fh.seek(self._journal_offset)
            raw = fh.read()
        if raw and not raw.endswith(b"\n"):
            # A row whose append never completed was never acknowledged: drop the torn tail.
            cut = raw.rfind(b"\n") + 1
            with self.wakes_path.open("r+b") as fh:
                fh.truncate(self._journal_offset + cut)
            raw = raw[:cut]
        self._journal_offset += len(raw)
        for line in raw.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            seq = int(row.get("seq") or self._seq + 1)
            if seq <= self._seq:
                continue
            t = float(row["ts"])
            self.dynamics.record_wake(t, woke=False, persist=False)
            drives = [float(c["drive"]) for c in (row.get("candidates") or {}).values()]
            self._lift_ceiling(max(drives, default=None))
            self._apply_row(seq, t, row["decision"], row.get("winner_node"))
            self._replayed.append(seq)


def js_divergence(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    """Jensen-Shannon divergence in bits (0..1) between two distributions over the same support."""
    keys = sorted(set(p) | set(q))

    def kl(a: Mapping[str, float], m: Mapping[str, float]) -> float:
        return math.fsum(a.get(k, 0.0) * math.log2(a[k] / m[k]) for k in keys if a.get(k, 0.0) > 0.0)

    m = {k: 0.5 * (p.get(k, 0.0) + q.get(k, 0.0)) for k in keys}
    return 0.5 * kl(p, m) + 0.5 * kl(q, m)


__all__ = [
    "CHANNELS", "DECISIONS", "PersonalityProfile", "SubjectiveDriveAndHomeostat", "WakeDecision",
    "js_divergence", "normalize_field", "validate_eval_trigger",
]

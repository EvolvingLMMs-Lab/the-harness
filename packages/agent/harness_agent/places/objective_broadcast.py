"""Ghost Bot v2 Wave 1 world kernel 3 of 3: the objective broadcast field (`ObjectiveBroadcastField`).

Every world object broadcasts six objective numbers, whatever any agent thinks of it:

    m(o) = (E_MM(o), H_exo(o), kappa_ext(o), kappa_write(o), u_o(t), F(o))

* ``E_MM``  controllable degrees of freedom: the Miller-Madow corrected mutual information
  between the action an actor takes and the outcome bucket it gets back,
  ``max(0, H(Y) - H(Y|A) - (|A_obs|-1)(|Y_obs|-1) / (2 N ln 2))``. A new object starts from the
  static prior ``0.5 * log2(max(1, |A_decl|))`` and is calibrated window by window,
  ``E_{k+1} = (1 - alpha) E_k + alpha E_MM(window)``.
* ``H_exo`` exogenous novelty: the (Miller-Madow corrected) conditional entropy of the next
  observable state given the previous one when nobody acts on the object, calibrated the same
  way. A pure noise box keeps a high ``H_exo`` while its ``E_MM`` collapses; judging whether the
  noise is worth anything is left to the agents, never to the world.
* ``kappa_ext`` / ``kappa_write`` the interface bits read from the object's declaration. They are
  declared, not measured.
* ``u_o`` the instantaneous unprocessed amount (unread, unclosed), always ``>= 0``.
* ``F`` whether what is left there gets read: of the writes made at the object, the share that later
  got a follow-up, in ``[0, 1]``. The two counts are measured from the event records outside this
  module and reported with ``set_write_counts``; a window that brought a new write or a new
  follow-up is calibrated the same way, ``F_{k+1} = (1 - alpha) F_k + alpha * followed / writes``.
  It is 0 until the object has a write.

The field then spreads each channel over the event topology without any model call:
``S^{(k+1)} = (1 - gamma) M + gamma W~^T S^{(k)}`` starting from ``S^{(0)} = M``, where ``W~`` is the
row-stochastic transition matrix a ``TopologyPort`` provides. Because ``W~`` is row-stochastic
every step keeps each channel's total mass exactly; the fixed point solves
``(I - gamma W~^T) S = (1 - gamma) M``.

Objectivity is structural: this module reads only object declarations, interaction outcomes,
exogenous state changes, write counts and the topology. It imports the standard library alone (the
``TopologyPort`` and ``WorldObjectSpec`` shapes are used by duck typing), holds no reference to any
agent, and ``snapshot_hash()`` is the byte-for-byte checkpoint two agents sharing a world compare.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import threading
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

# A state saved before the follow-up channel existed has field rows of the first five only.
_CHANNELS_BEFORE_FOLLOW_UP: tuple[str, ...] = ("empowerment", "h_exo", "kappa_ext", "kappa_write", "unprocessed")
CHANNELS: tuple[str, ...] = (*_CHANNELS_BEFORE_FOLLOW_UP, "follow_up")
SCHEMA = "objective-broadcast-v1"
DEFAULT_ALPHA = 0.6
DEFAULT_GAMMA = 0.35
DEFAULT_STEPS = 3
ROW_SUM_TOLERANCE = 1e-9
_LN2 = math.log(2.0)


# ---------------------------------------------------------------------------
# Estimators (pure functions; deterministic iteration order)
# ---------------------------------------------------------------------------


def entropy_bits(counts: Iterable[int]) -> float:
    """Plug-in Shannon entropy, in bits, of a histogram."""
    values = [c for c in counts if c > 0]
    total = sum(values)
    if total == 0:
        return 0.0
    return -math.fsum((c / total) * math.log2(c / total) for c in sorted(values))


def miller_madow_empowerment(samples: Iterable[tuple[str, str]]) -> float | None:
    """``max(0, H(Y) - H(Y|A) - (|A_obs|-1)(|Y_obs|-1)/(2 N ln 2))`` over ``(action, outcome)`` pairs.

    ``None`` when there are no samples (nothing to calibrate from).
    """
    pairs = [(str(a), str(y)) for a, y in samples]
    n = len(pairs)
    if n == 0:
        return None
    by_action: dict[str, Counter[str]] = {}
    for a, y in pairs:
        by_action.setdefault(a, Counter())[y] += 1
    outcomes = Counter(y for _, y in pairs)
    h_y = entropy_bits(outcomes.values())
    h_y_given_a = math.fsum(
        (sum(hist.values()) / n) * entropy_bits(hist.values()) for _, hist in sorted(by_action.items())
    )
    bias = (len(by_action) - 1) * (len(outcomes) - 1) / (2.0 * n * _LN2)
    return max(0.0, h_y - h_y_given_a - bias)


def miller_madow_conditional_entropy(transitions: Iterable[tuple[str, str]]) -> float | None:
    """Miller-Madow corrected ``H(next | prev)`` over ``(prev, next)`` exogenous transitions.

    ``H_MM(X, Y) - H_MM(X)`` with ``H_MM(Z) = H_plugin(Z) + (K_Z - 1) / (2 N ln 2)``. ``None`` without samples.
    """
    pairs = [(str(p), str(q)) for p, q in transitions]
    n = len(pairs)
    if n == 0:
        return None
    joint = Counter(pairs)
    prev = Counter(p for p, _ in pairs)
    h_joint = entropy_bits(joint.values()) + (len(joint) - 1) / (2.0 * n * _LN2)
    h_prev = entropy_bits(prev.values()) + (len(prev) - 1) / (2.0 * n * _LN2)
    return max(0.0, h_joint - h_prev)


def follow_up_share(writes: int, followed: int) -> float | None:
    """The share of ``writes`` that got a follow-up. ``None`` without a write (nothing to calibrate from)."""
    return followed / writes if writes else None


def static_prior(declared_action_count: int) -> float:
    """Cold-start empowerment prior ``0.5 * log2(max(1, |A_decl|))``."""
    return 0.5 * math.log2(max(1, int(declared_action_count)))


# ---------------------------------------------------------------------------
# Per-object state
# ---------------------------------------------------------------------------


class _ObjectState:
    __slots__ = (
        "calibrated_followed",
        "calibrated_writes",
        "declared_action_count",
        "empowerment",
        "follow_up",
        "followed",
        "h_exo",
        "kappa_ext",
        "kappa_write",
        "registered",
        "unprocessed",
        "window_actions",
        "window_exo",
        "windows",
        "writes",
    )

    def __init__(self) -> None:
        self.declared_action_count = 1
        self.kappa_ext = 0
        self.kappa_write = 0
        self.unprocessed = 0.0
        self.empowerment = 0.0
        self.h_exo = 0.0
        self.windows = 0
        self.window_actions: list[tuple[str, str]] = []
        self.window_exo: list[tuple[str, str]] = []
        self.registered = False
        self.follow_up = 0.0
        self.writes = 0  # as last reported
        self.followed = 0
        self.calibrated_writes = 0  # as they stood when the last window closed
        self.calibrated_followed = 0

    def vector(self) -> tuple[float, ...]:
        return (self.empowerment, self.h_exo, float(self.kappa_ext), float(self.kappa_write), self.unprocessed,
                self.follow_up)

    def to_dict(self) -> dict[str, Any]:
        return {
            "declared_action_count": self.declared_action_count,
            "kappa_ext": self.kappa_ext,
            "kappa_write": self.kappa_write,
            "unprocessed": self.unprocessed,
            "empowerment": self.empowerment,
            "h_exo": self.h_exo,
            "windows": self.windows,
            "window_actions": [list(p) for p in self.window_actions],
            "window_exo": [list(p) for p in self.window_exo],
            "registered": self.registered,
            "follow_up": self.follow_up,
            "writes": self.writes,
            "followed": self.followed,
            "calibrated_writes": self.calibrated_writes,
            "calibrated_followed": self.calibrated_followed,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> _ObjectState:
        st = cls()
        st.declared_action_count = _positive_int(raw["declared_action_count"], "declared_action_count")
        st.kappa_ext = _bit(raw["kappa_ext"], "kappa_ext")
        st.kappa_write = _bit(raw["kappa_write"], "kappa_write")
        st.unprocessed = _non_negative(raw["unprocessed"], "unprocessed")
        st.empowerment = _non_negative(raw["empowerment"], "empowerment")
        st.h_exo = _non_negative(raw["h_exo"], "h_exo")
        st.windows = int(raw["windows"])
        st.window_actions = [(str(a), str(y)) for a, y in raw.get("window_actions", [])]
        st.window_exo = [(str(p), str(q)) for p, q in raw.get("window_exo", [])]
        st.registered = bool(raw.get("registered", False))
        # Absent in a state saved before the follow-up channel existed: no write had been counted.
        st.follow_up = _non_negative(raw.get("follow_up", 0.0), "follow_up")
        if st.follow_up > 1.0:
            raise ValueError("follow_up must be a share in [0, 1]")
        st.writes, st.followed = _write_counts(raw.get("writes", 0), raw.get("followed", 0))
        st.calibrated_writes, st.calibrated_followed = _write_counts(
            raw.get("calibrated_writes", 0), raw.get("calibrated_followed", 0))
        return st


def _bit(value: Any, name: str) -> int:
    if isinstance(value, bool) or value not in (0, 1):
        raise ValueError(f"{name} must be 0 or 1")
    return int(value)


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be an integer >= 1")
    return value


def _write_counts(writes: Any, followed: Any) -> tuple[int, int]:
    for value in (writes, followed):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("writes and followed must be integers >= 0")
    if followed > writes:
        raise ValueError("followed must not exceed writes")
    return writes, followed


def _non_negative(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite number >= 0")
    return float(value)


def _object_id(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("object id must be a non-empty string")
    return value


# ---------------------------------------------------------------------------
# The field
# ---------------------------------------------------------------------------


class ObjectiveBroadcastField:
    """Objective six-channel broadcast per object and its spread over the event topology."""

    def __init__(self, *, alpha: float = DEFAULT_ALPHA) -> None:
        if not 0.0 < alpha <= 1.0:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = float(alpha)
        self._objects: dict[str, _ObjectState] = {}
        self._field: dict[str, tuple[float, ...]] = {}
        self._lock = threading.RLock()

    # -- registration and observations ------------------------------------

    def register_prior(self, spec_or_id: Any, *, declared_action_count: int | None = None, kappa_ext: int | None = None,
                       kappa_write: int | None = None, unprocessed: float = 0.0) -> tuple[float, ...]:
        """Register (or re-declare) an object from its interface. Accepts a ``WorldObjectSpec``-shaped object or an id.

        Re-declaring keeps the observation windows and the calibrated estimates; only a first
        registration sets the empowerment to the static prior.
        """
        if isinstance(spec_or_id, str):
            obj_id = _object_id(spec_or_id)
        else:
            obj_id = _object_id(getattr(spec_or_id, "id", None))
            declared_action_count = spec_or_id.declared_action_count if declared_action_count is None else declared_action_count
            kappa_ext = spec_or_id.kappa_ext if kappa_ext is None else kappa_ext
            kappa_write = spec_or_id.kappa_write if kappa_write is None else kappa_write
        if declared_action_count is None or kappa_ext is None or kappa_write is None:
            raise ValueError("register_prior needs declared_action_count, kappa_ext and kappa_write")
        count = _positive_int(declared_action_count, "declared_action_count")
        ext, write = _bit(kappa_ext, "kappa_ext"), _bit(kappa_write, "kappa_write")
        u = _non_negative(unprocessed, "unprocessed")
        with self._lock:
            st = self._objects.get(obj_id)
            fresh = st is None or not st.registered
            if st is None:
                st = self._objects[obj_id] = _ObjectState()
            st.declared_action_count, st.kappa_ext, st.kappa_write, st.unprocessed = count, ext, write, u
            if fresh and st.windows == 0:
                st.empowerment = static_prior(count)
            st.registered = True
            return st.vector()

    def _state(self, obj_id: str) -> _ObjectState:
        obj_id = _object_id(obj_id)
        st = self._objects.get(obj_id)
        if st is None:  # observations may precede the declaration; the prior arrives with register_prior
            st = self._objects[obj_id] = _ObjectState()
        return st

    def record_interaction(self, obj_id: str, action_key: str, outcome_key: str) -> None:
        """One actor action and the outcome bucket (``Y_o``, ``delta x_o``) it produced."""
        with self._lock:
            self._state(obj_id).window_actions.append((str(action_key), str(outcome_key)))

    def record_exogenous(self, obj_id: str, prev_state_key: str, next_state_key: str) -> None:
        """One state change nobody acted for (``a = empty``)."""
        with self._lock:
            self._state(obj_id).window_exo.append((str(prev_state_key), str(next_state_key)))

    def set_unprocessed(self, obj_id: str, u_o: float) -> None:
        with self._lock:
            self._state(obj_id).unprocessed = _non_negative(u_o, "unprocessed")

    def set_write_counts(self, obj_id: str, writes: int, followed: int) -> None:
        """How many writes were made at the object so far and how many of them have a follow-up.

        Both are totals measured from the event records; reporting the same totals again changes nothing.
        """
        counts = _write_counts(writes, followed)
        with self._lock:
            st = self._state(obj_id)
            st.writes, st.followed = counts

    def ingest_event(self, ev: Any) -> bool:
        """Fold a ``WorldEvent``-shaped event in. Returns whether it touched the field.

        An event with an ``action`` and an ``outcome_key`` is an interaction; one without an action
        but with an ``outcome_key`` is an exogenous change from ``prev_state_key``. An event whose
        ``caused_by.kind`` is ``"exogenous"`` is always an exogenous change, even if a producer filled
        in ``action`` (a feed push never raises empowerment). An interaction is counted under
        ``payload["data"]["action_key"]`` when the object's receipt names one: the agent's actual
        choice (``"open_url:<address>"`` under ``action="self_browse"``), since an action name alone
        hides the choice in its arguments and would measure no control. ``unprocessed_abs`` sets
        ``u_o``; otherwise ``unprocessed_delta`` moves it (never below 0). Actor identity is ignored.
        """
        obj_id = getattr(ev, "source_id", "")
        if not isinstance(obj_id, str) or not obj_id:
            return False
        caused_by = getattr(ev, "caused_by", None)
        exogenous = isinstance(caused_by, Mapping) and caused_by.get("kind") == "exogenous"
        action = "" if exogenous else str(getattr(ev, "action", "") or "")
        if action:
            payload = getattr(ev, "payload", None)
            data = payload.get("data") if isinstance(payload, Mapping) else None
            key = data.get("action_key") if isinstance(data, Mapping) else None
            if isinstance(key, str) and key:
                action = key
        outcome = str(getattr(ev, "outcome_key", "") or "")
        absolute = getattr(ev, "unprocessed_abs", None)
        delta = getattr(ev, "unprocessed_delta", 0.0) or 0.0
        touched = False
        with self._lock:
            if outcome and action:
                self.record_interaction(obj_id, action, outcome)
                touched = True
            elif outcome:
                self.record_exogenous(obj_id, str(getattr(ev, "prev_state_key", "") or ""), outcome)
                touched = True
            if absolute is not None:
                self.set_unprocessed(obj_id, absolute)
                touched = True
            elif delta:
                if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not math.isfinite(delta):
                    raise ValueError("unprocessed_delta must be a finite number")
                st = self._state(obj_id)
                st.unprocessed = max(0.0, st.unprocessed + float(delta))
                touched = True
        return touched

    # -- calibration -------------------------------------------------------

    def update_calibration(self, obj_id: str) -> tuple[float, ...]:
        """Close the current observation window and slide ``E``, ``H_exo`` and ``F`` toward its estimates."""
        with self._lock:
            st = self._state(obj_id)
            e_win = miller_madow_empowerment(st.window_actions)
            h_win = miller_madow_conditional_entropy(st.window_exo)
            # The window says something about follow-ups only if it brought a new write or a new follow-up.
            if (st.writes, st.followed) != (st.calibrated_writes, st.calibrated_followed):
                f_win = follow_up_share(st.writes, st.followed)
                if f_win is not None:
                    st.follow_up = (1.0 - self.alpha) * st.follow_up + self.alpha * f_win
                st.calibrated_writes, st.calibrated_followed = st.writes, st.followed
            if e_win is not None:
                st.empowerment = (1.0 - self.alpha) * st.empowerment + self.alpha * e_win
            if h_win is not None:
                st.h_exo = (1.0 - self.alpha) * st.h_exo + self.alpha * h_win
            if e_win is not None or h_win is not None:
                st.windows += 1
            st.window_actions, st.window_exo = [], []
            return st.vector()

    # -- reading -----------------------------------------------------------

    def object_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._objects))

    def vector(self, obj_id: str) -> dict[str, float]:
        """The undiffused broadcast ``m(o)`` of one object."""
        with self._lock:
            st = self._objects.get(obj_id)
            return dict(zip(CHANNELS, st.vector() if st else (0.0,) * len(CHANNELS)))

    def broadcast_of(self, node_id: str) -> dict[str, float]:
        """The diffused field ``S`` at a node (all zeros if the node got no mass or no diffusion ran yet)."""
        with self._lock:
            return dict(zip(CHANNELS, self._field.get(node_id, (0.0,) * len(CHANNELS))))

    # -- diffusion ---------------------------------------------------------

    def diffuse(self, topology: Any, *, t: float | None = None, gamma: float = DEFAULT_GAMMA,
                steps: int = DEFAULT_STEPS) -> dict[str, dict[str, float]]:
        """``K`` steps of ``S <- (1 - gamma) M + gamma W~^T S`` from ``S = M``, per channel. No model call.

        Nodes are the topology's nodes plus every known object; a node without an outgoing row
        (or an object the topology does not know) is isolated and keeps a self-loop.
        """
        if not 0.0 < gamma < 1.0:
            raise ValueError("gamma must be in (0, 1)")
        if isinstance(steps, bool) or not isinstance(steps, int) or steps < 1:
            raise ValueError("steps must be an integer >= 1")
        with self._lock:
            raw_nodes = tuple(topology.nodes())
            matrix = topology.transition_matrix(t)
            nodes = sorted(set(raw_nodes) | set(self._objects))
            index = {v: i for i, v in enumerate(nodes)}
            rows = _validated_rows(matrix, index)
            mass = [self._objects[v].vector() if v in self._objects else (0.0,) * len(CHANNELS) for v in nodes]
            field = _diffuse_channels(mass, rows, gamma, steps)
            self._field = {v: field[i] for i, v in enumerate(nodes)}
            return {v: dict(zip(CHANNELS, field[i])) for i, v in enumerate(nodes)}

    # -- identity and persistence -----------------------------------------

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": SCHEMA,
                "alpha": self.alpha,
                "objects": {k: self._objects[k].to_dict() for k in sorted(self._objects)},
                "field": {k: list(self._field[k]) for k in sorted(self._field)},
            }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ObjectiveBroadcastField:
        if raw.get("schema") != SCHEMA:
            raise ValueError(f"objective broadcast state must have schema {SCHEMA!r}")
        out = cls(alpha=float(raw["alpha"]))
        out._objects = {_object_id(k): _ObjectState.from_dict(v) for k, v in raw.get("objects", {}).items()}
        field: dict[str, tuple[float, ...]] = {}
        for k, v in raw.get("field", {}).items():
            if len(v) == len(_CHANNELS_BEFORE_FOLLOW_UP):
                v = [*v, 0.0]  # saved before the follow-up channel existed: nothing had spread on it
            if len(v) != len(CHANNELS):
                raise ValueError("field rows must have one value per channel")
            field[_object_id(k)] = tuple(_non_negative(x, "field") for x in v)
        out._field = field
        return out

    def snapshot_hash(self) -> str:
        """SHA-256 of the canonical JSON state: the byte-for-byte checkpoint agents sharing a world compare."""
        return hashlib.sha256(_canonical(self.to_dict())).hexdigest()

    def save(self, path: str | os.PathLike[str]) -> Path:
        """Atomic write: a temporary file in the same directory, flushed, then ``os.replace``."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = _canonical(self.to_dict())
        fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return target

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> ObjectiveBroadcastField:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")


def _validated_rows(matrix: Mapping[str, Mapping[str, float]], index: Mapping[str, int]) -> list[list[tuple[int, float]]]:
    """Sparse rows of ``W~`` over ``index``; each given row must be non-negative and sum to 1."""
    rows: list[list[tuple[int, float]]] = [[(i, 1.0)] for i in range(len(index))]  # isolated: self-loop
    for u, row in matrix.items():
        if u not in index:
            raise ValueError(f"transition matrix row {u!r} is not a topology node")
        entries: list[tuple[int, float]] = []
        for v, w in row.items():
            if v not in index:
                raise ValueError(f"transition matrix column {v!r} is not a topology node")
            if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w) or w < 0:
                raise ValueError(f"transition weight {u!r}->{v!r} must be a finite number >= 0")
            if w:
                entries.append((index[v], float(w)))
        if not entries:
            continue  # an empty row is an isolated node
        total = math.fsum(w for _, w in entries)
        if abs(total - 1.0) > ROW_SUM_TOLERANCE:
            raise ValueError(f"transition matrix row {u!r} sums to {total!r}, not 1")
        rows[index[u]] = sorted(entries)
    return rows


def _diffuse_channels(mass: list[tuple[float, ...]], rows: list[list[tuple[int, float]]], gamma: float,
                      steps: int) -> list[tuple[float, ...]]:
    n, width = len(mass), len(CHANNELS)
    state = [list(m) for m in mass]
    for _ in range(steps):
        incoming: list[list[list[float]]] = [[[] for _ in range(width)] for _ in range(n)]
        for u, row in enumerate(rows):  # (W~^T S)[v] = sum_u W~[u][v] S[u]
            for v, w in row:
                for c in range(width):
                    incoming[v][c].append(w * state[u][c])
        state = [[(1.0 - gamma) * mass[v][c] + gamma * math.fsum(incoming[v][c]) for c in range(width)]
                 for v in range(n)]
    return [tuple(s) for s in state]

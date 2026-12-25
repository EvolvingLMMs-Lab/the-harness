"""Event-driven spatial topology graph and zero-model neighbor exposure (Ghost Bot v2 Wave 1A).

Implements ``EventTopologyGraph`` (module 2 of the 7-module general kernel) over
``WorldEvent`` records emitted by ``SharedSubstrate``:
1. Three weighted decay edge channels: ``ref`` (explicit reference/causal),
   ``co`` (same-actor temporal co-occurrence), and ``struct`` (intrinsic structural floor).
2. Zero-model ``expose_neighbors(u, k, t, vis_filter=...)`` passive contact operator.
3. Row-stochastic ``transition_matrix(t)`` satisfying ``TopologyPort`` with isolated self-loops.
4. Append-only ``EdgeMutationRecord`` ledger (``topology_log.jsonl``) and atomic ``save``/``load``.
"""

from __future__ import annotations

import copy
import json
import math
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from harness.sdk import atomic_read_text, atomic_write, file_lock
from harness_agent.places.world_substrate import SharedSubstrate, WorldEvent

TOPOLOGY_SCHEMA = "event-topology-v2"
CHANNELS: tuple[str, str, str] = ("ref", "co", "struct")
MUTATION_OPS: frozenset[str] = frozenset({"create", "reinforce", "decay"})

DEFAULT_TAU_REF_S: float = 72.0 * 3600.0
DEFAULT_TAU_CO_S: float = 24.0 * 3600.0
DEFAULT_CO_WINDOW_S: float = 1800.0
DEFAULT_TAU_WIN_S: float = 900.0
DEFAULT_VIS_THRESHOLD: float = 0.05


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a non-empty string")
    if not value.strip() or "\x00" in value:
        raise ValueError(f"{name} must be a non-empty string without NUL bytes")
    return value.strip()


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite")
    return num


def _clean_json_dict(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping")
    try:
        encoded = json.dumps(dict(value), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be finite JSON data") from exc
    out = json.loads(encoded)
    if not isinstance(out, dict):
        raise TypeError(f"{name} must serialize to a JSON object")
    return out


@dataclass(frozen=True)
class NeighborExposure:
    """Zero-model passive neighbor contact snapshot (strictly objective, 0 agent bias)."""

    node_id: str
    weight: float
    channels: dict[str, float]
    state_summary: dict[str, Any]

    def __post_init__(self) -> None:
        nid = _require_non_empty_str(self.node_id, "NeighborExposure.node_id")
        w = _require_finite_float(self.weight, "NeighborExposure.weight")
        if w < 0.0:
            raise ValueError("NeighborExposure.weight must be >= 0.0")
        if not isinstance(self.channels, Mapping):
            raise TypeError("NeighborExposure.channels must be a mapping")
        ch_map = {
            c: _require_finite_float(self.channels.get(c, 0.0), f"channels[{c!r}]")
            for c in CHANNELS
        }
        summary = _clean_json_dict(self.state_summary, "NeighborExposure.state_summary")
        object.__setattr__(self, "node_id", nid)
        object.__setattr__(self, "weight", w)
        object.__setattr__(self, "channels", ch_map)
        object.__setattr__(self, "state_summary", summary)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "weight": self.weight,
            "channels": dict(self.channels),
            "state_summary": copy.deepcopy(self.state_summary),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> NeighborExposure:
        if not isinstance(raw, Mapping):
            raise TypeError("NeighborExposure.from_dict expects a mapping")
        return cls(
            node_id=str(raw["node_id"]),
            weight=float(raw["weight"]),
            channels=dict(raw.get("channels") or {}),
            state_summary=dict(raw.get("state_summary") or {}),
        )


@dataclass(frozen=True)
class EdgeMutationRecord:
    """Immutable append-only record of a topology edge creation, reinforcement, or decay."""

    ts: float
    op: str
    channel: str
    src: str
    dst: str
    prev_weight: float
    new_weight: float
    event_id: str = ""

    def __post_init__(self) -> None:
        ts_val = _require_finite_float(self.ts, "EdgeMutationRecord.ts")
        op_val = _require_non_empty_str(self.op, "EdgeMutationRecord.op")
        if op_val not in MUTATION_OPS:
            raise ValueError(f"EdgeMutationRecord.op must be one of {sorted(MUTATION_OPS)}")
        ch_val = _require_non_empty_str(self.channel, "EdgeMutationRecord.channel")
        if ch_val not in CHANNELS:
            raise ValueError(f"EdgeMutationRecord.channel must be one of {CHANNELS}")
        src_val = _require_non_empty_str(self.src, "EdgeMutationRecord.src")
        dst_val = _require_non_empty_str(self.dst, "EdgeMutationRecord.dst")
        prev_w = _require_finite_float(self.prev_weight, "EdgeMutationRecord.prev_weight")
        new_w = _require_finite_float(self.new_weight, "EdgeMutationRecord.new_weight")
        if prev_w < 0.0 or new_w < 0.0:
            raise ValueError("EdgeMutationRecord weights must be >= 0.0")
        if not isinstance(self.event_id, str):
            raise TypeError("EdgeMutationRecord.event_id must be a string")
        if "\x00" in self.event_id:
            raise ValueError("EdgeMutationRecord.event_id must not contain NUL bytes")

        object.__setattr__(self, "ts", ts_val)
        object.__setattr__(self, "op", op_val)
        object.__setattr__(self, "channel", ch_val)
        object.__setattr__(self, "src", src_val)
        object.__setattr__(self, "dst", dst_val)
        object.__setattr__(self, "prev_weight", prev_w)
        object.__setattr__(self, "new_weight", new_w)
        object.__setattr__(self, "event_id", self.event_id.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "op": self.op,
            "channel": self.channel,
            "src": self.src,
            "dst": self.dst,
            "prev_weight": self.prev_weight,
            "new_weight": self.new_weight,
            "event_id": self.event_id,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> EdgeMutationRecord:
        if not isinstance(raw, Mapping):
            raise TypeError("EdgeMutationRecord.from_dict expects a mapping")
        return cls(
            ts=float(raw["ts"]),
            op=str(raw["op"]),
            channel=str(raw["channel"]),
            src=str(raw["src"]),
            dst=str(raw["dst"]),
            prev_weight=float(raw["prev_weight"]),
            new_weight=float(raw["new_weight"]),
            event_id=str(raw.get("event_id", "")),
        )


@runtime_checkable
class TopologyPort(Protocol):
    """Minimal read-only structural topology port consumed by ``ObjectiveBroadcastField``."""

    def nodes(self) -> tuple[str, ...]: ...

    def transition_matrix(self, t: float | None = None) -> dict[str, dict[str, float]]:
        """Row-stochastic W_tilde[u][v] >= 0 with sum_v W_tilde[u][v] == 1.0.
        Isolated nodes (0 outgoing weight) MUST have self-loop W_tilde[u][u] == 1.0."""
        ...


class _ChannelCell:
    __slots__ = ("above_vis", "created", "updated_at", "weight")

    def __init__(
        self,
        weight: float = 0.0,
        updated_at: float = 0.0,
        created: bool = False,
        above_vis: bool = False,
    ) -> None:
        self.weight = weight
        self.updated_at = updated_at
        self.created = created
        self.above_vis = above_vis

    def to_dict(self) -> dict[str, Any]:
        return {
            "weight": self.weight,
            "updated_at": self.updated_at,
            "created": self.created,
            "above_vis": self.above_vis,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> _ChannelCell:
        return cls(
            weight=float(raw.get("weight", 0.0)),
            updated_at=float(raw.get("updated_at", 0.0)),
            created=bool(raw.get("created", False)),
            above_vis=bool(raw.get("above_vis", False)),
        )


class _HybridLoadDescriptor:
    """Allows both ``EventTopologyGraph.load(path)`` and ``instance.load(path=None)``."""

    def __get__(
        self, instance: EventTopologyGraph | None, owner: type[EventTopologyGraph]
    ) -> Callable[..., EventTopologyGraph]:
        if instance is None:
            return owner._load_classmethod
        return instance._load_instance


class EventTopologyGraph:
    """Three-channel decaying spatial topology graph implementing ``TopologyPort``."""

    SCHEMA = TOPOLOGY_SCHEMA

    def __init__(
        self,
        *,
        tau_ref: float = DEFAULT_TAU_REF_S,
        tau_co: float = DEFAULT_TAU_CO_S,
        tau_struct: float | None = None,
        co_window_s: float = DEFAULT_CO_WINDOW_S,
        tau_win: float = DEFAULT_TAU_WIN_S,
        alpha_ref: float = 0.8,
        alpha_ref_back: float = 0.5,
        alpha_co: float = 0.6,
        alpha_struct: float = 0.5,
        w_max: Mapping[str, float] | None = None,
        vis_threshold: float = DEFAULT_VIS_THRESHOLD,
        state_path: str | Path | None = None,
        log_path: str | Path | None = None,
        persist_dir: str | Path | None = None,
        substrate: SharedSubstrate | None = None,
        auto_subscribe: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if _require_finite_float(tau_ref, "tau_ref") <= 0.0:
            raise ValueError("tau_ref must be > 0")
        if _require_finite_float(tau_co, "tau_co") <= 0.0:
            raise ValueError("tau_co must be > 0")
        if tau_struct is not None and _require_finite_float(tau_struct, "tau_struct") <= 0.0:
            raise ValueError("tau_struct must be > 0 or None")
        if _require_finite_float(co_window_s, "co_window_s") <= 0.0:
            raise ValueError("co_window_s must be > 0")
        if _require_finite_float(tau_win, "tau_win") <= 0.0:
            raise ValueError("tau_win must be > 0")
        if _require_finite_float(vis_threshold, "vis_threshold") <= 0.0:
            raise ValueError("vis_threshold must be > 0")

        self._tau: dict[str, float | None] = {
            "ref": float(tau_ref),
            "co": float(tau_co),
            "struct": None if tau_struct is None else float(tau_struct),
        }
        self._co_window_s = float(co_window_s)
        self._tau_win = float(tau_win)
        self._alpha_ref = _require_finite_float(alpha_ref, "alpha_ref")
        self._alpha_ref_back = _require_finite_float(alpha_ref_back, "alpha_ref_back")
        self._alpha_co = _require_finite_float(alpha_co, "alpha_co")
        self._alpha_struct = _require_finite_float(alpha_struct, "alpha_struct")
        if min(self._alpha_ref, self._alpha_ref_back, self._alpha_co, self._alpha_struct) < 0.0:
            raise ValueError("reinforcement alphas must be >= 0")

        default_caps = {"ref": 1.0, "co": 1.0, "struct": 1.0}
        if w_max is not None:
            for ch in CHANNELS:
                if ch in w_max:
                    val = _require_finite_float(w_max[ch], f"w_max[{ch!r}]")
                    if val <= 0.0:
                        raise ValueError(f"w_max[{ch!r}] must be > 0")
                    default_caps[ch] = val
        self._w_max: dict[str, float] = default_caps
        self._vis_threshold = float(vis_threshold)
        self._clock = clock
        self._substrate = substrate

        resolved_state: Path | None = None
        resolved_log: Path | None = None
        if persist_dir is not None:
            pdir = Path(persist_dir)
            pdir.mkdir(parents=True, exist_ok=True)
            resolved_state = pdir / "topology_state.json"
            resolved_log = pdir / "topology_log.jsonl"
        if state_path is not None:
            resolved_state = Path(state_path)
            if resolved_log is None and log_path is None:
                resolved_log = resolved_state.with_name("topology_log.jsonl")
        if log_path is not None:
            resolved_log = Path(log_path)

        self._state_path: Path | None = resolved_state
        self._log_path: Path | None = resolved_log

        self._lock = threading.RLock()
        self._nodes: dict[str, dict[str, Any]] = {}
        self._node_vis: dict[str, tuple[str, ...]] = {}
        self._edges: dict[tuple[str, str], dict[str, _ChannelCell]] = {}
        self._actor_history: dict[str, list[tuple[str, float]]] = {}
        self._edge_log: list[EdgeMutationRecord] = []
        self._unsubscribe: Callable[[], None] | None = None

        if self._log_path is not None and self._log_path.is_file():
            self._load_log_file(self._log_path)
        if self._state_path is not None and self._state_path.is_file():
            self._load_instance(self._state_path)

        if auto_subscribe and self._substrate is not None:
            self._unsubscribe = self._substrate.subscribe(self.ingest_event)

    @property
    def vis_threshold(self) -> float:
        return self._vis_threshold

    @property
    def state_path(self) -> Path | None:
        return self._state_path

    @property
    def log_path(self) -> Path | None:
        return self._log_path

    def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def _now(self, t: float | None) -> float:
        if t is not None:
            return _require_finite_float(t, "t")
        if self._substrate is not None:
            return self._substrate.now()
        return _require_finite_float(self._clock(), "clock()")

    def _decayed_value(self, cell: _ChannelCell, channel: str, t: float) -> float:
        if cell.weight <= 0.0:
            return 0.0
        tau = self._tau[channel]
        if tau is None:
            return cell.weight
        dt = max(0.0, t - cell.updated_at)
        if dt == 0.0:
            return cell.weight
        return cell.weight * math.exp(-dt / tau)

    def _record_mutation_locked(self, rec: EdgeMutationRecord) -> None:
        self._edge_log.append(rec)
        if self._log_path is not None:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            line = (
                json.dumps(
                    rec.to_dict(),
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                + "\n"
            ).encode("utf-8")
            lock_file = self._log_path.with_name(self._log_path.name + ".lock")
            with file_lock(lock_file), open(self._log_path, "ab") as fh:
                fh.write(line)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass

    def _ensure_node_locked(
        self,
        node_id: str,
        *,
        vis: Sequence[str] | None = None,
        summary_update: Mapping[str, Any] | None = None,
    ) -> None:
        nid = _require_non_empty_str(node_id, "node_id")
        if nid not in self._nodes:
            self._nodes[nid] = {"node_id": nid}
        if nid not in self._node_vis:
            self._node_vis[nid] = ("*",)
        if vis is not None:
            self._node_vis[nid] = tuple(str(v).strip() for v in vis if str(v).strip()) or ("*",)
        if summary_update:
            cleaned = _clean_json_dict(summary_update, "state_summary")
            self._nodes[nid].update(cleaned)

    def ensure_node(
        self,
        node_id: str,
        *,
        vis: Sequence[str] | None = None,
        state_summary: Mapping[str, Any] | None = None,
    ) -> None:
        with self._lock:
            self._ensure_node_locked(node_id, vis=vis, summary_update=state_summary)

    def _reinforce_channel_locked(
        self,
        src: str,
        dst: str,
        channel: str,
        delta: float,
        ts: float,
        event_id: str,
    ) -> None:
        if src == dst or delta <= 0.0:
            return
        self._ensure_node_locked(src)
        self._ensure_node_locked(dst)
        pair = (src, dst)
        ch_map = self._edges.get(pair)
        if ch_map is None:
            ch_map = {c: _ChannelCell() for c in CHANNELS}
            self._edges[pair] = ch_map
        cell = ch_map[channel]

        if not cell.created:
            prev_w = 0.0
            new_w = min(self._w_max[channel], delta)
            cell.weight = new_w
            cell.updated_at = ts
            cell.created = True
            cell.above_vis = new_w >= self._vis_threshold
            self._record_mutation_locked(
                EdgeMutationRecord(
                    ts=ts,
                    op="create",
                    channel=channel,
                    src=src,
                    dst=dst,
                    prev_weight=prev_w,
                    new_weight=new_w,
                    event_id=event_id,
                )
            )
            return

        decayed_prev = self._decayed_value(cell, channel, ts)
        if cell.above_vis and decayed_prev < self._vis_threshold and ts >= cell.updated_at:
            self._record_mutation_locked(
                EdgeMutationRecord(
                    ts=ts,
                    op="decay",
                    channel=channel,
                    src=src,
                    dst=dst,
                    prev_weight=cell.weight,
                    new_weight=decayed_prev,
                    event_id=event_id,
                )
            )
            cell.weight = decayed_prev
            cell.updated_at = ts
            cell.above_vis = False

        new_w = min(self._w_max[channel], decayed_prev + delta)
        cell.weight = new_w
        cell.updated_at = max(ts, cell.updated_at)
        cell.above_vis = new_w >= self._vis_threshold
        self._record_mutation_locked(
            EdgeMutationRecord(
                ts=ts,
                op="reinforce",
                channel=channel,
                src=src,
                dst=dst,
                prev_weight=decayed_prev,
                new_weight=new_w,
                event_id=event_id,
            )
        )

    def _checkpoint_threshold_decay_locked(
        self,
        pairs: Sequence[tuple[str, str]],
        t: float,
        *,
        event_id: str = "",
        force_all: bool = False,
    ) -> list[EdgeMutationRecord]:
        emitted: list[EdgeMutationRecord] = []
        for pair in pairs:
            ch_map = self._edges.get(pair)
            if ch_map is None:
                continue
            src, dst = pair
            for ch in CHANNELS:
                cell = ch_map[ch]
                if not cell.created or cell.weight <= 0.0 or t < cell.updated_at:
                    continue
                decayed_w = self._decayed_value(cell, ch, t)
                crossed_below = cell.above_vis and decayed_w < self._vis_threshold
                significant_force = force_all and (cell.weight - decayed_w) > 1e-12
                if crossed_below or significant_force:
                    prev_w = cell.weight
                    cell.weight = decayed_w
                    cell.updated_at = t
                    cell.above_vis = decayed_w >= self._vis_threshold
                    rec = EdgeMutationRecord(
                        ts=t,
                        op="decay",
                        channel=ch,
                        src=src,
                        dst=dst,
                        prev_weight=prev_w,
                        new_weight=decayed_w,
                        event_id=event_id,
                    )
                    self._record_mutation_locked(rec)
                    emitted.append(rec)
        return emitted

    def materialize_decay(
        self, t: float | None = None, *, event_id: str = "", force_all: bool = False
    ) -> list[EdgeMutationRecord]:
        """Materialize decay checkpoints at ``t`` and emit ``EdgeMutationRecord(op='decay')``."""
        eval_t = self._now(t)
        with self._lock:
            all_pairs = sorted(self._edges.keys())
            return self._checkpoint_threshold_decay_locked(
                all_pairs, eval_t, event_id=event_id, force_all=force_all
            )

    def ingest_event(self, ev: WorldEvent) -> None:
        """Ingest one objective ``WorldEvent`` to update nodes and ``ref``/``co``/``struct`` edges."""
        if not isinstance(ev, WorldEvent):
            raise TypeError("ingest_event expects a WorldEvent")
        with self._lock:
            src_summary: dict[str, Any] = {
                "node_id": ev.source_id,
                "last_event_id": ev.event_id,
                "last_seq": ev.seq,
                "last_ts": ev.ts,
                "last_kind": ev.kind,
                "last_action": ev.action,
                "last_outcome_key": ev.outcome_key,
            }
            if ev.uris:
                src_summary["uris"] = list(ev.uris)
            # Whoever could already see the node still can: a record fewer can see does not hide it.
            seen_by = dict.fromkeys((*self._node_vis.get(ev.source_id, ()), *ev.vis))
            self._ensure_node_locked(ev.source_id, vis=tuple(seen_by), summary_update=src_summary)

            for target in ev.target_ids:
                self._ensure_node_locked(
                    target,
                    summary_update={
                        "node_id": target,
                        "last_referenced_by": ev.source_id,
                        "last_referenced_at": ev.ts,
                    },
                )
                if target != ev.source_id:
                    self._reinforce_channel_locked(
                        ev.source_id, target, "ref", self._alpha_ref, ev.ts, ev.event_id
                    )
                    if self._alpha_ref_back > 0.0:
                        self._reinforce_channel_locked(
                            target, ev.source_id, "ref", self._alpha_ref_back, ev.ts, ev.event_id
                        )

            for u, v in ev.struct_links:
                self._ensure_node_locked(u)
                self._ensure_node_locked(v)
                if u != v:
                    self._reinforce_channel_locked(
                        u, v, "struct", self._alpha_struct, ev.ts, ev.event_id
                    )
                    self._reinforce_channel_locked(
                        v, u, "struct", self._alpha_struct, ev.ts, ev.event_id
                    )

            if ev.actor_id:
                cutoff = ev.ts - self._co_window_s
                history = [
                    (prev_node, prev_ts)
                    for prev_node, prev_ts in self._actor_history.get(ev.actor_id, ())
                    if cutoff <= prev_ts <= ev.ts
                ]
                latest_by_node: dict[str, float] = {}
                for prev_node, prev_ts in history:
                    if prev_node != ev.source_id and (
                        prev_node not in latest_by_node or prev_ts > latest_by_node[prev_node]
                    ):
                        latest_by_node[prev_node] = prev_ts

                for prev_node, prev_ts in sorted(latest_by_node.items()):
                    dt = max(0.0, ev.ts - prev_ts)
                    if dt <= self._co_window_s:
                        delta_co = self._alpha_co * math.exp(-dt / self._tau_win)
                        self._reinforce_channel_locked(
                            prev_node, ev.source_id, "co", delta_co, ev.ts, ev.event_id
                        )
                        self._reinforce_channel_locked(
                            ev.source_id, prev_node, "co", delta_co, ev.ts, ev.event_id
                        )

                history.append((ev.source_id, ev.ts))
                self._actor_history[ev.actor_id] = history

    def channel_weights(self, u: str, v: str, t: float | None = None) -> dict[str, float]:
        eval_t = self._now(t)
        with self._lock:
            if u == v:
                return {"ref": 0.0, "co": 0.0, "struct": 0.0}
            ch_map = self._edges.get((u, v))
            if ch_map is None:
                return {"ref": 0.0, "co": 0.0, "struct": 0.0}
            return {c: self._decayed_value(ch_map[c], c, eval_t) for c in CHANNELS}

    def edge_weight(self, u: str, v: str, t: float | None = None) -> float:
        chs = self.channel_weights(u, v, t=t)
        return float(chs["ref"] + chs["co"] + chs["struct"])

    def vis_of(self, node_id: str) -> tuple[str, ...]:
        """Who can see a node: for a registered object its own ``vis``, otherwise what was said of the node."""
        obj = self._substrate.get_object(node_id) if self._substrate is not None else None
        with self._lock:
            return obj.spec().vis if obj is not None else self._node_vis.get(node_id, ("*",))

    def _node_visible_to(
        self,
        node_id: str,
        vis_filter: str | Callable[[str], bool] | None,
    ) -> bool:
        if vis_filter is None:
            return True
        if callable(vis_filter):
            return bool(vis_filter(node_id))
        actor = str(vis_filter).strip()
        if self._substrate is not None:
            obj = self._substrate.get_object(node_id)
            if obj is not None:
                vis = obj.spec().vis
                return "*" in vis or (bool(actor) and (actor == node_id or actor in vis))
        vis = self._node_vis.get(node_id, ("*",))
        return "*" in vis or (bool(actor) and (actor == node_id or actor in vis))

    def _objective_summary_for(self, node_id: str, actor_id: str) -> dict[str, Any]:
        base = copy.deepcopy(self._nodes.get(node_id, {"node_id": node_id}))
        if self._substrate is not None:
            obj = self._substrate.get_object(node_id)
            if obj is not None:
                spec = obj.spec()
                if "*" in spec.vis or (bool(actor_id) and actor_id in spec.vis):
                    try:
                        base["view"] = _clean_json_dict(obj.view(actor_id), f"{node_id}.view")
                    except Exception as exc:  # noqa: BLE001 - one that cannot show itself does not hide the others
                        base["view"] = {"error": f"{type(exc).__name__}: {exc}"}
                    base["kind"] = spec.kind
        return base

    def expose_neighbors(
        self,
        u: str,
        k: int = 5,
        t: float | None = None,
        *,
        vis_filter: str | Callable[[str], bool] | None = None,
    ) -> list[NeighborExposure]:
        """Zero-model passive neighbor contact operator TopK_{v != u}(W_t(u, v) >= tau_vis)."""
        if isinstance(k, bool) or not isinstance(k, int):
            raise TypeError("k must be a non-negative integer")
        if k < 0:
            raise ValueError("k must be a non-negative integer")
        if k == 0:
            return []
        eval_t = self._now(t)
        actor_for_view = vis_filter if isinstance(vis_filter, str) else ""

        with self._lock:
            if u not in self._nodes:
                return []
            outgoing_pairs = [(u, v) for v in sorted(self._nodes) if v != u and (u, v) in self._edges]
            self._checkpoint_threshold_decay_locked(outgoing_pairs, eval_t)

            candidates: list[NeighborExposure] = []
            for v in sorted(self._nodes):
                if v == u:
                    continue
                if not self._node_visible_to(v, vis_filter):
                    continue
                ch_map = self._edges.get((u, v))
                if ch_map is None:
                    continue
                chs = {c: self._decayed_value(ch_map[c], c, eval_t) for c in CHANNELS}
                total_w = float(chs["ref"] + chs["co"] + chs["struct"])
                if total_w < self._vis_threshold:
                    continue
                candidates.append(
                    NeighborExposure(
                        node_id=v,
                        weight=total_w,
                        channels=chs,
                        state_summary=self._objective_summary_for(v, actor_for_view),
                    )
                )

            candidates.sort(key=lambda item: (-item.weight, item.node_id))
            return candidates[:k]

    def nodes(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._nodes.keys()))

    def transition_matrix(self, t: float | None = None) -> dict[str, dict[str, float]]:
        """Row-stochastic W_tilde[u][v] >= 0 with sum_v W_tilde[u][v] == 1.0 and isolated self-loops."""
        eval_t = self._now(t)
        with self._lock:
            all_nodes = tuple(sorted(self._nodes.keys()))
            matrix: dict[str, dict[str, float]] = {}
            for u in all_nodes:
                raw_row: dict[str, float] = {}
                row_sum = 0.0
                for v in all_nodes:
                    if v == u:
                        raw_row[v] = 0.0
                    else:
                        ch_map = self._edges.get((u, v))
                        if ch_map is None:
                            w = 0.0
                        else:
                            w = sum(self._decayed_value(ch_map[c], c, eval_t) for c in CHANNELS)
                        raw_row[v] = w
                        row_sum += w

                if row_sum <= 1e-15:
                    matrix[u] = {v: (1.0 if v == u else 0.0) for v in all_nodes}
                else:
                    norm_row = {v: (raw_row[v] / row_sum if v != u else 0.0) for v in all_nodes}
                    best_v = max(all_nodes, key=lambda cand: norm_row[cand])
                    residual = 1.0 - sum(norm_row.values())
                    norm_row[best_v] = max(0.0, norm_row[best_v] + residual)
                    matrix[u] = norm_row
            return matrix

    def edge_log(self) -> list[EdgeMutationRecord]:
        with self._lock:
            return list(self._edge_log)

    def topology_log(self) -> list[EdgeMutationRecord]:
        return self.edge_log()

    # -- atomic persistence ------------------------------------------------------------

    def _to_state_doc_locked(self) -> dict[str, Any]:
        serialized_edges: list[dict[str, Any]] = []
        for (src, dst), ch_map in sorted(self._edges.items()):
            serialized_edges.append(
                {
                    "src": src,
                    "dst": dst,
                    "channels": {c: ch_map[c].to_dict() for c in CHANNELS},
                }
            )
        return {
            "schema": self.SCHEMA,
            "config": {
                "tau_ref": self._tau["ref"],
                "tau_co": self._tau["co"],
                "tau_struct": self._tau["struct"],
                "co_window_s": self._co_window_s,
                "tau_win": self._tau_win,
                "alpha_ref": self._alpha_ref,
                "alpha_ref_back": self._alpha_ref_back,
                "alpha_co": self._alpha_co,
                "alpha_struct": self._alpha_struct,
                "w_max": dict(self._w_max),
                "vis_threshold": self._vis_threshold,
            },
            "nodes": {nid: copy.deepcopy(summary) for nid, summary in sorted(self._nodes.items())},
            "node_vis": {nid: list(vis) for nid, vis in sorted(self._node_vis.items())},
            "edges": serialized_edges,
            "actor_history": {
                actor: [[n, ts] for n, ts in entries]
                for actor, entries in sorted(self._actor_history.items())
            },
        }

    def save(self, path: str | Path | None = None) -> Path:
        with self._lock:
            target = Path(path) if path is not None else self._state_path
            if target is None:
                raise ValueError("save() requires a path when EventTopologyGraph has no state_path")
            self._state_path = target
            target.parent.mkdir(parents=True, exist_ok=True)
            doc = self._to_state_doc_locked()
            text = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
            lock_file = target.with_name(target.name + ".lock")
            with file_lock(lock_file):
                atomic_write(target, text)
            return target

    def _load_log_file(self, log_file: Path) -> None:
        if not log_file.is_file():
            return
        lock_file = log_file.with_name(log_file.name + ".lock")
        with file_lock(lock_file):
            raw_bytes = log_file.read_bytes()
            lines = raw_bytes.splitlines(keepends=True)
            records: list[EdgeMutationRecord] = []
            offset = 0
            valid_prefix = 0
            last_idx = len(lines) - 1
            for idx, raw_line in enumerate(lines):
                next_offset = offset + len(raw_line)
                if idx == last_idx and not raw_line.endswith(b"\n"):
                    break
                stripped = raw_line.decode("utf-8").strip()
                if not stripped:
                    if valid_prefix == offset:
                        valid_prefix = next_offset
                    offset = next_offset
                    continue
                row = json.loads(stripped)
                records.append(EdgeMutationRecord.from_dict(row))
                valid_prefix = next_offset
                offset = next_offset
            if valid_prefix < len(raw_bytes):
                with open(log_file, "r+b") as fh:
                    fh.truncate(valid_prefix)
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except OSError:
                        pass
            self._edge_log = records

    def _load_instance(
        self, path: str | Path | None = None, *, log_path: str | Path | None = None
    ) -> EventTopologyGraph:
        with self._lock:
            target = Path(path) if path is not None else self._state_path
            if target is None:
                raise ValueError("load() requires a path when EventTopologyGraph has no state_path")
            self._state_path = target
            chosen_log = (
                Path(log_path)
                if log_path is not None
                else (self._log_path if self._log_path is not None else target.with_name("topology_log.jsonl"))
            )
            self._log_path = chosen_log

            lock_file = target.with_name(target.name + ".lock")
            with file_lock(lock_file):
                doc = json.loads(atomic_read_text(target))
            if not isinstance(doc, Mapping) or doc.get("schema") != self.SCHEMA:
                raise ValueError(f"expected schema {self.SCHEMA!r}")

            cfg = doc.get("config") or {}
            if isinstance(cfg, Mapping):
                if "tau_ref" in cfg:
                    self._tau["ref"] = float(cfg["tau_ref"])
                if "tau_co" in cfg:
                    self._tau["co"] = float(cfg["tau_co"])
                if "tau_struct" in cfg:
                    self._tau["struct"] = (
                        None if cfg["tau_struct"] is None else float(cfg["tau_struct"])
                    )
                if "co_window_s" in cfg:
                    self._co_window_s = float(cfg["co_window_s"])
                if "tau_win" in cfg:
                    self._tau_win = float(cfg["tau_win"])
                if "alpha_ref" in cfg:
                    self._alpha_ref = float(cfg["alpha_ref"])
                if "alpha_ref_back" in cfg:
                    self._alpha_ref_back = float(cfg["alpha_ref_back"])
                if "alpha_co" in cfg:
                    self._alpha_co = float(cfg["alpha_co"])
                if "alpha_struct" in cfg:
                    self._alpha_struct = float(cfg["alpha_struct"])
                if isinstance(cfg.get("w_max"), Mapping):
                    for ch in CHANNELS:
                        if ch in cfg["w_max"]:
                            self._w_max[ch] = float(cfg["w_max"][ch])
                if "vis_threshold" in cfg:
                    self._vis_threshold = float(cfg["vis_threshold"])

            raw_nodes = doc.get("nodes") or {}
            self._nodes = {
                str(nid): _clean_json_dict(summary, f"nodes[{nid!r}]")
                for nid, summary in raw_nodes.items()
            }
            raw_vis = doc.get("node_vis") or {}
            self._node_vis = {
                str(nid): tuple(str(v) for v in (vis_list or ("*",)))
                for nid, vis_list in raw_vis.items()
            }
            for nid in self._nodes:
                self._node_vis.setdefault(nid, ("*",))

            loaded_edges: dict[tuple[str, str], dict[str, _ChannelCell]] = {}
            for item in doc.get("edges") or ():
                if not isinstance(item, Mapping):
                    continue
                src = str(item["src"])
                dst = str(item["dst"])
                raw_ch = item.get("channels") or {}
                loaded_edges[(src, dst)] = {
                    c: _ChannelCell.from_dict(raw_ch.get(c) or {}) for c in CHANNELS
                }
            self._edges = loaded_edges

            raw_hist = doc.get("actor_history") or {}
            self._actor_history = {
                str(actor): [(str(pair[0]), float(pair[1])) for pair in entries]
                for actor, entries in raw_hist.items()
                if isinstance(entries, list)
            }

            if chosen_log is not None and chosen_log.is_file():
                self._load_log_file(chosen_log)
            return self

    @classmethod
    def _load_classmethod(
        cls,
        path: str | Path,
        *,
        log_path: str | Path | None = None,
        substrate: SharedSubstrate | None = None,
        clock: Callable[[], float] = time.time,
    ) -> EventTopologyGraph:
        target = Path(path)
        if target.is_dir():
            return cls(persist_dir=target, substrate=substrate, clock=clock)
        return cls(state_path=target, log_path=log_path, substrate=substrate, clock=clock)

    load = _HybridLoadDescriptor()


__all__ = [
    "CHANNELS",
    "DEFAULT_CO_WINDOW_S",
    "DEFAULT_TAU_CO_S",
    "DEFAULT_TAU_REF_S",
    "DEFAULT_TAU_WIN_S",
    "DEFAULT_VIS_THRESHOLD",
    "MUTATION_OPS",
    "TOPOLOGY_SCHEMA",
    "EdgeMutationRecord",
    "EventTopologyGraph",
    "NeighborExposure",
    "TopologyPort",
]

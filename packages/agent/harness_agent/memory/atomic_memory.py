"""Per-agent atomic facts, relationships and unfinished work, independent of chat history.

A newline-terminated journal row is the commit point. The JSON file and named
snapshots are atomic projections of its prefixes. Reads use the last loaded
immutable records and never acknowledge, reinforce or materialize graph decay.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, get_args

from harness.sdk import atomic_write, file_lock
from harness_agent.places.event_topology import EventTopologyGraph

TrustDomain = Literal["owner", "peer", "public"]
MemoryKind = Literal["fact", "preference", "boundary", "episode", "skill_hint", "relation_note"]
LoopStatus = Literal["open", "active", "resolved", "dropped"]
Role = Literal["owner", "peer", "group"]
DEFAULT_HALF_LIFE_S = 72 * 3600.0
_LIVE = ("open", "active")
_NEXT = {"open": ("active", "resolved", "dropped"), "active": ("resolved", "dropped")}
_SCHEMA = "atomic-memory-v1"


def _text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{name} must be a non-empty string without NUL")
    value.encode("utf-8")
    return value


def _id(value: str, name: str) -> str:
    if _text(value, name) != value.strip() or not value.isprintable():
        raise ValueError(f"invalid {name}")
    return value


def _strings(values: Sequence[str], name: str, *, ids: bool = True) -> tuple[str, ...]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        raise TypeError(f"{name} must be a sequence of strings")
    validate = _id if ids else _text
    return tuple(validate(value, name) for value in values)


def _number(value: float, name: str = "now") -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise TypeError(f"{name} must be a finite number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} out of range") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def _scope(domain: str, contact: str | None) -> None:
    if domain not in get_args(TrustDomain):
        raise ValueError("unknown trust_domain")
    if contact is not None or domain == "peer":
        _id(contact, "contact_id")


def _visible(item, domain: str, contact: str | None) -> bool:
    return (
        domain == "owner"
        or item.trust_domain == "public"
        or (domain == item.trust_domain == "peer" and item.contact_id == contact)
    )


def _validate_anchor(item: AtomicMemory | OpenLoop) -> None:
    _scope(item.trust_domain, item.contact_id)
    for name in ("topology_node_ids", "source_event_ids"):
        object.__setattr__(item, name, _strings(getattr(item, name), name))
    if _number(item.updated_at, "updated_at") < _number(item.created_at, "created_at"):
        raise ValueError("update predates creation")


@dataclass(frozen=True)
class AtomicMemory:
    memory_id: str
    kind: MemoryKind
    content: str
    trust_domain: TrustDomain
    contact_id: str | None
    topology_node_ids: tuple[str, ...]
    source_event_ids: tuple[str, ...]
    created_at: float
    updated_at: float
    last_recalled_at: float | None = None
    active: bool = True

    def __post_init__(self) -> None:
        _id(self.memory_id, "memory_id")
        if self.kind not in get_args(MemoryKind):
            raise ValueError("unknown memory kind")
        _text(self.content, "content")
        _validate_anchor(self)
        if not isinstance(self.active, bool):
            raise TypeError("active must be a boolean")
        if self.last_recalled_at is not None and _number(self.last_recalled_at) < self.created_at:
            raise ValueError("recall predates creation")


@dataclass(frozen=True)
class OpenLoop:
    loop_id: str
    summary: str
    status: LoopStatus
    topology_node_ids: tuple[str, ...]
    trust_domain: TrustDomain
    contact_id: str | None
    source_event_ids: tuple[str, ...]
    created_at: float
    updated_at: float
    base_tension: float = 1.0
    half_life_s: float = DEFAULT_HALF_LIFE_S
    evidence_event_id: str | None = None
    resolved_at: float | None = None

    def __post_init__(self) -> None:
        _id(self.loop_id, "loop_id")
        _text(self.summary, "summary")
        _validate_anchor(self)
        if self.status not in get_args(LoopStatus):
            raise ValueError("unknown loop status")
        if not 0 < _number(self.base_tension, "base_tension") <= 1.5:
            raise ValueError("base_tension must be in (0, 1.5]")
        if _number(self.half_life_s, "half_life_s") <= 0:
            raise ValueError("half_life_s must be positive")
        if self.evidence_event_id is not None or self.status == "resolved":
            _id(self.evidence_event_id, "evidence_event_id")
        if self.status == "resolved":
            if _number(self.resolved_at, "resolved_at") != self.updated_at:
                raise ValueError("resolved_at must be the closing time")
        elif self.resolved_at is not None:
            raise ValueError("only resolved loops have a resolved_at")

    def tension(self, now: float) -> float:
        elapsed = max(0.0, _number(now) - self.updated_at)
        if self.status not in _LIVE:
            return 0.0
        return self.base_tension * 0.5 ** (elapsed / self.half_life_s)


@dataclass(frozen=True)
class ContactRelation:
    contact_id: str
    role: Role
    trust_domain: TrustDomain
    style_notes: tuple[str, ...]
    boundaries: tuple[str, ...]
    shared_topics: tuple[str, ...]
    updated_at: float

    def __post_init__(self) -> None:
        _id(self.contact_id, "contact_id")
        _scope(self.trust_domain, self.contact_id)
        if self.role not in get_args(Role):
            raise ValueError("unknown contact role")
        if self.role == "owner" and self.trust_domain != "owner":
            raise ValueError("owner notes require the owner domain")
        for name in ("style_notes", "boundaries", "shared_topics"):
            object.__setattr__(self, name, _strings(getattr(self, name), name, ids=False))
        _number(self.updated_at, "updated_at")


def _record(item) -> dict[str, Any]:
    """Detach nested sequences too. Callers may freely edit compiled context."""
    return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(item).items()}


class ProjectionError(OSError):
    """The change is durable. Retry load(), never the original mutation."""

    committed = True

    def __init__(self, seq: int, item_id: str):
        self.seq = seq
        self.item_id = item_id
        super().__init__(f"memory change {seq} committed, reload to repair its JSON projection")


def _label(label: str) -> str:
    if not re.fullmatch(r"[\w-][\w.-]{0,99}", _id(label, "label")):
        raise ValueError("snapshot label must be a single safe filename component")
    # Leave space for the sequence, extension and atomic_write's temporary
    # filename. Reject DOS devices even on hosts that would accept them.
    device = re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9¹²³]", label.split(".")[0], re.IGNORECASE)
    if device or len(label.encode("utf-8")) > 200:
        raise ValueError("snapshot label is not portable")
    return label


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"


@dataclass
class _State:
    seq: int = 0
    memories: dict[str, AtomicMemory] = field(default_factory=dict)
    loops: dict[str, OpenLoop] = field(default_factory=dict)
    contacts: dict[str, ContactRelation] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {
            "schema": _SCHEMA,
            "seq": self.seq,
            "memories": [_record(m) for m in self.memories.values()],
            "loops": [_record(loop) for loop in self.loops.values()],
            "contacts": [_record(c) for c in self.contacts.values()],
        }

    def change(self, op: str, item: AtomicMemory | OpenLoop | ContactRelation | str, ts: float,
               reason: str = "", evidence: str | None = None) -> dict[str, Any]:
        """Validate the same invariants for live changes and journal recovery."""
        status = domain = source = None
        nodes = []
        record = None
        if evidence is not None:
            _id(evidence, "evidence_event_id")
        if reason != "":
            _text(reason, "reason")
        if not isinstance(item, str):
            domain = item.trust_domain
            record = _record(item)
            if item.updated_at != ts:
                raise ValueError("inconsistent audit timestamp")
        if isinstance(item, (AtomicMemory, OpenLoop)):
            nodes = list(item.topology_node_ids)
            if item.source_event_ids:
                source = item.source_event_ids[0]

        if isinstance(item, AtomicMemory):
            kind, key = "memory", item.memory_id
            status = "active" if item.active else "inactive"
            summary = reason or item.content
            old = self.memories.get(key)
            if op == "add_memory":
                if old is not None or not item.active or item.created_at != ts:
                    raise ValueError("invalid or duplicate memory")
            elif op == "deactivate_memory":
                if not old or not old.active or ts < old.updated_at or item != replace(old, active=False, updated_at=ts):
                    raise ValueError("invalid deactivation")
            else:
                raise ValueError("invalid memory operation")
        elif isinstance(item, OpenLoop):
            kind, key, status, summary = "loop", item.loop_id, item.status, item.summary
            evidence = item.evidence_event_id
            prior = self.loops.get(key)
            if op == "open_loop":
                if prior is not None or status != "open" or item.created_at != ts or evidence is not None:
                    raise ValueError("invalid or duplicate loop")
            elif op == "transition_loop":
                if not prior or ts < prior.updated_at or status not in _NEXT.get(prior.status, ()):
                    raise ValueError("illegal loop transition")
                if item != replace(prior, status=status, updated_at=ts, evidence_event_id=evidence,
                                   resolved_at=ts if status == "resolved" else None):
                    raise ValueError("loop transition changed its origin")
            else:
                raise ValueError("invalid loop operation")
        elif isinstance(item, ContactRelation):
            kind, key, summary = "contact", item.contact_id, item.role
            previous = self.contacts.get(key)
            if op != "upsert_contact" or (previous and ts < previous.updated_at):
                raise ValueError("invalid contact update")
        else:
            kind, key, summary = "snapshot", _label(item), item
            if op != "snapshot":
                raise ValueError("invalid snapshot operation")
        return {
            "seq": self.seq + 1, "ts": ts, "op": op, "item_id": key, "item_kind": kind,
            "source_event_id": source, "evidence_event_id": evidence, "trust_domain": domain,
            "status": status, "topology_node_ids": nodes, "summary": summary[:160],
            "reason": reason, "record": record,
        }

    def apply(self, item) -> None:
        if isinstance(item, AtomicMemory):
            self.memories[item.memory_id] = item
        elif isinstance(item, OpenLoop):
            self.loops[item.loop_id] = item
        elif isinstance(item, ContactRelation):
            self.contacts[item.contact_id] = item
        self.seq += 1

    def replay(self, row: dict) -> None:
        models = {"memory": AtomicMemory, "loop": OpenLoop, "contact": ContactRelation}
        kind = row["item_kind"]
        item = row["item_id"] if kind == "snapshot" else models[kind](**row["record"])
        expected = self.change(row["op"], item, _number(row["ts"]), row["reason"], row["evidence_event_id"])
        if _json(row) != _json(expected):
            raise ValueError("inconsistent memory journal")
        self.apply(item)


class AtomicMemoryStore:
    """One private store per agent. Omit persist_dir for an ephemeral store.

    Writers sharing a directory serialize under the SDK file lock. A reader
    sees a stable local prefix until load() or its next write. The runtime
    supplies the authenticated domain and contact, never model-generated values.
    """

    def __init__(self, persist_dir: str | Path | None = None, *, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.RLock()
        self._state = _State()
        self._offset = 0
        self._repair = False
        self._root = None if persist_dir is None else Path(persist_dir).resolve()
        self.state_path = self._root / "atomic_memory.json" if self._root else None
        self.log_path = self._root / "memory_log.jsonl" if self._root else None
        if self._root:
            self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.load()

    def _now(self, now):
        return _number(self._clock() if now is None else now)

    @contextmanager
    def _writer(self, *, reload: bool = False):
        with self._lock:
            guard = file_lock(self._root / ".memory.lock", mode=0o600) if self._root else nullcontext()
            with guard:
                if self.log_path:
                    length = self.log_path.stat().st_size if self.log_path.exists() else 0
                    if length < self._offset:
                        raise ValueError("memory journal was shortened")
                    if reload or self._repair or length != self._offset:
                        self._restore()
                yield

    def _snapshot_path(self, label: str, seq: int) -> Path:
        if self._root is None:
            raise ValueError("snapshot requires persist_dir")
        directory = self._root / "memory_snapshots"
        if directory.is_symlink() or directory.resolve().parent != self._root:
            raise ValueError("invalid snapshot directory")
        return directory / f"{_label(label)}_{seq}.json"

    def _restore(self):
        """Replay complete lines. Only a noncommitted, unterminated tail may be removed."""
        state = _State()
        offset = 0
        if self.log_path.exists():
            with self.log_path.open("r+b") as stream:
                for line in stream:
                    if not line.endswith(b"\n"):
                        break
                    try:
                        row = json.loads(line)
                        state.replay(row)
                    except (KeyError, TypeError, ValueError) as exc:
                        raise ValueError(f"invalid memory journal at seq {state.seq + 1}") from exc
                    offset += len(line)
                    if row["op"] == "snapshot":
                        path = self._snapshot_path(row["item_id"], state.seq)
                        if not path.exists():
                            atomic_write(path, _json(state.document()), private=True)
        # A checkpoint ahead of the log means committed history was lost.
        # Never silently roll back a deactivation or a terminal loop.
        cached = self.state_path.read_bytes() if self.state_path.exists() else None
        if cached is not None:
            try:
                checkpoint = json.loads(cached)
            except ValueError:
                if not state.seq:
                    raise ValueError("cannot recover memory without its journal") from None
            else:
                seq = checkpoint.get("seq") if isinstance(checkpoint, dict) else None
                if type(seq) is int and seq > state.seq:
                    raise ValueError("incomplete memory journal")
                if not state.seq and (type(seq) is not int or seq != 0 or checkpoint != state.document()):
                    raise ValueError("cannot recover memory without its journal")
        if self.log_path.exists() and self.log_path.stat().st_size != offset:
            with self.log_path.open("r+b") as stream:
                stream.truncate(offset)
                stream.flush()
                os.fsync(stream.fileno())
        if cached is not None or state.seq:
            data = _json(state.document()).encode()
            if cached != data:
                atomic_write(self.state_path, data, private=True)
        self._state, self._offset = state, offset
        self._repair = False

    def load(self) -> AtomicMemoryStore:
        """Reconstitute the latest committed prefix without emitting new operations."""
        with self._writer(reload=True):
            return self

    def save(self) -> Path:
        """Checkpoint the current prefix without adding an audit operation."""
        if self.state_path is None:
            raise ValueError("save requires persist_dir")
        with self._writer():
            atomic_write(self.state_path, _json(self._state.document()), private=True)
            return self.state_path

    def _commit(self, op, item, ts, reason="", evidence=None):
        row = self._state.change(op, item, ts, reason, evidence)
        path = self._snapshot_path(item, row["seq"]) if op == "snapshot" else None
        if self.log_path:
            data = _json(row).encode()
            if not self.log_path.exists():
                self.log_path.touch(mode=0o600, exist_ok=False)
            with self.log_path.open("ab", buffering=0) as stream:
                try:
                    if stream.write(data) != len(data):
                        raise OSError("incomplete memory journal write")
                    os.fsync(stream.fileno())
                except OSError:
                    stream.truncate(self._offset)
                    raise
            self._offset += len(data)
        self._state.apply(item)
        if self.state_path:
            # After fsync, failures here leave a committed record. Recovery
            # fills in either projection without appending the operation again.
            doc = _json(self._state.document())
            try:
                if path is not None:
                    atomic_write(path, doc, private=True)
                atomic_write(self.state_path, doc, private=True)
            except OSError as exc:
                self._repair = True
                raise ProjectionError(row["seq"], row["item_id"]) from exc
        return path if path is not None else item

    def snapshot(self, label: str, now: float) -> Path:
        with self._writer():
            return self._commit("snapshot", _label(label), _number(now))

    def add_memory(
        self, kind: MemoryKind, content: str, *, memory_id: str | None = None,
        trust_domain: TrustDomain = "owner", contact_id: str | None = None,
        topology_node_ids: Sequence[str] = (), source_event_ids: Sequence[str] = (),
        now: float | None = None,
    ) -> AtomicMemory:
        with self._writer():
            ts = self._now(now)
            memory = AtomicMemory(
                memory_id if memory_id is not None else f"mem-{uuid.uuid4().hex}",
                kind, content, trust_domain, contact_id, topology_node_ids, source_event_ids, ts, ts,
            )
            return self._commit("add_memory", memory, ts)

    def deactivate_memory(
        self, memory_id: str, *, reason: str = "", evidence_event_id: str | None = None,
        now: float | None = None,
    ) -> AtomicMemory:
        with self._writer():
            old = self._state.memories[_id(memory_id, "memory_id")]
            ts = self._now(now)
            return self._commit("deactivate_memory", replace(old, active=False, updated_at=ts),
                                ts, reason, evidence_event_id)

    def open_loop(
        self, summary: str, *, loop_id: str | None = None,
        trust_domain: TrustDomain = "owner", contact_id: str | None = None,
        topology_node_ids: Sequence[str] = (), source_event_ids: Sequence[str] = (),
        base_tension: float = 1.0, half_life_s: float = DEFAULT_HALF_LIFE_S, now: float | None = None,
    ) -> OpenLoop:
        with self._writer():
            ts = self._now(now)
            loop = OpenLoop(
                loop_id if loop_id is not None else f"loop-{uuid.uuid4().hex}",
                summary, "open", topology_node_ids, trust_domain, contact_id, source_event_ids,
                ts, ts, _number(base_tension, "base_tension"), _number(half_life_s, "half_life_s"),
            )
            return self._commit("open_loop", loop, ts)

    def transition_loop(
        self, loop_id: str, status: str, *, now: float | None = None, evidence_event_id: str | None = None,
    ) -> OpenLoop:
        with self._writer():
            old = self._state.loops[_id(loop_id, "loop_id")]
            ts = self._now(now)
            loop = replace(old, status=status, updated_at=ts, evidence_event_id=evidence_event_id,
                           resolved_at=ts if status == "resolved" else None)
            return self._commit("transition_loop", loop, ts)

    def upsert_contact_relation(
        self, contact_id: str, role: Role, *, trust_domain: TrustDomain = "owner",
        style_notes: Sequence[str] = (), boundaries: Sequence[str] = (), shared_topics: Sequence[str] = (),
        now: float | None = None,
    ) -> ContactRelation:
        with self._writer():
            ts = self._now(now)
            item = ContactRelation(contact_id, role, trust_domain, style_notes, boundaries, shared_topics, ts)
            return self._commit("upsert_contact", item, ts)

    def get_contact_relation(
        self, contact_id: str, *, trust_domain: str = "owner", viewer_contact_id: str | None = None,
    ) -> ContactRelation | None:
        """A peer lookup must name the authenticated viewer; it is never inferred from the target.

        Without that, a peer context asking about someone else would read their notes as if it were them.
        """
        key = _id(contact_id, "contact_id")
        if trust_domain == "peer" and viewer_contact_id is None:
            raise ValueError("a peer lookup needs viewer_contact_id")
        viewer = viewer_contact_id
        _scope(trust_domain, viewer)
        with self._lock:
            item = self._state.contacts.get(key)
            return item if item and _visible(item, trust_domain, viewer) else None

    def open_loops_for_node(
        self, node_id: str, now: float, *, trust_domain: str = "owner", contact_id: str | None = None,
    ) -> list[OpenLoop]:
        _scope(trust_domain, contact_id)
        _id(node_id, "node_id")
        _number(now)
        with self._lock:
            return [loop for loop in self._state.loops.values()
                    if loop.status in _LIVE and node_id in loop.topology_node_ids
                    and _visible(loop, trust_domain, contact_id)]

    def node_tension(
        self, node_id: str, now: float, *, trust_domain: str = "owner", contact_id: str | None = None,
    ) -> float:
        loops = self.open_loops_for_node(node_id, now, trust_domain=trust_domain, contact_id=contact_id)
        return math.fsum(loop.tension(now) for loop in loops)

    def recall_by_topology(
        self, cue_node_ids: Sequence[str], topology: Any | None, now: float, *,
        trust_domain: str = "owner", contact_id: str | None = None, limit: int = 12,
        include_resolved_loops: bool = False,
    ) -> dict[str, Any]:
        """Rank visible items by strongest link plus a bounded 72-hour recency bonus.

        One budget covers all lists. Neither duplicate cues nor multiple anchors
        inflate relevance. An empty cue set cannot enumerate the store.
        """
        _scope(trust_domain, contact_id)
        now = _number(now)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError("limit must be a nonnegative integer")
        if not isinstance(include_resolved_loops, bool):
            raise TypeError("include_resolved_loops must be boolean")
        cues = tuple(dict.fromkeys(_strings(cue_node_ids, "cue_node_ids")))
        result = {"memories": [], "open_loops": [], "resolved_loops": [],
                  "recalled_memory_ids": [], "recalled_loop_ids": []}
        if not cues or not limit:
            return result
        with self._lock:
            candidates = [
                m for m in self._state.memories.values()
                if m.active and _visible(m, trust_domain, contact_id)
            ]
            candidates.extend(
                loop for loop in self._state.loops.values()
                if (loop.status in _LIVE or (include_resolved_loops and loop.status == "resolved"))
                and _visible(loop, trust_domain, contact_id)
            )
        anchors = {node for item in candidates for node in item.topology_node_ids}
        weights = dict.fromkeys(cues, 1.0)
        if topology is not None:
            for cue in cues:
                for node, weight in _neighbors(topology, cue, anchors, now):
                    if node in anchors and weight > weights.get(node, 0.0):
                        weights[node] = weight

        ranked = []
        for item in candidates:
            strength = max((weights.get(n, 0.0) for n in item.topology_node_ids), default=0.0)
            if strength > 0:
                age = max(0.0, now - item.updated_at)
                score = strength + 0.5 ** (age / DEFAULT_HALF_LIFE_S)
                key = item.memory_id if isinstance(item, AtomicMemory) else item.loop_id
                ranked.append(((-score, -item.updated_at, key), item))
        ranked.sort(key=lambda pair: pair[0])
        for _, item in ranked[:limit]:
            if isinstance(item, AtomicMemory):
                result["memories"].append(_record(item))
                result["recalled_memory_ids"].append(item.memory_id)
            else:
                bucket = "resolved_loops" if item.status == "resolved" else "open_loops"
                result[bucket].append(_record(item))
                result["recalled_loop_ids"].append({"loop_id": item.loop_id, "status": item.status})
        return result


def _neighbors(topology, cue: str, anchors: set[str], now: float):
    """Read only the one-hop weights, never a world object's state summary.

    Wave 1 ETG.expose_neighbors(u, k, t) journals threshold crossings and
    can call object views. Its pure edge_weight and vis_threshold give the
    same untruncated neighbor weights restricted to authorized anchors.
    Adapters own their visibility rules. Always honor their two-argument
    expose_neighbors(node_id, now), even if they also expose raw weights.
    """
    if type(topology) is EventTopologyGraph:
        minimum = _number(topology.vis_threshold, "visibility threshold")
        for node in sorted(anchors - {cue}):
            weight = _number(topology.edge_weight(cue, node, t=now), "edge weight")
            if weight >= minimum:
                yield node, weight
        return
    for exposure in topology.expose_neighbors(cue, now):
        if isinstance(exposure, Mapping):
            node, weight = exposure["node_id"], exposure["weight"]
        else:
            node, weight = exposure.node_id, exposure.weight
        if _number(weight, "edge weight") < 0:
            raise ValueError("negative edge weight")
        if _id(node, "node_id") != cue:
            yield node, weight

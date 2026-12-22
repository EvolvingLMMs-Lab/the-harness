"""Evidence-backed growth and pre-model decisions for one agent.

The caller supplies authenticated observations, the current memory and drive
ports, and the wake id. Decisions propose data only. Execution still passes
through the runtime's ordinary authorization and world-action ledger.
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from harness.sdk import atomic_write, file_lock

Action = Literal["skill_reuse", "silent", "react", "set_presence", "boundary_block", "escalate_llm"]
_FILTER_ACTIONS = ("silent", "react", "set_presence")
_HITS = ("boundary_block", "zero_llm_filter_hit", "skill_reused")
_SCHEMA = "skill-growth-v1"


@dataclass(frozen=True)
class ReflexResult:
    handled: bool
    action: Action
    rule_id: str | None = None
    skill_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CrystallizedSkill:
    skill_id: str
    name: str
    trigger_signature: dict[str, Any]
    steps: tuple[dict[str, Any], ...]
    evidence_event_ids: tuple[str, ...]
    caused_by: dict[str, Any]
    ts: float


@dataclass(frozen=True)
class NoiseFilter:
    rule_id: str
    source_id: str
    min_slow_weight_threshold: float
    default_action: str
    evidence_wake_ids: tuple[str, ...]
    ts: float


@dataclass(frozen=True)
class BoundaryRule:
    rule_id: str
    boundary_memory_id: str
    pattern_spec: dict[str, Any]
    blocked_action_kind: str
    ts: float


def _id(value, field_name="identifier"):
    if not isinstance(value, str) or not value or value.strip() != value or not value.isprintable():
        raise ValueError(f"invalid {field_name}")
    return value


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError("expected a finite number")
    return float(value)


def _sequence(value):
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError("expected a sequence")
    return value


def _ids(values):
    result = tuple(_id(v) for v in _sequence(values))
    if len(set(result)) != len(result):
        raise ValueError("duplicate evidence id")
    return result


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n"


def _mapping(value, *, empty=False):
    """Detach port inputs and require lossless, finite JSON feature values."""
    if not isinstance(value, Mapping) or (not value and not empty):
        raise ValueError("expected a feature mapping")
    data = dict(value)
    detached = json.loads(_encode(data))
    if detached != data:
        raise ValueError("mapping is not lossless JSON")
    return detached


def _cause(value):
    if not isinstance(value, Mapping) or value.get("kind") not in ("wake", "owner", "peer", "event", "timer"):
        raise ValueError("invalid cause")
    return {"kind": value["kind"], "ref_id": _id(value.get("ref_id"), "cause ref_id")}


def _matches(pattern, features):
    """Map subset, including nested maps. Never treat True as the number 1."""
    if isinstance(pattern, dict):
        return isinstance(features, dict) and all(
            k in features and _matches(v, features[k]) for k, v in pattern.items()
        )
    if isinstance(pattern, list):
        return isinstance(features, list) and len(pattern) == len(features) and all(
            _matches(a, b) for a, b in zip(pattern, features)
        )
    return type(pattern) is type(features) and pattern == features


def _observation(event):
    """Retain causal metadata, not command output, page bodies or private arguments."""
    raw = event if isinstance(event, Mapping) else event.to_dict()
    if raw.get("kind", "object.invoked") != "object.invoked" or not raw.get("actor_id"):
        return None
    vis = _sequence(raw.get("vis", ("*",)))
    if "*" not in vis and raw["actor_id"] not in vis and raw["actor_id"] != raw.get("source_id"):
        return None
    payload = raw.get("payload", {})
    receipt = payload.get("receipt", {})
    data = receipt.get("data", payload.get("data", {}))
    if "data" in payload and "data" in receipt and _encode(data) != _encode(payload["data"]):
        raise ValueError("contradictory receipt data")
    ok = receipt.get("ok", payload.get("ok"))
    code = data.get("exit_code", payload.get("exit_code"))
    if type(ok) is not bool or (code is not None and type(code) is not int):
        return None
    if "ok" in payload and ok is not payload["ok"]:
        raise ValueError("contradictory outcome")
    seq = raw["seq"]
    if type(seq) is not int or seq <= 0:
        raise ValueError("observation needs an assigned sequence")
    cause = raw.get("caused_by")
    targets = _ids(raw.get("target_ids", ()))
    uris = _ids(raw.get("uris", ()))
    success = ok and code in (0, None) and not data.get("timed_out")
    # A locator on a write receipt alone is not evidence of a lookup.
    reading = bool({"text_excerpt", "text", "entries", "results"} & data.keys())
    lookup = success and code is None and bool(uris or targets) and (
        reading or not data or data.keys() <= {"action_key"}
    )
    return {
        "event_id": _id(raw["event_id"]), "seq": seq, "ts": _number(raw["ts"]),
        "actor_id": _id(raw["actor_id"]), "source_id": _id(raw["source_id"]),
        "action": raw.get("action", ""), "action_key": data.get("action_key"),
        "cwd": data.get("cwd"), "exit_code": code, "ok": ok, "success": success,
        "lookup": lookup, "caused_by": None if cause is None else _cause(cause),
        "targets": sorted(t for t in targets if t not in uris and "://" not in t),
    }


def _lineage(events, end):
    """Follow explicit parents. A wake alone is insufficient to join sibling tasks."""
    chain = [end]
    child = end
    while child["caused_by"] and child["caused_by"]["kind"] == "event":
        parent = events.get(child["caused_by"]["ref_id"])
        if not parent or parent["actor_id"] != child["actor_id"] or parent["seq"] >= child["seq"]:
            break
        chain.append(parent)
        child = parent
    root = child["caused_by"]
    if root and root["kind"] == "wake" and child["targets"]:
        tasks = set(child["targets"])
        for prior in reversed(events.values()):
            if (prior["seq"] < child["seq"] and prior["actor_id"] == child["actor_id"]
                    and prior["caused_by"] == root and tasks.intersection(prior["targets"])):
                tasks.intersection_update(prior["targets"])
                chain.append(prior)
    return list(reversed(chain))


def _proof(events, end):
    """Find the latest failure and a subsequent reference in this recovery's ancestry."""
    if not end["success"]:
        return ()
    trail = _lineage(events, end)
    reference = None
    for item in reversed(trail[:-1]):
        if all(item[k] == end[k] for k in ("source_id", "action", "action_key", "cwd")):
            if item["success"] or not reference:
                return ()
            if item["exit_code"] is not None and end["exit_code"] != 0:
                return ()
            return item["event_id"], reference, end["event_id"]
        if item["lookup"] and not reference:
            reference = item["event_id"]
    return ()


def _weight(sdh, node, now):
    if hasattr(sdh, "slow_weight"):
        return _number(sdh.slow_weight(node, now))
    dynamics = getattr(sdh, "dynamics", sdh)
    if hasattr(dynamics, "current_weight"):
        return _number(dynamics.current_weight(node, now=now))
    return None


def _live_filter(rule, weight):
    """A noise filter absorbs its source while trust has dropped below its threshold but not to zero."""
    return weight is not None and 0.1 <= weight < rule["min_slow_weight_threshold"]


def _boundaries(ams, node, now):
    """Prefer a complete read port for global boundaries. AMS recall is node-local."""
    if hasattr(ams, "active_boundary_ids"):
        ids = ams.active_boundary_ids()
        if isinstance(ids, (str, bytes, Mapping)):
            raise TypeError("expected a collection of active boundary ids")
        return {_id(key) for key in ids}
    if hasattr(ams, "recall_by_topology"):
        rows = ams.recall_by_topology([node], None, now, trust_domain="owner", limit=sys.maxsize)
        return {row["memory_id"] for row in rows["memories"]
                if row["kind"] == "boundary" and row.get("active") is True}
    return None


def _action(spec):
    name = spec.get("action_kind", spec.get("action"))
    if name != spec.get("action", name):
        raise ValueError("conflicting action names")
    return name


def _blocked(rule, features, action=None):
    spec = features if action is None else action
    kind = _action(spec)
    if kind != rule["blocked_action_kind"]:
        return False
    proposed = {**features, **spec, "action_kind": kind, "action": kind}
    return _matches(rule["pattern_spec"], proposed)


def _validate_filter(threshold, action, wakes):
    if not 0.1 < _number(threshold) <= 1.0 or action not in _FILTER_ACTIONS:
        raise ValueError("invalid denoising threshold or action")
    if not _ids(wakes):
        raise ValueError("filter requires observed wakes")


class GrowthCommittedError(RuntimeError):
    """The ledger entry is durable. Reload projections instead of issuing it again."""

    committed = True

    def __init__(self, row):
        self.seq = row["seq"]
        super().__init__(f"growth record {self.seq} committed, reload before resuming")


@dataclass
class _Index:
    seq: int = 0
    skills: dict = field(default_factory=dict)
    noise: dict = field(default_factory=dict)
    boundaries: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)
    hits: set = field(default_factory=set)
    snapshot: dict | None = None

    def inventory(self):
        return {"skill_ids": list(self.skills), "rule_ids": list(self.noise),
                "boundary_rule_ids": list(self.boundaries)}

    def definitions(self):
        return {"skills": list(self.skills.values()), "noise_filters": list(self.noise.values()),
                "boundary_rules": list(self.boundaries.values())}

    def check_evidence(self, evidence, now):
        if len(evidence) < 3 or any(key not in self.events for key in evidence):
            raise ValueError("missing observed evidence")
        end = self.events[evidence[-1]]
        proof = _proof(self.events, end)
        if not proof or evidence[0] != proof[0] or proof[1] not in evidence or now < end["ts"]:
            raise ValueError("expected failure, lookup and successful retry")
        relevant = [e["event_id"] for e in _lineage(self.events, end) if e["event_id"] in evidence]
        if relevant != list(evidence):
            raise ValueError("unrelated or unordered evidence")
        if any(skill["evidence_event_ids"][-1] == evidence[-1] for skill in self.skills.values()):
            raise ValueError("evidence already used")
        return self.events[proof[1]]

    def apply(self, row, append=None):
        """Run the same checks on new entries and on recovery before publishing a change."""
        kind, ts = row["kind"], _number(row["ts"])
        if type(row["seq"]) is not int or row["seq"] != self.seq + 1:
            raise ValueError("growth sequence gap")
        if kind == "run_init_snapshot":
            if any(row[k] != v for k, v in self.inventory().items()):
                raise ValueError("incomplete run snapshot")
        elif kind == "event_observed":
            event = row["event"]
            if event["event_id"] in self.events or (
                self.events and event["seq"] <= next(reversed(self.events.values()))["seq"]
            ):
                raise ValueError("out-of-order or conflicting event")
        elif kind == "skill_crystallized":
            reference = self.check_evidence(_ids(row["evidence_event_ids"]), ts)
            _id(row["skill_id"])
            _id(row["name"])
            _cause(row["caused_by"])
            _mapping(row["trigger_signature"])
            if not _sequence(row["steps"]):
                raise ValueError("empty skill")
            for step in row["steps"]:
                action = _id(_action(_mapping(step)), "step action")
                if action == reference["action"] and step.get("source_id", reference["source_id"]) == reference["source_id"]:
                    raise ValueError("procedure repeats the lookup")
            if row["skill_id"] in self.skills:
                raise ValueError("duplicate skill")
        elif kind in ("boundary_rule_crystallized", "noise_filter_crystallized"):
            _id(row["rule_id"])
            if kind == "noise_filter_crystallized":
                _id(row["source_id"])
                _validate_filter(row["min_slow_weight_threshold"], row["default_action"], row["evidence_wake_ids"])
            else:
                _id(row["boundary_memory_id"])
                _id(row["blocked_action_kind"])
                _mapping(row["pattern_spec"], empty=True)
            if row["rule_id"] in self.boundaries or row["rule_id"] in self.noise:
                raise ValueError("duplicate rule")
        elif kind in _HITS:
            _id(row["node_id"])
            if row["caused_by"] != {"kind": "wake", "ref_id": row["wake_id"]}:
                raise ValueError("hit does not match wake")
            if _id(row["wake_id"]) in self.hits:
                raise ValueError("wake already handled")
            if kind == "skill_reused":
                if row["skill_id"] not in self.skills or row["reuse_web_queries"] != 0:
                    raise ValueError("invalid skill reuse")
            elif row["rule_id"] not in (self.noise if kind == "zero_llm_filter_hit" else self.boundaries):
                raise ValueError("unknown rule")
        else:
            raise ValueError("unknown growth operation")

        if append is not None:
            append(row)
        if kind == "run_init_snapshot":
            self.snapshot = row
        elif kind == "event_observed":
            self.events[event["event_id"]] = event
        elif kind in _HITS:
            self.hits.add(row["wake_id"])
        elif kind == "skill_crystallized":
            self.skills[row["skill_id"]] = row
        elif kind == "noise_filter_crystallized":
            self.noise[row["rule_id"]] = row
        else:
            self.boundaries[row["rule_id"]] = row
        self.seq += 1


class BehaviorTreeAndSkillGrowth:
    """One agent's reflexes and the evidence that authorized their creation.

    The append-only log is authoritative, including in-progress observations.
    The state file checkpoints definitions. Reloading also restores the latest
    run-start inventory, which never changes when a new rule is learned.
    """

    def __init__(self, persist_dir: str | Path | None = None, *, clock=time.time, agent_id: str | None = None):
        self._clock = clock
        self._agent_id = None if agent_id is None else _id(agent_id)
        self._lock = threading.RLock()
        self._index = _Index()
        self._offset = 0
        self._dirty = False
        self._root = Path(persist_dir).resolve() if persist_dir is not None else None
        self.log_path = self._root / "tree_growth_log.jsonl" if self._root else None
        self.state_path = self._root / "skill_growth_state.json" if self._root else None
        self.snapshot_path = self._root / "tree_initial_snapshot.json" if self._root else None
        if self._root:
            self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.load()

    @contextmanager
    def _writer(self, *, reload=False):
        with self._lock:
            guard = file_lock(self._root / ".growth.lock", mode=0o600) if self._root else nullcontext()
            with guard:
                if self.log_path:
                    size = self.log_path.stat().st_size if self.log_path.exists() else 0
                    if size < self._offset:
                        raise ValueError("shortened growth log")
                    if reload or self._dirty or self._offset != size:
                        self._restore()
                yield

    def _project(self):
        index = self._index
        state = {"schema": _SCHEMA, "seq": index.seq, **index.definitions()}
        for path, doc in ((self.snapshot_path, index.snapshot), (self.state_path, state)):
            if path and doc is not None:
                content = _encode(doc)
                if not path.exists() or path.read_bytes() != content.encode():
                    atomic_write(path, content, private=True)
        self._dirty = False

    def _restore(self):
        index = _Index()
        offset = 0
        if self.log_path.exists():
            with self.log_path.open("rb") as stream:
                for line in stream:
                    if not line.endswith(b"\n"):
                        break
                    try:
                        index.apply(json.loads(line))
                    except (ValueError, TypeError, KeyError) as exc:
                        raise ValueError(f"invalid growth audit at {index.seq + 1}") from exc
                    offset += len(line)
        for path in (self.snapshot_path, self.state_path):
            if path.exists():
                try:
                    cached = json.loads(path.read_bytes())
                except ValueError:
                    if not index.seq:
                        raise ValueError("missing growth history") from None
                    continue
                seq = cached.get("seq") if isinstance(cached, dict) else None
                if (type(seq) is int and seq > index.seq) or (not index.seq and seq != 0):
                    raise ValueError("incomplete growth history")
        if self.log_path.exists() and self.log_path.stat().st_size > offset:
            with self.log_path.open("r+b") as stream:
                stream.truncate(offset)
                stream.flush()
                os.fsync(stream.fileno())
        self._index, self._offset = index, offset
        if index.seq:
            self._project()

    def _append(self, row):
        if self.log_path is None:
            return
        data = _encode(row).encode()
        with self.log_path.open("ab", buffering=0) as stream:
            try:
                if stream.write(data) != len(data):
                    raise OSError("short growth log write")
                os.fsync(stream.fileno())
            except OSError:
                stream.truncate(self._offset)
                raise
        self._offset += len(data)

    def _record(self, kind, ts, **data):
        row = json.loads(_encode(dict(seq=self._index.seq + 1, kind=kind, ts=ts, **data)))
        self._index.apply(row, self._append)
        if kind not in _HITS and kind != "event_observed":
            self._dirty = True
            try:
                self._project()
            except OSError as exc:
                raise GrowthCommittedError(row) from exc
        return deepcopy(row)

    def load(self):
        with self._writer(reload=True):
            return self

    def save(self) -> Path:
        if self.state_path is None:
            raise ValueError("save requires persist_dir")
        with self._writer():
            self._project()
            return self.state_path

    def record_initial_snapshot(self, now: float, *, label: str = "run_start") -> dict[str, Any]:
        with self._writer():
            return self._record("run_init_snapshot", _number(now), label=_id(label), **self._index.inventory())

    def active_skills_and_rules(self) -> dict[str, Any]:
        """Detached definitions for the local compiler, never an action authorization."""
        with self._lock:
            return deepcopy(self._index.definitions())

    def filtered_nodes(self, sdh: Any, now: float) -> frozenset[str]:
        """Sources a crystallized noise filter would absorb at ``now``. Read-only: records nothing.

        Ask before evaluating and pass the result to SDH as ``low_signal_nodes``, so a filtered winner is
        written as ``zero_llm_reflex`` and costs no wake; then dispatch it here with that row's ``wake_id``.
        """
        now = _number(now)
        with self._lock:
            rules = [dict(r) for r in self._index.noise.values()]
        return frozenset(r["source_id"] for r in rules if _live_filter(r, _weight(sdh, r["source_id"], now)))

    def observe_event(self, event) -> tuple[str, ...] | None:
        """Return the verified evidence triple at recovery. Observation alone creates no rule."""
        item = _observation(event)
        if item is None or (self._agent_id is not None and item["actor_id"] != self._agent_id):
            return None
        with self._writer():
            events = self._index.events
            if events.get(item["event_id"]) == item:
                return None
            self._record("event_observed", item["ts"], event=item)
            return _proof(events, item) or None

    def _publish(self, kind, definition, tree_port):
        register = None if tree_port is None else tree_port.register_reflex
        if register is not None and not callable(register):
            raise TypeError("tree_port.register_reflex must be callable")
        body = asdict(definition)
        ts = body.pop("ts")
        with self._writer():
            row = self._record(kind, ts, **body)
        if register is not None:
            # Never run a foreign callback under the journal lock.
            try:
                register(deepcopy(row))
            except Exception as exc:
                raise GrowthCommittedError(row) from exc
        return definition

    def crystallize_skill(
        self, name: str, trigger_signature: Mapping[str, Any], steps: Sequence[Mapping[str, Any]],
        evidence_event_ids: Sequence[str], *, now: float, caused_by: Mapping[str, Any] | None = None,
        ams: Any | None = None, tree_port: Any | None = None,
    ) -> CrystallizedSkill:
        """Save a proposed procedure only after validating its observed lineage.

        Steps are declarative. This layer neither executes instructions nor
        copies the original lookup into the procedure.
        """
        evidence = _ids(evidence_event_ids)
        procedure = tuple(_mapping(step) for step in _sequence(steps))
        if not procedure or not evidence:
            raise ValueError("skill requires steps and observed evidence")
        cause = _cause(caused_by if caused_by is not None else {"kind": "event", "ref_id": evidence[-1]})
        skill = CrystallizedSkill(
            f"skill-{uuid.uuid4().hex}", _id(name, "name"), _mapping(trigger_signature),
            procedure, evidence, cause, _number(now),
        )
        return self._publish("skill_crystallized", skill, tree_port)

    def crystallize_noise_filter(
        self, source_id: str, min_slow_weight_threshold: float, default_action: str = "silent",
        evidence_wake_ids: Sequence[str] = (), *, now: float | None = None, tree_port: Any | None = None,
    ) -> NoiseFilter:
        threshold = _number(min_slow_weight_threshold)
        wakes = _ids(evidence_wake_ids)
        rule = NoiseFilter(
            f"filter-{uuid.uuid4().hex}", _id(source_id), threshold, default_action,
            wakes, _number(self._clock() if now is None else now),
        )
        return self._publish("noise_filter_crystallized", rule, tree_port)

    def crystallize_boundary_rule(
        self, boundary_memory_id: str, pattern_spec: Mapping[str, Any], blocked_action_kind: str, *,
        now: float | None = None, tree_port: Any | None = None,
    ) -> BoundaryRule:
        rule = BoundaryRule(
            f"guard-{uuid.uuid4().hex}", _id(boundary_memory_id), _mapping(pattern_spec, empty=True),
            _id(blocked_action_kind), _number(self._clock() if now is None else now),
        )
        return self._publish("boundary_rule_crystallized", rule, tree_port)

    def try_zero_llm_reflex(
        self, node_id: str, signal_features: Mapping[str, Any], ams: Any, sdh: Any, now: float, *,
        wake_id: str = "",
    ) -> ReflexResult:
        """Select one reflex. The wake ledger supplies the join key for any hit."""
        node_id, now = _id(node_id), _number(now)
        features = _mapping(signal_features, empty=True)
        miss = ReflexResult(False, "escalate_llm")
        with self._writer():
            index = self._index
            if wake_id in index.hits:
                raise ValueError("wake already handled")
            _action(features)
            guards = list(index.boundaries.values())
            active = _boundaries(ams, node_id, now) if guards else set()

            def blocked(action=None):
                for guard in guards:
                    if (active is None or guard["boundary_memory_id"] in active) and _blocked(guard, features, action):
                        return guard
                return None

            def hit(kind, action, *, rule_id=None, skill_id=None, **payload):
                cause = {"kind": "wake", "ref_id": _id(wake_id, "wake_id")}
                self._record(
                    kind, now, node_id=node_id, wake_id=wake_id, caused_by=cause, action=action,
                    rule_id=rule_id, skill_id=skill_id, llm_calls=0, **payload,
                )
                return ReflexResult(True, action, rule_id, skill_id, {**payload, "caused_by": cause})

            def block(rule):
                return hit("boundary_block", "boundary_block", rule_id=rule["rule_id"],
                           blocked_action_kind=rule["blocked_action_kind"])

            guard = blocked()
            if guard:
                return block(guard)
            filters = [r for r in index.noise.values() if r["source_id"] == node_id]
            if filters:
                weight = _weight(sdh, node_id, now)
                for rule in filters:
                    if _live_filter(rule, weight):
                        action = rule["default_action"]
                        guard = blocked({"action_kind": action})
                        if guard:
                            return block(guard)
                        return hit("zero_llm_filter_hit", action, rule_id=rule["rule_id"], w_slow=weight)
            for skill in index.skills.values():
                if not _matches(skill["trigger_signature"], features):
                    continue
                for step in ({"action_kind": "skill_reuse", "skill_id": skill["skill_id"]}, *skill["steps"]):
                    guard = blocked(step)
                    if guard:
                        return block(guard)
                result = hit("skill_reused", "skill_reuse", skill_id=skill["skill_id"], reuse_web_queries=0)
                result.payload["steps"] = deepcopy(skill["steps"])
                return result
            return miss

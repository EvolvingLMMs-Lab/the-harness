"""Shared world substrate and equal external object protocol (Ghost Bot v2 Wave 1A).

Composes ``WorldKernel`` (``world_kernel.py``) and ``OpenObjectRegistry``
(``open_objects.py``) without duplicating ``R_min`` rules, providing:
1. Canonical ``WorldObjectSpec``, ``WorldReceipt``, ``WorldEvent``, and ``WorldObject`` protocol.
2. Fail-closed filesystem/URI boundary resolution (``resolve_uri`` -> ``BoundaryViolationError``)
   strictly confined to ``personal_root`` and explicitly authorized ``mounted_roots``.
3. Append-only objective ``events.jsonl`` ledger with structured ``caused_by`` causal pointers
   and deterministic ancestor chain traversal.
4. What an action left behind and what it used, as its object declares them (``data["wrote"]``,
   ``data["wrote_in"]``, ``data["used"]``), and the judgement of which later records are follow-ups
   of a write, from the records alone (``world_writes``, ``follow_ups``, ``write_follow_up_counts``).
5. Who can see a record, as the object that made it says (``WorldReceipt.vis``), and what an object says
   can be done with it (``DeclaresActions``).
6. A look at an object as a record of its own (``SharedSubstrate.look``), and what any reader of the record
   can tell of a record without knowing the object: who did it (``who_did``), whether something changed
   (``is_change``), what was written (``written_texts``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from harness.sdk import file_lock
from harness_agent.places.open_objects import OpenObjectRegistry, is_visible_to
from harness_agent.places.world_kernel import (
    CAP_TOKENS,
    PUBLIC_VIS,
    Entity,
    WorldKernel,
)

SUBSTRATE_SCHEMA = "world-substrate-v2"

CAUSED_BY_KINDS: frozenset[str] = frozenset(
    {"wake", "event", "owner", "peer", "exogenous", "timer"}
)
SCHEDULE_CREATORS: frozenset[str] = frozenset(
    {"owner", "agent", "host", "scenario", "none"}
)
_TIMER_CREATORS: frozenset[str] = frozenset({"owner", "agent", "host", "scenario"})

# The three fields an object declares in a receipt's ``data`` (see ``WorldObject``): what the action
# left, the place it left it in, and which existing things it used.
WROTE = "wrote"
WROTE_IN = "wrote_in"
USED = "used"

# A record of an actor looking at an object (``SharedSubstrate.look``).
LOOKED = "object.looked"
# What is in the record about an object without being something that happened at it: it was set up or taken down.
BOOKKEEPING_KINDS: frozenset[str] = frozenset({"object.registered", "object.unregistered"})

_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
_WIN_DRIVE_ABS_RE = re.compile(r"^[A-Za-z]:[/\\]")
_WIN_DRIVE_REL_RE = re.compile(r"^[A-Za-z]:(?![/\\])")
_DOS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class BoundaryViolationError(PermissionError):
    """Raised when an action, capability, visibility check, or URI escapes authorized bounds."""


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a non-empty string")
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    if "\x00" in value:
        raise ValueError(f"{name} must not contain NUL bytes")
    return value.strip()


def _require_strict_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer (not bool)")
    return int(value)


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a finite number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite")
    return num


def _normalize_str_tuple(values: Any, name: str, *, allow_empty: bool = True) -> tuple[str, ...]:
    if values is None:
        items: tuple[str, ...] = ()
    elif isinstance(values, str):
        if not values.strip() or "\x00" in values:
            raise ValueError(f"{name} must be a non-empty string without NUL bytes")
        items = (values.strip(),)
    elif isinstance(values, Iterable):
        out: list[str] = []
        for item in values:
            if not isinstance(item, str):
                raise TypeError(f"{name} entries must be strings")
            if not item.strip() or "\x00" in item:
                raise ValueError(f"{name} entries must be non-empty strings without NUL bytes")
            out.append(item.strip())
        items = tuple(out)
    else:
        raise TypeError(f"{name} must be a sequence of strings")
    if not allow_empty and not items:
        raise ValueError(f"{name} must not be empty")
    return items


def _normalize_struct_links(values: Any) -> tuple[tuple[str, str], ...]:
    if values is None:
        return ()
    if not isinstance(values, Iterable) or isinstance(values, (str, bytes, Mapping)):
        raise TypeError("struct_links must be a sequence of (u, v) pairs")
    pairs: list[tuple[str, str]] = []
    for entry in values:
        if not isinstance(entry, (tuple, list)):
            raise TypeError("each struct_links entry must be a (u, v) tuple or list")
        if (
            len(entry) != 2
            or not isinstance(entry[0], str)
            or not isinstance(entry[1], str)
            or not entry[0].strip()
            or not entry[1].strip()
        ):
            raise ValueError("each struct_links entry must be a pair of non-empty node id strings")
        pairs.append((entry[0].strip(), entry[1].strip()))
    return tuple(pairs)


def _normalize_json_dict(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping")
    plain = dict(value)
    try:
        serialized = json.dumps(plain, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain strict finite JSON data") from exc
    loaded = json.loads(serialized)
    if not isinstance(loaded, dict):
        raise TypeError(f"{name} must serialize to a JSON object")
    return loaded


def _require_identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or "\x00" in value:
        raise ValueError(f"{name} must be a non-empty string without surrounding whitespace or NUL bytes")
    return value


def _validate_declarations(data: Mapping[str, Any], name: str) -> None:
    """Reject a malformed ``wrote`` / ``wrote_in`` / ``used`` declaration; declaring none of them is valid."""
    for key in (WROTE, USED):
        if key not in data:
            continue
        listed = data[key]
        if not isinstance(listed, list) or not listed:
            raise ValueError(f"{name}[{key!r}] must be a non-empty list of identifiers")
        for item in listed:
            _require_identifier(item, f"{name}[{key!r}] entries")
        if len(set(listed)) != len(listed):
            raise ValueError(f"{name}[{key!r}] must not repeat an identifier")
    if WROTE_IN in data:
        _require_identifier(data[WROTE_IN], f"{name}[{WROTE_IN!r}]")


def _validate_caused_by(raw: Any) -> dict[str, Any] | None:
    """Validate structured ``caused_by`` per wave1_contracts.md v1.2 (cfd5379f)."""
    if raw is None:
        return None
    is_mapping = isinstance(raw, Mapping)
    if not is_mapping:
        raise ValueError(
            "caused_by must be a structured dict or None; bare strings such as 'self_wake' are forbidden"
        )
    cleaned = _normalize_json_dict(raw, "caused_by")
    raw_kind = cleaned.get("kind")
    is_kind_str = isinstance(raw_kind, str)
    if not is_kind_str or not raw_kind.strip():
        raise ValueError(f"caused_by.kind is required and must be one of {sorted(CAUSED_BY_KINDS)}")
    kind = raw_kind.strip()
    if kind not in CAUSED_BY_KINDS:
        raise ValueError(
            f"caused_by.kind {kind!r} is invalid; expected one of {sorted(CAUSED_BY_KINDS)}"
        )

    raw_ref = cleaned.get("ref_id")
    if raw_ref is None or (isinstance(raw_ref, str) and not raw_ref.strip()):
        if kind == "wake":
            alias_wake = cleaned.get("wake_id")
            if isinstance(alias_wake, str) and alias_wake.strip():
                raw_ref = alias_wake
        elif kind == "event":
            for alias_key in ("event_id", "parent_event_id"):
                alias_ev = cleaned.get(alias_key)
                if isinstance(alias_ev, str) and alias_ev.strip():
                    raw_ref = alias_ev
                    break

    is_ref_str = isinstance(raw_ref, str)
    if not is_ref_str or not raw_ref.strip() or "\x00" in raw_ref:
        raise ValueError("caused_by.ref_id must be a non-empty string")

    cleaned["kind"] = kind
    cleaned["ref_id"] = raw_ref.strip()

    if kind == "timer":
        raw_creator = cleaned.get("created_by")
        if not isinstance(raw_creator, str) or not raw_creator.strip():
            raise ValueError(
                f"caused_by.created_by is required for kind='timer' and must be one of {sorted(_TIMER_CREATORS)}"
            )
        creator = raw_creator.strip()
        if creator not in _TIMER_CREATORS:
            raise ValueError(
                f"caused_by.created_by {creator!r} must be one of {sorted(_TIMER_CREATORS)}"
            )
        cleaned["created_by"] = creator
    elif "created_by" in cleaned and cleaned["created_by"] is not None:
        raw_creator = cleaned["created_by"]
        is_creator_str = isinstance(raw_creator, str)
        if not is_creator_str:
            raise ValueError("caused_by.created_by must be a string when provided")
        creator = raw_creator.strip()
        if creator not in SCHEDULE_CREATORS:
            raise ValueError(
                f"caused_by.created_by {creator!r} must be one of {sorted(SCHEDULE_CREATORS)}"
            )
        cleaned["created_by"] = creator

    return cleaned


def _extract_parent_event_id(caused_by: Mapping[str, Any] | None) -> str:
    if not isinstance(caused_by, Mapping):
        return ""
    if caused_by.get("kind") != "event":
        return ""
    ref = caused_by.get("ref_id")
    return ref.strip() if isinstance(ref, str) else ""


def _canonical_state_hash(data: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _dedup_preserve(items: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return tuple(out)


def _looks_like_uri_or_path(token: str) -> bool:
    return "://" in token or "/" in token or "\\" in token or token.startswith("file:")


@dataclass(frozen=True)
class WorldObjectSpec:
    """Immutable objective capability & boundary specification of a ``WorldObject``."""

    id: str
    kind: str
    declared_action_count: int
    kappa_ext: int
    kappa_write: int
    vis: tuple[str, ...] = ("*",)
    cap: frozenset[str] = frozenset({"read", "reversible"})

    def __post_init__(self) -> None:
        oid = _require_non_empty_str(self.id, "WorldObjectSpec.id")
        if oid == PUBLIC_VIS:
            raise ValueError("WorldObjectSpec.id cannot be the wildcard '*' token")
        kind = _require_non_empty_str(self.kind, "WorldObjectSpec.kind")
        act_count = _require_strict_int(
            self.declared_action_count, "WorldObjectSpec.declared_action_count"
        )
        if act_count < 1:
            raise ValueError("WorldObjectSpec.declared_action_count must be >= 1")
        k_ext = _require_strict_int(self.kappa_ext, "WorldObjectSpec.kappa_ext")
        if k_ext not in (0, 1):
            raise ValueError("WorldObjectSpec.kappa_ext must be 0 or 1")
        k_write = _require_strict_int(self.kappa_write, "WorldObjectSpec.kappa_write")
        if k_write not in (0, 1):
            raise ValueError("WorldObjectSpec.kappa_write must be 0 or 1")
        norm_vis = _normalize_str_tuple(self.vis, "WorldObjectSpec.vis", allow_empty=False)
        if not isinstance(self.cap, Iterable) or isinstance(self.cap, (str, bytes)):
            raise TypeError("WorldObjectSpec.cap must be an iterable of capability tokens")
        norm_cap = frozenset(str(c).strip() for c in self.cap if str(c).strip())
        if not norm_cap or not (norm_cap <= CAP_TOKENS):
            raise ValueError(
                f"WorldObjectSpec.cap must be a non-empty subset of {sorted(CAP_TOKENS)}"
            )
        object.__setattr__(self, "id", oid)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "declared_action_count", act_count)
        object.__setattr__(self, "kappa_ext", k_ext)
        object.__setattr__(self, "kappa_write", k_write)
        object.__setattr__(self, "vis", norm_vis)
        object.__setattr__(self, "cap", norm_cap)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "declared_action_count": self.declared_action_count,
            "kappa_ext": self.kappa_ext,
            "kappa_write": self.kappa_write,
            "vis": list(self.vis),
            "cap": sorted(self.cap),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> WorldObjectSpec:
        if not isinstance(raw, Mapping):
            raise TypeError("WorldObjectSpec.from_dict expects a mapping")
        return cls(
            id=raw["id"],
            kind=raw["kind"],
            declared_action_count=raw["declared_action_count"],
            kappa_ext=raw["kappa_ext"],
            kappa_write=raw["kappa_write"],
            vis=tuple(raw.get("vis", ("*",))),
            cap=frozenset(raw.get("cap", ("read", "reversible"))),
        )


@dataclass(frozen=True)
class WorldReceipt:
    """Objective execution receipt returned by ``WorldObject.invoke``.

    ``vis`` is who can see the record of the action; ``None`` is everyone who can see the object.
    """

    ok: bool
    object_id: str
    action: str
    outcome_key: str
    delta_hash: str
    ts: float
    artifacts: tuple[str, ...] = ()
    error: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    vis: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.ok, bool):
            raise TypeError("WorldReceipt.ok must be a bool")
        oid = _require_non_empty_str(self.object_id, "WorldReceipt.object_id")
        act = _require_non_empty_str(self.action, "WorldReceipt.action")
        if not isinstance(self.outcome_key, str):
            raise TypeError("WorldReceipt.outcome_key must be a string")
        if not isinstance(self.delta_hash, str):
            raise TypeError("WorldReceipt.delta_hash must be a string")
        ts_val = _require_finite_float(self.ts, "WorldReceipt.ts")
        norm_art = _normalize_str_tuple(self.artifacts, "WorldReceipt.artifacts")
        if not isinstance(self.error, str):
            raise TypeError("WorldReceipt.error must be a string")
        norm_data = _normalize_json_dict(self.data, "WorldReceipt.data")
        _validate_declarations(norm_data, "WorldReceipt.data")
        if self.vis is not None:
            object.__setattr__(
                self, "vis", _normalize_str_tuple(self.vis, "WorldReceipt.vis", allow_empty=False)
            )
        object.__setattr__(self, "object_id", oid)
        object.__setattr__(self, "action", act)
        object.__setattr__(self, "ts", ts_val)
        object.__setattr__(self, "artifacts", norm_art)
        object.__setattr__(self, "data", norm_data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "object_id": self.object_id,
            "action": self.action,
            "outcome_key": self.outcome_key,
            "delta_hash": self.delta_hash,
            "ts": self.ts,
            "artifacts": list(self.artifacts),
            "error": self.error,
            "data": copy.deepcopy(self.data),
            **({} if self.vis is None else {"vis": list(self.vis)}),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> WorldReceipt:
        if not isinstance(raw, Mapping):
            raise TypeError("WorldReceipt.from_dict expects a mapping")
        return cls(
            ok=bool(raw["ok"]),
            object_id=raw["object_id"],
            action=raw["action"],
            outcome_key=str(raw.get("outcome_key", "")),
            delta_hash=str(raw.get("delta_hash", "")),
            ts=float(raw["ts"]),
            artifacts=tuple(raw.get("artifacts", ())),
            error=str(raw.get("error", "")),
            data=dict(raw.get("data") or {}),
            vis=None if raw.get("vis") is None else tuple(raw["vis"]),
        )


@dataclass(frozen=True)
class WorldEvent:
    """Immutable objective event record persisted to the append-only ``events.jsonl`` stream."""

    seq: int
    ts: float
    kind: str
    actor_id: str
    source_id: str
    event_id: str = ""
    target_ids: tuple[str, ...] = ()
    uris: tuple[str, ...] = ()
    struct_links: tuple[tuple[str, str], ...] = ()
    action: str = ""
    outcome_key: str = ""
    prev_state_key: str = ""
    unprocessed_delta: float = 0.0
    unprocessed_abs: float | None = None
    vis: tuple[str, ...] = ("*",)
    caused_by: dict[str, Any] | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        seq_val = _require_strict_int(self.seq, "WorldEvent.seq")
        if seq_val < 0:
            raise ValueError("WorldEvent.seq must be >= 0")
        ts_val = _require_finite_float(self.ts, "WorldEvent.ts")
        kind_val = _require_non_empty_str(self.kind, "WorldEvent.kind")
        if not isinstance(self.actor_id, str):
            raise TypeError("WorldEvent.actor_id must be a string")
        if "\x00" in self.actor_id:
            raise ValueError("WorldEvent.actor_id must not contain NUL bytes")
        src_val = _require_non_empty_str(self.source_id, "WorldEvent.source_id")
        if not isinstance(self.event_id, str):
            raise TypeError("WorldEvent.event_id must be a string")
        if "\x00" in self.event_id:
            raise ValueError("WorldEvent.event_id must not contain NUL bytes")
        ev_id = self.event_id.strip()
        if not ev_id and seq_val > 0:
            ev_id = f"ev-{seq_val:08d}"
        norm_targets = _normalize_str_tuple(self.target_ids, "WorldEvent.target_ids")
        norm_uris = _normalize_str_tuple(self.uris, "WorldEvent.uris")
        norm_struct = _normalize_struct_links(self.struct_links)
        if not isinstance(self.action, str):
            raise TypeError("WorldEvent.action must be a string")
        if "\x00" in self.action:
            raise ValueError("WorldEvent.action must not contain NUL bytes")
        if not isinstance(self.outcome_key, str) or not isinstance(self.prev_state_key, str):
            raise TypeError("WorldEvent outcome_key and prev_state_key must be strings")
        u_delta = _require_finite_float(self.unprocessed_delta, "WorldEvent.unprocessed_delta")
        u_abs: float | None = None
        if self.unprocessed_abs is not None:
            u_abs = _require_finite_float(self.unprocessed_abs, "WorldEvent.unprocessed_abs")
            if u_abs < 0.0:
                raise ValueError("WorldEvent.unprocessed_abs must be >= 0.0")
        norm_vis = _normalize_str_tuple(self.vis, "WorldEvent.vis", allow_empty=False)
        norm_caused = _validate_caused_by(self.caused_by)
        norm_payload = _normalize_json_dict(self.payload, "WorldEvent.payload")
        if isinstance(norm_payload.get("data"), dict):
            _validate_declarations(norm_payload["data"], "WorldEvent.payload['data']")

        object.__setattr__(self, "seq", seq_val)
        object.__setattr__(self, "ts", ts_val)
        object.__setattr__(self, "kind", kind_val)
        object.__setattr__(self, "actor_id", self.actor_id.strip())
        object.__setattr__(self, "source_id", src_val)
        object.__setattr__(self, "event_id", ev_id)
        object.__setattr__(self, "target_ids", norm_targets)
        object.__setattr__(self, "uris", norm_uris)
        object.__setattr__(self, "struct_links", norm_struct)
        object.__setattr__(self, "action", self.action.strip())
        object.__setattr__(self, "unprocessed_delta", u_delta)
        object.__setattr__(self, "unprocessed_abs", u_abs)
        object.__setattr__(self, "vis", norm_vis)
        object.__setattr__(self, "caused_by", norm_caused)
        object.__setattr__(self, "payload", norm_payload)

    @property
    def agent_id(self) -> str:
        return self.actor_id

    @property
    def object_id(self) -> str:
        return self.source_id

    @property
    def action_kind(self) -> str:
        return f"{self.kind}:{self.action}" if self.action else self.kind

    @property
    def refs(self) -> tuple[str, ...]:
        return self.target_ids

    def to_dict(self) -> dict[str, Any]:
        """Serialize both canonical ``WorldEvent`` fields and ``events.jsonl`` audit fields."""
        return {
            "event_id": self.event_id,
            "seq": self.seq,
            "ts": self.ts,
            "kind": self.kind,
            "actor_id": self.actor_id,
            "agent_id": self.agent_id,
            "source_id": self.source_id,
            "object_id": self.object_id,
            "action": self.action,
            "action_kind": self.action_kind,
            "target_ids": list(self.target_ids),
            "refs": list(self.refs),
            "uris": list(self.uris),
            "struct_links": [[u, v] for u, v in self.struct_links],
            "outcome_key": self.outcome_key,
            "prev_state_key": self.prev_state_key,
            "unprocessed_delta": self.unprocessed_delta,
            "unprocessed_abs": self.unprocessed_abs,
            "vis": list(self.vis),
            "caused_by": copy.deepcopy(self.caused_by),
            "payload": copy.deepcopy(self.payload),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> WorldEvent:
        if not isinstance(raw, Mapping):
            raise TypeError("WorldEvent.from_dict expects a mapping")
        actor = raw.get("actor_id", raw.get("agent_id", ""))
        source = raw.get("source_id", raw.get("object_id", ""))
        action_val = raw.get("action", "")
        kind_val = raw.get("kind")
        if not kind_val:
            ak = str(raw.get("action_kind", ""))
            if ":" in ak and not action_val:
                kind_val, action_val = ak.split(":", 1)
            else:
                kind_val = ak
        targets = raw.get("target_ids") if "target_ids" in raw else raw.get("refs", ())
        raw_links = raw.get("struct_links", ())
        links = tuple((str(pair[0]), str(pair[1])) for pair in raw_links)
        return cls(
            seq=int(raw["seq"]),
            ts=float(raw["ts"]),
            kind=str(kind_val),
            actor_id=str(actor or ""),
            source_id=str(source),
            event_id=str(raw.get("event_id", "")),
            target_ids=tuple(targets or ()),
            uris=tuple(raw.get("uris", ())),
            struct_links=links,
            action=str(action_val or ""),
            outcome_key=str(raw.get("outcome_key", "")),
            prev_state_key=str(raw.get("prev_state_key", "")),
            unprocessed_delta=float(raw.get("unprocessed_delta", 0.0)),
            unprocessed_abs=(
                None if raw.get("unprocessed_abs") is None else float(raw["unprocessed_abs"])
            ),
            vis=tuple(raw.get("vis", ("*",))),
            caused_by=raw.get("caused_by"),
            payload=dict(raw.get("payload") or {}),
        )


@runtime_checkable
class WorldObject(Protocol):
    """Equal external world object protocol mounted onto ``SharedSubstrate``.

    What an action left behind and what it used are the object's to say; nothing else works them
    out. A receipt declares them in ``data``, which ``invoke_object`` records as the event's
    ``payload["data"]``:

    * ``data["wrote"]``: a non-empty list of distinct identifiers, one for each concrete thing the
      action left at the object (a file's address, a message's id). An identifier is the exact string
      a later event carries in ``target_ids`` or ``uris`` when it is about that thing, or cites as its
      cause. Absent when the action left nothing; reading leaves nothing.
    * ``data["wrote_in"]``: the identifier of the one place the content was put into, when that is a
      place where parties add content in turn (a conversation, the thread under a post), spelled the
      one way every record of that place spells it. Absent when there is no such place. Without
      ``data["wrote"]`` it is the place the action was aimed at, where it left nothing: a record of an
      action that failed belongs to a conversation as much as one that succeeded.
    * ``data["used"]``: a non-empty list of distinct identifiers, one for each existing thing the
      action read in or cited: the file it read, the page it opened, the things a message refers to.
      Absent when it used none. Acting on a thing (changing, overwriting, marking, reacting to or
      removing it) is not using it, and an action that cannot know what it read declares nothing.

    What to declare as left:

    * Only what a later record can point at: a thing with an identifier later records use, or content
      in a place where others can still add theirs. A status line or a bookmark is not declared.
    * Only what is new. Repeating something already done, which leaves nothing new, is not declared.
    * Only what the action was asked to leave. What the object stores for its own working is not
      declared.
    * Whatever was left, even when the action as a whole failed.

    A record the object emits itself where content was left without an actor's action (content that
    arrived from outside, what a process left when it ended on its own) carries the same fields in
    ``payload["data"]``. ``world_writes`` and ``follow_ups`` read these fields and nothing specific
    to any object.

    Whom and what a record is of, for a reader that does not know the object:

    * A record of something a person outside did names that person's id in ``payload["sender_id"]``. Without
      it, what arrived came from no party.
    * The words of a thing an action left are the ``text`` beside its ``id``, in any mapping of the payload;
      the words of the only thing a record left may also be the ``text`` of the payload, its ``data`` or its
      ``args``.

    Who can see what is the object's to say too:

    * ``WorldReceipt.vis`` lists the ids of those who can see the record of that action, when they are
      fewer than those who can see the object; a record the object emits itself carries the same list
      in ``vis``. Follow-ups and the readings are worked out from every record, whoever can see it.
    * ``view(actor_id)`` holds only what that actor can see, and ``view("")`` only what everyone who
      sees the object can. A block of it (any mapping inside it) that not everyone who sees the object
      can see carries the ids of those who can, as a list under the key ``vis``.

    An object may also list its actions (``DeclaresActions``), name the place an action is aimed at
    (``AimsActions``) and say what it no longer holds (``Forgets``).
    """

    def spec(self) -> WorldObjectSpec: ...

    def view(self, actor_id: str) -> dict[str, Any]: ...

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt: ...


@runtime_checkable
class DeclaresActions(Protocol):
    """The optional part of ``WorldObject``: the actions ``invoke`` takes from an actor.

    Each is a mapping with exactly three keys. ``action`` is the name ``invoke`` takes. ``description``
    is one sentence saying what the action leaves or reads. ``parameters`` is a JSON Schema of type
    ``object`` over ``invoke``'s ``args``, written with ``type``, ``properties``, ``required``,
    ``items``, ``enum``, ``description`` and ``additionalProperties`` only. The texts are put in front
    of a model: they state facts, never whether, when, how often or in what style to act.
    """

    def declared_actions(self, actor_id: str) -> list[dict[str, Any]]: ...


@runtime_checkable
class AimsActions(Protocol):
    """The optional part of ``WorldObject`` for one that raises instead of returning a receipt: where the
    action it refused was aimed. The answer is the place as a successful action there would have declared it
    (``wrote_in``), ``""`` when the action is aimed at no place, and ``None`` when it names one that is not
    there for this actor."""

    def place_of(self, actor_id: str, action: str, args: Mapping[str, Any]) -> str | None: ...


@runtime_checkable
class Forgets(Protocol):
    """The optional part of ``WorldObject`` for one whose content can be taken away: the record keeps what was
    written, the object is the truth about what is there now. Of ``(thing, place)`` pairs as records declare
    them (``place`` is ``""`` without one), the things it held and holds no longer."""

    def gone(self, things: Iterable[tuple[str, str]]) -> set[str]: ...


# -- writes and their follow-ups, judged from the records alone --------------------------

# The kinds of cause that cite a record or a thing: a consequence of an event, a response to someone.
# The id of a wake or of a timer, or the mark of an arrival from outside, never refers to a record or
# to a thing, even when the strings coincide.
_CITING_KINDS: frozenset[str] = frozenset({"event", "owner", "peer"})

# Who did something: ("actor", id), or the outside party for something that arrived from outside.
_Doer = tuple[str, str]
_OUTSIDE: _Doer = ("outside", "")
# Who did a record (None when the records do not say) and in which burst (None when it cannot be traced).
_Trace = tuple[_Doer | None, str | None]


def can_see(actor_id: str, ev: WorldEvent) -> bool:
    """Whether an actor can see a record: one everyone or it can see, and any record of its own doing."""
    return PUBLIC_VIS in ev.vis or actor_id == ev.actor_id or is_visible_to(
        actor_id, vis=ev.vis, owner="", entity_id=ev.source_id)


def declared_write(ev: WorldEvent) -> tuple[tuple[str, ...], str] | None:
    """``(wrote, wrote_in)`` as the record's object declared them, or ``None`` when it declared nothing left.

    ``wrote_in`` is ``""`` when no place was declared.
    """
    data = ev.payload.get("data")
    if not isinstance(data, Mapping) or WROTE not in data:
        return None
    return tuple(data[WROTE]), str(data.get(WROTE_IN, ""))


def declared_place(ev: WorldEvent) -> str:
    """The place the record's object declared it wrote in, or aimed at in vain; ``""`` when it declared none."""
    data = ev.payload.get("data")
    return str(data.get(WROTE_IN, "")) if isinstance(data, Mapping) else ""


def declared_use(ev: WorldEvent) -> tuple[str, ...]:
    """The existing things the record's object declared the action used; empty when it declared none."""
    data = ev.payload.get("data")
    return tuple(data.get(USED, ())) if isinstance(data, Mapping) else ()


def is_change(ev: WorldEvent) -> bool:
    """Whether the record says that something changed at the object it is about.

    An action changed it when its receipt says so (``delta_hash``): reading does not. Any other record
    does when it carries an outcome or something left. Setting an object up and looking at it do not.
    """
    if ev.kind in BOOKKEEPING_KINDS or ev.kind == LOOKED:
        return False
    if ev.action:
        return bool(ev.payload.get("delta_hash"))
    return bool(ev.outcome_key) or declared_write(ev) is not None


def written_texts(ev: WorldEvent) -> list[tuple[str, str]]:
    """``(id, text)`` of each thing the record says was left that has words, in the order left."""
    wrote, _ = declared_write(ev) or ((), "")
    found: dict[str, str] = {}
    pending: list[Any] = [ev.payload]
    while pending:
        part = pending.pop()
        if isinstance(part, Mapping):
            if part.get("id") in wrote and isinstance(part.get("text"), str):
                found.setdefault(part["id"], part["text"])
            pending.extend(part.values())
        elif isinstance(part, list):
            pending.extend(part)
    if len(wrote) == 1 and not found:
        for part in (ev.payload, ev.payload.get("data"), ev.payload.get("args")):
            if isinstance(part, Mapping) and isinstance(part.get("text"), str):
                found[wrote[0]] = part["text"]
                break
    return [(thing, found[thing]) for thing in wrote if found.get(thing)]


@dataclass(frozen=True)
class WorldWrite:
    """One write: the record, who did it, in which burst, what it left and where, and its follow-up.

    ``first_follow_up`` is the earliest record that is a follow-up of it, and ``followed_since`` the
    record with whose arrival it first had one; both are ``None`` while it has none. They differ when
    the first follow-up is the writer's own use, which counts only from the moment someone else
    followed what that use led to.
    """

    event: WorldEvent
    writer: str
    burst: str | None
    wrote: tuple[str, ...]
    wrote_in: str
    first_follow_up: WorldEvent | None
    followed_since: WorldEvent | None


def _failed(ev: WorldEvent) -> bool:
    """Whether the record is of an action whose receipt was not ok."""
    return ev.payload.get("ok") is False


def _cited(ev: WorldEvent) -> str:
    """The id the record's cause cites, of a record or of a thing; ``""`` when its cause cites nothing."""
    cause = ev.caused_by
    return str(cause["ref_id"]) if cause is not None and cause["kind"] in _CITING_KINDS else ""


def _extend(ev: WorldEvent, upstream: _Trace | None) -> _Trace:
    """The trace of a record given the trace of the earlier record its cause cites (``None`` without one).

    Who: the actor written on it; without one, whoever did the upstream record; the outside party
    when it is marked as arriving from outside; otherwise unknown. Which burst: the wake its own
    cause names; otherwise the burst of the upstream record, but only when the same known doer did
    that record too. A trace never passes through someone else's record.
    """
    cause = ev.caused_by
    if ev.actor_id:
        doer: _Doer | None = ("actor", ev.actor_id)
    elif upstream is not None:
        doer = upstream[0]
    else:
        doer = _OUTSIDE if cause is not None and cause["kind"] == "exogenous" else None
    if cause is not None and cause["kind"] == "wake":
        burst: str | None = str(cause["ref_id"])
    elif upstream is not None and doer is not None and upstream[0] == doer:
        burst = upstream[1]
    else:
        burst = None
    return doer, burst


def _traces(ordered: Sequence[WorldEvent]) -> dict[str, _Trace]:
    """Who did each record and in which burst, following causes back through the records.

    A cause resolves only to a record that is already there. One that names a record not yet
    recorded cites nothing, and stays so when a record with that id arrives later.
    """
    traces: dict[str, _Trace] = {}
    for ev in ordered:
        traces[ev.event_id] = _extend(ev, traces.get(_cited(ev)))
    return traces


def who_did(events: Iterable[WorldEvent]) -> dict[str, str | None]:
    """Who did each record, by its id: a party's id, ``None`` for what came from outside and from no party
    its object names, ``""`` when the records do not say."""
    ordered = sorted(events, key=lambda e: e.seq)
    out: dict[str, str | None] = {}
    for ev, (doer, _) in zip(ordered, _traces(ordered).values()):
        if doer is None:
            out[ev.event_id] = ""
        elif doer != _OUTSIDE:
            out[ev.event_id] = doer[1]
        else:
            sender = ev.payload.get("sender_id")
            out[ev.event_id] = sender if isinstance(sender, str) and sender else out.get(_cited(ev))
    return out


def _can_follow(write: WorldEvent, ev: WorldEvent, traces: Mapping[str, _Trace]) -> bool:
    """What any follow-up needs: it came after the write, it succeeded, and it is known who did it."""
    # After it: later in the record, and its own time not earlier than the write's.
    return ev.seq > write.seq and ev.ts >= write.ts and not _failed(ev) and traces[ev.event_id][0] is not None


def _touched_by_another(
    write: WorldEvent,
    wrote: tuple[str, ...],
    wrote_in: str,
    ev: WorldEvent,
    traces: Mapping[str, _Trace],
) -> bool:
    """Whether ``ev`` is someone else's record that touched what the write ``write`` left.

    By its cause (citing the write itself or a thing the write left), by being about a thing the
    write left, by declaring it used one, by writing onto one or under one, or by adding content in
    the place the write is in.
    """
    if not _can_follow(write, ev, traces) or traces[ev.event_id][0] == traces[write.event_id][0]:
        return False
    cited = _cited(ev)
    left, place = declared_write(ev) or ((), "")
    named = any(token in wrote for token in (cited, *ev.target_ids, *ev.uris, *declared_use(ev), *left, place))
    return cited == write.event_id or named or (bool(wrote_in) and place == wrote_in)


def _used_by_the_writer(
    write: WorldEvent, wrote: tuple[str, ...], ev: WorldEvent, traces: Mapping[str, _Trace]
) -> bool:
    """Whether ``ev`` is the writer's own record, in another burst, that declares it used a thing the write left.

    The burst of the write must be known. Such a use is a follow-up only once the burst that used the
    thing has itself left something that has a follow-up (``_Judgement``), which a use in an unknown
    burst never has.
    """
    (writer, written_in), (doer, burst) = traces[write.event_id], traces[ev.event_id]
    return (
        _can_follow(write, ev, traces)
        and doer == writer
        and written_in is not None
        and burst != written_in
        and any(token in wrote for token in declared_use(ev))
    )


class _Judgement:
    """Every write among the records and, for each, whether and since when it has a follow-up.

    A write has a follow-up when someone else touched what it left, or when the writer used it in
    another burst and that burst, from the use on, left something that itself has a follow-up. So a
    chain of the writer's own uses counts only from the record with which someone else followed its
    far end, and then for every link back.
    """

    def __init__(self, events: Iterable[WorldEvent]) -> None:
        self.ordered = sorted(events, key=lambda e: e.seq)
        self.traces = _traces(self.ordered)
        self.writes: dict[str, tuple[WorldEvent, tuple[str, ...], str]] = {}
        self.writers: dict[str, str] = {}
        # (writer, burst) -> its writes, in record order.
        self.left_in_burst: dict[tuple[str, str], list[str]] = {}
        by_another: dict[str, WorldEvent] = {}
        own_uses: dict[str, list[WorldEvent]] = {}
        # Writes nobody else has touched yet, by each thing they left and by place and writer.
        open_by_thing: dict[str, list[str]] = {}
        open_by_place: dict[str, dict[str, list[str]]] = {}

        def still_open(index: dict[str, list[str]], key: str) -> list[str]:
            kept = [wid for wid in index.get(key, ()) if wid not in by_another]
            if kept:
                index[key] = kept
            else:
                index.pop(key, None)
            return kept

        for ev in self.ordered:
            doer, burst = self.traces[ev.event_id]
            left, place = declared_write(ev) or ((), "")
            # Every write this record could follow; the two predicates decide.
            cited = _cited(ev)
            candidates: list[str] = [cited] if cited in self.writes else []
            for token in sorted({cited, *ev.target_ids, *ev.uris, *declared_use(ev), *left, place}):
                candidates.extend(still_open(open_by_thing, token))
            if place:
                by_writer = open_by_place.get(place, {})
                # Adding content in a place touches the writes of others there, never the doer's own.
                for other in [w for w in by_writer if doer != ("actor", w)]:
                    candidates.extend(still_open(by_writer, other))
            for wid in dict.fromkeys(candidates):
                if wid in by_another:
                    continue
                write, wrote, wrote_in = self.writes[wid]
                if _touched_by_another(write, wrote, wrote_in, ev, self.traces):
                    by_another[wid] = ev
                elif _used_by_the_writer(write, wrote, ev, self.traces):
                    own_uses.setdefault(wid, []).append(ev)
            if doer is not None and doer != _OUTSIDE and left:
                self.writes[ev.event_id] = (ev, left, place)
                self.writers[ev.event_id] = doer[1]
                if burst is not None:
                    self.left_in_burst.setdefault((doer[1], burst), []).append(ev.event_id)
                for thing in left:
                    open_by_thing.setdefault(thing, []).append(ev.event_id)
                if place:
                    open_by_place.setdefault(place, {}).setdefault(doer[1], []).append(ev.event_id)

        # A use points only to writes recorded at or after it, so the latest writes are settled first.
        self.first: dict[str, WorldEvent] = {}
        self.since: dict[str, WorldEvent] = {}
        for wid in reversed(self.writes):
            # (the follow-up, the record since which it counts as one)
            found = [(other, other) for other in (by_another.get(wid),) if other is not None]
            for use in own_uses.get(wid, ()):
                grounded = self.grounded_since(use)
                if grounded is not None:
                    found.append((use, grounded))
            if found:
                self.first[wid] = min((follow_up for follow_up, _ in found), key=lambda e: e.seq)
                self.since[wid] = min((since for _, since in found), key=lambda e: e.seq)

    def grounded_since(self, use: WorldEvent) -> WorldEvent | None:
        """The record since which the burst of ``use`` has, from the use on, left something with a follow-up."""
        doer, burst = self.traces[use.event_id]
        if doer is None or burst is None:
            return None
        since = [
            self.since[wid]
            for wid in self.left_in_burst.get((doer[1], burst), ())
            if self.writes[wid][0].seq >= use.seq and wid in self.since
        ]
        return min(since, key=lambda e: e.seq) if since else None

    def is_follow_up(self, wid: str, ev: WorldEvent) -> bool:
        write, wrote, wrote_in = self.writes[wid]
        if _touched_by_another(write, wrote, wrote_in, ev, self.traces):
            return True
        return _used_by_the_writer(write, wrote, ev, self.traces) and self.grounded_since(ev) is not None


def world_writes(events: Iterable[WorldEvent]) -> list[WorldWrite]:
    """Every write among ``events``, in record order, each with its follow-up as the records stand.

    A write is a record that declared something left and that a known agent did, by its own action or
    by something its action set going. Whether it has a follow-up can change from none to one as
    records arrive, never back. Only the records are read: the generic event fields and the declared
    fields, never anything specific to an object.
    """
    judged = _Judgement(events)
    return [
        WorldWrite(w, judged.writers[wid], judged.traces[wid][1], wrote, wrote_in,
                   judged.first.get(wid), judged.since.get(wid))
        for wid, (w, wrote, wrote_in) in judged.writes.items()
    ]


def follow_ups(events: Iterable[WorldEvent], write: WorldEvent | str) -> tuple[WorldEvent, ...]:
    """Every record among ``events`` that is a follow-up of ``write`` (a record or its id), in record order."""
    judged = _Judgement(events)
    write_id = write if isinstance(write, str) else write.event_id
    if write_id not in judged.writes:
        raise ValueError(f"event {write_id!r} is not a recorded write")
    return tuple(ev for ev in judged.ordered if judged.is_follow_up(write_id, ev))


def write_follow_up_counts(events: Iterable[WorldEvent]) -> dict[str, tuple[int, int]]:
    """Per object: how many writes were made there, and how many of those have a follow-up."""
    counts: dict[str, tuple[int, int]] = {}
    for write in world_writes(events):
        made, followed = counts.get(write.event.source_id, (0, 0))
        counts[write.event.source_id] = (made + 1, followed + (write.followed_since is not None))
    return counts


class SharedSubstrate:
    """Objective world substrate composing ``WorldKernel``, ``OpenObjectRegistry``, and ``events.jsonl``."""

    SCHEMA = SUBSTRATE_SCHEMA

    def __init__(
        self,
        personal_root: str | Path,
        *,
        mounted_roots: Sequence[str | Path] = (),
        persist_dir: str | Path | None = None,
        state_dir: str | Path | None = None,
        kernel: WorldKernel | None = None,
        open_objects: OpenObjectRegistry | None = None,
        clock: Callable[[], float] = time.time,
        allowed_cap: Iterable[str] = CAP_TOKENS,
    ) -> None:
        if personal_root is None or (isinstance(personal_root, str) and not personal_root.strip()):
            raise ValueError("personal_root must be a valid directory path")
        p_root = Path(personal_root)
        p_root.mkdir(parents=True, exist_ok=True)
        self._personal_root: Path = Path(os.path.realpath(p_root))

        resolved_mounts: list[Path] = []
        for m in mounted_roots:
            if m is None or (isinstance(m, str) and not m.strip()):
                raise ValueError("mounted_roots entries must be non-empty paths")
            mp = Path(m)
            mp.mkdir(parents=True, exist_ok=True)
            real_m = Path(os.path.realpath(mp))
            if real_m not in resolved_mounts and real_m != self._personal_root:
                resolved_mounts.append(real_m)
        self._mounted_roots: tuple[Path, ...] = tuple(resolved_mounts)
        self._allowed_roots: tuple[Path, ...] = (self._personal_root, *self._mounted_roots)
        self._spaces: dict[str, Path] = {}  # actor -> the personal space of its own (``give_space``)

        chosen_persist = persist_dir if persist_dir is not None else state_dir
        self._persist_dir: Path | None = None
        self._events_log_path: Path | None = None
        if chosen_persist is not None:
            pdir = Path(chosen_persist)
            pdir.mkdir(parents=True, exist_ok=True)
            self._persist_dir = Path(os.path.realpath(pdir))
            self._events_log_path = self._persist_dir / "events.jsonl"

        self._clock = clock
        norm_caps = frozenset(str(c).strip() for c in allowed_cap if str(c).strip())
        if not norm_caps or not (norm_caps <= CAP_TOKENS):
            raise ValueError(f"allowed_cap must be a non-empty subset of {sorted(CAP_TOKENS)}")
        self._allowed_cap: frozenset[str] = norm_caps

        self._lock = threading.RLock()
        if kernel is not None:
            self._kernel = kernel
        else:
            kernel_path = (
                self._persist_dir / "world_kernel.json" if self._persist_dir is not None else None
            )
            self._kernel = WorldKernel(state_path=kernel_path, clock=self._clock)

        if open_objects is not None:
            self._open_objects = open_objects
        else:
            reg_path = (
                self._persist_dir / "open_objects.json" if self._persist_dir is not None else None
            )
            self._open_objects = OpenObjectRegistry(self._kernel, state_path=reg_path)

        self._objects: dict[str, WorldObject] = {}
        self._events: list[WorldEvent] = []
        self._events_by_id: dict[str, WorldEvent] = {}
        self._events_by_seq: dict[int, WorldEvent] = {}
        self._next_seq: int = 1
        self._last_ts: float = 0.0  # of the last record
        self._subscribers: list[Callable[[WorldEvent], None]] = []

        if self._events_log_path is not None and self._events_log_path.is_file():
            self._load_persisted_events()

    @property
    def personal_root(self) -> Path:
        return self._personal_root

    @property
    def mounted_roots(self) -> tuple[Path, ...]:
        return self._mounted_roots

    def give_space(self, actor_id: str, root: str | Path) -> Path:
        """Give ``actor_id`` a personal space of its own: its paths resolve there and in the mounted
        roots, and nowhere else. ``personal_root`` stays the space of actors that were given none."""
        actor = _require_identifier(actor_id, "actor_id")
        path = Path(root)
        path.mkdir(parents=True, exist_ok=True)
        real = Path(os.path.realpath(path))
        with self._lock:
            for other, held in self._spaces.items():
                if other != actor and (real.is_relative_to(held) or held.is_relative_to(real)):
                    raise BoundaryViolationError(f"{real} overlaps the personal space of {other!r}")
            self._spaces[actor] = real
        return real

    def space_of(self, actor_id: str) -> Path:
        """The personal space of an actor: its own when it was given one."""
        return self._spaces.get(actor_id, self._personal_root)

    def roots_of(self, actor_id: str) -> tuple[Path, ...]:
        """The roots an actor's paths may resolve into. The host itself (``""``) and the owner reach every space."""
        own = self._spaces.get(actor_id)
        if own is not None:
            return (own, *self._mounted_roots)
        if actor_id in ("", "owner"):
            return (*self._allowed_roots, *self._spaces.values())
        return self._allowed_roots

    @property
    def persist_dir(self) -> Path | None:
        return self._persist_dir

    @property
    def events_log_path(self) -> Path | None:
        return self._events_log_path

    @property
    def kernel(self) -> WorldKernel:
        return self._kernel

    @property
    def open_objects(self) -> OpenObjectRegistry:
        return self._open_objects

    @property
    def registry(self) -> OpenObjectRegistry:
        return self._open_objects

    def exclusive(self) -> threading.RLock:
        """The lock an action is taken under, for one who takes locks of its own around ``emit_event``."""
        return self._lock

    def now(self) -> float:
        """The world's time: the clock's, but never before the last record. A clock that is set back does not
        take the world with it. It takes no lock: objects read it under locks of their own."""
        return max(_require_finite_float(self._clock(), "clock()"), self._last_ts)

    # -- filesystem & URI boundary guard -----------------------------------------------

    def resolve_uri(self, uri_or_path: str | Path, actor_id: str = "") -> Path:
        """Resolve ``uri_or_path`` strictly inside the roots of ``actor_id`` (``roots_of``), a relative
        path in its personal space."""
        if isinstance(uri_or_path, Path):
            raw = str(uri_or_path)
        elif isinstance(uri_or_path, str):
            raw = uri_or_path
        else:
            raise BoundaryViolationError("URI or path must be a str or Path")

        if not raw or not raw.strip():
            raise BoundaryViolationError("URI or path must not be empty")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
            raise BoundaryViolationError("URI or path contains forbidden control characters or NUL")

        path_str = raw
        if _WIN_DRIVE_REL_RE.match(raw):
            raise BoundaryViolationError(f"drive-relative path is forbidden: {raw!r}")

        scheme_match = _SCHEME_RE.match(raw)
        if scheme_match and not _WIN_DRIVE_ABS_RE.match(raw):
            scheme = scheme_match.group(1).lower()
            if scheme != "file":
                raise BoundaryViolationError(f"disallowed URI scheme {scheme!r}; only 'file://' is permitted")
            if not raw.lower().startswith("file://"):
                raise BoundaryViolationError(f"malformed file URI (expected 'file://'): {raw!r}")
            parsed = urllib.parse.urlsplit(raw)
            if parsed.netloc.lower() not in ("", "localhost"):
                raise BoundaryViolationError(
                    f"remote file:// authority {parsed.netloc!r} is forbidden"
                )
            if parsed.query or parsed.fragment:
                raise BoundaryViolationError("file:// URI must not include query or fragment")
            decoded = urllib.request.url2pathname(parsed.path)
            if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in decoded):
                raise BoundaryViolationError("decoded file:// URI contains control characters or NUL")
            path_str = decoded

        if path_str.startswith(("\\\\", "//", "\\\\?\\", "\\\\.\\")):
            raise BoundaryViolationError(f"UNC and device paths are forbidden: {raw!r}")
        if _WIN_DRIVE_REL_RE.match(path_str):
            raise BoundaryViolationError(f"drive-relative path is forbidden: {raw!r}")

        remainder = path_str[2:] if _WIN_DRIVE_ABS_RE.match(path_str) else path_str
        if ":" in remainder:
            raise BoundaryViolationError(
                f"colon / NTFS alternate data stream in path is forbidden: {raw!r}"
            )

        candidate = Path(path_str)
        for part in candidate.parts:
            if part in ("/", "\\") or _WIN_DRIVE_ABS_RE.match(part + "\\"):
                continue
            stem = part.split(".", 1)[0].strip().upper()
            if stem in _DOS_RESERVED_NAMES:
                raise BoundaryViolationError(f"reserved device name {part!r} is forbidden")

        if not candidate.is_absolute():
            if os.name == "nt" and (path_str.startswith(("/", "\\")) or candidate.root):
                raise BoundaryViolationError(
                    f"drive-root-anchored path without drive letter is forbidden: {raw!r}"
                )
            anchored = self.space_of(actor_id) / candidate
        else:
            anchored = candidate

        try:
            resolved = Path(os.path.realpath(anchored))
        except OSError as exc:
            raise BoundaryViolationError(f"unable to resolve path {raw!r}: {exc}") from exc

        if not any(resolved == root or resolved.is_relative_to(root) for root in self.roots_of(actor_id)):
            raise BoundaryViolationError(
                f"path {raw!r} resolves to {str(resolved)!r} outside authorized roots"
            )
        return resolved

    def guard_action(
        self,
        actor_id: str,
        obj_id: str,
        action: str = "",
        args: Mapping[str, Any] | None = None,
        *,
        effect: str = "reversible",
        required_cap: Iterable[str] | None = None,
        local_uris: Sequence[str | Path] = (),
    ) -> WorldObjectSpec:
        """Enforce visibility, capability ceiling, and optional local URI bounds fail-closed."""
        del action
        if args is not None and not isinstance(args, Mapping):
            raise BoundaryViolationError("action args must be a mapping or None")
        if effect not in CAP_TOKENS:
            raise BoundaryViolationError(f"unknown action effect {effect!r}")

        with self._lock:
            obj = self._objects.get(obj_id)
            if obj is None:
                raise KeyError(f"unregistered world object {obj_id!r}")
            spec = obj.spec()

            actor = str(actor_id or "").strip()
            if PUBLIC_VIS not in spec.vis and not is_visible_to(
                actor, vis=spec.vis, owner="", entity_id=spec.id
            ):
                self._kernel.check_boundary(
                    actor,
                    target_id=spec.id,
                    target_vis=spec.vis,
                    effect=effect,
                    required_cap=frozenset({effect}),
                    allowed_cap=self._allowed_cap,
                )
                raise BoundaryViolationError(
                    f"actor {actor!r} is not permitted to access object {spec.id!r} (vis={spec.vis})"
                )

            if effect != "read" and not actor:
                self._kernel.check_boundary(
                    actor,
                    target_id=spec.id,
                    target_vis=spec.vis,
                    effect=effect,
                    required_cap=frozenset({effect}),
                    allowed_cap=self._allowed_cap,
                )
                raise BoundaryViolationError("non-read action requires a non-empty actor_id")

            effective_cap = spec.cap & self._allowed_cap
            needed = frozenset({effect})
            if required_cap is not None:
                req_tokens = frozenset(str(c).strip() for c in required_cap if str(c).strip())
                if not (req_tokens <= CAP_TOKENS):
                    raise BoundaryViolationError(
                        f"unknown capability tokens in required_cap: {sorted(req_tokens - CAP_TOKENS)}"
                    )
                needed |= req_tokens

            can_read = effect == "read" and needed == frozenset({"read"}) and bool(effective_cap)
            if not (needed <= effective_cap) and not can_read:
                self._kernel.check_boundary(
                    actor,
                    target_id=spec.id,
                    target_vis=spec.vis,
                    effect=effect,
                    required_cap=needed,
                    allowed_cap=effective_cap,
                )
                raise BoundaryViolationError(
                    f"object {spec.id!r} / substrate cap {sorted(effective_cap)} denies {sorted(needed)}"
                )

            for loc_uri in local_uris:
                self.resolve_uri(loc_uri, actor_id=actor)

            return spec

    # -- WorldObject lifecycle & invocation --------------------------------------------

    def register_object(
        self,
        obj: WorldObject,
        *,
        actor_id: str = "substrate",
        caused_by: dict[str, Any] | None = None,
        struct_links: Sequence[tuple[str, str]] = (),
    ) -> WorldObjectSpec:
        if not isinstance(obj, WorldObject):
            raise TypeError("obj must implement the WorldObject protocol (spec, view, invoke)")
        spec = obj.spec()
        if not isinstance(spec, WorldObjectSpec):
            raise TypeError("obj.spec() must return a WorldObjectSpec")
        norm_caused_by = _validate_caused_by(caused_by)
        norm_links = _normalize_struct_links(struct_links)

        with self._lock:
            self._objects[spec.id] = obj
            obj_view = _normalize_json_dict(obj.view(""), f"{spec.id}.view")
            kernel_actor = str(actor_id or "").strip() or spec.id
            ent_payload = {"spec": spec.to_dict(), "view": obj_view}
            existing = self._kernel.get_entity(spec.id)
            if existing is None:
                self._kernel.create_entity(
                    Entity(
                        id=spec.id,
                        kind=spec.kind,
                        owner=kernel_actor,
                        vis=spec.vis,
                        cap=spec.cap,
                        payload=ent_payload,
                    ),
                    actor_id=kernel_actor,
                    allowed_cap=CAP_TOKENS,
                )
            else:
                self._kernel.write_entity(
                    spec.id,
                    actor_id=existing.owner or kernel_actor,
                    payload=ent_payload,
                    vis=spec.vis,
                    cap=spec.cap,
                    allowed_cap=CAP_TOKENS,
                )

            ev_actor = "" if actor_id == "substrate" else str(actor_id or "").strip()
            self.emit_event(
                WorldEvent(
                    seq=0,
                    ts=self.now(),
                    kind="object.registered",
                    actor_id=ev_actor,
                    source_id=spec.id,
                    struct_links=norm_links,
                    outcome_key="registered",
                    vis=spec.vis,
                    caused_by=norm_caused_by,
                    payload={"spec": spec.to_dict(), "view": obj_view},
                )
            )
            return spec

    def unregister_object(
        self,
        obj_id: str,
        *,
        actor_id: str = "substrate",
        caused_by: dict[str, Any] | None = None,
    ) -> bool:
        norm_caused_by = _validate_caused_by(caused_by)
        with self._lock:
            obj = self._objects.pop(obj_id, None)
            if obj is None:
                return False
            spec = obj.spec()
            existing = self._kernel.get_entity(obj_id)
            if existing is not None:
                self._kernel.remove_entity(
                    obj_id,
                    actor_id=existing.owner or str(actor_id or "").strip() or obj_id,
                    allowed_cap=CAP_TOKENS,
                )
            ev_actor = "" if actor_id == "substrate" else str(actor_id or "").strip()
            self.emit_event(
                WorldEvent(
                    seq=0,
                    ts=self.now(),
                    kind="object.unregistered",
                    actor_id=ev_actor,
                    source_id=obj_id,
                    outcome_key="unregistered",
                    vis=spec.vis,
                    caused_by=norm_caused_by,
                    payload={"object_id": obj_id},
                )
            )
            return True

    def get_object(self, obj_id: str) -> WorldObject | None:
        with self._lock:
            return self._objects.get(obj_id)

    def list_objects(self, *, actor_id: str | None = None) -> list[WorldObjectSpec]:
        with self._lock:
            specs: list[WorldObjectSpec] = []
            for oid in sorted(self._objects):
                spec = self._objects[oid].spec()
                if actor_id is not None and PUBLIC_VIS not in spec.vis and not is_visible_to(
                    actor_id, vis=spec.vis, owner="", entity_id=spec.id
                ):
                    continue
                specs.append(spec)
            return specs

    def invoke_object(
        self,
        actor_id: str,
        obj_id: str,
        action: str,
        args: Mapping[str, Any] | None = None,
        *,
        caused_by: dict[str, Any] | None = None,
        target_ids: Sequence[str] = (),
        uris: Sequence[str] = (),
        struct_links: Sequence[tuple[str, str]] = (),
        effect: str | None = None,
        local_uris: Sequence[str | Path] = (),
        unprocessed_delta: float = 0.0,
        unprocessed_abs: float | None = None,
    ) -> WorldReceipt:
        act_name = _require_non_empty_str(action, "action")
        call_args = _normalize_json_dict(args, "args") if args is not None else {}
        norm_caused_by = _validate_caused_by(caused_by)
        norm_target_ids = _normalize_str_tuple(target_ids, "target_ids")
        norm_uris = _normalize_str_tuple(uris, "uris")
        norm_struct_links = _normalize_struct_links(struct_links)
        u_delta = _require_finite_float(unprocessed_delta, "unprocessed_delta")
        u_abs: float | None = None
        if unprocessed_abs is not None:
            u_abs = _require_finite_float(unprocessed_abs, "unprocessed_abs")
            if u_abs < 0.0:
                raise ValueError("unprocessed_abs must be >= 0.0")

        with self._lock:
            obj = self._objects.get(obj_id)
            if obj is None:
                raise KeyError(f"unregistered world object {obj_id!r}")
            spec = obj.spec()
            if effect is not None:
                chosen_effect = effect
            elif "reversible" in (spec.cap & self._allowed_cap):
                chosen_effect = "reversible"
            else:
                chosen_effect = "read"

            self.guard_action(
                actor_id,
                obj_id,
                act_name,
                call_args,
                effect=chosen_effect,
                local_uris=local_uris,
            )

            pre_view = _normalize_json_dict(obj.view(actor_id), f"{obj_id}.view")
            prev_state_key = _canonical_state_hash(pre_view)

            receipt = obj.invoke(actor_id, act_name, copy.deepcopy(call_args))
            if not isinstance(receipt, WorldReceipt):
                raise TypeError(f"{obj_id}.invoke() must return a WorldReceipt")

            # From here on the action has happened: whatever becomes of the bookkeeping, the record says so.
            try:
                post_view = _normalize_json_dict(obj.view(""), f"{obj_id}.view")
                existing = self._kernel.get_entity(obj_id)
                kernel_actor = str(actor_id or "").strip() or (
                    existing.owner if existing is not None else obj_id
                )
                if existing is not None:
                    if receipt.delta_hash:
                        self._kernel.write_entity(
                            obj_id,
                            actor_id=kernel_actor,
                            payload={"spec": spec.to_dict(), "view": post_view},
                            effect=chosen_effect if chosen_effect != "read" else "reversible",
                            allowed_cap=CAP_TOKENS,
                        )
                    elif kernel_actor:
                        self._kernel.check_boundary(
                            kernel_actor,
                            target_id=obj_id,
                            target_vis=spec.vis,
                            effect=chosen_effect,
                            allowed_cap=CAP_TOKENS,
                        )
            finally:
                merged_targets = _dedup_preserve(
                    (*norm_target_ids, *(a for a in receipt.artifacts if a != obj_id))
                )
                merged_uris = _dedup_preserve(
                    (*norm_uris, *(a for a in receipt.artifacts if _looks_like_uri_or_path(a)))
                )

                self.emit_event(
                    WorldEvent(
                        seq=0,
                        ts=receipt.ts,
                        kind="object.invoked",
                        actor_id=str(actor_id or "").strip(),
                        source_id=obj_id,
                        target_ids=merged_targets,
                        uris=merged_uris,
                        struct_links=norm_struct_links,
                        action=act_name,
                        outcome_key=receipt.outcome_key,
                        prev_state_key=prev_state_key,
                        unprocessed_delta=u_delta,
                        unprocessed_abs=u_abs,
                        vis=spec.vis if receipt.vis is None else receipt.vis,
                        caused_by=norm_caused_by,
                        payload={
                            "ok": receipt.ok,
                            "args": call_args,
                            "receipt": receipt.to_dict(),
                            "delta_hash": receipt.delta_hash,
                            "artifacts": list(receipt.artifacts),
                            "error": receipt.error,
                            "data": copy.deepcopy(receipt.data),
                        },
                    )
                )
            return receipt

    def look(self, actor_id: str, obj_id: str, *, caused_by: dict[str, Any],
             note: Mapping[str, Any] | None = None) -> tuple[dict[str, Any] | None, WorldEvent]:
        """What the object shows ``actor_id``, and the record that it looked, visible to it alone.

        The record's ``prev_state_key`` is the key of what was shown, the one an action of the same actor
        at that moment would carry. Nothing is asked of the object but its view. An object that raises
        instead shows nothing (``None``), and the record says so (``ok``, ``error``). ``note`` is what the
        one who looks keeps with the record about its looking.
        """
        with self._lock:
            self.guard_action(actor_id, obj_id, effect="read")
            view, payload = None, dict(note or {})
            try:
                view = _normalize_json_dict(self._objects[obj_id].view(actor_id), f"{obj_id}.view")
            except Exception as exc:  # noqa: BLE001 - whatever it raises, that is what the look came to
                payload |= {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            return view, self.emit_event(WorldEvent(
                seq=0, ts=self.now(), kind=LOOKED, actor_id=_require_identifier(actor_id, "actor_id"),
                source_id=obj_id, prev_state_key="" if view is None else _canonical_state_hash(view),
                vis=(actor_id,), caused_by=caused_by, payload=payload))

    # -- append-only event stream & causality tracing ----------------------------------

    def _load_persisted_events(self) -> None:
        assert self._events_log_path is not None
        lock_path = self._events_log_path.with_name(self._events_log_path.name + ".lock")
        with file_lock(lock_path):
            raw_bytes = self._events_log_path.read_bytes()
            lines = raw_bytes.splitlines(keepends=True)
            offset = 0
            valid_prefix = 0
            last_idx = len(lines) - 1
            for idx, raw_line in enumerate(lines):
                next_offset = offset + len(raw_line)
                if idx == last_idx and not raw_line.endswith(b"\n"):
                    break
                text = raw_line.decode("utf-8").strip()
                if not text:
                    if valid_prefix == offset:
                        valid_prefix = next_offset
                    offset = next_offset
                    continue
                row = json.loads(text)
                ev = WorldEvent.from_dict(row)
                if ev.seq <= 0:
                    raise ValueError(f"persisted event at line {idx + 1} has non-positive seq")
                if ev.event_id in self._events_by_id or ev.seq in self._events_by_seq:
                    raise ValueError(
                        f"duplicate event_id {ev.event_id!r} or seq {ev.seq} in events.jsonl"
                    )
                self._events.append(ev)
                self._events_by_id[ev.event_id] = ev
                self._events_by_seq[ev.seq] = ev
                self._last_ts = max(self._last_ts, ev.ts)
                if ev.seq >= self._next_seq:
                    self._next_seq = ev.seq + 1
                valid_prefix = next_offset
                offset = next_offset
            if valid_prefix < len(raw_bytes):
                with open(self._events_log_path, "r+b") as fh:
                    fh.truncate(valid_prefix)
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except OSError:
                        pass

    def emit_event(self, ev: WorldEvent) -> WorldEvent:
        """Record ``ev``. Its time is when it entered the record: the time it carries, held between the record
        before it and now. What an outside stamp says beyond that is content, for the payload to keep."""
        if not isinstance(ev, WorldEvent):
            raise TypeError("ev must be a WorldEvent")
        with self._lock:
            assigned_seq = self._next_seq
            now = self.now()
            assigned_ts = min(max(ev.ts, self._last_ts), now) if ev.ts > 0.0 else now
            explicit_id = ev.event_id.strip()
            if not explicit_id or (ev.seq > 0 and explicit_id == f"ev-{ev.seq:08d}" and ev.seq != assigned_seq):
                assigned_id = f"ev-{assigned_seq:08d}"
            else:
                assigned_id = explicit_id
            if assigned_id in self._events_by_id:
                raise ValueError(f"duplicate event_id {assigned_id!r}")

            committed = replace(ev, seq=assigned_seq, ts=assigned_ts, event_id=assigned_id)
            if self._events_log_path is not None:
                line_bytes = (
                    json.dumps(
                        committed.to_dict(),
                        ensure_ascii=False,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    + "\n"
                ).encode("utf-8")
                lock_path = self._events_log_path.with_name(self._events_log_path.name + ".lock")
                self._events_log_path.parent.mkdir(parents=True, exist_ok=True)
                with file_lock(lock_path), open(self._events_log_path, "ab") as fh:
                    fh.write(line_bytes)
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except OSError:
                        pass

            self._events.append(committed)
            self._events_by_id[committed.event_id] = committed
            self._events_by_seq[committed.seq] = committed
            self._next_seq = assigned_seq + 1
            self._last_ts = assigned_ts
            subscribers = list(self._subscribers)

        for callback in subscribers:
            callback(committed)
        return committed

    def subscribe(self, fn: Callable[[WorldEvent], None]) -> Callable[[], None]:
        if not callable(fn):
            raise TypeError("subscriber must be callable")
        with self._lock:
            self._subscribers.append(fn)

        def unsubscribe() -> None:
            with self._lock:
                if fn in self._subscribers:
                    self._subscribers.remove(fn)

        return unsubscribe

    def events_since(self, seq: int = 0, *, actor_id: str | None = None) -> list[WorldEvent]:
        cursor = max(0, _require_strict_int(seq, "seq"))
        with self._lock:
            out: list[WorldEvent] = []
            for ev in self._events:
                if ev.seq <= cursor:
                    continue
                if actor_id is not None and not can_see(actor_id, ev):
                    continue
                out.append(ev)
            return out

    def get_event(self, event_id_or_seq: str | int) -> WorldEvent | None:
        with self._lock:
            if isinstance(event_id_or_seq, int) and not isinstance(event_id_or_seq, bool):
                return self._events_by_seq.get(event_id_or_seq)
            if isinstance(event_id_or_seq, str):
                return self._events_by_id.get(event_id_or_seq.strip())
            return None

    def causal_chain(self, event_id_or_seq: str | int) -> list[WorldEvent]:
        """Trace ``caused_by`` links back to the earliest persisted ancestor event."""
        with self._lock:
            cur = self.get_event(event_id_or_seq)
            if cur is None:
                return []
            rev_chain: list[WorldEvent] = [cur]
            seen: set[str] = {cur.event_id}
            max_hops = len(self._events_by_id) + 1
            for _ in range(max_hops):
                parent_id = _extract_parent_event_id(cur.caused_by)
                if not parent_id or parent_id in seen:
                    break
                parent = self._events_by_id.get(parent_id)
                if parent is None:
                    break
                seen.add(parent.event_id)
                rev_chain.append(parent)
                cur = parent
            rev_chain.reverse()
            return rev_chain

    def trace_causality(self, event_id_or_seq: str | int) -> list[WorldEvent]:
        """Alias for ``causal_chain`` supporting ancestor tracing by ``event_id`` or ``seq``."""
        return self.causal_chain(event_id_or_seq)

    def root_cause(self, event_id_or_seq: str | int) -> dict[str, Any] | None:
        """Return the ``caused_by`` origin dictionary on the root event of a causal chain."""
        chain = self.causal_chain(event_id_or_seq)
        if not chain or chain[0].caused_by is None:
            return None
        return copy.deepcopy(chain[0].caused_by)


__all__ = [
    "BOOKKEEPING_KINDS",
    "CAUSED_BY_KINDS",
    "LOOKED",
    "SCHEDULE_CREATORS",
    "SUBSTRATE_SCHEMA",
    "USED",
    "WROTE",
    "WROTE_IN",
    "AimsActions",
    "BoundaryViolationError",
    "DeclaresActions",
    "Forgets",
    "SharedSubstrate",
    "WorldEvent",
    "WorldObject",
    "WorldObjectSpec",
    "WorldReceipt",
    "WorldWrite",
    "can_see",
    "declared_place",
    "declared_use",
    "declared_write",
    "follow_ups",
    "is_change",
    "who_did",
    "world_writes",
    "write_follow_up_counts",
    "written_texts",
]

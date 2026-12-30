"""Single-world container, atomic persistence, event-driven execution, and read-only observer hooks."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import threading
from typing import Any, Callable, Literal, Mapping, Sequence

from harness.sdk import atomic_read_text, atomic_write, file_lock

from harness_agent.world.errors import (
    ApprovalRequiredError,
    ContainmentError,
    EventCategoryError,
    IsolationError,
    ObjectNotFoundError,
    PathError,
    PermissionDeniedError,
    ProgramError,
    WorldError,
)
from harness_agent.world.execution import (
    STANDARD_HANDLERS,
    EventCategory,
    EventWaiter,
    ExecutionContext,
    ExecutionReason,
    ExecutionRecord,
    ProgramHandler,
    execute_script,
    validate_event_category,
    validate_script_source,
)
from harness_agent.world.location import (
    canonical_path,
    check_removable,
    children_of,
    distance,
    next_step_location,
    resolve_path,
    validate_containment_tree,
)
from harness_agent.world.object import (
    TOP_LEVEL,
    ObjectContent,
    ObjectSpec,
    ObjectView,
    ProgramSpec,
    WorldObjectRecord,
    normalize_programs,
    validate_json_value,
    validate_object_name,
)
from harness_agent.world.permissions import PermissionPolicy, default_permission_policy
from harness_agent.world.signal_field import SignalFieldEngine
from harness_agent.world.signal_policy import default_signal_field_strategy
from harness_agent.world.signal_types import (
    LOCAL_FIELD_CHANGED_EVENT,
    LocalField,
    SignalFieldStrategy,
    validate_strategy,
)

WORLD_SCHEMA = "v2-world-layer1"
_UNSET = object()


@dataclass(frozen=True)
class BootCall:
    """Initial program execution invoked during World.boot()."""

    target_path: str
    program_name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DispatchResult:
    """Result of dispatching one legal event into the world."""

    event_id: str
    category: EventCategory
    payload: dict[str, Any]
    records: tuple[ExecutionRecord, ...]


class _StagingFrame:
    """Per-execution staging buffer enforcing process-style isolation and atomic commit."""

    def __init__(
        self,
        target_record: WorldObjectRecord,
        *,
        next_object_seq: int,
        next_waiter_seq: int,
    ) -> None:
        self.object_id: str = target_record.object_id
        self.working_self: WorldObjectRecord = target_record.clone()
        self.self_ops: list[tuple[str, Any]] = []
        self.created_objects: dict[str, WorldObjectRecord] = {}
        self.removed_ids: set[str] = set()
        self.added_waiters: dict[str, EventWaiter] = {}
        self.removed_waiter_ids: set[str] = set()
        self.next_object_seq: int = next_object_seq
        self.next_waiter_seq: int = next_waiter_seq


class World:
    """An isolated single-world Layer 1 kernel backed by atomic disk persistence.

    Each World instance manages its own independent object tree, execution log,
    and disk directory with zero cross-world shared state.
    """

    def __init__(
        self,
        world_id: str,
        root_dir: str | Path,
        *,
        handlers: Mapping[str, ProgramHandler] | None = None,
        approval_decider: Callable[[str | None, ObjectView, str, dict[str, Any]], bool] | None = None,
        max_call_depth: int = 64,
        script_max_steps: int = 10_000,
        signal_strategy: SignalFieldStrategy | None = None,
        max_field_cascade_depth: int = 16,
    ) -> None:
        if not isinstance(world_id, str) or not world_id.strip():
            raise WorldError("world_id must be a non-empty string", code="invalid_world_id")
        if max_call_depth < 1:
            raise WorldError("max_call_depth must be >= 1", code="invalid_config")
        if max_field_cascade_depth < 1:
            raise WorldError("max_field_cascade_depth must be >= 1", code="invalid_config")

        resolved_strategy = (
            default_signal_field_strategy()
            if signal_strategy is None
            else validate_strategy(signal_strategy)
        )

        self.world_id: str = world_id
        self.root_dir: Path = Path(root_dir).resolve()
        self._state_dir: Path = self.root_dir / ".world"
        self._state_file: Path = self._state_dir / "world.json"
        self._lock_file: Path = self._state_dir / "world.lock"
        self._exec_log_file: Path = self._state_dir / "executions.jsonl"
        self._event_log_file: Path = self._state_dir / "events.jsonl"

        self._lock = threading.RLock()
        self._handlers: dict[str, ProgramHandler] = dict(STANDARD_HANDLERS)
        if handlers:
            for name, fn in handlers.items():
                self.register_handler(name, fn)
        self._approval_decider = approval_decider
        self._max_call_depth = int(max_call_depth)
        self._script_max_steps = int(script_max_steps)
        self._signal_strategy: SignalFieldStrategy = resolved_strategy
        self._max_field_cascade_depth: int = int(max_field_cascade_depth)
        self._signal_engine: SignalFieldEngine = SignalFieldEngine(resolved_strategy)
        self._field_check_pending: bool = False
        self._draining_local_field: bool = False
        self._field_callback_local = threading.local()

        self._objects: dict[str, WorldObjectRecord] = {}
        self._waiters: dict[str, EventWaiter] = {}
        self._booted: bool = False
        self._state_version: int = 0
        self._next_object_seq: int = 1
        self._next_waiter_seq: int = 1
        self._next_action_seq: int = 1
        self._next_event_seq: int = 1
        self._active_frames_local = threading.local()
        self._all_active_frames: list[_StagingFrame] = []
        self._observer_local = threading.local()

        self._created_hooks: list[Callable[[ObjectView], None]] = []
        self._moved_hooks: list[Callable[[ObjectView, str | None, str | None], None]] = []
        self._mutated_hooks: list[Callable[[ObjectView, ExecutionRecord], None]] = []

        if self._state_file.is_file():
            self._load_from_disk()

    def _thread_frames(self) -> list[_StagingFrame]:
        frames = getattr(self._active_frames_local, "frames", None)
        if frames is None:
            frames = []
            self._active_frames_local.frames = frames
        return frames

    def _is_in_observer(self) -> bool:
        return bool(getattr(self._observer_local, "active", False))

    def _set_in_observer(self, value: bool) -> bool:
        prev = self._is_in_observer()
        self._observer_local.active = value
        return prev

    def _is_in_local_field_callback(self) -> bool:
        return bool(getattr(self._field_callback_local, "active", False))

    def _set_in_local_field_callback(self, value: bool) -> bool:
        prev = self._is_in_local_field_callback()
        self._field_callback_local.active = value
        return prev

    # ------------------------------------------------------------------
    # Handler registry and read-only observer hooks
    # ------------------------------------------------------------------

    def register_handler(self, name: str, handler: ProgramHandler) -> None:
        """Register a reusable Python handler function on this World instance."""
        if not isinstance(name, str) or not name.strip():
            raise ProgramError("Handler name must be a non-empty string", code="invalid_handler")
        if not callable(handler):
            raise ProgramError(f"Handler {name!r} must be callable", code="invalid_handler")
        with self._lock:
            self._handlers[name] = handler

    def on_object_created(self, callback: Callable[[ObjectView], None]) -> Callable[[], None]:
        """Subscribe a read-only observer notified after an object is created."""
        if not callable(callback):
            raise WorldError("Observer callback must be callable", code="invalid_observer")
        self._created_hooks.append(callback)
        return lambda: self._created_hooks.remove(callback) if callback in self._created_hooks else None

    def on_object_moved(
        self,
        callback: Callable[[ObjectView, str | None, str | None], None],
    ) -> Callable[[], None]:
        """Subscribe a read-only observer notified after an object changes current_location."""
        if not callable(callback):
            raise WorldError("Observer callback must be callable", code="invalid_observer")
        self._moved_hooks.append(callback)
        return lambda: self._moved_hooks.remove(callback) if callback in self._moved_hooks else None

    def on_object_mutated(
        self,
        callback: Callable[[ObjectView, ExecutionRecord], None],
    ) -> Callable[[], None]:
        """Subscribe a read-only observer notified after an object is mutated by an action."""
        if not callable(callback):
            raise WorldError("Observer callback must be callable", code="invalid_observer")
        self._mutated_hooks.append(callback)
        return lambda: self._mutated_hooks.remove(callback) if callback in self._mutated_hooks else None

    # ------------------------------------------------------------------
    # Read-only inspection API
    # ------------------------------------------------------------------

    @property
    def booted(self) -> bool:
        with self._lock:
            return self._booted

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    @property
    def signal_strategy(self) -> SignalFieldStrategy:
        return self._signal_strategy

    def observe_local_field(self, object_id: str) -> LocalField:
        """Host/test read-only inspection of the local field at object_id's current_location."""
        with self._lock:
            rec = self._objects.get(object_id)
            if rec is None:
                raise ObjectNotFoundError(f"Object {object_id!r} does not exist")
            return self._signal_engine.local_field_at(rec.content.current_location)

    def observe_field_at(self, location_id: str | None) -> LocalField:
        """Host/test read-only inspection of objective Field(p) at any location vertex p."""
        with self._lock:
            if location_id is not None and location_id not in self._objects:
                raise ObjectNotFoundError(f"Location {location_id!r} does not exist")
            return self._signal_engine.local_field_at(location_id)

    def state_bytes(self) -> bytes:
        """Return canonical UTF-8 JSON bytes representing the exact persisted world state."""
        with self._lock:
            payload = {
                "schema": WORLD_SCHEMA,
                "world_id": self.world_id,
                "booted": self._booted,
                "state_version": self._state_version,
                "next_object_seq": self._next_object_seq,
                "next_waiter_seq": self._next_waiter_seq,
                "objects": {
                    obj_id: self._objects[obj_id].to_dict()
                    for obj_id in sorted(self._objects)
                },
                "waiters": {
                    wid: self._waiters[wid].to_dict()
                    for wid in sorted(self._waiters)
                },
            }
            text = json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
            return text.encode("utf-8")

    def state_digest(self) -> str:
        """Return SHA-256 hex digest of canonical world state bytes."""
        return hashlib.sha256(self.state_bytes()).hexdigest()

    def list_objects(self) -> tuple[ObjectView, ...]:
        with self._lock:
            views = [
                rec.to_view(path=canonical_path(self._objects, rec.object_id))
                for rec in self._objects.values()
            ]
            views.sort(key=lambda view: view.path)
            return tuple(views)

    def get_object(self, object_id: str) -> ObjectView:
        with self._lock:
            rec = self._objects.get(object_id)
            if rec is None:
                raise ObjectNotFoundError(f"Object {object_id!r} does not exist")
            return rec.to_view(path=canonical_path(self._objects, object_id))

    def get_object_by_path(self, path: str, *, from_location: str | None = None) -> ObjectView:
        with self._lock:
            obj_id = resolve_path(self._objects, path, from_location=from_location)
            if obj_id is None:
                raise PathError("Top level '/' is a location, not an object")
            return self.get_object(obj_id)

    def resolve_path(self, path: str, *, from_location: str | None = None) -> str | None:
        with self._lock:
            return resolve_path(self._objects, path, from_location=from_location)

    def canonical_path(self, object_id: str | None) -> str:
        with self._lock:
            return canonical_path(self._objects, object_id)

    def current_location_of(self, object_id: str) -> str | None:
        with self._lock:
            rec = self._objects.get(object_id)
            if rec is None:
                raise ObjectNotFoundError(f"Object {object_id!r} does not exist")
            return rec.content.current_location

    def adjacent_objects(self, location_id: str | None) -> tuple[ObjectView, ...]:
        with self._lock:
            return tuple(
                rec.to_view(path=canonical_path(self._objects, rec.object_id))
                for rec in children_of(self._objects, location_id)
            )

    def distance(self, from_loc: str | None, to_loc: str | None) -> int:
        with self._lock:
            return distance(self._objects, from_loc, to_loc)

    def distance_by_path(self, from_path: str, to_path: str) -> int:
        with self._lock:
            src = resolve_path(self._objects, from_path)
            dst = resolve_path(self._objects, to_path)
            return distance(self._objects, src, dst)

    def list_programs(self, object_id: str) -> tuple[str, ...]:
        with self._lock:
            rec = self._objects.get(object_id)
            if rec is None:
                raise ObjectNotFoundError(f"Object {object_id!r} does not exist")
            return tuple(sorted(rec.content.programs.keys()))

    def list_waiters(self, object_id: str | None = None) -> tuple[EventWaiter, ...]:
        with self._lock:
            waiters = [
                w for w in self._waiters.values()
                if object_id is None or w.object_id == object_id
            ]
            waiters.sort(key=lambda w: w.waiter_id)
            return tuple(waiters)

    def execution_records(self) -> tuple[ExecutionRecord, ...]:
        with self._lock:
            if not self._exec_log_file.is_file():
                return ()
            records: list[ExecutionRecord] = []
            with file_lock(self._lock_file):
                raw_text = atomic_read_text(self._exec_log_file)
            for line in raw_text.splitlines():
                line = line.strip()
                if not line:
                    continue
                records.append(ExecutionRecord.from_dict(json.loads(line)))
            return tuple(records)

    def event_records(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            if not self._event_log_file.is_file():
                return ()
            events: list[dict[str, Any]] = []
            with file_lock(self._lock_file):
                raw_text = atomic_read_text(self._event_log_file)
            for line in raw_text.splitlines():
                line = line.strip()
                if not line:
                    continue
                events.append(json.loads(line))
            return tuple(events)

    # ------------------------------------------------------------------
    # Boot & Event-driven execution (rules 3.2, 3.5)
    # ------------------------------------------------------------------

    def boot(
        self,
        initial_objects: Sequence[ObjectSpec],
        *,
        boot_calls: Sequence[BootCall | tuple[Any, ...]] = (),
    ) -> tuple[ExecutionRecord, ...]:
        """Initialize the world once with initial_objects and execute boot_calls."""
        with self._lock:
            if self._is_in_observer():
                raise IsolationError("Read-only observers cannot mutate world state")
            if self._booted:
                raise WorldError("World has already been booted", code="already_booted")

            objects: dict[str, WorldObjectRecord] = {}
            pending_link_paths: list[tuple[str, str]] = []
            next_obj_seq = self._next_object_seq

            for spec in initial_objects:
                if not isinstance(spec, ObjectSpec):
                    raise WorldError("initial_objects entries must be ObjectSpec instances", code="invalid_boot")
                name = validate_object_name(spec.name)
                if spec.parent is None or spec.parent == TOP_LEVEL:
                    parent_id: str | None = None
                elif spec.parent in objects:
                    parent_id = spec.parent
                else:
                    parent_id = resolve_path(objects, spec.parent)

                if spec.object_id is not None:
                    if not isinstance(spec.object_id, str) or not spec.object_id:
                        raise WorldError("ObjectSpec.object_id must be a non-empty string", code="invalid_boot")
                    if spec.object_id in objects:
                        raise ContainmentError(f"Duplicate object_id in boot: {spec.object_id!r}")
                    obj_id = spec.object_id
                else:
                    while True:
                        candidate_id = f"obj_{next_obj_seq:06x}"
                        next_obj_seq += 1
                        if candidate_id not in objects:
                            obj_id = candidate_id
                            break

                programs = normalize_programs(spec.programs)
                self._validate_program_specs(programs.values())

                data_clean = validate_json_value(spec.data, field_path=f"{name}.data")
                if not isinstance(data_clean, dict):
                    raise WorldError(f"Initial data for {name!r} must be a dict", code="invalid_data")

                policy = PermissionPolicy.from_dict(spec.permissions) if spec.permissions is not None else default_permission_policy()
                if spec.link_target is not None and spec.link_target_path is not None:
                    raise WorldError(
                        f"ObjectSpec {name!r} cannot specify both link_target and link_target_path",
                        code="invalid_boot",
                    )

                # Rule 4.3: Initial current_location equals the containing object (or top level).
                record = WorldObjectRecord(
                    object_id=obj_id,
                    name=name,
                    parent_id=parent_id,
                    content=ObjectContent(
                        current_location=parent_id,
                        link_target=spec.link_target,
                        programs=programs,
                        permissions=policy,
                        data=data_clean,
                    ),
                )
                objects[obj_id] = record
                if spec.link_target_path is not None:
                    pending_link_paths.append((obj_id, spec.link_target_path))

            for obj_id, target_path in pending_link_paths:
                resolved = resolve_path(objects, target_path)
                if resolved is None:
                    raise PathError(f"Link target path {target_path!r} must resolve to an object")
                objects[obj_id].content.link_target = resolved

            for rec in objects.values():
                if rec.content.link_target is not None and rec.content.link_target not in objects:
                    raise ObjectNotFoundError(
                        f"Link target {rec.content.link_target!r} on {rec.name!r} does not exist"
                    )

            validate_containment_tree(objects)
            normalized_calls = [self._normalize_boot_call(entry) for entry in boot_calls]

            self._objects = objects
            self._waiters = {}
            self._next_object_seq = next_obj_seq
            self._booted = True
            self._state_version = 0
            self._signal_engine.rebuild(self._objects, waiters=self._waiters)
            self._field_check_pending = False
            self._persist_state_unlocked()

            initial_views = [
                rec.to_view(path=canonical_path(self._objects, rec.object_id))
                for rec in self._objects.values()
            ]

        for view in initial_views:
            self._notify_created(view)

        records: list[ExecutionRecord] = []
        for call_spec in normalized_calls:
            with self._lock:
                target_id = resolve_path(self._objects, call_spec.target_path)
            if target_id is None:
                raise PathError(f"Boot call target {call_spec.target_path!r} is not an object")
            rec, exc = self._execute_action(
                target_id=target_id,
                program_name=call_spec.program_name,
                args=call_spec.args,
                reason="boot",
                cause_id="boot",
                event_category=None,
                caller_id=None,
                depth=0,
            )
            records.append(rec)
            if exc is not None:
                raise exc
        return tuple(records)

    def dispatch_event(
        self,
        category: EventCategory,
        payload: dict[str, Any] | None = None,
        *,
        target_location: Any = _UNSET,
        event_id: str | None = None,
        raise_on_error: bool = False,
    ) -> DispatchResult:
        """Deliver one legal event into the world and run all matching waiters."""
        with self._lock:
            if self._is_in_observer():
                raise IsolationError("Read-only observers cannot dispatch events")
            if not self._booted:
                raise WorldError("World has not been booted", code="not_booted")

            valid_cat = validate_event_category(category)
            clean_payload: dict[str, Any] = {}
            if payload is not None:
                if not isinstance(payload, dict):
                    raise WorldError("Event payload must be a dict", code="invalid_event")
                clean_payload = validate_json_value(payload, field_path="event.payload")

            has_target_loc = target_location is not _UNSET
            if valid_cat == "signal" and not has_target_loc:
                raise EventCategoryError("Signal events require an explicit target_location (object_id or None)")
            if has_target_loc and target_location is not None:
                if not isinstance(target_location, str) or target_location not in self._objects:
                    raise ObjectNotFoundError(f"Event target_location {target_location!r} does not exist")

            seq = self._next_event_seq
            self._next_event_seq += 1
            evt_id = event_id if event_id is not None else f"evt_{seq}"

            self._append_event_record_unlocked(
                {
                    "seq": seq,
                    "event_id": evt_id,
                    "category": valid_cat,
                    "target_location": None if not has_target_loc else target_location,
                    "has_target_location": has_target_loc,
                    "payload": copy.deepcopy(clean_payload),
                }
            )

            event_type = clean_payload.get("type")
            matching = []
            for waiter in sorted(self._waiters.values(), key=lambda w: w.waiter_id):
                if waiter.category != valid_cat:
                    continue
                if waiter.event_type is not None and waiter.event_type != event_type:
                    continue
                obj = self._objects.get(waiter.object_id)
                if obj is None:
                    continue
                if has_target_loc and obj.content.current_location != target_location:
                    continue
                matching.append(waiter)

        records: list[ExecutionRecord] = []
        for waiter in matching:
            with self._lock:
                if waiter.object_id not in self._objects:
                    continue
            event_args: dict[str, Any] = {
                "event_id": evt_id,
                "category": valid_cat,
                "payload": copy.deepcopy(clean_payload),
            }
            if has_target_loc:
                event_args["target_location"] = target_location
            rec, exc = self._execute_action(
                target_id=waiter.object_id,
                program_name=waiter.program_name,
                args=event_args,
                reason="event",
                cause_id=evt_id,
                event_category=valid_cat,
                caller_id=None,
                depth=0,
            )
            records.append(rec)
            if exc is not None and raise_on_error:
                raise exc

        return DispatchResult(
            event_id=evt_id,
            category=valid_cat,
            payload=copy.deepcopy(clean_payload),
            records=tuple(records),
        )

    # ------------------------------------------------------------------
    # Internal execution engine (rules 3.1, 3.2, 3.3, 3.5, 3.6)
    # ------------------------------------------------------------------

    def _normalize_boot_call(self, entry: BootCall | tuple[Any, ...]) -> BootCall:
        if isinstance(entry, BootCall):
            return entry
        if isinstance(entry, tuple) and len(entry) in (2, 3):
            target_path = entry[0]
            program_name = entry[1]
            args = entry[2] if len(entry) == 3 and entry[2] is not None else {}
            if not isinstance(args, dict):
                raise WorldError("Boot call args must be a dict", code="invalid_boot")
            return BootCall(target_path=target_path, program_name=program_name, args=validate_json_value(args))
        raise WorldError(f"Unsupported boot_call entry: {entry!r}", code="invalid_boot")

    def _validate_program_specs(self, specs: Any) -> None:
        for spec in specs:
            if spec.mode == "script":
                validate_script_source(spec.source or "")

    def _evaluate_permission_unlocked(
        self,
        *,
        operation: str,
        target: WorldObjectRecord,
        caller_id: str | None,
        program_name: str,
        args: dict[str, Any],
    ) -> None:
        if caller_id is None:
            return
        caller_path = canonical_path(self._objects, caller_id) if caller_id in self._objects else None
        decision = target.content.permissions.evaluate(
            operation=operation,  # type: ignore[arg-type]
            target_id=target.object_id,
            caller_id=caller_id,
            caller_path=caller_path,
            program_name=program_name,
        )
        if decision == "allow":
            return
        if decision == "require_approval":
            if self._approval_decider is not None:
                target_view = target.to_view(path=canonical_path(self._objects, target.object_id))
                approved = bool(self._approval_decider(caller_id, target_view, program_name, copy.deepcopy(args)))
                if approved:
                    return
            raise ApprovalRequiredError(
                f"Object {canonical_path(self._objects, target.object_id)!r} requires approval for "
                f"{operation} {program_name!r} by {caller_id!r}",
                caller_id=caller_id,
                target_id=target.object_id,
                program_name=program_name,
                operation=operation,
            )
        raise PermissionDeniedError(
            f"Object {canonical_path(self._objects, target.object_id)!r} denied "
            f"{operation} {program_name!r} by {caller_id!r}",
            caller_id=caller_id,
            target_id=target.object_id,
            program_name=program_name,
            decision="deny",
            operation=operation,
        )

    def _execute_action(
        self,
        *,
        target_id: str,
        program_name: str,
        args: dict[str, Any],
        reason: ExecutionReason,
        cause_id: str | None,
        event_category: EventCategory | None,
        caller_id: str | None,
        depth: int,
    ) -> tuple[ExecutionRecord, Exception | None]:
        with self._lock:
            seq = self._next_action_seq
            self._next_action_seq += 1
            action_id = f"act_{seq}"

            target = self._objects.get(target_id)
            if target is None:
                err = ObjectNotFoundError(f"Target object {target_id!r} does not exist")
                rec = self._record_failure_unlocked(
                    seq=seq,
                    action_id=action_id,
                    reason=reason,
                    cause_id=cause_id,
                    event_category=event_category,
                    caller_id=caller_id,
                    target_id=target_id,
                    target_path="<missing>",
                    program_name=program_name,
                    args=args,
                    status="failed",
                    error=err,
                )
                return rec, err

            target_path = canonical_path(self._objects, target_id)

            if depth > self._max_call_depth:
                err = ProgramError(
                    f"Maximum call depth ({self._max_call_depth}) exceeded calling {target_path}:{program_name}",
                    code="max_call_depth",
                )
                rec = self._record_failure_unlocked(
                    seq=seq,
                    action_id=action_id,
                    reason=reason,
                    cause_id=cause_id,
                    event_category=event_category,
                    caller_id=caller_id,
                    target_id=target_id,
                    target_path=target_path,
                    program_name=program_name,
                    args=args,
                    status="failed",
                    error=err,
                )
                return rec, err

            # Permission check for cross-object calls (rule 3.6).
            try:
                self._evaluate_permission_unlocked(
                    operation="execute",
                    target=target,
                    caller_id=caller_id,
                    program_name=program_name,
                    args=args,
                )
            except PermissionDeniedError as exc:
                rec = self._record_failure_unlocked(
                    seq=seq,
                    action_id=action_id,
                    reason=reason,
                    cause_id=cause_id,
                    event_category=event_category,
                    caller_id=caller_id,
                    target_id=target_id,
                    target_path=target_path,
                    program_name=program_name,
                    args=args,
                    status="denied",
                    error=exc,
                )
                return rec, exc

            spec = target.content.programs.get(program_name)
            if spec is None:
                err = ProgramError(
                    f"Object {target_path!r} has no program named {program_name!r}",
                    code="program_not_found",
                )
                rec = self._record_failure_unlocked(
                    seq=seq,
                    action_id=action_id,
                    reason=reason,
                    cause_id=cause_id,
                    event_category=event_category,
                    caller_id=caller_id,
                    target_id=target_id,
                    target_path=target_path,
                    program_name=program_name,
                    args=args,
                    status="failed",
                    error=err,
                )
                return rec, err

            handler: ProgramHandler | None = None
            if spec.mode == "handler":
                handler_name = spec.handler or ""
                handler = self._handlers.get(handler_name)
                if handler is None:
                    err = ProgramError(
                        f"Handler {handler_name!r} for program {program_name!r} is not registered",
                        code="handler_not_found",
                    )
                    rec = self._record_failure_unlocked(
                        seq=seq,
                        action_id=action_id,
                        reason=reason,
                        cause_id=cause_id,
                        event_category=event_category,
                        caller_id=caller_id,
                        target_id=target_id,
                        target_path=target_path,
                        program_name=program_name,
                        args=args,
                        status="failed",
                        error=err,
                    )
                    return rec, err

            frame = _StagingFrame(
                target,
                next_object_seq=self._next_object_seq,
                next_waiter_seq=self._next_waiter_seq,
            )
            ctx = self._build_context(
                frame=frame,
                action_id=action_id,
                reason=reason,
                caller_id=caller_id,
                depth=depth,
            )
            self._all_active_frames.append(frame)
            self._thread_frames().append(frame)

        created_views: list[ObjectView] = []
        moved_info: tuple[ObjectView, str | None, str | None] | None = None
        mutated_views: list[ObjectView] = []
        error_return: tuple[ExecutionRecord, Exception] | None = None
        try:
            # Release self._lock while running program bodies so concurrent executions can progress (rule 3.5).
            try:
                if spec.mode == "script":
                    raw_result = execute_script(
                        spec.source or "",
                        ctx,
                        copy.deepcopy(args),
                        max_steps=self._script_max_steps,
                    )
                else:
                    assert handler is not None
                    raw_result = handler(ctx, copy.deepcopy(args))
                clean_result = validate_json_value(raw_result, field_path="result")
            except Exception as exc:
                ctx._deactivate()
                wrapped = exc if isinstance(exc, WorldError) else ProgramError(
                    f"Program {target_path}:{program_name} raised {type(exc).__name__}: {exc}",
                    code="program_runtime_error",
                )
                with self._lock:
                    rec = self._record_failure_unlocked(
                        seq=seq,
                        action_id=action_id,
                        reason=reason,
                        cause_id=cause_id,
                        event_category=event_category,
                        caller_id=caller_id,
                        target_id=target_id,
                        target_path=target_path,
                        program_name=program_name,
                        args=args,
                        status="failed",
                        error=wrapped,
                    )
                error_return = (rec, wrapped)
            finally:
                ctx._deactivate()

            if error_return is None:
                # Commit staged mutations atomically under self._lock.
                with self._lock:
                    try:
                        rec, created_views, moved_info, mutated_views = self._commit_frame_unlocked(
                            frame=frame,
                            seq=seq,
                            action_id=action_id,
                            reason=reason,
                            cause_id=cause_id,
                            event_category=event_category,
                            caller_id=caller_id,
                            target_path=target_path,
                            program_name=program_name,
                            args=args,
                            result=clean_result,
                        )
                    except Exception as exc:
                        wrapped = exc if isinstance(exc, WorldError) else WorldError(str(exc), code="commit_failed")
                        rec = self._record_failure_unlocked(
                            seq=seq,
                            action_id=action_id,
                            reason=reason,
                            cause_id=cause_id,
                            event_category=event_category,
                            caller_id=caller_id,
                            target_id=target_id,
                            target_path=target_path,
                            program_name=program_name,
                            args=args,
                            status="failed",
                            error=wrapped,
                        )
                        error_return = (rec, wrapped)
        finally:
            with self._lock:
                if frame in self._all_active_frames:
                    self._all_active_frames.remove(frame)
            thread_frames = self._thread_frames()
            if thread_frames and thread_frames[-1] is frame:
                thread_frames.pop()
            elif frame in thread_frames:
                thread_frames.remove(frame)

        if error_return is not None:
            if depth == 0 and not self._is_in_local_field_callback():
                self._drain_local_field_notifications()
            return error_return

        # Notify read-only observers outside self._lock after atomic commit.
        for view in created_views:
            self._notify_created(view)
        if moved_info is not None:
            self._notify_moved(*moved_info)
        for view in mutated_views:
            self._notify_mutated(view, rec)

        # Drain edge-triggered local-field notifications iteratively outside self._lock.
        if depth == 0 and not self._is_in_local_field_callback():
            self._drain_local_field_notifications()

        return rec, None

    def _build_context(
        self,
        *,
        frame: _StagingFrame,
        action_id: str,
        reason: ExecutionReason,
        caller_id: str | None,
        depth: int,
    ) -> ExecutionContext:
        def effective_objects_unlocked() -> dict[str, WorldObjectRecord]:
            merged: dict[str, WorldObjectRecord] = {
                obj_id: rec
                for obj_id, rec in self._objects.items()
                if obj_id not in frame.removed_ids
            }
            merged.update(frame.created_objects)
            merged[frame.object_id] = frame.working_self
            return merged

        def effective_waiters_unlocked() -> dict[str, EventWaiter]:
            merged = {
                wid: w
                for wid, w in self._waiters.items()
                if wid not in frame.removed_waiter_ids and w.object_id not in frame.removed_ids
            }
            merged.update(frame.added_waiters)
            return merged

        def _alloc_object_id_unlocked() -> str:
            existing = set(self._objects)
            seq = self._next_object_seq
            for active in self._all_active_frames:
                existing.update(active.created_objects.keys())
                if active.next_object_seq > seq:
                    seq = active.next_object_seq
            while True:
                candidate = f"obj_{seq:06x}"
                seq += 1
                if candidate not in existing:
                    frame.next_object_seq = seq
                    return candidate

        def _alloc_waiter_id_unlocked() -> str:
            existing = set(self._waiters)
            seq = self._next_waiter_seq
            for active in self._all_active_frames:
                existing.update(active.added_waiters.keys())
                if active.next_waiter_seq > seq:
                    seq = active.next_waiter_seq
            while True:
                candidate = f"wait_{seq:06x}"
                seq += 1
                if candidate not in existing:
                    frame.next_waiter_seq = seq
                    return candidate

        def _current_location() -> str | None:
            return frame.working_self.content.current_location

        def _canonical_path(obj_id: str | None) -> str:
            with self._lock:
                return canonical_path(effective_objects_unlocked(), obj_id)

        def _resolve_path(path: str) -> str | None:
            with self._lock:
                return resolve_path(effective_objects_unlocked(), path, from_location=_current_location())

        def _read_self() -> ObjectView:
            with self._lock:
                objs = effective_objects_unlocked()
                return frame.working_self.to_view(path=canonical_path(objs, frame.object_id))

        def _read_data(key: str, default: Any = None) -> Any:
            if key not in frame.working_self.content.data:
                return copy.deepcopy(default)
            return copy.deepcopy(frame.working_self.content.data[key])

        def _read_object(path: str) -> ObjectView:
            with self._lock:
                objs = effective_objects_unlocked()
                target_id = resolve_path(objs, path, from_location=_current_location())
                if target_id is None:
                    raise PathError("Top level '/' is a location, not an object")
                target = objs[target_id]
                self._evaluate_permission_unlocked(
                    operation="read",
                    target=target,
                    caller_id=frame.object_id,
                    program_name="*",
                    args={},
                )
                return target.to_view(path=canonical_path(objs, target_id))

        def _list_adjacent() -> tuple[ObjectView, ...]:
            with self._lock:
                objs = effective_objects_unlocked()
                loc = _current_location()
                return tuple(
                    rec.to_view(path=canonical_path(objs, rec.object_id))
                    for rec in children_of(objs, loc)
                )

        def _distance(from_path: str | None = None, to_path: str | None = None) -> int:
            with self._lock:
                objs = effective_objects_unlocked()
                if to_path is None:
                    raise PathError("distance() requires to_path")
                src = _current_location() if from_path is None else resolve_path(objs, from_path, from_location=_current_location())
                dst = resolve_path(objs, to_path, from_location=_current_location())
                return distance(objs, src, dst)

        def _list_programs(path: str | None = None) -> tuple[str, ...]:
            if path is None:
                return tuple(sorted(frame.working_self.content.programs.keys()))
            view = _read_object(path)
            return tuple(sorted(view.programs.keys()))

        def _write_data(key: str, value: Any) -> None:
            frame.working_self.content.data[key] = copy.deepcopy(value)
            frame.self_ops.append(("write_data", (key, copy.deepcopy(value))))

        def _delete_data(key: str) -> bool:
            existed = key in frame.working_self.content.data
            if existed:
                del frame.working_self.content.data[key]
                frame.self_ops.append(("delete_data", key))
            return existed

        def _move_step(target: str) -> str | None:
            with self._lock:
                objs = effective_objects_unlocked()
                new_loc = next_step_location(objs, frame.working_self.content.current_location, target)
            frame.working_self.content.current_location = new_loc
            frame.self_ops.append(("move_step", target))
            return new_loc

        def _set_link_target(target_id: str | None) -> None:
            if target_id is not None:
                with self._lock:
                    objs = effective_objects_unlocked()
                    if not isinstance(target_id, str) or target_id not in objs:
                        raise ObjectNotFoundError(f"Link target {target_id!r} does not exist")
            frame.working_self.content.link_target = target_id
            frame.self_ops.append(("set_link_target", target_id))

        def _define_program(spec: ProgramSpec) -> None:
            frame.working_self.content.programs[spec.name] = spec
            frame.self_ops.append(("define_program", spec))

        def _remove_program(name: str) -> bool:
            existed = name in frame.working_self.content.programs
            if existed:
                del frame.working_self.content.programs[name]
                frame.self_ops.append(("remove_program", name))
            return existed

        def _set_permissions(policy: PermissionPolicy) -> None:
            frame.working_self.content.permissions = policy
            frame.self_ops.append(("set_permissions", policy))

        def _create_object(
            *,
            parent_id: str | None,
            name: str,
            data: dict[str, Any] | None,
            programs: Any,
            permissions: Any,
            link_target: str | None,
        ) -> str:
            valid_name = validate_object_name(name)
            norm_programs = normalize_programs(programs)
            self._validate_program_specs(norm_programs.values())

            clean_data: dict[str, Any] = {}
            if data is not None:
                clean = validate_json_value(data, field_path=f"{valid_name}.data")
                if not isinstance(clean, dict):
                    raise WorldError("Object data must be a dict", code="invalid_data")
                clean_data = clean

            policy = PermissionPolicy.from_dict(permissions) if permissions is not None else default_permission_policy()
            with self._lock:
                objs = effective_objects_unlocked()
                for existing in objs.values():
                    if existing.parent_id == parent_id and existing.name == valid_name:
                        raise ContainmentError(
                            f"Object {valid_name!r} already exists under {canonical_path(objs, parent_id)!r}"
                        )
                if link_target is not None:
                    if not isinstance(link_target, str) or link_target not in objs:
                        raise ObjectNotFoundError(f"Link target {link_target!r} does not exist")

                new_id = _alloc_object_id_unlocked()
                # Rule 4.3: newly created object starts at its containing object (or top level).
                new_record = WorldObjectRecord(
                    object_id=new_id,
                    name=valid_name,
                    parent_id=parent_id,
                    content=ObjectContent(
                        current_location=parent_id,
                        link_target=link_target,
                        programs=norm_programs,
                        permissions=policy,
                        data=clean_data,
                    ),
                )
                frame.created_objects[new_id] = new_record
                return new_id

        def _create_child(
            name: str,
            *,
            data: dict[str, Any] | None = None,
            programs: Any = None,
            permissions: Any = None,
            link_target: str | None = None,
        ) -> str:
            return _create_object(
                parent_id=frame.object_id,
                name=name,
                data=data,
                programs=programs,
                permissions=permissions,
                link_target=link_target,
            )

        def _create_top_level(
            name: str,
            *,
            data: dict[str, Any] | None = None,
            programs: Any = None,
            permissions: Any = None,
            link_target: str | None = None,
        ) -> str:
            return _create_object(
                parent_id=None,
                name=name,
                data=data,
                programs=programs,
                permissions=permissions,
                link_target=link_target,
            )

        def _remove_child(target: str) -> tuple[str, ...]:
            with self._lock:
                objs = effective_objects_unlocked()
                child_match: WorldObjectRecord | None = None
                for rec in children_of(objs, frame.object_id):
                    if rec.name == target or rec.object_id == target:
                        child_match = rec
                        break
                if child_match is None:
                    raise ObjectNotFoundError(
                        f"Direct child {target!r} not found under {canonical_path(objs, frame.object_id)!r}"
                    )
                to_remove = check_removable(objs, child_match.object_id)
                for rid in to_remove:
                    if rid in frame.created_objects:
                        del frame.created_objects[rid]
                    else:
                        frame.removed_ids.add(rid)
                return tuple(sorted(to_remove))

        def _register_wait(
            category: EventCategory,
            program_name: str,
            *,
            event_type: str | None = None,
        ) -> str:
            valid_cat = validate_event_category(category)
            if program_name not in frame.working_self.content.programs:
                raise ProgramError(
                    f"Cannot wait with undefined program {program_name!r}",
                    code="program_not_found",
                )
            with self._lock:
                wid = _alloc_waiter_id_unlocked()
                waiter = EventWaiter(
                    waiter_id=wid,
                    object_id=frame.object_id,
                    program_name=program_name,
                    category=valid_cat,
                    event_type=event_type,
                )
                frame.added_waiters[wid] = waiter
                return wid

        def _unregister_wait(waiter_id: str) -> bool:
            with self._lock:
                waiters = effective_waiters_unlocked()
                existing = waiters.get(waiter_id)
                if existing is None:
                    return False
                if existing.object_id != frame.object_id:
                    raise IsolationError(
                        f"Object {frame.object_id!r} cannot unregister waiter {waiter_id!r} belonging to "
                        f"{existing.object_id!r}"
                    )
                if waiter_id in frame.added_waiters:
                    del frame.added_waiters[waiter_id]
                else:
                    frame.removed_waiter_ids.add(waiter_id)
                return True

        def _observe_local_field() -> LocalField:
            with self._lock:
                loc = _current_location()
                has_staged = bool(frame.self_ops or frame.created_objects or frame.removed_ids)
                if not has_staged:
                    return self._signal_engine.local_field_at(loc)
                objs = effective_objects_unlocked()
                return SignalFieldEngine.compute_local_field_snapshot(
                    self._signal_strategy,
                    objs,
                    loc,
                )

        def _watch_local_field(program_name: str) -> str:
            return _register_wait("signal", program_name, event_type=LOCAL_FIELD_CHANGED_EVENT)

        def _unwatch_local_field(waiter_id: str) -> bool:
            return _unregister_wait(waiter_id)

        def _call(path: str, program_name: str, call_args: dict[str, Any]) -> Any:
            with self._lock:
                target_id = resolve_path(
                    effective_objects_unlocked(),
                    path,
                    from_location=_current_location(),
                )
                if target_id is None:
                    raise PathError(f"Path {path!r} resolves to top level '/', which has no programs")
                if target_id not in self._objects:
                    raise IsolationError(
                        f"Target object {path!r} has not committed yet and cannot be called within the same action"
                    )
            rec, exc = self._execute_action(
                target_id=target_id,
                program_name=program_name,
                args=call_args,
                reason="call",
                cause_id=action_id,
                event_category=None,
                caller_id=frame.object_id,
                depth=depth + 1,
            )
            if exc is not None:
                raise exc
            return copy.deepcopy(rec.result)

        return ExecutionContext(
            object_id=frame.object_id,
            action_id=action_id,
            reason=reason,
            caller_id=caller_id,
            callbacks={
                "current_location": _current_location,
                "canonical_path": _canonical_path,
                "resolve_path": _resolve_path,
                "read_self": _read_self,
                "read_data": _read_data,
                "read_object": _read_object,
                "list_adjacent": _list_adjacent,
                "distance": _distance,
                "list_programs": _list_programs,
                "write_data": _write_data,
                "delete_data": _delete_data,
                "move_step": _move_step,
                "set_link_target": _set_link_target,
                "define_program": _define_program,
                "remove_program": _remove_program,
                "set_permissions": _set_permissions,
                "create_child": _create_child,
                "remove_child": _remove_child,
                "create_top_level": _create_top_level,
                "register_wait": _register_wait,
                "unregister_wait": _unregister_wait,
                "observe_local_field": _observe_local_field,
                "watch_local_field": _watch_local_field,
                "unwatch_local_field": _unwatch_local_field,
                "call": _call,
            },
        )

    def _commit_frame_unlocked(
        self,
        *,
        frame: _StagingFrame,
        seq: int,
        action_id: str,
        reason: ExecutionReason,
        cause_id: str | None,
        event_category: EventCategory | None,
        caller_id: str | None,
        target_path: str,
        program_name: str,
        args: dict[str, Any],
        result: Any,
    ) -> tuple[
        ExecutionRecord,
        list[ObjectView],
        tuple[ObjectView, str | None, str | None] | None,
        list[ObjectView],
    ]:
        v_before = self._state_version
        has_work = bool(
            frame.self_ops
            or frame.created_objects
            or frame.removed_ids
            or frame.added_waiters
            or frame.removed_waiter_ids
        )
        if not has_work:
            rec = ExecutionRecord(
                seq=seq,
                action_id=action_id,
                reason=reason,
                cause_id=cause_id,
                event_category=event_category,
                caller_id=caller_id,
                target_id=frame.object_id,
                target_path=target_path,
                program_name=program_name,
                args=copy.deepcopy(args),
                status="ok",
                result=copy.deepcopy(result),
                error=None,
                mutated_object_ids=(),
                state_version_before=v_before,
                state_version_after=v_before,
            )
            self._append_execution_record_unlocked(rec)
            return rec, [], None, []

        candidate_objects: dict[str, WorldObjectRecord] = dict(self._objects)
        if frame.object_id not in candidate_objects:
            raise ObjectNotFoundError(f"Target object {frame.object_id!r} was removed before commit")

        old_self = self._objects[frame.object_id]
        old_self_dict = old_self.to_dict()
        old_location = old_self.content.current_location
        old_link_target = old_self.content.link_target

        new_self = old_self.clone()
        candidate_objects[frame.object_id] = new_self

        # Add newly created objects first so self_ops referencing them stay valid.
        for new_id, new_rec in frame.created_objects.items():
            if new_id in candidate_objects:
                raise ContainmentError(f"Object id collision on commit: {new_id!r}")
            candidate_objects[new_id] = new_rec.clone()

        # Replay self operations onto the latest self record.
        for op_name, op_arg in frame.self_ops:
            if op_name == "write_data":
                k, v = op_arg
                new_self.content.data[k] = copy.deepcopy(v)
            elif op_name == "delete_data":
                new_self.content.data.pop(op_arg, None)
            elif op_name == "move_step":
                new_loc = next_step_location(candidate_objects, new_self.content.current_location, op_arg)
                new_self.content.current_location = new_loc
            elif op_name == "set_link_target":
                if op_arg is not None and op_arg not in candidate_objects:
                    raise ObjectNotFoundError(f"Link target {op_arg!r} does not exist")
                new_self.content.link_target = op_arg
            elif op_name == "define_program":
                new_self.content.programs[op_arg.name] = op_arg
            elif op_name == "remove_program":
                new_self.content.programs.pop(op_arg, None)
            elif op_name == "set_permissions":
                new_self.content.permissions = op_arg

        # Re-verify and apply child removals.
        actually_removed: set[str] = set()
        if frame.removed_ids:
            # Find top-level roots of removed_ids to re-check removability cleanly.
            roots = [
                rid for rid in frame.removed_ids
                if rid in candidate_objects and candidate_objects[rid].parent_id not in frame.removed_ids
            ]
            for root_id in roots:
                actually_removed.update(check_removable(candidate_objects, root_id))
            for rid in actually_removed:
                candidate_objects.pop(rid, None)

        validate_containment_tree(candidate_objects)

        # Build candidate waiters.
        candidate_waiters: dict[str, EventWaiter] = {
            wid: w
            for wid, w in self._waiters.items()
            if wid not in frame.removed_waiter_ids and w.object_id not in actually_removed
        }
        for wid, w in frame.added_waiters.items():
            if w.object_id in candidate_objects:
                candidate_waiters[wid] = w

        mutated_ids: set[str] = set()
        self_changed = new_self.to_dict() != old_self_dict
        if self_changed:
            new_self.revision = old_self.revision + 1
        waiters_changed = candidate_waiters != self._waiters
        if self_changed or waiters_changed:
            mutated_ids.add(frame.object_id)
        mutated_ids.update(frame.created_objects.keys())
        mutated_ids.update(actually_removed)

        if not mutated_ids:
            rec = ExecutionRecord(
                seq=seq,
                action_id=action_id,
                reason=reason,
                cause_id=cause_id,
                event_category=event_category,
                caller_id=caller_id,
                target_id=frame.object_id,
                target_path=target_path,
                program_name=program_name,
                args=copy.deepcopy(args),
                status="ok",
                result=copy.deepcopy(result),
                error=None,
                mutated_object_ids=(),
                state_version_before=v_before,
                state_version_after=v_before,
            )
            self._append_execution_record_unlocked(rec)
            return rec, [], None, []

        moved_ids = {frame.object_id} if new_self.content.current_location != old_location else set()
        link_changed = new_self.content.link_target != old_link_target
        removed_parent_ids = {
            self._objects[rid].parent_id for rid in actually_removed if rid in self._objects
        }
        added_local_waiters = [
            w
            for w in frame.added_waiters.values()
            if w.category == "signal"
            and w.event_type == LOCAL_FIELD_CHANGED_EVENT
            and w.waiter_id in candidate_waiters
        ]
        removed_waiter_ids = [wid for wid in self._waiters if wid not in candidate_waiters]

        prepared_field = self._signal_engine.prepare_commit(
            old_objects=self._objects,
            new_objects=candidate_objects,
            created_ids=set(frame.created_objects.keys()),
            removed_ids=actually_removed,
            mutated_self_id=frame.object_id if self_changed else None,
            moved_ids=moved_ids,
            link_changed_id=frame.object_id if link_changed else None,
            removed_parent_ids=removed_parent_ids,
        )

        self._objects = candidate_objects
        self._waiters = candidate_waiters
        if frame.created_objects:
            self._next_object_seq = max(self._next_object_seq, frame.next_object_seq)
        if frame.added_waiters:
            self._next_waiter_seq = max(self._next_waiter_seq, frame.next_waiter_seq)
        self._state_version = v_before + 1
        self._persist_state_unlocked()

        self._signal_engine.commit_prepared(
            prepared_field,
            added_waiters=added_local_waiters,
            removed_waiter_ids=removed_waiter_ids,
        )
        if prepared_field.has_any_change:
            if (not self._is_in_local_field_callback()) or prepared_field.is_salient:
                self._field_check_pending = True

        rec = ExecutionRecord(
            seq=seq,
            action_id=action_id,
            reason=reason,
            cause_id=cause_id,
            event_category=event_category,
            caller_id=caller_id,
            target_id=frame.object_id,
            target_path=target_path,
            program_name=program_name,
            args=copy.deepcopy(args),
            status="ok",
            result=copy.deepcopy(result),
            error=None,
            mutated_object_ids=tuple(sorted(mutated_ids)),
            state_version_before=v_before,
            state_version_after=self._state_version,
        )
        self._append_execution_record_unlocked(rec)

        created_views: list[ObjectView] = []
        for created_id in sorted(frame.created_objects):
            if created_id in self._objects:
                created_views.append(
                    self._objects[created_id].to_view(path=canonical_path(self._objects, created_id))
                )
        moved_info: tuple[ObjectView, str | None, str | None] | None = None
        new_location = self._objects[frame.object_id].content.current_location
        if new_location != old_location:
            moved_info = (
                self._objects[frame.object_id].to_view(path=canonical_path(self._objects, frame.object_id)),
                old_location,
                new_location,
            )
        mutated_views: list[ObjectView] = []
        for mid in rec.mutated_object_ids:
            if mid in self._objects:
                mutated_views.append(
                    self._objects[mid].to_view(path=canonical_path(self._objects, mid))
                )

        return rec, created_views, moved_info, mutated_views

    def _record_failure_unlocked(
        self,
        *,
        seq: int,
        action_id: str,
        reason: ExecutionReason,
        cause_id: str | None,
        event_category: EventCategory | None,
        caller_id: str | None,
        target_id: str,
        target_path: str,
        program_name: str,
        args: dict[str, Any],
        status: Literal["failed", "denied"],
        error: WorldError,
    ) -> ExecutionRecord:
        v = self._state_version
        rec = ExecutionRecord(
            seq=seq,
            action_id=action_id,
            reason=reason,
            cause_id=cause_id,
            event_category=event_category,
            caller_id=caller_id,
            target_id=target_id,
            target_path=target_path,
            program_name=program_name,
            args=copy.deepcopy(args),
            status=status,
            result=None,
            error=error.to_dict(),
            mutated_object_ids=(),
            state_version_before=v,
            state_version_after=v,
        )
        self._append_execution_record_unlocked(rec)
        return rec

    # ------------------------------------------------------------------
    # Edge-triggered local-field notification drain (clauses 5.4, 4.1, 4.2)
    # ------------------------------------------------------------------

    def _collect_local_field_deliveries_unlocked(
        self,
    ) -> list[tuple[str, EventWaiter, dict[str, Any]]]:
        deliveries: list[tuple[str, EventWaiter, dict[str, Any]]] = []
        for waiter in sorted(self._waiters.values(), key=lambda w: w.waiter_id):
            if waiter.category != "signal" or waiter.event_type != LOCAL_FIELD_CHANGED_EVENT:
                continue
            if waiter.object_id not in self._objects:
                continue
            delta, full_field = self._signal_engine.consume_waiter_delta(waiter, self._objects)
            if delta.is_empty():
                continue

            seq = self._next_event_seq
            self._next_event_seq += 1
            evt_id = f"evt_{seq}"
            loc = full_field.location
            loc_path = canonical_path(self._objects, loc)
            evt_payload = {
                "type": LOCAL_FIELD_CHANGED_EVENT,
                "location": loc,
                "location_path": loc_path,
                "delta": delta.to_dict(),
                "field": full_field.to_dict(),
            }
            self._append_event_record_unlocked(
                {
                    "seq": seq,
                    "event_id": evt_id,
                    "category": "signal",
                    "target_location": loc,
                    "has_target_location": True,
                    "payload": copy.deepcopy(evt_payload),
                }
            )
            event_args = {
                "event_id": evt_id,
                "category": "signal",
                "target_location": loc,
                "payload": evt_payload,
            }
            deliveries.append((evt_id, waiter, event_args))
        return deliveries

    def _drain_local_field_notifications(self) -> None:
        """Iteratively dispatch edge-triggered local_field_changed notifications outside self._lock."""
        with self._lock:
            if self._draining_local_field or not self._field_check_pending:
                return
            self._draining_local_field = True

        cascade_depth = 0
        try:
            while cascade_depth < self._max_field_cascade_depth:
                with self._lock:
                    if not self._field_check_pending:
                        break
                    self._field_check_pending = False
                    deliveries = self._collect_local_field_deliveries_unlocked()
                if not deliveries:
                    break

                cascade_depth += 1
                prev_cb = self._set_in_local_field_callback(True)
                try:
                    for evt_id, waiter, event_args in deliveries:
                        with self._lock:
                            if waiter.object_id not in self._objects:
                                continue
                            if waiter.waiter_id not in self._waiters:
                                continue
                        self._execute_action(
                            target_id=waiter.object_id,
                            program_name=waiter.program_name,
                            args=event_args,
                            reason="event",
                            cause_id=evt_id,
                            event_category="signal",
                            caller_id=None,
                            depth=0,
                        )
                finally:
                    self._set_in_local_field_callback(prev_cb)
        finally:
            recheck = False
            with self._lock:
                if cascade_depth >= self._max_field_cascade_depth:
                    self._field_check_pending = False
                self._draining_local_field = False
                recheck = self._field_check_pending
            if recheck:
                self._drain_local_field_notifications()

    # ------------------------------------------------------------------
    # Read-only observer dispatch
    # ------------------------------------------------------------------

    def _notify_created(self, view: ObjectView) -> None:
        if not self._created_hooks:
            return
        prev = self._set_in_observer(True)
        try:
            for cb in list(self._created_hooks):
                cb(view)
        finally:
            self._set_in_observer(prev)

    def _notify_moved(self, view: ObjectView, old_loc: str | None, new_loc: str | None) -> None:
        if not self._moved_hooks:
            return
        prev = self._set_in_observer(True)
        try:
            for cb in list(self._moved_hooks):
                cb(view, old_loc, new_loc)
        finally:
            self._set_in_observer(prev)

    def _notify_mutated(self, view: ObjectView, rec: ExecutionRecord) -> None:
        if not self._mutated_hooks:
            return
        prev = self._set_in_observer(True)
        try:
            for cb in list(self._mutated_hooks):
                cb(view, rec)
        finally:
            self._set_in_observer(prev)

    # ------------------------------------------------------------------
    # Atomic disk persistence
    # ------------------------------------------------------------------

    def _persist_state_unlocked(self) -> None:
        self._state_dir.mkdir(parents=True, exist_ok=True)
        raw = self.state_bytes()
        with file_lock(self._lock_file):
            atomic_write(self._state_file, raw)

    def _append_execution_record_unlocked(self, record: ExecutionRecord) -> None:
        self._state_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=False) + "\n"
        with file_lock(self._lock_file):
            with self._exec_log_file.open("a", encoding="utf-8") as out:
                out.write(line)
                out.flush()

    def _append_event_record_unlocked(self, payload: dict[str, Any]) -> None:
        self._state_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n"
        with file_lock(self._lock_file):
            with self._event_log_file.open("a", encoding="utf-8") as out:
                out.write(line)
                out.flush()

    def _load_from_disk(self) -> None:
        with file_lock(self._lock_file):
            text = atomic_read_text(self._state_file)
        data = json.loads(text)
        if data.get("schema") != WORLD_SCHEMA:
            raise WorldError(
                f"Unsupported world schema: {data.get('schema')!r}",
                code="invalid_schema",
            )
        if data.get("world_id") != self.world_id:
            raise WorldError(
                f"Persisted world_id {data.get('world_id')!r} does not match {self.world_id!r}",
                code="world_id_mismatch",
            )

        objects = {
            obj_id: WorldObjectRecord.from_dict(raw_obj)
            for obj_id, raw_obj in data.get("objects", {}).items()
        }
        for rec in objects.values():
            self._validate_program_specs(rec.content.programs.values())
        validate_containment_tree(objects)

        waiters = {
            wid: EventWaiter.from_dict(raw_w)
            for wid, raw_w in data.get("waiters", {}).items()
        }

        self._objects = objects
        self._waiters = waiters
        self._booted = bool(data.get("booted", False))
        self._state_version = int(data.get("state_version", 0))
        self._next_object_seq = int(data.get("next_object_seq", 1))
        self._next_waiter_seq = int(data.get("next_waiter_seq", 1))
        self._signal_engine.rebuild(self._objects, waiters=self._waiters)
        self._field_check_pending = False

        # Recover monotonic log sequences without rewriting world.json.
        max_action_seq = 0
        if self._exec_log_file.is_file():
            with file_lock(self._lock_file):
                exec_text = atomic_read_text(self._exec_log_file)
            for line in exec_text.splitlines():
                line = line.strip()
                if line:
                    row = json.loads(line)
                    max_action_seq = max(max_action_seq, int(row.get("seq", 0)))
        self._next_action_seq = max_action_seq + 1

        max_event_seq = 0
        if self._event_log_file.is_file():
            with file_lock(self._lock_file):
                evt_text = atomic_read_text(self._event_log_file)
            for line in evt_text.splitlines():
                line = line.strip()
                if line:
                    row = json.loads(line)
                    max_event_seq = max(max_event_seq, int(row.get("seq", 0)))
        self._next_event_seq = max_event_seq + 1

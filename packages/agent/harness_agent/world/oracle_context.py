"""Host-level Oracle pure-function context slot manager (clause 7.3).

OracleSlotManager belongs to host primitives (outside World._objects): it has no
object path, no location, and emits no spatial signals. Every Oracle invocation
receives a fresh empty slot whose entries are strictly written by explicit program
executions carrying verifiable kernel `action_id` provenance, executes without
holding the slot manager lock so concurrent invocations for the same Agent stay
isolated, and clears the slot unconditionally in `finally`.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import threading
from typing import Any, Callable, Literal

from harness_agent.world.errors import (
    ContextSlotError,
    ModelCancelledError,
    ModelError,
    QuotaExhaustedError,
    WorldStoppedError,
)
from harness_agent.world.model import ModelOutput, WorldModel
from harness_agent.world.object import validate_json_value

SlotState = Literal["open", "invoking", "cleared"]
InvocationStatus = Literal["ok", "failed", "cancelled", "quota_exhausted"]


@dataclass(frozen=True)
class ContextEntry:
    """One explicitly written slice inside an Oracle invocation context slot."""

    entry_id: str
    slot_id: str
    key: str
    content: Any
    writer_object_id: str
    writer_program: str
    action_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "slot_id": self.slot_id,
            "key": self.key,
            "content": copy.deepcopy(self.content),
            "writer_object_id": self.writer_object_id,
            "writer_program": self.writer_program,
            "action_id": self.action_id,
        }


@dataclass(frozen=True)
class ContextSlot:
    """Immutable snapshot of a context slot."""

    slot_id: str
    holder_object_id: str
    state: SlotState
    entries: tuple[ContextEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "holder_object_id": self.holder_object_id,
            "state": self.state,
            "entries": [entry.to_dict() for entry in self.entries],
        }


@dataclass(frozen=True)
class OracleInvocationRecord:
    """Immutable audit record of one Oracle pure-function invocation."""

    invocation_id: str
    slot_id: str
    holder_object_id: str
    wake_action_id: str
    entries: tuple[ContextEntry, ...]
    status: InvocationStatus
    cleared_after: bool
    output_text: str = ""
    output_calls: tuple[dict[str, Any], ...] = ()
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "invocation_id": self.invocation_id,
            "slot_id": self.slot_id,
            "holder_object_id": self.holder_object_id,
            "wake_action_id": self.wake_action_id,
            "entries": [entry.to_dict() for entry in self.entries],
            "status": self.status,
            "cleared_after": self.cleared_after,
            "output_text": self.output_text,
            "output_calls": copy.deepcopy(list(self.output_calls)),
            "error": self.error,
        }


class _MutableSlot:
    __slots__ = ("slot_id", "holder_object_id", "state", "entries")

    def __init__(self, slot_id: str, holder_object_id: str) -> None:
        self.slot_id: str = slot_id
        self.holder_object_id: str = holder_object_id
        self.state: SlotState = "open"
        self.entries: list[ContextEntry] = []

    def snapshot(self) -> ContextSlot:
        return ContextSlot(
            slot_id=self.slot_id,
            holder_object_id=self.holder_object_id,
            state=self.state,
            entries=tuple(self.entries),
        )


class OracleSlotManager:
    """Isolated per-invocation context slot registry for pure-function Oracle calls."""

    def __init__(
        self,
        get_model: Callable[[], WorldModel | None],
        *,
        is_stopped: Callable[[], bool] | None = None,
    ) -> None:
        self._get_model = get_model
        self._is_stopped = is_stopped
        self._lock = threading.Lock()
        self._slots: dict[str, _MutableSlot] = {}
        self._invocations: list[OracleInvocationRecord] = []
        self._next_slot_seq: int = 1
        self._next_entry_seq: int = 1
        self._next_inv_seq: int = 1

    def allocate_slot(self, holder_object_id: str) -> str:
        """Allocate a fresh, strictly empty context slot bound to holder_object_id."""
        if not isinstance(holder_object_id, str) or not holder_object_id.strip():
            raise ContextSlotError("holder_object_id must be a non-empty string", code="invalid_holder")
        with self._lock:
            slot_id = f"slot_{self._next_slot_seq:06x}"
            self._next_slot_seq += 1
            self._slots[slot_id] = _MutableSlot(slot_id, holder_object_id.strip())
            return slot_id

    def active_slot_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._slots.keys()))

    def inspect_slot(self, slot_id: str, *, holder_object_id: str | None = None) -> ContextSlot:
        with self._lock:
            slot = self._slots.get(slot_id)
            if slot is None:
                raise ContextSlotError(f"Context slot {slot_id!r} does not exist or was cleared", code="slot_not_found")
            if holder_object_id is not None and slot.holder_object_id != holder_object_id:
                raise ContextSlotError(
                    f"Context slot {slot_id!r} does not belong to {holder_object_id!r}",
                    code="slot_scope_mismatch",
                )
            return slot.snapshot()

    def append_entry(
        self,
        slot_id: str,
        *,
        holder_object_id: str,
        key: str,
        content: Any,
        writer_program: str,
        action_id: str,
    ) -> ContextEntry:
        """Append one provenance-tagged slice written by an explicit program execution."""
        if not isinstance(slot_id, str) or not slot_id.strip():
            raise ContextSlotError("slot_id must be a non-empty string", code="invalid_slot")
        if not isinstance(key, str) or not key.strip():
            raise ContextSlotError("context entry key must be a non-empty string", code="invalid_entry")
        if not isinstance(writer_program, str) or not writer_program.strip():
            raise ContextSlotError("writer_program must be a non-empty string", code="missing_provenance")
        if not isinstance(action_id, str) or not action_id.strip():
            raise ContextSlotError("action_id must be a non-empty string", code="missing_provenance")
        clean_content = validate_json_value(content, field_path=f"context.{key}")

        with self._lock:
            slot = self._slots.get(slot_id)
            if slot is None:
                raise ContextSlotError(f"Context slot {slot_id!r} does not exist or was cleared", code="slot_not_found")
            if slot.holder_object_id != holder_object_id:
                raise ContextSlotError(
                    f"Context slot {slot_id!r} belongs to another object",
                    code="slot_scope_mismatch",
                )
            if slot.state != "open":
                raise ContextSlotError(
                    f"Context slot {slot_id!r} is in state {slot.state!r} and cannot accept writes",
                    code="slot_not_open",
                )
            entry_id = f"ctx_{self._next_entry_seq:06x}"
            self._next_entry_seq += 1
            entry = ContextEntry(
                entry_id=entry_id,
                slot_id=slot_id,
                key=key.strip(),
                content=copy.deepcopy(clean_content),
                writer_object_id=holder_object_id,
                writer_program=writer_program.strip(),
                action_id=action_id.strip(),
            )
            slot.entries.append(entry)
            return entry

    def invoke_slot(
        self,
        slot_id: str,
        *,
        holder_object_id: str,
        wake_action_id: str,
        estimated_cost: float = 0.0,
        clear_after: bool = True,
    ) -> tuple[ModelOutput, OracleInvocationRecord]:
        """Invoke WorldModel on the explicit entries in slot_id and clear it when clear_after=True.

        When clear_after=False (controlled multi-step receipt loop within a single wake),
        the slot returns to state 'open' ONLY if model execution succeeded; any failure,
        cancellation, or quota exhaustion still clears the slot unconditionally.
        """
        if not isinstance(wake_action_id, str) or not wake_action_id.strip():
            raise ContextSlotError("wake_action_id must be a non-empty string", code="missing_provenance")

        with self._lock:
            slot = self._slots.get(slot_id)
            if slot is None:
                raise ContextSlotError(f"Context slot {slot_id!r} does not exist or was cleared", code="slot_not_found")
            if slot.holder_object_id != holder_object_id:
                raise ContextSlotError(
                    f"Context slot {slot_id!r} belongs to another object",
                    code="slot_scope_mismatch",
                )
            if slot.state != "open":
                raise ContextSlotError(
                    f"Context slot {slot_id!r} is already in state {slot.state!r}",
                    code="slot_not_open",
                )
            slot.state = "invoking"
            snapshot_entries = tuple(slot.entries)
            inv_id = f"inv_{self._next_inv_seq:06x}"
            self._next_inv_seq += 1

        context_payload: dict[str, Any] = {
            "slot_id": slot_id,
            "entries": [entry.to_dict() for entry in snapshot_entries],
        }

        status: InvocationStatus = "failed"
        output: ModelOutput | None = None
        err_text: str | None = None
        try:
            if self._is_stopped is not None and self._is_stopped():
                raise WorldStoppedError("Cannot invoke Oracle after world has stopped")
            model = self._get_model()
            if model is None:
                raise ModelError("No model backend is configured on this world runtime")
            output = model.execute(context_payload, estimated_cost=estimated_cost)
            status = "ok"
        except QuotaExhaustedError as exc:
            status = "quota_exhausted"
            err_text = str(exc)
            raise
        except ModelCancelledError as exc:
            status = "cancelled"
            err_text = str(exc)
            raise
        except BaseException as exc:
            status = "failed"
            err_text = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            should_clear = bool(clear_after) or status != "ok"
            with self._lock:
                if should_clear:
                    removed = self._slots.pop(slot_id, None)
                    if removed is not None:
                        removed.entries.clear()
                        removed.state = "cleared"
                else:
                    existing = self._slots.get(slot_id)
                    if existing is not None:
                        existing.state = "open"
                record = OracleInvocationRecord(
                    invocation_id=inv_id,
                    slot_id=slot_id,
                    holder_object_id=holder_object_id,
                    wake_action_id=wake_action_id.strip(),
                    entries=snapshot_entries,
                    status=status,
                    cleared_after=should_clear,
                    output_text=output.text if output is not None else "",
                    output_calls=tuple(c.to_dict() for c in output.calls) if output is not None else (),
                    error=err_text,
                )
                self._invocations.append(record)

        assert output is not None
        return output, record

    def clear_slot(self, slot_id: str, *, holder_object_id: str | None = None) -> bool:
        """Clear and remove an unconsumed slot (for example when a tick did not wake Oracle)."""
        with self._lock:
            slot = self._slots.get(slot_id)
            if slot is None:
                return False
            if holder_object_id is not None and slot.holder_object_id != holder_object_id:
                raise ContextSlotError(
                    f"Context slot {slot_id!r} belongs to another object",
                    code="slot_scope_mismatch",
                )
            self._slots.pop(slot_id, None)
            slot.entries.clear()
            slot.state = "cleared"
            return True

    def invocation_records(self) -> tuple[OracleInvocationRecord, ...]:
        with self._lock:
            return tuple(self._invocations)

    def invocation_count(self) -> int:
        with self._lock:
            return len(self._invocations)

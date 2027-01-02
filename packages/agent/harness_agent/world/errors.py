"""Structured exception hierarchy for the world kernel (Layers 1 and 2)."""

from __future__ import annotations

import copy
from typing import Any


class WorldError(Exception):
    """Base error for all world rule violations and failures."""

    default_code = "world_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        self.code = code or self.default_code
        self.details: dict[str, Any] = copy.deepcopy(details) if details else {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.details:
            payload["details"] = copy.deepcopy(self.details)
        return payload


class ObjectNotFoundError(WorldError):
    """Raised when an object identifier does not exist in this world."""

    default_code = "object_not_found"


class PathError(WorldError):
    """Raised when a path is malformed, escapes the world, or cannot be resolved."""

    default_code = "path_error"


class ContainmentError(WorldError):
    """Raised when an operation violates single-parent containment tree invariants."""

    default_code = "containment_error"


class PermissionDeniedError(WorldError):
    """Raised when a target object's permission policy denies an operation."""

    default_code = "permission_denied"

    def __init__(
        self,
        message: str,
        *,
        caller_id: str | None,
        target_id: str,
        program_name: str = "*",
        decision: str = "deny",
        operation: str = "execute",
        code: str | None = None,
    ) -> None:
        self.caller_id = caller_id
        self.target_id = target_id
        self.program_name = program_name
        self.decision = decision
        self.operation = operation
        super().__init__(
            message,
            code=code or self.default_code,
            details={
                "caller_id": caller_id,
                "target_id": target_id,
                "program_name": program_name,
                "decision": decision,
                "operation": operation,
            },
        )


class ApprovalRequiredError(PermissionDeniedError):
    """Raised when a target object requires approval and no approval was granted."""

    default_code = "approval_required"

    def __init__(
        self,
        message: str,
        *,
        caller_id: str | None = None,
        target_id: str = "",
        program_name: str = "*",
        operation: str = "execute",
        approval_id: str | None = None,
    ) -> None:
        self.approval_id = approval_id
        super().__init__(
            message,
            caller_id=caller_id,
            target_id=target_id,
            program_name=program_name,
            decision="require_approval",
            operation=operation,
            code=self.default_code,
        )
        if approval_id is not None:
            self.details["approval_id"] = approval_id


class IsolationError(WorldError):
    """Raised when code attempts to mutate state outside its own object context."""

    default_code = "isolation_error"


class ProgramError(WorldError):
    """Raised when a program definition is invalid, missing, or fails during execution."""

    default_code = "program_error"


class InvalidMoveError(WorldError):
    """Raised when a move violates single-step movement rules."""

    default_code = "invalid_move"


class EventCategoryError(WorldError):
    """Raised when waiting for or dispatching an event outside the three legal categories."""

    default_code = "event_category_error"


class ClockError(WorldError):
    """Raised when a world clock operation receives an invalid or non-monotonic timestamp."""

    default_code = "clock_error"


class QuotaExhaustedError(WorldError):
    """Raised when the world quota has been exhausted and model execution is rejected."""

    default_code = "quota_exhausted"


class ModelCancelledError(WorldError):
    """Raised when an active model execution is cancelled by the operator."""

    default_code = "model_cancelled"


class ModelError(WorldError):
    """Raised when a world model backend fails or is misconfigured."""

    default_code = "model_error"


class AppDisconnectedError(WorldError):
    """Raised when an external App operation is attempted while the App client is disconnected."""

    default_code = "app_disconnected"


class WorldStoppedError(WorldError):
    """Raised when an operation is attempted after the world runtime has been stopped."""

    default_code = "world_stopped"


class SignalPolicyError(WorldError):
    """Raised when a signal field strategy violates kernel invariants or returns invalid values."""

    default_code = "signal_policy_error"


class BehaviorTreeError(WorldError):
    """Raised when a behavior tree mutation or validation violates Layer 4 v2 invariants."""

    default_code = "behavior_tree_error"


class BlackboardError(WorldError):
    """Raised when a blackboard write or observation violates transparency or locality rules."""

    default_code = "blackboard_error"


class ContextSlotError(WorldError):
    """Raised when an Oracle context slot is missing, closed, invalid, or accessed out of scope."""

    default_code = "context_slot_error"

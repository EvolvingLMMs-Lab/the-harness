"""Structured exception hierarchy for Layer 1 of the world kernel."""

from __future__ import annotations

import copy
from typing import Any


class WorldError(Exception):
    """Base error for all Layer 1 world rule violations and failures."""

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
        caller_id: str | None,
        target_id: str,
        program_name: str = "*",
        operation: str = "execute",
    ) -> None:
        super().__init__(
            message,
            caller_id=caller_id,
            target_id=target_id,
            program_name=program_name,
            decision="require_approval",
            operation=operation,
            code=self.default_code,
        )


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

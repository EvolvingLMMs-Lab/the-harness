"""Object-level permission model for Layer 1 of the world kernel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Literal

from harness_agent.world.errors import WorldError

PermissionDecision = Literal["allow", "deny", "require_approval"]
PermissionOperation = Literal["read", "execute", "*"]

VALID_DECISIONS: frozenset[str] = frozenset({"allow", "deny", "require_approval"})
VALID_OPERATIONS: frozenset[str] = frozenset({"read", "execute", "*"})


def _validate_decision(value: Any, field_name: str) -> PermissionDecision:
    if not isinstance(value, str) or value not in VALID_DECISIONS:
        raise WorldError(
            f"Invalid permission decision for {field_name}: {value!r}",
            code="invalid_permission",
        )
    return value  # type: ignore[return-value]


def _validate_operation(value: Any) -> PermissionOperation:
    if not isinstance(value, str) or value not in VALID_OPERATIONS:
        raise WorldError(
            f"Invalid permission operation: {value!r}",
            code="invalid_permission",
        )
    return value  # type: ignore[return-value]


def _validate_selector(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorldError(
            f"Invalid permission selector for {field_name}: {value!r}",
            code="invalid_permission",
        )
    return value


@dataclass(frozen=True)
class PermissionRule:
    """One permission rule attached to an object."""

    operation: PermissionOperation = "execute"
    program: str = "*"
    caller: str = "*"
    decision: PermissionDecision = "allow"

    def __post_init__(self) -> None:
        object.__setattr__(self, "operation", _validate_operation(self.operation))
        object.__setattr__(self, "program", _validate_selector(self.program, "program"))
        object.__setattr__(self, "caller", _validate_selector(self.caller, "caller"))
        object.__setattr__(self, "decision", _validate_decision(self.decision, "decision"))

    def to_dict(self) -> dict[str, str]:
        return {
            "operation": self.operation,
            "program": self.program,
            "caller": self.caller,
            "decision": self.decision,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PermissionRule:
        if not isinstance(raw, dict):
            raise WorldError("Permission rule must be a mapping", code="invalid_permission")
        return cls(
            operation=raw.get("operation", "execute"),
            program=raw.get("program", "*"),
            caller=raw.get("caller", "*"),
            decision=raw.get("decision", "allow"),
        )


@dataclass(frozen=True)
class PermissionPolicy:
    """Permission policy stored inside an object's content.

    Every object is created with explicit defaults (allow read and execute).
    Self-access (caller_id == target_id) is always allowed without exception.
    """

    default_read: PermissionDecision = "allow"
    default_execute: PermissionDecision = "allow"
    rules: tuple[PermissionRule, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "default_read", _validate_decision(self.default_read, "default_read"))
        object.__setattr__(self, "default_execute", _validate_decision(self.default_execute, "default_execute"))
        normalized: list[PermissionRule] = []
        raw_rules: Iterable[Any] = self.rules
        for item in raw_rules:
            if isinstance(item, PermissionRule):
                normalized.append(item)
            elif isinstance(item, dict):
                normalized.append(PermissionRule.from_dict(item))
            else:
                raise WorldError(f"Unsupported permission rule entry: {item!r}", code="invalid_permission")
        object.__setattr__(self, "rules", tuple(normalized))

    def evaluate(
        self,
        *,
        operation: Literal["read", "execute"],
        target_id: str,
        caller_id: str | None,
        caller_path: str | None = None,
        program_name: str = "*",
    ) -> PermissionDecision:
        if operation not in ("read", "execute"):
            raise WorldError(f"Unsupported permission evaluation operation: {operation!r}", code="invalid_permission")
        # An object calling, reading, or modifying itself never requires external consent.
        if caller_id is not None and caller_id == target_id:
            return "allow"

        best_rank: tuple[int, int, int] | None = None
        best_decision: PermissionDecision | None = None

        for rule in self.rules:
            if rule.operation != "*" and rule.operation != operation:
                continue
            if rule.program != "*":
                if program_name == "*" or rule.program != program_name:
                    continue
                prog_specificity = 1
            else:
                prog_specificity = 0

            if rule.caller != "*":
                caller_matches = (
                    (caller_id is not None and rule.caller == caller_id)
                    or (caller_path is not None and rule.caller == caller_path)
                )
                if not caller_matches:
                    continue
                caller_specificity = 1
            else:
                caller_specificity = 0

            op_specificity = 1 if rule.operation == operation else 0
            # Precedence: (specific program & specific caller) > (specific program & *)
            # > (* & specific caller) > (* & *); exact operation breaks ties; earlier rule wins ties.
            rank = (prog_specificity, caller_specificity, op_specificity)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_decision = rule.decision

        if best_decision is not None:
            return best_decision
        return self.default_read if operation == "read" else self.default_execute

    def to_dict(self) -> dict[str, Any]:
        return {
            "default_read": self.default_read,
            "default_execute": self.default_execute,
            "rules": [rule.to_dict() for rule in self.rules],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | PermissionPolicy | None) -> PermissionPolicy:
        if raw is None:
            return cls()
        if isinstance(raw, PermissionPolicy):
            return raw
        if not isinstance(raw, dict):
            raise WorldError("Permission policy must be a mapping", code="invalid_permission")
        return cls(
            default_read=raw.get("default_read", "allow"),
            default_execute=raw.get("default_execute", "allow"),
            rules=tuple(PermissionRule.from_dict(r) for r in raw.get("rules", ())),
        )


def default_permission_policy() -> PermissionPolicy:
    """Return the default permission policy assigned to every newly created object."""
    return PermissionPolicy(default_read="allow", default_execute="allow", rules=())

"""Process-style isolated execution context, path-based calls, script sandbox, and execution records."""

from __future__ import annotations

import ast
import copy
from dataclasses import dataclass
from typing import Any, Callable, Literal, Mapping, Sequence

from harness_agent.world.errors import (
    ApprovalRequiredError,
    ContainmentError,
    EventCategoryError,
    InvalidMoveError,
    IsolationError,
    ObjectNotFoundError,
    PathError,
    PermissionDeniedError,
    ProgramError,
    SignalPolicyError,
    WorldError,
)
from harness_agent.world.object import (
    ObjectView,
    ProgramSpec,
    validate_json_value,
)
from harness_agent.world.permissions import PermissionPolicy
from harness_agent.world.signal_types import LocalField

EventCategory = Literal["app_external", "clock", "signal"]
VALID_EVENT_CATEGORIES: frozenset[str] = frozenset({"app_external", "clock", "signal"})

ExecutionReason = Literal["boot", "call", "event"]
ExecutionStatus = Literal["ok", "failed", "denied"]

ProgramHandler = Callable[["ExecutionContext", dict[str, Any]], Any]


def validate_event_category(category: Any) -> EventCategory:
    """Validate that an event category belongs to the three legal categories (rule 3.5)."""
    if not isinstance(category, str) or category not in VALID_EVENT_CATEGORIES:
        raise EventCategoryError(
            f"Illegal event category {category!r}; allowed categories are "
            f"{sorted(VALID_EVENT_CATEGORIES)}"
        )
    return category  # type: ignore[return-value]


@dataclass(frozen=True)
class EventWaiter:
    """Registration of an object's program waiting on one of the three legal event categories."""

    waiter_id: str
    object_id: str
    program_name: str
    category: EventCategory
    event_type: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "category", validate_event_category(self.category))
        if not isinstance(self.waiter_id, str) or not self.waiter_id:
            raise WorldError("EventWaiter requires non-empty waiter_id", code="invalid_waiter")
        if not isinstance(self.object_id, str) or not self.object_id:
            raise WorldError("EventWaiter requires non-empty object_id", code="invalid_waiter")
        if not isinstance(self.program_name, str) or not self.program_name:
            raise WorldError("EventWaiter requires non-empty program_name", code="invalid_waiter")
        if self.event_type is not None and (not isinstance(self.event_type, str) or not self.event_type):
            raise WorldError("EventWaiter event_type must be None or non-empty string", code="invalid_waiter")

    def to_dict(self) -> dict[str, Any]:
        return {
            "waiter_id": self.waiter_id,
            "object_id": self.object_id,
            "program_name": self.program_name,
            "category": self.category,
            "event_type": self.event_type,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EventWaiter:
        if not isinstance(raw, dict):
            raise WorldError("EventWaiter record must be a mapping", code="invalid_waiter")
        return cls(
            waiter_id=raw["waiter_id"],
            object_id=raw["object_id"],
            program_name=raw["program_name"],
            category=raw["category"],
            event_type=raw.get("event_type"),
        )


@dataclass(frozen=True)
class ExecutionRecord:
    """Immutable audit record of a single program execution attempt (action)."""

    seq: int
    action_id: str
    reason: ExecutionReason
    cause_id: str | None
    event_category: EventCategory | None
    caller_id: str | None
    target_id: str
    target_path: str
    program_name: str
    args: dict[str, Any]
    status: ExecutionStatus
    result: Any = None
    error: dict[str, Any] | None = None
    mutated_object_ids: tuple[str, ...] = ()
    state_version_before: int = 0
    state_version_after: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "action_id": self.action_id,
            "reason": self.reason,
            "cause_id": self.cause_id,
            "event_category": self.event_category,
            "caller_id": self.caller_id,
            "target_id": self.target_id,
            "target_path": self.target_path,
            "program_name": self.program_name,
            "args": copy.deepcopy(self.args),
            "status": self.status,
            "result": copy.deepcopy(self.result),
            "error": copy.deepcopy(self.error),
            "mutated_object_ids": list(self.mutated_object_ids),
            "state_version_before": self.state_version_before,
            "state_version_after": self.state_version_after,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ExecutionRecord:
        return cls(
            seq=int(raw["seq"]),
            action_id=str(raw["action_id"]),
            reason=raw["reason"],
            cause_id=raw.get("cause_id"),
            event_category=raw.get("event_category"),
            caller_id=raw.get("caller_id"),
            target_id=str(raw["target_id"]),
            target_path=str(raw["target_path"]),
            program_name=str(raw["program_name"]),
            args=copy.deepcopy(raw.get("args", {})),
            status=raw["status"],
            result=copy.deepcopy(raw.get("result")),
            error=copy.deepcopy(raw.get("error")),
            mutated_object_ids=tuple(raw.get("mutated_object_ids", ())),
            state_version_before=int(raw.get("state_version_before", 0)),
            state_version_after=int(raw.get("state_version_after", 0)),
        )


# ---------------------------------------------------------------------------
# Restricted Python script AST validator & sandbox
# ---------------------------------------------------------------------------

_FORBIDDEN_AST_NODES: tuple[type[ast.AST], ...] = tuple(
    node_type
    for node_type in (
        ast.Import,
        ast.ImportFrom,
        ast.Global,
        ast.Nonlocal,
        ast.ClassDef,
        ast.With,
        ast.AsyncWith,
        ast.AsyncFor,
        ast.AsyncFunctionDef,
        ast.Await,
        getattr(ast, "TryStar", None),
    )
    if node_type is not None
)

_FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "globals",
        "locals",
        "vars",
        "dir",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "type",
        "object",
        "super",
        "memoryview",
        "breakpoint",
        "help",
        "exit",
        "quit",
        "classmethod",
        "staticmethod",
        "property",
        "bytearray",
        "bytes",
    }
)

_SAFE_BUILTINS: dict[str, Any] = {
    "None": None,
    "True": True,
    "False": False,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": range,
    "reversed": reversed,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "Exception": Exception,
    "ValueError": ValueError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "RuntimeError": RuntimeError,
    "WorldError": WorldError,
    "ObjectNotFoundError": ObjectNotFoundError,
    "PathError": PathError,
    "ContainmentError": ContainmentError,
    "PermissionDeniedError": PermissionDeniedError,
    "ApprovalRequiredError": ApprovalRequiredError,
    "IsolationError": IsolationError,
    "ProgramError": ProgramError,
    "InvalidMoveError": InvalidMoveError,
    "EventCategoryError": EventCategoryError,
    "SignalPolicyError": SignalPolicyError,
}


def validate_script_source(source: str) -> ast.Module:
    """Validate script program source against the Layer 1 AST whitelist."""
    if not isinstance(source, str) or not source.strip():
        raise ProgramError("Script source must be a non-empty string", code="invalid_script")
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise ProgramError(f"Script syntax error: {exc}", code="script_syntax_error") from exc

    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_AST_NODES):
            raise ProgramError(
                f"Forbidden syntax in script: {type(node).__name__}",
                code="forbidden_script_syntax",
            )
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise ProgramError(
                    f"Access to private or dunder attribute {node.attr!r} is forbidden",
                    code="forbidden_script_attribute",
                )
        elif isinstance(node, ast.Name):
            if node.id.startswith("_") or node.id in _FORBIDDEN_NAMES:
                raise ProgramError(
                    f"Use of forbidden identifier {node.id!r} in script",
                    code="forbidden_script_name",
                )
        elif isinstance(node, ast.FunctionDef):
            if node.name.startswith("_"):
                raise ProgramError(
                    f"Function name {node.name!r} cannot start with '_'",
                    code="forbidden_script_name",
                )
            all_args = (
                list(node.args.posonlyargs)
                + list(node.args.args)
                + list(node.args.kwonlyargs)
                + ([node.args.vararg] if node.args.vararg else [])
                + ([node.args.kwarg] if node.args.kwarg else [])
            )
            for arg in all_args:
                if arg.arg.startswith("_"):
                    raise ProgramError(
                        f"Parameter name {arg.arg!r} cannot start with '_'",
                        code="forbidden_script_name",
                    )
        elif isinstance(node, ast.ExceptHandler):
            if node.name and node.name.startswith("_"):
                raise ProgramError(
                    f"Exception binding {node.name!r} cannot start with '_'",
                    code="forbidden_script_name",
                )
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                if isinstance(target, ast.Attribute):
                    raise ProgramError(
                        "Deleting attributes is forbidden in scripts",
                        code="forbidden_script_syntax",
                    )

    return tree


class _StepLimiter(ast.NodeTransformer):
    """Inject a hidden step check into loops and function bodies."""

    def _tick_stmt(self) -> ast.Expr:
        return ast.Expr(
            value=ast.Call(
                func=ast.Name(id="_tick", ctx=ast.Load()),
                args=[],
                keywords=[],
            )
        )

    def visit_While(self, node: ast.While) -> ast.AST:
        self.generic_visit(node)
        node.body.insert(0, self._tick_stmt())
        return node

    def visit_For(self, node: ast.For) -> ast.AST:
        self.generic_visit(node)
        node.body.insert(0, self._tick_stmt())
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        node.body.insert(0, self._tick_stmt())
        return node


def execute_script(
    source: str,
    ctx: ExecutionContext,
    args: dict[str, Any],
    *,
    max_steps: int = 10_000,
) -> Any:
    """Execute a validated script program in a restricted namespace with step limits."""
    tree = validate_script_source(source)
    instrumented = _StepLimiter().visit(tree)
    ast.fix_missing_locations(instrumented)
    code = compile(instrumented, "<world-script>", "exec")

    steps = 0

    def _tick() -> None:
        nonlocal steps
        steps += 1
        if steps > max_steps:
            raise ProgramError(
                f"Script exceeded maximum execution step limit ({max_steps})",
                code="script_step_limit",
            )

    proxy = _make_script_context_proxy(ctx)
    namespace: dict[str, Any] = {
        "__builtins__": dict(_SAFE_BUILTINS),
        "_tick": _tick,
        "ctx": proxy,
        "args": copy.deepcopy(args),
        "ProgramSpec": ProgramSpec,
        "PermissionPolicy": PermissionPolicy,
    }
    exec(code, namespace, namespace)  # noqa: S102
    entry = namespace.get("main")
    if callable(entry):
        return entry(proxy, copy.deepcopy(args))
    return namespace.get("result")


class _ScriptContextProxy:
    """Thin public-only proxy for script programs without references to world internals."""

    __slots__ = ("_ops",)

    def __init__(self, ops: Mapping[str, Callable[..., Any]]) -> None:
        object.__setattr__(self, "_ops", dict(ops))

    def __setattr__(self, name: str, value: Any) -> None:
        raise IsolationError(f"ExecutionContext attribute {name!r} is read-only")

    def __delattr__(self, name: str) -> None:
        raise IsolationError(f"ExecutionContext attribute {name!r} cannot be deleted")

    @property
    def object_id(self) -> str:
        return self._ops["object_id"]()

    @property
    def self_path(self) -> str:
        return self._ops["self_path"]()

    @property
    def current_location(self) -> str | None:
        return self._ops["current_location"]()

    @property
    def current_location_path(self) -> str:
        return self._ops["current_location_path"]()

    @property
    def action_id(self) -> str:
        return self._ops["action_id"]()

    @property
    def caller_id(self) -> str | None:
        return self._ops["caller_id"]()

    @property
    def reason(self) -> ExecutionReason:
        return self._ops["reason"]()

    def read_self(self) -> ObjectView:
        return self._ops["read_self"]()

    def read_data(self, key: str, default: Any = None) -> Any:
        return self._ops["read_data"](key, default)

    def read_object(self, path: str) -> ObjectView:
        return self._ops["read_object"](path)

    def list_adjacent(self) -> tuple[ObjectView, ...]:
        return self._ops["list_adjacent"]()

    def resolve_path(self, path: str) -> str | None:
        return self._ops["resolve_path"](path)

    def canonical_path(self, object_id: str | None) -> str:
        return self._ops["canonical_path"](object_id)

    def distance(self, from_path: str | None = None, to_path: str | None = None) -> int:
        return self._ops["distance"](from_path, to_path)

    def list_programs(self, path: str | None = None) -> tuple[str, ...]:
        return self._ops["list_programs"](path)

    def write_data(self, key: str, value: Any) -> None:
        self._ops["write_data"](key, value)

    def delete_data(self, key: str) -> bool:
        return self._ops["delete_data"](key)

    def move_step(self, target: str) -> str | None:
        return self._ops["move_step"](target)

    def set_link_target(self, target_id: str | None) -> None:
        self._ops["set_link_target"](target_id)

    def define_program(self, spec: ProgramSpec | dict[str, Any]) -> None:
        self._ops["define_program"](spec)

    def remove_program(self, name: str) -> bool:
        return self._ops["remove_program"](name)

    def set_permissions(self, policy: PermissionPolicy | dict[str, Any]) -> None:
        self._ops["set_permissions"](policy)

    def create_child(
        self,
        name: str,
        *,
        data: dict[str, Any] | None = None,
        programs: Mapping[str, Any] | Sequence[Any] | None = None,
        permissions: PermissionPolicy | dict[str, Any] | None = None,
        link_target: str | None = None,
    ) -> str:
        return self._ops["create_child"](
            name,
            data=data,
            programs=programs,
            permissions=permissions,
            link_target=link_target,
        )

    def remove_child(self, target: str) -> tuple[str, ...]:
        return self._ops["remove_child"](target)

    def create_top_level(
        self,
        name: str,
        *,
        data: dict[str, Any] | None = None,
        programs: Mapping[str, Any] | Sequence[Any] | None = None,
        permissions: PermissionPolicy | dict[str, Any] | None = None,
        link_target: str | None = None,
    ) -> str:
        return self._ops["create_top_level"](
            name,
            data=data,
            programs=programs,
            permissions=permissions,
            link_target=link_target,
        )

    def register_wait(
        self,
        category: EventCategory,
        program_name: str,
        *,
        event_type: str | None = None,
    ) -> str:
        return self._ops["register_wait"](category, program_name, event_type=event_type)

    def unregister_wait(self, waiter_id: str) -> bool:
        return self._ops["unregister_wait"](waiter_id)

    def observe_local_field(self) -> LocalField:
        return self._ops["observe_local_field"]()

    def watch_local_field(self, program_name: str) -> str:
        return self._ops["watch_local_field"](program_name)

    def unwatch_local_field(self, waiter_id: str) -> bool:
        return self._ops["unwatch_local_field"](waiter_id)

    def call(
        self,
        path: str,
        program_name: str,
        args: dict[str, Any] | None = None,
    ) -> Any:
        return self._ops["call"](path, program_name, args)


def _make_script_context_proxy(ctx: ExecutionContext) -> _ScriptContextProxy:
    return _ScriptContextProxy(
        {
            "object_id": lambda: ctx.object_id,
            "self_path": lambda: ctx.self_path,
            "current_location": lambda: ctx.current_location,
            "current_location_path": lambda: ctx.current_location_path,
            "action_id": lambda: ctx.action_id,
            "caller_id": lambda: ctx.caller_id,
            "reason": lambda: ctx.reason,
            "read_self": ctx.read_self,
            "read_data": ctx.read_data,
            "read_object": ctx.read_object,
            "list_adjacent": ctx.list_adjacent,
            "resolve_path": ctx.resolve_path,
            "canonical_path": ctx.canonical_path,
            "distance": ctx.distance,
            "list_programs": ctx.list_programs,
            "write_data": ctx.write_data,
            "delete_data": ctx.delete_data,
            "move_step": ctx.move_step,
            "set_link_target": ctx.set_link_target,
            "define_program": ctx.define_program,
            "remove_program": ctx.remove_program,
            "set_permissions": ctx.set_permissions,
            "create_child": ctx.create_child,
            "remove_child": ctx.remove_child,
            "create_top_level": ctx.create_top_level,
            "register_wait": ctx.register_wait,
            "unregister_wait": ctx.unregister_wait,
            "observe_local_field": ctx.observe_local_field,
            "watch_local_field": ctx.watch_local_field,
            "unwatch_local_field": ctx.unwatch_local_field,
            "call": ctx.call,
        }
    )


# ---------------------------------------------------------------------------
# ExecutionContext (process-style isolation bound strictly to one object)
# ---------------------------------------------------------------------------


class ExecutionContext:
    """Isolated execution context bound exclusively to one target object.

    Every mutating operation modifies only the bound object (or creates a new
    object without altering any other existing object). Changing another object
    is possible only via ``call(path, program_name, args)``.
    """

    def __init__(
        self,
        *,
        object_id: str,
        action_id: str,
        reason: ExecutionReason,
        caller_id: str | None,
        callbacks: Mapping[str, Callable[..., Any]],
    ) -> None:
        self._object_id = object_id
        self._action_id = action_id
        self._reason = reason
        self._caller_id = caller_id
        self._callbacks = dict(callbacks)
        self._active = True

    def _ensure_active(self) -> None:
        if not self._active:
            raise IsolationError(
                f"ExecutionContext for {self._object_id!r} ({self._action_id}) is no longer active"
            )

    def _deactivate(self) -> None:
        self._active = False

    @property
    def object_id(self) -> str:
        return self._object_id

    @property
    def action_id(self) -> str:
        return self._action_id

    @property
    def reason(self) -> ExecutionReason:
        return self._reason

    @property
    def caller_id(self) -> str | None:
        return self._caller_id

    @property
    def self_path(self) -> str:
        self._ensure_active()
        return self._callbacks["canonical_path"](self._object_id)

    @property
    def current_location(self) -> str | None:
        self._ensure_active()
        return self._callbacks["current_location"]()

    @property
    def current_location_path(self) -> str:
        self._ensure_active()
        return self._callbacks["canonical_path"](self._callbacks["current_location"]())

    # -- Read operations --

    def read_self(self) -> ObjectView:
        self._ensure_active()
        return self._callbacks["read_self"]()

    def read_data(self, key: str, default: Any = None) -> Any:
        self._ensure_active()
        if not isinstance(key, str) or not key:
            raise WorldError("Data key must be a non-empty string", code="invalid_data")
        return self._callbacks["read_data"](key, default)

    def read_object(self, path: str) -> ObjectView:
        self._ensure_active()
        return self._callbacks["read_object"](path)

    def list_adjacent(self) -> tuple[ObjectView, ...]:
        self._ensure_active()
        return self._callbacks["list_adjacent"]()

    def resolve_path(self, path: str) -> str | None:
        self._ensure_active()
        return self._callbacks["resolve_path"](path)

    def canonical_path(self, object_id: str | None) -> str:
        self._ensure_active()
        return self._callbacks["canonical_path"](object_id)

    def distance(self, from_path: str | None = None, to_path: str | None = None) -> int:
        self._ensure_active()
        return self._callbacks["distance"](from_path, to_path)

    def list_programs(self, path: str | None = None) -> tuple[str, ...]:
        self._ensure_active()
        return self._callbacks["list_programs"](path)

    # -- Self-bound write operations (no external target parameter) --

    def write_data(self, key: str, value: Any) -> None:
        self._ensure_active()
        if not isinstance(key, str) or not key:
            raise WorldError("Data key must be a non-empty string", code="invalid_data")
        cleaned = validate_json_value(value, field_path=f"data.{key}")
        self._callbacks["write_data"](key, cleaned)

    def delete_data(self, key: str) -> bool:
        self._ensure_active()
        if not isinstance(key, str) or not key:
            raise WorldError("Data key must be a non-empty string", code="invalid_data")
        return self._callbacks["delete_data"](key)

    def move_step(self, target: str) -> str | None:
        self._ensure_active()
        return self._callbacks["move_step"](target)

    def set_link_target(self, target_id: str | None) -> None:
        self._ensure_active()
        self._callbacks["set_link_target"](target_id)

    def define_program(self, spec: ProgramSpec | dict[str, Any]) -> None:
        self._ensure_active()
        program = ProgramSpec.from_dict(spec)
        if program.mode == "script":
            validate_script_source(program.source or "")
        self._callbacks["define_program"](program)

    def remove_program(self, name: str) -> bool:
        self._ensure_active()
        return self._callbacks["remove_program"](name)

    def set_permissions(self, policy: PermissionPolicy | dict[str, Any]) -> None:
        self._ensure_active()
        parsed = PermissionPolicy.from_dict(policy)
        self._callbacks["set_permissions"](parsed)

    def create_child(
        self,
        name: str,
        *,
        data: dict[str, Any] | None = None,
        programs: Mapping[str, Any] | Sequence[Any] | None = None,
        permissions: PermissionPolicy | dict[str, Any] | None = None,
        link_target: str | None = None,
    ) -> str:
        self._ensure_active()
        return self._callbacks["create_child"](
            name,
            data=data,
            programs=programs,
            permissions=permissions,
            link_target=link_target,
        )

    def remove_child(self, target: str) -> tuple[str, ...]:
        self._ensure_active()
        return self._callbacks["remove_child"](target)

    def create_top_level(
        self,
        name: str,
        *,
        data: dict[str, Any] | None = None,
        programs: Mapping[str, Any] | Sequence[Any] | None = None,
        permissions: PermissionPolicy | dict[str, Any] | None = None,
        link_target: str | None = None,
    ) -> str:
        self._ensure_active()
        return self._callbacks["create_top_level"](
            name,
            data=data,
            programs=programs,
            permissions=permissions,
            link_target=link_target,
        )

    def register_wait(
        self,
        category: EventCategory,
        program_name: str,
        *,
        event_type: str | None = None,
    ) -> str:
        self._ensure_active()
        validate_event_category(category)
        return self._callbacks["register_wait"](category, program_name, event_type=event_type)

    def unregister_wait(self, waiter_id: str) -> bool:
        self._ensure_active()
        return self._callbacks["unregister_wait"](waiter_id)

    # -- Strictly local spatial-field perception (clauses 5.4, 4.1) --

    def observe_local_field(self) -> LocalField:
        self._ensure_active()
        return self._callbacks["observe_local_field"]()

    def watch_local_field(self, program_name: str) -> str:
        self._ensure_active()
        return self._callbacks["watch_local_field"](program_name)

    def unwatch_local_field(self, waiter_id: str) -> bool:
        self._ensure_active()
        return self._callbacks["unwatch_local_field"](waiter_id)

    # -- Cross-object call via path --

    def call(
        self,
        path: str,
        program_name: str,
        args: dict[str, Any] | None = None,
    ) -> Any:
        self._ensure_active()
        safe_args: dict[str, Any] = {}
        if args is not None:
            if not isinstance(args, dict):
                raise ProgramError("Call arguments must be a dictionary", code="invalid_args")
            safe_args = validate_json_value(args, field_path="args")
        return self._callbacks["call"](path, program_name, safe_args)


# ---------------------------------------------------------------------------
# Standard reusable handlers (mounted only on objects that explicitly declare them)
# ---------------------------------------------------------------------------


def _std_read_self(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
    return ctx.read_self().to_dict()


def _std_read_data(ctx: ExecutionContext, args: dict[str, Any]) -> Any:
    if "key" in args:
        return ctx.read_data(args["key"], args.get("default"))
    return ctx.read_self().to_dict()["data"]


def _std_write_data(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
    if "key" not in args:
        raise ProgramError("std.write_data requires 'key'", code="invalid_args")
    ctx.write_data(args["key"], args.get("value"))
    return {"key": args["key"], "value": ctx.read_data(args["key"])}


def _std_delete_data(ctx: ExecutionContext, args: dict[str, Any]) -> bool:
    if "key" not in args:
        raise ProgramError("std.delete_data requires 'key'", code="invalid_args")
    return ctx.delete_data(args["key"])


def _std_move_step(ctx: ExecutionContext, args: dict[str, Any]) -> str:
    if "target" not in args:
        raise ProgramError("std.move_step requires 'target'", code="invalid_args")
    new_loc = ctx.move_step(args["target"])
    return ctx.canonical_path(new_loc)


def _std_set_permissions(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
    if "permissions" not in args:
        raise ProgramError("std.set_permissions requires 'permissions'", code="invalid_args")
    policy = PermissionPolicy.from_dict(args["permissions"])
    ctx.set_permissions(policy)
    return policy.to_dict()


def _std_set_link_target(ctx: ExecutionContext, args: dict[str, Any]) -> str | None:
    if "target_path" in args:
        target_path = args["target_path"]
        target_id = None if target_path is None else ctx.resolve_path(target_path)
    elif "target_id" in args:
        target_id = args["target_id"]
    else:
        raise ProgramError("std.set_link_target requires 'target_id' or 'target_path'", code="invalid_args")
    ctx.set_link_target(target_id)
    return target_id


def _std_create_child(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, str]:
    if "name" not in args:
        raise ProgramError("std.create_child requires 'name'", code="invalid_args")
    link_target = args.get("link_target")
    if link_target is None and args.get("link_target_path") is not None:
        link_target = ctx.resolve_path(args["link_target_path"])
    obj_id = ctx.create_child(
        args["name"],
        data=args.get("data"),
        programs=args.get("programs"),
        permissions=args.get("permissions"),
        link_target=link_target,
    )
    return {"object_id": obj_id, "path": ctx.canonical_path(obj_id)}


def _std_remove_child(ctx: ExecutionContext, args: dict[str, Any]) -> list[str]:
    if "target" not in args:
        raise ProgramError("std.remove_child requires 'target'", code="invalid_args")
    return list(ctx.remove_child(args["target"]))


def _std_create_top_level(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, str]:
    if "name" not in args:
        raise ProgramError("std.create_top_level requires 'name'", code="invalid_args")
    link_target = args.get("link_target")
    if link_target is None and args.get("link_target_path") is not None:
        link_target = ctx.resolve_path(args["link_target_path"])
    obj_id = ctx.create_top_level(
        args["name"],
        data=args.get("data"),
        programs=args.get("programs"),
        permissions=args.get("permissions"),
        link_target=link_target,
    )
    return {"object_id": obj_id, "path": ctx.canonical_path(obj_id)}


def _std_list_adjacent(ctx: ExecutionContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"object_id": view.object_id, "name": view.name, "path": view.path}
        for view in ctx.list_adjacent()
    ]


def _std_list_programs(ctx: ExecutionContext, args: dict[str, Any]) -> list[str]:
    return list(ctx.list_programs(args.get("path")))


def _std_read_object(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
    if "path" not in args:
        raise ProgramError("std.read_object requires 'path'", code="invalid_args")
    return ctx.read_object(args["path"]).to_dict()


def _std_define_program(ctx: ExecutionContext, args: dict[str, Any]) -> str:
    if "program" not in args:
        raise ProgramError("std.define_program requires 'program'", code="invalid_args")
    spec = ProgramSpec.from_dict(args["program"])
    ctx.define_program(spec)
    return spec.name


def _std_remove_program(ctx: ExecutionContext, args: dict[str, Any]) -> bool:
    if "name" not in args:
        raise ProgramError("std.remove_program requires 'name'", code="invalid_args")
    return ctx.remove_program(args["name"])


def _std_register_wait(ctx: ExecutionContext, args: dict[str, Any]) -> str:
    if "category" not in args or "program" not in args:
        raise ProgramError("std.register_wait requires 'category' and 'program'", code="invalid_args")
    return ctx.register_wait(args["category"], args["program"], event_type=args.get("event_type"))


def _std_unregister_wait(ctx: ExecutionContext, args: dict[str, Any]) -> bool:
    if "waiter_id" not in args:
        raise ProgramError("std.unregister_wait requires 'waiter_id'", code="invalid_args")
    return ctx.unregister_wait(args["waiter_id"])


_FORBIDDEN_LOCAL_FIELD_ARGS: frozenset[str] = frozenset(
    {"location", "path", "target", "target_location"}
)


def _reject_cross_location_args(handler_name: str, args: dict[str, Any]) -> None:
    forbidden = sorted(_FORBIDDEN_LOCAL_FIELD_ARGS.intersection(args.keys()))
    if forbidden:
        raise IsolationError(
            f"{handler_name} is strictly bound to current_location and forbids cross-location arguments: {forbidden}"
        )


def _std_observe_local_field(ctx: ExecutionContext, args: dict[str, Any]) -> dict[str, Any]:
    _reject_cross_location_args("std.observe_local_field", args)
    return ctx.observe_local_field().to_dict()


def _std_watch_local_field(ctx: ExecutionContext, args: dict[str, Any]) -> str:
    _reject_cross_location_args("std.watch_local_field", args)
    if "program" not in args:
        raise ProgramError("std.watch_local_field requires 'program'", code="invalid_args")
    return ctx.watch_local_field(args["program"])


def _std_unwatch_local_field(ctx: ExecutionContext, args: dict[str, Any]) -> bool:
    if "waiter_id" not in args:
        raise ProgramError("std.unwatch_local_field requires 'waiter_id'", code="invalid_args")
    return ctx.unwatch_local_field(args["waiter_id"])


def _std_call(ctx: ExecutionContext, args: dict[str, Any]) -> Any:
    if "path" not in args or "program" not in args:
        raise ProgramError("std.call requires 'path' and 'program'", code="invalid_args")
    return ctx.call(args["path"], args["program"], args.get("args"))


def _std_noop(ctx: ExecutionContext, args: dict[str, Any]) -> None:
    return None


STANDARD_HANDLERS: dict[str, ProgramHandler] = {
    "std.read_self": _std_read_self,
    "std.read_data": _std_read_data,
    "std.write_data": _std_write_data,
    "std.delete_data": _std_delete_data,
    "std.move_step": _std_move_step,
    "std.set_permissions": _std_set_permissions,
    "std.set_link_target": _std_set_link_target,
    "std.create_child": _std_create_child,
    "std.remove_child": _std_remove_child,
    "std.create_top_level": _std_create_top_level,
    "std.list_adjacent": _std_list_adjacent,
    "std.list_programs": _std_list_programs,
    "std.read_object": _std_read_object,
    "std.define_program": _std_define_program,
    "std.remove_program": _std_remove_program,
    "std.register_wait": _std_register_wait,
    "std.unregister_wait": _std_unregister_wait,
    "std.observe_local_field": _std_observe_local_field,
    "std.watch_local_field": _std_watch_local_field,
    "std.unwatch_local_field": _std_unwatch_local_field,
    "std.call": _std_call,
    "std.noop": _std_noop,
}

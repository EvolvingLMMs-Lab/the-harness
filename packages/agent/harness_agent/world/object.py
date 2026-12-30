"""Unified object storage model, program definitions, and immutable snapshots."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import math
from types import MappingProxyType
from typing import Any, Literal, Mapping, Sequence

from harness_agent.world.errors import ContainmentError, ProgramError, WorldError
from harness_agent.world.permissions import PermissionPolicy, default_permission_policy

TOP_LEVEL = "/"
ProgramMode = Literal["script", "handler"]


def validate_object_name(name: Any) -> str:
    """Validate an object's segment name within its container or top level."""
    if not isinstance(name, str) or not name:
        raise ContainmentError("Object name must be a non-empty string")
    if name in (".", ".."):
        raise ContainmentError(f"Object name cannot be {name!r}")
    for ch in name:
        if ch in ("/", "\\") or ord(ch) < 32 or ord(ch) == 127:
            raise ContainmentError(f"Object name contains illegal character: {name!r}")
    return name


def validate_program_name(name: Any) -> str:
    """Validate a program identifier inside an object's program table."""
    if not isinstance(name, str) or not name or name != name.strip():
        raise ProgramError(f"Invalid program name: {name!r}", code="invalid_program_name")
    for ch in name:
        if ord(ch) < 32 or ord(ch) == 127:
            raise ProgramError(f"Program name contains control character: {name!r}", code="invalid_program_name")
    return name


def validate_json_value(value: Any, *, field_path: str = "data") -> Any:
    """Validate that a value is JSON-serializable and return a detached deep copy."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise WorldError(f"Non-finite float in {field_path}", code="invalid_data")
        return value
    if isinstance(value, list):
        return [validate_json_value(item, field_path=f"{field_path}[{idx}]") for idx, item in enumerate(value)]
    if isinstance(value, tuple):
        return [validate_json_value(item, field_path=f"{field_path}[{idx}]") for idx, item in enumerate(value)]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str):
                raise WorldError(f"Dictionary keys in {field_path} must be strings", code="invalid_data")
            result[k] = validate_json_value(v, field_path=f"{field_path}.{k}")
        return result
    raise WorldError(
        f"Value in {field_path} is not JSON-serializable: {type(value).__name__}",
        code="invalid_data",
    )


def _freeze_mapping(value: Any) -> Any:
    """Return a detached copy where mappings are immutable MappingProxyType wrappers."""
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze_mapping(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_freeze_mapping(item) for item in value]
    return copy.deepcopy(value)


def _unfreeze_value(value: Any) -> Any:
    """Convert frozen MappingProxyType trees back into plain JSON-serializable objects."""
    if isinstance(value, Mapping):
        return {k: _unfreeze_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unfreeze_value(item) for item in value]
    return copy.deepcopy(value)


@dataclass(frozen=True)
class ProgramSpec:
    """Definition of an executable program stored in an object's content."""

    name: str
    mode: ProgramMode
    source: str | None = None
    handler: str | None = None
    description: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", validate_program_name(self.name))
        if self.mode not in ("script", "handler"):
            raise ProgramError(f"Unsupported program mode: {self.mode!r}", code="invalid_program")
        if self.mode == "script":
            if not isinstance(self.source, str) or not self.source.strip():
                raise ProgramError(f"Script program {self.name!r} requires non-empty source", code="invalid_program")
            if self.handler is not None:
                raise ProgramError(f"Script program {self.name!r} cannot specify handler", code="invalid_program")
        else:
            if not isinstance(self.handler, str) or not self.handler.strip():
                raise ProgramError(f"Handler program {self.name!r} requires non-empty handler", code="invalid_program")
            if self.source is not None:
                raise ProgramError(f"Handler program {self.name!r} cannot specify source", code="invalid_program")
        if not isinstance(self.description, str):
            raise ProgramError(f"Program description must be a string", code="invalid_program")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "mode": self.mode,
        }
        if self.source is not None:
            payload["source"] = self.source
        if self.handler is not None:
            payload["handler"] = self.handler
        if self.description:
            payload["description"] = self.description
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | ProgramSpec) -> ProgramSpec:
        if isinstance(raw, ProgramSpec):
            return raw
        if not isinstance(raw, dict):
            raise ProgramError("Program definition must be a mapping", code="invalid_program")
        return cls(
            name=raw["name"],
            mode=raw["mode"],
            source=raw.get("source"),
            handler=raw.get("handler"),
            description=raw.get("description", ""),
        )


def normalize_programs(
    programs: Mapping[str, ProgramSpec | dict[str, Any]] | Sequence[ProgramSpec | dict[str, Any]] | None,
) -> dict[str, ProgramSpec]:
    """Normalize a mapping or sequence of ProgramSpec definitions into a validated dict."""
    if not programs:
        return {}
    result: dict[str, ProgramSpec] = {}
    if isinstance(programs, Mapping):
        for key, raw_spec in programs.items():
            if isinstance(raw_spec, dict) and "name" not in raw_spec:
                raw_spec = {**raw_spec, "name": key}
            spec = ProgramSpec.from_dict(raw_spec)
            if spec.name != key:
                raise ProgramError(
                    f"Program key {key!r} does not match spec name {spec.name!r}",
                    code="invalid_program",
                )
            result[spec.name] = spec
    else:
        for raw_spec in programs:
            spec = ProgramSpec.from_dict(raw_spec)
            if spec.name in result:
                raise ProgramError(f"Duplicate program name: {spec.name!r}", code="invalid_program")
            result[spec.name] = spec
    return result


@dataclass
class ObjectContent:
    """Mutable internal content of a world object (never exposed directly)."""

    current_location: str | None = None
    link_target: str | None = None
    programs: dict[str, ProgramSpec] = field(default_factory=dict)
    permissions: PermissionPolicy = field(default_factory=default_permission_policy)
    data: dict[str, Any] = field(default_factory=dict)

    def clone(self) -> ObjectContent:
        return ObjectContent(
            current_location=self.current_location,
            link_target=self.link_target,
            programs=dict(self.programs),
            permissions=self.permissions,
            data=copy.deepcopy(self.data),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_location": self.current_location,
            "link_target": self.link_target,
            "programs": {name: self.programs[name].to_dict() for name in sorted(self.programs)},
            "permissions": self.permissions.to_dict(),
            "data": copy.deepcopy(self.data),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ObjectContent:
        if not isinstance(raw, dict):
            raise WorldError("Object content must be a mapping", code="invalid_object")
        data = validate_json_value(raw.get("data", {}), field_path="content.data")
        if not isinstance(data, dict):
            raise WorldError("Object content.data must be a mapping", code="invalid_data")
        return cls(
            current_location=raw.get("current_location"),
            link_target=raw.get("link_target"),
            programs=normalize_programs(raw.get("programs", {})),
            permissions=PermissionPolicy.from_dict(raw.get("permissions")),
            data=data,
        )


@dataclass(frozen=True)
class ObjectView:
    """Immutable, detached snapshot of an object.

    Mutating any part of an ObjectView cannot affect world storage.
    """

    object_id: str
    name: str
    parent_id: str | None
    path: str
    current_location: str | None
    link_target: str | None
    programs: Mapping[str, ProgramSpec]
    permissions: PermissionPolicy
    data: Mapping[str, Any]
    revision: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "object_id": self.object_id,
            "name": self.name,
            "parent_id": self.parent_id,
            "path": self.path,
            "current_location": self.current_location,
            "link_target": self.link_target,
            "programs": {name: self.programs[name].to_dict() for name in sorted(self.programs)},
            "permissions": self.permissions.to_dict(),
            "data": _unfreeze_value(self.data),
            "revision": self.revision,
        }


@dataclass
class WorldObjectRecord:
    """Unified internal storage record for every object in the world.

    All objects share this single schema with no classification or privilege fields.
    """

    object_id: str
    name: str
    parent_id: str | None
    content: ObjectContent
    revision: int = 1

    def clone(self) -> WorldObjectRecord:
        return WorldObjectRecord(
            object_id=self.object_id,
            name=self.name,
            parent_id=self.parent_id,
            content=self.content.clone(),
            revision=self.revision,
        )

    def to_view(self, *, path: str) -> ObjectView:
        return ObjectView(
            object_id=self.object_id,
            name=self.name,
            parent_id=self.parent_id,
            path=path,
            current_location=self.content.current_location,
            link_target=self.content.link_target,
            programs=MappingProxyType(dict(sorted(self.content.programs.items()))),
            permissions=self.content.permissions,
            data=_freeze_mapping(self.content.data),
            revision=self.revision,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "object_id": self.object_id,
            "name": self.name,
            "parent_id": self.parent_id,
            "content": self.content.to_dict(),
            "revision": self.revision,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> WorldObjectRecord:
        if not isinstance(raw, dict):
            raise WorldError("Object record must be a mapping", code="invalid_object")
        object_id = raw.get("object_id")
        if not isinstance(object_id, str) or not object_id:
            raise WorldError("Object record requires non-empty object_id", code="invalid_object")
        name = validate_object_name(raw.get("name"))
        parent_id = raw.get("parent_id")
        if parent_id is not None and (not isinstance(parent_id, str) or not parent_id):
            raise ContainmentError(f"Invalid parent_id: {parent_id!r}")
        raw_revision = raw.get("revision", 1)
        if isinstance(raw_revision, bool) or not isinstance(raw_revision, int) or raw_revision < 1:
            raise WorldError(f"Invalid object revision: {raw_revision!r}", code="invalid_object")
        content = ObjectContent.from_dict(raw.get("content", {}))
        return cls(
            object_id=object_id,
            name=name,
            parent_id=parent_id,
            content=content,
            revision=raw_revision,
        )


@dataclass(frozen=True)
class ObjectSpec:
    """Declaration for creating an initial object during World.boot()."""

    name: str
    parent: str | None = None
    object_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    programs: Mapping[str, ProgramSpec | dict[str, Any]] | Sequence[ProgramSpec | dict[str, Any]] = field(
        default_factory=dict
    )
    permissions: PermissionPolicy | dict[str, Any] | None = None
    link_target: str | None = None
    link_target_path: str | None = None

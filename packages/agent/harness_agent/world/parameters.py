"""What a program takes: for each of its arguments by name, `{"required": true or false, "about": text, "schema": schema}`. A native program has it in its attribute
`parameters`, which `takes` sets; for one that is source it is in the content of the object, next to the program. It is for whoever wants to call the program. A program can be without.

The schema is a JSON Schema, as the programs of whatever is connected to the App come with one: of these it is handed on as it is. `{}` is of any value. Two things are said in it that JSON Schema
leaves to whoever writes one:
- `format`, what a value names: `PATH` an object of the world, `TIME` seconds since the epoch (or, if it can be a text, a local time in the form of ISO 8601), `BYTES` bytes, as a model writes
  them, `{"$bytes": base64}`. The App adds `participant` and `group`.
- of a list of types the first is the one that a value usually has.

A call is not checked against it: a program knows itself what it takes, and says so to who calls it. `check` is for calls that are written down to be made later, when nobody who wrote them is there
to be told (`harness_agent.agent.nodes`).

CHOICE, REPLACEABLE: JSON Schema, and which of its words `check` knows. It lets pass what it does not know."""

from __future__ import annotations

import base64
import binascii
import copy
import json
import math
import re
from collections.abc import Callable, Mapping
from typing import Any

# Not the names that others give to something else: `path` is of a file in the schemas that Python programs generate.
PATH = "object-path"
TIME = "epoch-time"
BYTES = "bytes"

ANYTHING: dict[str, Any] = {}
A_TEXT = {"type": "string", "minLength": 1}
ANY_TEXT = {"type": "string"}  # also an empty one
YES_OR_NO = {"type": "boolean"}
A_NUMBER = {"type": "number"}
WHOLE = {"type": "integer"}
COUNTED = {"type": "integer", "minimum": 0}  # from 0 on
SOME_SECONDS = {"type": "number", "exclusiveMinimum": 0}
A_TIME = {"type": "number", "format": TIME}
A_PATH = {"type": "string", "format": PATH, "minLength": 1}
SOME_FIELDS = {"type": "object"}
SOME_BYTES = {"type": "object", "format": BYTES, "properties": {"$bytes": {"type": "string"}}, "required": ["$bytes"], "additionalProperties": False}
A_CALL = {"type": "object", "properties": {"path": A_PATH, "program": A_TEXT, "arguments": SOME_FIELDS}, "required": ["path", "program"], "additionalProperties": False}

Declared = Mapping[str, tuple[str, Mapping[str, Any]]]  # what an argument is, in words and as a schema, by its name


def up_to(most: int) -> dict[str, Any]:
    """How many at most: a number from 1 to this one."""
    return {"type": "integer", "minimum": 1, "maximum": most}


def one_of(*values: Any) -> dict[str, Any]:
    return {"enum": list(values)}


def list_of(schema: Mapping[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": schema}


def fields_of(*, more: Mapping[str, Any] | None = None, **needed: Mapping[str, Any]) -> dict[str, Any]:
    """Named fields: those that there have to be, `more` that there can be, and no others."""
    return {"type": "object", "properties": needed | dict(more or {}), "required": list(needed), "additionalProperties": False}


def named(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Named fields, of which each is like this."""
    return {"type": "object", "additionalProperties": schema}


def either(*schemas: Mapping[str, Any]) -> dict[str, Any]:
    return {"anyOf": list(schemas)}


def or_null(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The same, or null, which says that there is none."""
    if "enum" in schema:
        return {**schema, "enum": [*schema["enum"], None]}
    if "anyOf" in schema:
        return {**schema, "anyOf": [*schema["anyOf"], {"type": "null"}]}
    types = schema["type"]
    return {**schema, "type": [*([types] if isinstance(types, str) else types), "null"]}


def takes(required: Declared | None = None, optional: Declared | None = None) -> Callable[[Any], Any]:
    """Say of a native program which arguments it takes, each by its name with a word on what it is and its schema."""
    def say(program: Any) -> Any:
        program.parameters = {name: {"required": needed, "about": about, "schema": schema}
                              for given, needed in ((required, True), (optional, False)) for name, (about, schema) in (given or {}).items()}
        return program

    return say


def said_to_take(said: Any) -> dict[str, dict[str, Any]] | None:
    """What is said that a program takes, as a copy; None if nothing is, or nothing that can be read."""
    if not isinstance(said, dict):
        return None
    found = {}
    for name, one in said.items():
        if not isinstance(one, dict) or not isinstance(one.get("required"), bool) or not isinstance(one.get("about"), str) or not isinstance(one.get("schema", ANYTHING), dict):
            return None
        found[name] = {"required": one["required"], "about": one["about"], "schema": copy.deepcopy(one.get("schema", ANYTHING))}
    return found


def check_names(program: str, said: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
    """Raises if there is an argument that a program is not said to take, or not one that it needs."""
    if unknown := set(arguments) - set(said):
        raise ValueError(f"{program!r} takes {', '.join(said) or 'nothing'}, not {', '.join(sorted(unknown))}")
    if missing := [name for name, one in said.items() if one["required"] and name not in arguments]:
        raise ValueError(f"{program!r} needs {', '.join(missing)}")


def check(program: str, said: Mapping[str, Any], arguments: Mapping[str, Any]) -> None:
    """Raises if these are not such arguments as a program is said to take, and says which one is not."""
    check_names(program, said, arguments)
    for name, value in arguments.items():
        if (wrong := _wrong(said[name].get("schema", ANYTHING), value, name)) is not None:
            raise ValueError(f"{program!r} does not take this: {wrong}")


# What a value is, by the name of its type in a schema.
_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda value: isinstance(value, str), "boolean": lambda value: isinstance(value, bool), "null": lambda value: value is None,
    "integer": lambda value: type(value) is int, "number": lambda value: type(value) in (int, float) and _finite(value),
    "array": lambda value: isinstance(value, list), "object": lambda value: isinstance(value, Mapping)}
_CALLED = {"string": "text", "integer": "a whole number", "number": "a number", "boolean": "true or false", "array": "a list", "object": "named fields", "null": "null"}
# The words of a schema that bound a value: which values they are about, whether one is within, and how that is said.
_BOUNDS: dict[str, tuple[Callable[[Any], bool], Callable[[Any, Any], bool], str]] = {
    "minimum": (_TYPES["number"], lambda value, bound: value >= bound, "at least {}"), "exclusiveMinimum": (_TYPES["number"], lambda value, bound: value > bound, "above {}"),
    "maximum": (_TYPES["number"], lambda value, bound: value <= bound, "at most {}"),
    "minLength": (_TYPES["string"], lambda value, bound: len(value) >= bound, "of at least {} characters"),
    "maxLength": (_TYPES["string"], lambda value, bound: len(value) <= bound, "of at most {} characters")}


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:  # an int beyond every float
        return False


def _types(schema: Mapping[str, Any]) -> list[str]:
    """The types that a value can have; none if the schema does not say it, or names one that is not known."""
    given = schema.get("type")
    given = given if isinstance(given, list) else [given]
    return given if all(isinstance(one, str) and one in _TYPES for one in given) else []


def in_words(schema: Mapping[str, Any]) -> str:
    """What a schema says that a value is; empty if it says nothing of that."""
    if isinstance(any_of := schema.get("anyOf"), list):
        return " or ".join(dict.fromkeys(filter(None, (in_words(one) for one in any_of if isinstance(one, Mapping)))))
    kinds = [_CALLED[one] for one in _types(schema)]
    if schema.get("format") == TIME:
        kinds = [{"a number": "seconds since the epoch", "text": "a local time such as 2026-12-25T09:00"}.get(one, one) for one in kinds]
    elif schema.get("format") == PATH:
        kinds = ["the path of an object" if one == "text" else one for one in kinds]
    elif schema.get("format") == BYTES:
        kinds = ["bytes"]
    said = [" or ".join(kinds)]
    if isinstance(values := schema.get("enum"), list):
        said.append(f"one of {', '.join('null' if one is None else str(one) for one in values)}")
    said += [how.format(schema[word]) for word, (_, _, how) in _BOUNDS.items() if _TYPES["number"](schema.get(word)) and not (word == "minLength" and schema[word] == 1)]
    return ", ".join(filter(None, said))


def _wrong(schema: Any, value: Any, name: str) -> str | None:
    """Which value is not as the schema says, and what it should be; None if it is as it says. What of the schema cannot be read says nothing."""
    if not isinstance(schema, Mapping):
        return None
    if isinstance(value, (bytes, bytearray)):
        value = {"$bytes": base64.b64encode(value).decode()}
    is_not = f"`{name}` is {in_words(schema)}, not {_short(value)}"
    if isinstance(any_of := schema.get("anyOf"), list) and any_of:
        inside = [_wrong(one, value, name) for one in any_of]
        if None not in inside:
            return is_not
    if isinstance(values := schema.get("enum"), list) and not any(_same(value, one) for one in values):
        return is_not
    types = _types(schema)
    if types and not any(_TYPES[one](value) for one in types):
        return is_not
    if schema.get("minLength") and value == "" or schema.get("minItems") and value == []:
        return f"`{name}` is empty"
    for word, (about, within, _) in _BOUNDS.items():
        if about(value) and _TYPES["number"](schema.get(word)) and not within(value, schema[word]):
            return is_not
    if schema.get("format") == TIME and isinstance(value, str) and not _local_time(value) or schema.get("format") == BYTES and isinstance(value, Mapping) and not _base64(value.get("$bytes")):
        return is_not
    if isinstance(value, list) and "items" in schema:
        return next((wrong for number, one in enumerate(value) if (wrong := _wrong(schema["items"], one, f"{name}[{number}]")) is not None), None)
    if isinstance(value, Mapping):
        return _wrong_fields(schema, value, name)
    return None


def _wrong_fields(schema: Mapping[str, Any], value: Mapping[str, Any], name: str) -> str | None:
    known = schema["properties"] if isinstance(schema.get("properties"), Mapping) else {}
    needed = schema["required"] if isinstance(schema.get("required"), list) else []
    if missing := [one for one in needed if one not in value]:
        return f"`{name}` needs {', '.join(map(str, missing))}"
    if schema.get("additionalProperties") is False and "patternProperties" not in schema and (unknown := set(value) - set(known)):
        return f"`{name}` has {', '.join(known) or 'no fields'}, not {', '.join(sorted(map(str, unknown)))}"
    others = schema.get("additionalProperties") if "patternProperties" not in schema else None
    return next((wrong for field, one in value.items() if (wrong := _wrong(known.get(field, others), one, f"{name}.{field}")) is not None), None)


def _same(value: Any, other: Any) -> bool:
    return value == other and isinstance(value, bool) == isinstance(other, bool)


_LOCAL_TIME = re.compile(r"(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?:[T ](?:[01]\d|2[0-3])(?::[0-5]\d(?::[0-5]\d(?:\.\d{1,6})?)?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?)?", re.ASCII)


def _local_time(value: str) -> bool:
    if (found := _LOCAL_TIME.fullmatch(value)) is None:
        return False
    year, month, day = map(int, found.groups())
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    return year > 0 and day <= (31, 28 + leap, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[month - 1]


def _base64(value: Any) -> bool:
    try:
        base64.b64decode(value, validate=True)
    except (TypeError, ValueError, binascii.Error):
        return False
    return True


def _short(value: Any) -> str:
    said = json.dumps(value, ensure_ascii=False, default=str)
    return said if len(said) <= 80 else f"{said[:80]}..."

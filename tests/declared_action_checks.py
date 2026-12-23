"""What the actions a world object declares (`DeclaresActions`) are held to, whatever the object."""

from __future__ import annotations

import json
import re
import unittest
from collections.abc import Iterator, Mapping
from typing import Any

KEYWORDS = {"type", "properties", "required", "items", "enum", "description", "additionalProperties"}
TYPES: dict[str, Any] = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None), "integer": int, "number": (int, float),
}
# Phrasings that tell someone what to do, how often, in what style, or that suggest doing it (hard rule 3 of
# the design). The check is lexical: a phrasing that is not listed passes.
INSTRUCTIONS = re.compile(
    r"\b(?:should|must|ought|please|always|never|remember|prefer(?:ably)?|avoid|consider|recommend(?:ed)?|suggest(?:ed)?|"
    r"try to|be sure|make sure|need to|have to|feel free|good idea|you|your|whenever|"
    r"often|regularly|periodically|frequently|every (?:\w+ )?(?:minute|hour|day|week|time)|per (?:hour|day|week)|"
    r"tone|style|friendly|polite|concise|brief|natural(?:ly)?|proactive(?:ly)?|initiative|use (?:this|it) (?:when|to|for|if))\b"
)


def schemas(schema: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    yield schema
    for sub in (*schema.get("properties", {}).values(), *([schema["items"]] if "items" in schema else ())):
        yield from schemas(sub)


def misfit(value: Any, schema: Mapping[str, Any], at: str = "args") -> str:
    """How `value` fails the schema, or ''."""
    names = [schema["type"]] if isinstance(schema["type"], str) else schema["type"]
    if not any(isinstance(value, TYPES[n]) and (n == "boolean" or not isinstance(value, bool)) for n in names):
        return f"{at} is not {names}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{at} is not one of {schema['enum']}"
    if isinstance(value, dict):
        lacks = [n for n in schema.get("required", ()) if n not in value]
        extra = [n for n in value if n not in schema.get("properties", {})]
        if lacks or extra:
            return f"{at} lacks {lacks} and has undeclared {extra}"
        return next(filter(None, (misfit(v, schema["properties"][n], f"{at}.{n}") for n, v in value.items())), "")
    if isinstance(value, list) and "items" in schema:
        return next(filter(None, (misfit(v, schema["items"], f"{at}[]") for v in value)), "")
    return ""


def check_form(test: unittest.TestCase, declared: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The form every declaration has, and that its texts hold no behaviour instruction; the parameters by action."""
    json.dumps(declared, allow_nan=False)
    for one in declared:
        with test.subTest(action=one.get("action")):
            test.assertEqual(set(one), {"action", "description", "parameters"})
            test.assertRegex(one["description"], r"^[A-Z].*[^.]\.$")
            test.assertNotRegex(one["description"], r"\.\s")  # one sentence
            test.assertEqual(one["parameters"]["type"], "object")
            test.assertIs(one["parameters"]["additionalProperties"], False)
            for schema in schemas(one["parameters"]):
                test.assertLessEqual(set(schema), KEYWORDS)
                names = [schema["type"]] if isinstance(schema["type"], str) else schema["type"]
                test.assertLessEqual(set(names), set(TYPES))
                test.assertLessEqual(set(schema.get("required", ())), set(schema.get("properties", {})))
            for text in (one["description"], *(s["description"] for s in schemas(one["parameters"]) if "description" in s)):
                test.assertIsNone(INSTRUCTIONS.search(text.casefold()), text)
    parameters = {one["action"]: one["parameters"] for one in declared}
    test.assertEqual(len(parameters), len(declared))
    return parameters


def check_calls(test: unittest.TestCase, parameters: Mapping[str, Mapping[str, Any]],
                calls: list[tuple[str, dict[str, Any]]]) -> None:
    """`calls` fit the declarations and between them give every declared argument of every declared action."""
    given: dict[str, set[str]] = {}
    for action, args in calls:
        test.assertEqual(misfit(args, parameters[action]), "", action)
        given.setdefault(action, set()).update(args)
    test.assertEqual(given, {action: set(schema["properties"]) for action, schema in parameters.items()})

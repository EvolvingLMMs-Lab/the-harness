"""Unified OpenAI-format tool declarations for native API tool calling (`TaskRun`).

Single source of truth shared with ACP (`HostToolServer`):
- Host-owned tools (`host_tools`, e.g. `life__*`) consume the exact `_mcp_description` and
  `_mcp_schema` attached by `Session._life_tools()` (from `_LIFE_TOOL_METADATA`).
- Layer 2/3 programmatic & Think-While-Act primitives (`python`, `wait`, `answer_program`,
  `verify`, `end_turn_silent`) map 1:1 onto TaskRun's non-blocking execution loop.
"""
from __future__ import annotations

import inspect
from typing import Any


_PYTHON_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "python",
        "description": (
            "Execute Python code in the persistent workspace/environment kernel (variables, "
            "workspace skills, reactive `when(...)` guards, and `life.*` persist across calls). "
            "Ordinary commands run to completion and return their output directly; set "
            "`background=true` for long-running tasks you want to run asynchronously while you "
            "keep thinking, do concurrent work, or call `wait`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python code to run in the persistent kernel.",
                },
                "background": {
                    "type": "boolean",
                    "description": (
                        "Set true to launch a long-running task asynchronously and return a background "
                        "handle immediately. Omit or false for ordinary commands."
                    ),
                },
            },
            "required": ["code"],
        },
    },
}

_WAIT_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "wait",
        "description": (
            "Pause thinking until a running background unit finishes, an event/user message arrives, "
            "or `seconds` elapses."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "seconds": {
                    "type": "number",
                    "description": "Optional maximum seconds to wait before waking.",
                },
                "check": {
                    "type": "string",
                    "description": "Optional short read-only Python snippet to run when the wait ends.",
                },
            },
        },
    },
}

_ANSWER_PROGRAM_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "answer_program",
        "description": (
            "Deliver your decision to a background Python unit currently paused on `decide(...)`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "answer": {
                    "type": "string",
                    "description": "The decision text to return from `decide(...)`.",
                },
            },
            "required": ["answer"],
        },
    },
}

_VERIFY_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "verify",
        "description": "Ask the verifier model to check a claim against the current observation views.",
        "parameters": {
            "type": "object",
            "properties": {
                "claim": {
                    "type": "string",
                    "description": "The concrete claim to verify.",
                },
            },
            "required": ["claim"],
        },
    },
}

_END_TURN_SILENT_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "end_turn_silent",
        "description": (
            "End an autonomous wake turn silently without sending a visible reply to the user."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "description": "Brief internal note explaining why no reply is needed.",
                },
            },
            "required": ["reason"],
        },
    },
}


def _fallback_schema(fn) -> tuple[str, dict[str, Any]]:
    """Derive a minimal JSON Schema from a Python callable when no `_mcp_schema` is attached."""
    doc = (inspect.getdoc(fn) or "").splitlines()
    desc = doc[0].strip() if doc else "Host tool."
    props: dict[str, Any] = {}
    required: list[str] = []
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return desc, {"type": "object", "properties": {}}
    try:
        import typing

        resolved = typing.get_type_hints(fn)
    except Exception:
        resolved = {}
    for pname, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        ann = resolved.get(pname, param.annotation)
        ann_name = ann if isinstance(ann, str) else getattr(ann, "__name__", "")
        if ann is bool or ann_name == "bool":
            ptype = "boolean"
        elif ann is int or ann_name == "int":
            ptype = "integer"
        elif ann is float or ann_name == "float":
            ptype = "number"
        elif ann is dict or ann_name == "dict":
            ptype = "object"
        elif ann is list or ann_name == "list":
            ptype = "array"
        else:
            ptype = "string"
        props[pname] = {"type": ptype}
        if param.default is inspect.Parameter.empty:
            required.append(pname)
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return desc, schema


_JSON_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def validate_host_tool_args(fn, args: dict[str, Any]) -> dict[str, Any] | None:
    """Validate model-supplied arguments against the tool's declared schema before dispatch.

    Returns ``None`` when the call may proceed. Otherwise returns a structured error
    payload naming the unexpected, missing, and invalid fields plus the valid field
    list, so the model can correct itself in the same turn instead of receiving a raw
    Python ``TypeError`` leaked from the call (issue #566).

    Tools that accept ``**kwargs`` and carry no declared schema cannot be judged and
    always pass. Only clear mismatches are flagged: unknown keys when the schema
    forbids additional properties (or derives from the signature), missing required
    fields, enum violations, and primitive JSON type mismatches.
    """
    if not isinstance(args, dict):
        return {"error": "tool arguments must be a JSON object"}
    schema = getattr(fn, "_mcp_schema", None)
    declared = isinstance(schema, dict)
    if not declared:
        _, schema = _fallback_schema(fn)
        try:
            params = inspect.signature(fn).parameters.values()
        except (TypeError, ValueError):
            return None
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params):
            return None
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    strict_keys = declared and schema.get("additionalProperties") is False
    unexpected = sorted(set(args) - set(props)) if (strict_keys or not declared) else []
    missing = [name for name in (schema.get("required") or []) if name not in args]
    invalid: dict[str, str] = {}
    for key, value in args.items():
        spec = props.get(key)
        if not isinstance(spec, dict):
            continue
        enum = spec.get("enum")
        if isinstance(enum, list) and enum and value not in enum:
            invalid[key] = f"must be one of {enum}"
            continue
        check = _JSON_TYPE_CHECKS.get(str(spec.get("type") or ""))
        if check is not None and not check(value):
            invalid[key] = f"must be of type {spec.get('type')}"
    if not unexpected and not missing and not invalid:
        return None
    valid_fields = sorted(props)
    parts = []
    if unexpected:
        parts.append(f"unexpected fields {unexpected}")
    if missing:
        parts.append(f"missing required fields {missing}")
    if invalid:
        parts.append(f"invalid fields {invalid}")
    payload: dict[str, Any] = {
        "error": (
            "invalid tool arguments: " + "; ".join(parts)
            + f". Valid fields are {valid_fields}. Retry with corrected arguments."
        ),
        "valid_fields": valid_fields,
    }
    if unexpected:
        payload["unexpected_fields"] = unexpected
    if missing:
        payload["missing_fields"] = missing
    if invalid:
        payload["invalid_fields"] = invalid
    return payload


def build_native_tools(
    *,
    kinds: tuple[str, ...] = ("python", "wait", "answer", "done"),
    host_tools: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str]]]:
    """Build deterministic OpenAI `tools=[...]` declarations and a dispatch table
    `{tool_name: (namespace, name)}` for host-owned tools.

    Keeping tool order deterministic preserves prompt KV cache across turns.
    """
    tools: list[dict[str, Any]] = []
    host_map: dict[str, tuple[str, str]] = {}
    seen: set[str] = set()

    if "python" in kinds:
        tools.append(_PYTHON_TOOL)
        seen.add("python")
    if "wait" in kinds:
        tools.append(_WAIT_TOOL)
        seen.add("wait")
    if "answer" in kinds:
        tools.append(_ANSWER_PROGRAM_TOOL)
        seen.add("answer_program")
    if "verify" in kinds:
        tools.append(_VERIFY_TOOL)
        seen.add("verify")

    has_silent_host = False
    if isinstance(host_tools, dict):
        for ns in sorted(host_tools):
            funcs = host_tools.get(ns)
            if not isinstance(funcs, dict):
                continue
            for name in sorted(funcs):
                fn = funcs.get(name)
                if not callable(fn):
                    continue
                if name == "end_turn_silent":
                    has_silent_host = True
                    host_map["end_turn_silent"] = (ns, name)
                    continue
                full_name = f"{ns}__{name}"
                if full_name in seen:
                    continue
                desc = getattr(fn, "_mcp_description", None)
                schema = getattr(fn, "_mcp_schema", None)
                if not isinstance(desc, str) or not isinstance(schema, dict):
                    fb_desc, fb_schema = _fallback_schema(fn)
                    desc = desc if isinstance(desc, str) and desc else fb_desc
                    schema = schema if isinstance(schema, dict) else fb_schema
                tools.append({
                    "type": "function",
                    "function": {
                        "name": full_name,
                        "description": desc,
                        "parameters": schema,
                    },
                })
                seen.add(full_name)
                host_map[full_name] = (ns, name)

    if ("done" in kinds or has_silent_host) and "end_turn_silent" not in seen:
        tools.append(_END_TURN_SILENT_TOOL)
        seen.add("end_turn_silent")

    return tools, host_map

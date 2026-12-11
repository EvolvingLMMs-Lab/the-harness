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
            "End an autonomous wake or shared-room turn silently without sending a visible reply. "
            "Do not call this to wait for background tasks or during a direct 1:1 reply to the owner."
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


def validate_tool_arguments(
    name: str,
    args: dict[str, Any],
    schema: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Validate ``args`` against a tool's JSON Schema before invoking the Python callable.

    Returns ``None`` when valid, or a structured error payload (always containing ``"error"``
    and ``"valid_fields"``) when ``additionalProperties`` is ``False`` and unexpected keys
    are passed, or when declared ``required`` fields are missing.
    """
    if not isinstance(schema, dict):
        return None
    properties = schema.get("properties")
    valid_fields = sorted(properties.keys()) if isinstance(properties, dict) else []
    if schema.get("additionalProperties") is False and isinstance(properties, dict):
        unexpected = sorted(k for k in args if k not in properties)
        if unexpected:
            valid_list = ", ".join(valid_fields) if valid_fields else "(none)"
            bad_list = ", ".join(repr(k) for k in unexpected)
            return {
                "error": (
                    f"invalid arguments for {name}: unexpected field(s) {bad_list}; "
                    f"valid fields are: {valid_list}"
                ),
                "unexpected_fields": unexpected,
                "valid_fields": valid_fields,
            }
    required = schema.get("required")
    if isinstance(required, (list, tuple)):
        missing = [k for k in required if k not in args]
        if missing:
            valid_list = ", ".join(valid_fields) if valid_fields else "(none)"
            miss_list = ", ".join(repr(k) for k in missing)
            return {
                "error": (
                    f"invalid arguments for {name}: missing required field(s) {miss_list}; "
                    f"valid fields are: {valid_list}"
                ),
                "missing_fields": missing,
                "valid_fields": valid_fields,
            }
    return None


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
    for pname, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        ann = param.annotation
        if ann is bool:
            ptype = "boolean"
        elif ann is int:
            ptype = "integer"
        elif ann is float:
            ptype = "number"
        elif ann is dict:
            ptype = "object"
        elif ann is list:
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

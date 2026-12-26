"""Dynamic host-tools RPC server and stdio MCP bridge specification.

Reflects any caller-supplied `host_tools` mapping (`{namespace: {name: callable}}` or flat
`{name: callable}`) into standard MCP tools without hardcoding domain schemas, while
enforcing a strict schema byte budget (safe under ACP clients' ~40 KB eager schema limit).
Standard library only.
"""

from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
import os
from pathlib import Path
import re
import secrets
import threading
from typing import Any, Callable

from harness.sdk import script_python

# Conservative serialized schema ceiling for `tools/list` (well below agy acp's ~40 KB limit),
# plus a strict per-tool ceiling (well below ACP clients' 2 KB single-tool drop threshold even
# after client-side wrapper fields).
DEFAULT_MAX_SCHEMA_BYTES = 24_000
DEFAULT_MAX_TOOL_SCHEMA_BYTES = 1_450
MAX_REQUEST_BYTES = 1024 * 1024
# Codex and Claude Code are set to hand on that much whole (`restricted.RESULT_TOKENS`). CONFIRMED for Codex: codex-acp 2.18.0, codex 0.180.0.
MAX_RESULT_CHARS = 120_000
MAX_IMAGE_B64_CHARS = 8_000_000
_ALLOWED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _cut(text: str) -> str:
    """The beginning of a text that is too long, with how long it was."""
    rest = f"\n[... output truncated: {len(text)} characters ...]"
    return text[: MAX_RESULT_CHARS - len(rest)] + rest


def _normalize_mcp_content(raw_blocks: Any) -> list[dict[str, Any]]:
    """Validate and bound a host-tool `_mcp_content` list into standard MCP content blocks."""
    if not isinstance(raw_blocks, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_blocks:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").strip().lower()
        if kind == "text":
            text = str(item.get("text") or "")
            if len(text) > MAX_RESULT_CHARS:
                text = _cut(text)
            out.append({"type": "text", "text": text})
        elif kind == "image":
            mime = str(item.get("mimeType") or item.get("mime_type") or "").strip().lower()
            data = item.get("data")
            if mime in _ALLOWED_IMAGE_MIMES and isinstance(data, str) and 0 < len(data) <= MAX_IMAGE_B64_CHARS:
                out.append({"type": "image", "data": data, "mimeType": mime})
    return out


def _safe_tool_name(namespace: str, name: str) -> str:
    raw = f"{namespace}__{name}" if namespace else name
    cleaned = _SAFE_NAME_RE.sub("_", str(raw)).strip("_") or "tool"
    return cleaned[:64]


def _json_type(annotation: Any) -> str | None:
    if annotation is inspect.Parameter.empty or annotation is Any:
        return None
    if annotation is str:
        return "string"
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    if annotation in (dict, list):
        return "object" if annotation is dict else "array"
    text = str(annotation).lower()
    if "bool" in text:
        return "boolean"
    if "int" in text and "str" not in text:
        return "integer"
    if "float" in text and "str" not in text:
        return "number"
    if "str" in text and "dict" not in text and "list" not in text:
        return "string"
    return None


def _trim_text(text: str, limit: int | None) -> str:
    normalized = " ".join(str(text or "").split())
    if limit is None:
        return normalized
    if limit <= 0:
        return ""
    if len(normalized) > limit:
        return normalized[: max(0, limit - 1)].rstrip() + "…"
    return normalized


def _trim_schema_descriptions(schema: Any, limit: int | None) -> Any:
    """Return a copy of a JSON Schema with property `description` strings progressively
    shortened (or omitted when `limit <= 0`), while preserving parameter names, `type`,
    `enum`, `items`, `required`, and `additionalProperties` intact."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, val in schema.items():
        if key == "description" and isinstance(val, str):
            trimmed = _trim_text(val, limit)
            if trimmed:
                out[key] = trimmed
        elif key == "properties" and isinstance(val, dict):
            out[key] = {str(pk): _trim_schema_descriptions(pv, limit) for pk, pv in val.items()}
        elif key == "items" and isinstance(val, dict):
            out[key] = _trim_schema_descriptions(val, limit)
        elif key in ("anyOf", "oneOf", "allOf") and isinstance(val, list):
            out[key] = [_trim_schema_descriptions(item, limit) for item in val]
        else:
            out[key] = val
    return out


def _serialized_bytes(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _fit_tool_descriptor(desc: dict[str, Any], max_bytes: int | None) -> dict[str, Any]:
    """Ensure one MCP tool descriptor stays within `max_bytes` by progressively trimming
    top-level and property descriptions without losing structural JSON Schema fields."""
    if not max_bytes or _serialized_bytes(desc) <= max_bytes:
        return desc

    raw_desc = str(desc.get("description") or "")
    raw_schema = desc.get("inputSchema")
    base_extra = {k: v for k, v in desc.items() if k not in ("name", "description", "inputSchema")}
    name = desc.get("name", "")

    # Progressive schedule: trim top-level description first, then property descriptions.
    stages: tuple[tuple[int | None, int | None], ...] = (
        (160, None),
        (96, None),
        (96, 72),
        (64, 40),
        (48, 20),
        (48, 0),
        (0, 0),
    )
    for top_limit, prop_limit in stages:
        cand: dict[str, Any] = {
            "name": name,
            "description": _trim_text(raw_desc, top_limit),
            "inputSchema": _trim_schema_descriptions(raw_schema, prop_limit)
            if isinstance(raw_schema, dict)
            else raw_schema,
            **base_extra,
        }
        if _serialized_bytes(cand) <= max_bytes:
            return cand

    # Extreme fallback (a tool with dozens of parameters even with zero descriptions):
    return {
        "name": name,
        "description": _trim_text(raw_desc, 64),
        "inputSchema": {"type": "object", "additionalProperties": True},
        **base_extra,
    }


def _tool_descriptor(
    tool_name: str,
    fn: Callable,
    *,
    desc_limit: int | None = 240,
    max_tool_bytes: int | None = None,
) -> dict[str, Any]:
    """Build an MCP tool descriptor by reflecting `fn`'s signature and docstring."""
    explicit_schema = getattr(fn, "_mcp_schema", None)
    explicit_desc = getattr(fn, "_mcp_description", None)

    doc = explicit_desc if isinstance(explicit_desc, str) else (inspect.getdoc(fn) or "")
    description = _trim_text(doc or f"Call host tool {tool_name}.", desc_limit)

    if isinstance(explicit_schema, dict):
        schema = dict(explicit_schema)
    else:
        properties: dict[str, dict[str, Any]] = {}
        required: list[str] = []
        has_varkw = False
        try:
            sig = inspect.signature(fn)
            for param_name, param in sig.parameters.items():
                if param.kind == inspect.Parameter.VAR_KEYWORD:
                    has_varkw = True
                    continue
                if param.kind == inspect.Parameter.VAR_POSITIONAL:
                    continue
                prop: dict[str, Any] = {}
                jtype = _json_type(param.annotation)
                if jtype:
                    prop["type"] = jtype
                properties[param_name] = prop
                if param.default is inspect.Parameter.empty:
                    required.append(param_name)
        except (TypeError, ValueError):
            has_varkw = True

        schema = {
            "type": "object",
            "properties": properties,
            "additionalProperties": has_varkw,
        }
        if required:
            schema["required"] = required

    descriptor = {
        "name": tool_name,
        "description": description,
        "inputSchema": schema,
        **(getattr(fn, "_mcp_fields", None) or {}),
    }
    return _fit_tool_descriptor(descriptor, max_tool_bytes)


def _flatten_tools(host_tools: dict | None) -> dict[str, tuple[str, str, Callable]]:
    """Flatten `{namespace: {name: fn}}` or `{name: fn}` into `{mcp_name: (namespace, short_name, fn)}`."""
    flat: dict[str, tuple[str, str, Callable]] = {}
    if not isinstance(host_tools, dict):
        return flat
    for key, value in host_tools.items():
        if callable(value):
            mcp_name = _safe_tool_name("", str(key))
            flat[mcp_name] = ("", str(key), value)
        elif isinstance(value, dict):
            ns = str(key or "")
            for sub_name, fn in value.items():
                if callable(fn):
                    mcp_name = _safe_tool_name(ns, str(sub_name))
                    flat[mcp_name] = (ns, str(sub_name), fn)
    return flat


SHARED_ROOM_DISALLOWED_BUILTIN_TOOLS: tuple[str, ...] = (
    "Bash",
    "PowerShell",
    "Edit",
    "Write",
    "MultiEdit",
    "NotebookEdit",
    "Read",
    "Glob",
    "Grep",
    "Agent",
    "Task",
    "WebFetch",
    "WebSearch",
)


def session_meta(
    agent: str,
    names,
    *,
    restrict_builtin_tools: bool = False,
    disallowed_tools=(),
    claude_settings: str | None = None,
    claude_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """The `_meta` of a session that has host tools, for ACP adapters.

    For Claude Code's adapter: `names` (tools of this bridge, or "*") are pre-allowed
    there, since the host authorizes their calls itself and the agent's own classifier
    would refuse some before they arrive. When `restrict_builtin_tools=True` (shared
    rooms or `authority == "other"`), built-in local shell/file tools AND user/project/
    plugin external MCP configurations are explicitly stripped (`tools: []`,
    `disallowedTools`, `allowDangerouslySkipPermissions: False`, `strictMcpConfig: True`,
    `settingSources: []`, `plugins: []`, and `_meta.disableBuiltInTools: True`) so only
    `mcpServers` passed in `session/new` (`harness-host`) are loaded in shared rooms.
    When `disallowed_tools` is provided (e.g. per-bot access policy disabling `web_search`
    or `subagents`), those built-in tools are passed in `disallowedTools`.
    When `claude_settings` is given (Tier 2B session-isolated 0-LLM pre-tool hook),
    forwards it via `options.settings` (and optional `options.env`) without touching
    `settingSources` or user `~/.claude` configs.
    """
    allowed = [f"mcp__harness-host__{name}" for name in names]
    extra_disallowed = tuple(dict.fromkeys(str(t).strip() for t in (disallowed_tools or ()) if str(t or "").strip()))
    is_claude = "claude" in str(agent or "").lower()
    if is_claude:
        has_hook_settings = bool(claude_settings and not restrict_builtin_tools)
        if not allowed and not restrict_builtin_tools and not extra_disallowed and not has_hook_settings:
            return {}
        options: dict[str, Any] = {}
        if allowed:
            options["allowedTools"] = allowed
        if restrict_builtin_tools:
            options["tools"] = []
            options["disallowedTools"] = list(dict.fromkeys((*SHARED_ROOM_DISALLOWED_BUILTIN_TOOLS, *extra_disallowed)))
            options["allowDangerouslySkipPermissions"] = False
            options["strictMcpConfig"] = True
            options["settingSources"] = []
            options["plugins"] = []
        else:
            if extra_disallowed:
                options["disallowedTools"] = list(extra_disallowed)
            if has_hook_settings:
                options["settings"] = str(claude_settings)
                if isinstance(claude_env, dict) and claude_env:
                    options["env"] = dict(claude_env)
        meta: dict[str, Any] = {"claudeCode": {"options": options}}
        if restrict_builtin_tools:
            meta["disableBuiltInTools"] = True
        if extra_disallowed:
            meta["disallowedTools"] = list(extra_disallowed)
        return meta
    meta_out: dict[str, Any] = {}
    if restrict_builtin_tools:
        meta_out["disableBuiltInTools"] = True
    if extra_disallowed:
        meta_out["disallowedTools"] = list(extra_disallowed)
    return meta_out


def _write_bridge_file(path: Path, url: str, token: str) -> None:
    """Atomically persist the live loopback RPC endpoint and token to `path` with owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"url": url, "token": token}, ensure_ascii=False) + "\n"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _cleanup_bridge_file(path: Path | None, token: str) -> None:
    """Remove `path` only if it still points at this server's token (never clobber a newer restart)."""
    if path is None or not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("token") == token:
            path.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


class HostToolServer:
    """Loopback-only authenticated RPC server exposing live in-process `host_tools`
    to the thin `mcp_stdio_bridge.py` subprocess launched by an ACP agent."""

    def __init__(
        self,
        host_tools: dict | None = None,
        *,
        on_start: Callable[[str, dict], None] | None = None,
        on_call: Callable[[str, dict, bool, Any, str | None], None] | None = None,
        max_schema_bytes: int = DEFAULT_MAX_SCHEMA_BYTES,
        max_tool_schema_bytes: int | None = DEFAULT_MAX_TOOL_SCHEMA_BYTES,
        bridge_file: Path | str | None = None,
    ):
        self._lock = threading.RLock()
        self._tools: dict[str, tuple[str, str, Callable]] = _flatten_tools(host_tools)
        self._on_start = on_start
        self._on_call = on_call
        self._on_call_accepts_refused = False
        if callable(on_call):
            try:
                params = inspect.signature(on_call).parameters
                self._on_call_accepts_refused = (
                    "refused" in params
                    or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                )
            except (TypeError, ValueError):
                self._on_call_accepts_refused = False
        self._max_schema_bytes = max(2048, int(max_schema_bytes))
        self._max_tool_schema_bytes = (
            max(256, int(max_tool_schema_bytes)) if max_tool_schema_bytes is not None else None
        )
        self._bridge_file: Path | None = Path(bridge_file).resolve() if bridge_file is not None else None
        self.token = secrets.token_urlsafe(32)
        self._revoked = threading.Event()
        self._closed = False
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(300)

            def do_POST(self):
                if (
                    self.path != "/rpc"
                    or self.headers.get("Origin")
                    or server_ref._revoked.is_set()
                    or not hmac.compare_digest(
                        self.headers.get("Authorization", ""),
                        "Bearer " + server_ref.token,
                    )
                ):
                    self.send_error(403)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= MAX_REQUEST_BYTES:
                        raise ValueError("invalid RPC body size")
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError("invalid RPC payload")
                except (ValueError, OSError):
                    self.send_error(400)
                    return

                action = body.get("action")
                if action == "list":
                    result = {"tools": server_ref.list_descriptors()}
                    status = 200
                elif action == "call":
                    name = str(body.get("name") or "")
                    arguments = body.get("arguments")
                    if arguments is None:
                        arguments = {}
                    if not isinstance(arguments, dict):
                        result = {"ok": False, "error": "tool arguments must be a JSON object"}
                    else:
                        result = server_ref.invoke(name, arguments)
                    status = 200
                else:
                    result = {"ok": False, "error": f"unknown action: {action!r}"}
                    status = 400

                encoded = json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = int(self._httpd.server_port)
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="acp-host-tools", daemon=True)
        self._thread.start()
        if self._bridge_file is not None:
            _write_bridge_file(self._bridge_file, self.url, self.token)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/rpc"

    def list_descriptors(self) -> list[dict[str, Any]]:
        """Return MCP tool descriptors guaranteed to stay within both `max_tool_schema_bytes`
        (per tool) and `max_schema_bytes` (total payload)."""
        with self._lock:
            entries = list(self._tools.items())

        per_tool = self._max_tool_schema_bytes
        for limit in (None, 240, 96, 36, 0):
            descriptors = [
                _tool_descriptor(name, fn, desc_limit=limit, max_tool_bytes=per_tool)
                for name, (_, _, fn) in entries
            ]
            size = _serialized_bytes({"tools": descriptors})
            if size <= self._max_schema_bytes:
                return descriptors

        # Extreme fallback (hundreds of tools): strip property schemas to minimal object shell
        # and truncate cleanly to fit the strict ceiling.
        compact: list[dict[str, Any]] = []
        used = 16
        for name, _ in entries:
            item = {"name": name, "description": "", "inputSchema": {"type": "object", "additionalProperties": True}}
            item_bytes = len(json.dumps(item, ensure_ascii=False).encode("utf-8")) + 2
            if used + item_bytes > self._max_schema_bytes:
                break
            compact.append(item)
            used += item_bytes
        return compact

    def invoke(self, mcp_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            entry = self._tools.get(mcp_name)
        if entry is None:
            return {"ok": False, "error": f"unknown host tool: {mcp_name}"}
        _, short_name, fn = entry
        if callable(self._on_start):
            try:
                self._on_start(short_name, arguments)
            except Exception:
                pass
        try:
            output = fn(**arguments)
            blocks = _normalize_mcp_content(output.get("_mcp_content")) if isinstance(output, dict) else []
            trace_output = (
                {k: v for k, v in output.items() if k != "_mcp_content"}
                if isinstance(output, dict) and "_mcp_content" in output
                else output
            )
            if callable(self._on_call):
                try:
                    self._on_call(short_name, arguments, True, trace_output, None)
                except Exception:
                    pass
            if blocks:
                text = "\n".join(b["text"] for b in blocks if b.get("type") == "text")
                return {"ok": True, "text": text, "content": blocks}
            text = trace_output if isinstance(trace_output, str) else json.dumps(trace_output, ensure_ascii=False, default=str)
            if len(text) > MAX_RESULT_CHARS:
                text = _cut(text)
            return {"ok": True, "text": text}
        except Exception as exc:
            err = str(exc) or type(exc).__name__
            is_refused = (
                isinstance(exc, PermissionError)
                or bool(getattr(exc, "refused", False))
                or getattr(exc, "error_kind", None) == "refused"
            )
            if callable(self._on_call):
                try:
                    if self._on_call_accepts_refused:
                        self._on_call(short_name, arguments, False, None, err, refused=is_refused)
                    else:
                        self._on_call(short_name, arguments, False, None, err)
                except Exception:
                    pass
            return {"ok": False, "error": err}

    def mcp_server_spec(self, *, name: str = "harness-host", timeout: float | None = None) -> dict[str, Any]:
        """Standard ACP v1 stdio `mcpServers` entry pointing at `mcp_stdio_bridge.py`. `timeout`: seconds the bridge
        waits for a call, 0 for as long as it takes, None for its own default.

        When `bridge_file` is configured, `env` stays byte-for-byte invariant across restarts
        and hibernations so ACP clients reuse a single stable `harness-host` server instead of
        accumulating duplicate `harness-host_<hash>` bridges."""
        bridge_script = str(Path(__file__).resolve().with_name("mcp_stdio_bridge.py"))
        if self._bridge_file is not None:
            env = [
                {"name": "HARNESS_BRIDGE_FILE", "value": str(self._bridge_file)},
                {"name": "PYTHONUTF8", "value": "1"},
                {"name": "PYTHONIOENCODING", "value": "utf-8"},
            ]
        else:
            env = [
                {"name": "HARNESS_BRIDGE_URL", "value": self.url},
                {"name": "HARNESS_BRIDGE_TOKEN", "value": self.token},
                {"name": "PYTHONUTF8", "value": "1"},
                {"name": "PYTHONIOENCODING", "value": "utf-8"},
            ]
        if timeout is not None:
            env.append({"name": "HARNESS_BRIDGE_TIMEOUT", "value": f"{timeout:g}"})
        return {
            "name": name,
            "command": script_python(),
            "args": [bridge_script],
            "env": env,
        }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._revoked.set()
        _cleanup_bridge_file(self._bridge_file, self.token)
        try:
            self._httpd.shutdown()
        except Exception:
            pass
        try:
            self._httpd.server_close()
        except Exception:
            pass

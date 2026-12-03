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
from pathlib import Path
import re
import secrets
import sys
import threading
from typing import Any, Callable

# Conservative serialized schema ceiling for `tools/list` (well below agy acp's ~40 KB limit).
DEFAULT_MAX_SCHEMA_BYTES = 24_000
MAX_REQUEST_BYTES = 1024 * 1024
MAX_RESULT_CHARS = 120_000
MAX_IMAGE_B64_CHARS = 8_000_000
_ALLOWED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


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
                text = text[: MAX_RESULT_CHARS - 32] + "\n[... output truncated ...]"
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


def _tool_descriptor(tool_name: str, fn: Callable, *, desc_limit: int | None = 240) -> dict[str, Any]:
    """Build an MCP tool descriptor by reflecting `fn`'s signature and docstring."""
    explicit_schema = getattr(fn, "_mcp_schema", None)
    explicit_desc = getattr(fn, "_mcp_description", None)

    doc = explicit_desc if isinstance(explicit_desc, str) else (inspect.getdoc(fn) or "")
    normalized = " ".join(doc.split()) if doc else f"Call host tool {tool_name}."
    if desc_limit is None:
        description = normalized
    elif desc_limit <= 0:
        description = ""
    elif len(normalized) > desc_limit:
        description = normalized[: max(0, desc_limit - 1)].rstrip() + "…"
    else:
        description = normalized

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

    return {
        "name": tool_name,
        "description": description,
        "inputSchema": schema,
    }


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


def session_meta(agent: str, names) -> dict[str, Any]:
    """The `_meta` of a session that has host tools, for Claude Code's adapter: `names` (tools of
    this bridge, or "*") are allowed there, since the host authorizes their calls itself and the
    agent's own classifier would refuse some before they arrive. Nothing for other agents."""
    allowed = [f"mcp__harness-host__{name}" for name in names]
    if not allowed or "claude" not in str(agent or "").lower():
        return {}
    return {"claudeCode": {"options": {"allowedTools": allowed}}}


class HostToolServer:
    """Loopback-only authenticated RPC server exposing live in-process `host_tools`
    to the thin `mcp_stdio_bridge.py` subprocess launched by an ACP agent."""

    def __init__(
        self,
        host_tools: dict | None = None,
        *,
        on_call: Callable[[str, dict, bool, Any, str | None], None] | None = None,
        max_schema_bytes: int = DEFAULT_MAX_SCHEMA_BYTES,
    ):
        self._lock = threading.RLock()
        self._tools: dict[str, tuple[str, str, Callable]] = _flatten_tools(host_tools)
        self._on_call = on_call
        self._max_schema_bytes = max(2048, int(max_schema_bytes))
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

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/rpc"

    def set_tools(self, host_tools: dict | None) -> None:
        with self._lock:
            self._tools = _flatten_tools(host_tools)

    def list_descriptors(self) -> list[dict[str, Any]]:
        """Return MCP tool descriptors guaranteed to stay within `max_schema_bytes`."""
        with self._lock:
            entries = list(self._tools.items())

        for limit in (None, 240, 96, 36, 0):
            descriptors = [_tool_descriptor(name, fn, desc_limit=limit) for name, (_, _, fn) in entries]
            size = len(json.dumps({"tools": descriptors}, ensure_ascii=False).encode("utf-8"))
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
                text = text[: MAX_RESULT_CHARS - 32] + "\n[... output truncated ...]"
            return {"ok": True, "text": text}
        except Exception as exc:
            err = str(exc) or type(exc).__name__
            if callable(self._on_call):
                try:
                    self._on_call(short_name, arguments, False, None, err)
                except Exception:
                    pass
            return {"ok": False, "error": err}

    def mcp_server_spec(self, *, name: str = "harness-host") -> dict[str, Any]:
        """Standard ACP v1 stdio `mcpServers` entry pointing at `mcp_stdio_bridge.py`."""
        bridge_script = str(Path(__file__).resolve().with_name("mcp_stdio_bridge.py"))
        return {
            "name": name,
            "command": sys.executable,
            "args": [bridge_script],
            "env": [
                {"name": "HARNESS_BRIDGE_URL", "value": self.url},
                {"name": "HARNESS_BRIDGE_TOKEN", "value": self.token},
                {"name": "PYTHONUTF8", "value": "1"},
                {"name": "PYTHONIOENCODING", "value": "utf-8"},
            ],
        }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._revoked.set()
        try:
            self._httpd.shutdown()
        except Exception:
            pass
        try:
            self._httpd.server_close()
        except Exception:
            pass

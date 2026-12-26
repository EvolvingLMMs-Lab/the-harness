"""Minimal stdio MCP (2025-11-25) bridge subprocess forwarding `tools/list` and `tools/call`
to an authenticated loopback `HostToolServer`.

Invoked directly by path (`[script_python(), ".../mcp_stdio_bridge.py"]`) so it works across
editable checkouts, installed wheels, and isolated package directories with zero extra
PYTHONPATH setup. Standard library only.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TIMEOUT = float(os.environ.get("HARNESS_BRIDGE_TIMEOUT", "").strip() or 300) or None  # seconds of one call; 0: none


def _load_endpoint(bridge_file: str, fallback_url: str, fallback_token: str) -> tuple[str, str]:
    """Resolve current `(url, token)` dynamically from `HARNESS_BRIDGE_FILE` when configured,
    falling back to static `HARNESS_BRIDGE_URL` / `HARNESS_BRIDGE_TOKEN`."""
    if bridge_file:
        with open(bridge_file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("invalid bridge endpoint file")
        url = str(data.get("url") or "").strip()
        token = str(data.get("token") or "").strip()
        if not url or not token:
            raise ValueError("bridge endpoint file missing url or token")
        return url, token
    return fallback_url, fallback_token


def _rpc(url: str, token: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    # Bypass any system HTTP(S) proxy for local 127.0.0.1 loopback calls.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _rpc_with_reconnect(
    bridge_file: str, fallback_url: str, fallback_token: str, payload: dict
) -> dict:
    """Invoke `_rpc`, transparently retrying once against an updated `bridge_file` if the
    previous loopback server restarted mid-flight."""
    url, token = _load_endpoint(bridge_file, fallback_url, fallback_token)
    try:
        return _rpc(url, token, payload)
    except (OSError, urllib.error.URLError, ValueError) as first_exc:
        if not bridge_file:
            raise
        if isinstance(first_exc, urllib.error.HTTPError) and first_exc.code not in (403, 502, 503):
            raise
        time.sleep(0.1)
        new_url, new_token = _load_endpoint(bridge_file, fallback_url, fallback_token)
        if (new_url, new_token) == (url, token):
            raise
        return _rpc(new_url, new_token, payload)


def _write(message: dict) -> None:
    line = json.dumps(message, ensure_ascii=False, allow_nan=False) + "\n"
    buf = getattr(sys.stdout, "buffer", None)
    if buf is not None:
        buf.write(line.encode("utf-8"))
        buf.flush()
    else:
        sys.stdout.write(line)
        sys.stdout.flush()


def main() -> int:
    bridge_file = os.environ.get("HARNESS_BRIDGE_FILE", "").strip()
    url = os.environ.get("HARNESS_BRIDGE_URL", "").strip()
    token = os.environ.get("HARNESS_BRIDGE_TOKEN", "").strip()
    server_key = os.environ.get("HARNESS_BRIDGE_SERVER", "").strip()
    server_name = os.environ.get("HARNESS_BRIDGE_NAME", "").strip() or "harness-host"
    if not bridge_file and (not url or not token):
        sys.stderr.write(
            f"{server_name} MCP bridge requires HARNESS_BRIDGE_FILE or HARNESS_BRIDGE_URL and HARNESS_BRIDGE_TOKEN\n"
        )
        return 2

    agreed: dict = {}  # the version of the protocol, from `initialize` on

    def _base_payload(action: str, **extra) -> dict:
        payload = {"action": action, **agreed, **extra}
        if server_key:
            payload["server"] = server_key
        return payload

    stream = getattr(sys.stdin, "buffer", sys.stdin)
    for raw in stream:
        if isinstance(raw, (bytes, bytearray)):
            try:
                line = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                continue
        else:
            line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        method = msg.get("method")
        params = msg.get("params") or {}
        identifier = msg.get("id")
        if identifier is None:
            # JSON-RPC notification (e.g., notifications/initialized): no reply.
            continue

        if method == "initialize":
            asked = params.get("protocolVersion")
            version = agreed["protocol"] = asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
            _write({
                "jsonrpc": "2.0",
                "id": identifier,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": server_name, "version": "1"},
                },
            })
            continue

        if method == "ping":
            _write({"jsonrpc": "2.0", "id": identifier, "result": {}})
            continue

        if method == "tools/list":
            try:
                ans = _rpc_with_reconnect(bridge_file, url, token, _base_payload("list"))
                if ans.get("error"):
                    _write({
                        "jsonrpc": "2.0",
                        "id": identifier,
                        "error": {"code": -32000, "message": str(ans["error"])},
                    })
                else:
                    _write({"jsonrpc": "2.0", "id": identifier, "result": {"tools": ans.get("tools") or []}})
            except (OSError, urllib.error.URLError, ValueError) as exc:
                _write({
                    "jsonrpc": "2.0",
                    "id": identifier,
                    "error": {"code": -32000, "message": f"{server_name} MCP bridge unavailable: {exc}"},
                })
            continue

        if method == "tools/call":
            name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            try:
                ans = _rpc_with_reconnect(
                    bridge_file, url, token, _base_payload("call", name=name, arguments=arguments)
                )
                if ans.get("ok"):
                    content = ans.get("content")
                    if not (isinstance(content, list) and content):
                        content = [{"type": "text", "text": str(ans.get("text") or "")}]
                    _write({
                        "jsonrpc": "2.0",
                        "id": identifier,
                        "result": {
                            "content": content,
                            "isError": bool(ans.get("isError", False)),
                        },
                    })
                else:
                    _write({
                        "jsonrpc": "2.0",
                        "id": identifier,
                        "result": {
                            "content": [{"type": "text", "text": str(ans.get("error") or "tool failed")}],
                            "isError": True,
                        },
                    })
            except (OSError, urllib.error.URLError, ValueError) as exc:
                _write({
                    "jsonrpc": "2.0",
                    "id": identifier,
                    "result": {
                        "content": [{"type": "text", "text": f"host tool bridge error: {exc}"}],
                        "isError": True,
                    },
                })
            continue

        _write({
            "jsonrpc": "2.0",
            "id": identifier,
            "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"},
        })

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

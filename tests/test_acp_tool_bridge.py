"""Contract tests for the dynamic stdlib host_tools stdio MCP bridge."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "packages" / "external-agents"))

import helpers  # noqa: F401
from harness_external_agents.tool_bridge import HostToolServer  # noqa: E402


def _rpc_proc(spec: dict) -> subprocess.Popen:
    env = {item["name"]: item["value"] for item in spec.get("env") or []}
    return subprocess.Popen(
        [spec["command"], *spec.get("args", [])],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={**env, **({k: v for k, v in __import__("os").environ.items() if k in ("PATH", "SYSTEMROOT", "COMSPEC")})},
    )


def _send(proc: subprocess.Popen, payload: dict) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line, f"bridge exited early: {proc.stderr.read() if proc.stderr else ''}"
    return json.loads(line)


class HostToolBridgeTests(unittest.TestCase):
    def test_stdio_mcp_roundtrip_dynamic_reflection_and_error_handling(self):
        recorded: list[tuple] = []

        def add_numbers(a: int, b: int = 1) -> dict:
            """Add two integers together."""
            return {"sum": a + b}

        def failing_tool(**kwargs):
            """Always raises a domain error."""
            raise ValueError(f"bad args: {sorted(kwargs)}")

        server = HostToolServer(
            {"math": {"add": add_numbers, "fail": failing_tool}},
            on_call=lambda name, args, ok, res, err: recorded.append((name, args, ok, res, err)),
        )
        proc = _rpc_proc(server.mcp_server_spec())
        try:
            init = _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
            self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
            self.assertIn("tools", init["result"]["capabilities"])

            ping = _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
            self.assertEqual(ping["result"], {})

            listed = _send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            by_name = {row["name"]: row for row in listed["result"]["tools"]}
            self.assertEqual(set(by_name), {"math__add", "math__fail"})
            self.assertEqual(by_name["math__add"]["inputSchema"]["required"], ["a"])
            self.assertEqual(by_name["math__add"]["inputSchema"]["properties"]["a"]["type"], "integer")
            self.assertTrue(by_name["math__fail"]["inputSchema"]["additionalProperties"])

            ok_call = _send(proc, {
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "math__add", "arguments": {"a": 4, "b": 5}},
            })
            self.assertFalse(ok_call["result"]["isError"])
            self.assertEqual(json.loads(ok_call["result"]["content"][0]["text"]), {"sum": 9})

            err_call = _send(proc, {
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "math__fail", "arguments": {"x": 1}},
            })
            self.assertTrue(err_call["result"]["isError"])
            self.assertIn("bad args: ['x']", err_call["result"]["content"][0]["text"])

            # Dynamic orthogonality: swap tools live without restarting bridge subprocess.
            server.set_tools({"custom": {"echo": lambda msg="": f"echo:{msg}"}})
            listed2 = _send(proc, {"jsonrpc": "2.0", "id": 6, "method": "tools/list", "params": {}})
            self.assertEqual([row["name"] for row in listed2["result"]["tools"]], ["custom__echo"])
            echo_call = _send(proc, {
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "custom__echo", "arguments": {"msg": "hi"}},
            })
            self.assertEqual(echo_call["result"]["content"][0]["text"], "echo:hi")

            self.assertEqual([(r[0], r[2]) for r in recorded], [("add", True), ("fail", False), ("echo", True)])
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            server.close()

    def test_security_auth_origin_and_revocation(self):
        server = HostToolServer({"ping": lambda: "pong"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def post(headers: dict) -> int:
            req = urllib.request.Request(
                server.url,
                data=b'{"action":"list"}',
                headers={"Content-Type": "application/json", **headers},
                method="POST",
            )
            try:
                with opener.open(req, timeout=5) as resp:
                    return resp.status
            except urllib.error.HTTPError as err:
                return err.code

        try:
            self.assertEqual(post({}), 403)
            self.assertEqual(post({"Authorization": "Bearer wrong"}), 403)
            self.assertEqual(post({"Authorization": f"Bearer {server.token}", "Origin": "https://evil.example"}), 403)
            self.assertEqual(post({"Authorization": f"Bearer {server.token}"}), 200)
        finally:
            server.close()

        with self.assertRaises((urllib.error.URLError, OSError)):
            post({"Authorization": f"Bearer {server.token}"})

    def test_schema_budget_stays_below_limit_for_many_verbose_tools(self):
        big_doc = "Long description " * 40
        tools = {}
        for i in range(120):
            def _fn(x: str = "", y: int = 0):
                return x
            _fn.__doc__ = f"Tool {i}: {big_doc}"
            tools[f"tool_{i:03d}"] = _fn

        budget = 16_000
        server = HostToolServer({"ns": tools}, max_schema_bytes=budget)
        try:
            descriptors = server.list_descriptors()
            encoded = json.dumps({"tools": descriptors}, ensure_ascii=False).encode("utf-8")
            self.assertLessEqual(len(encoded), budget)
            self.assertGreater(len(descriptors), 0)
        finally:
            server.close()

    def test_stdio_mcp_bridge_utf8_roundtrip_under_non_utf8_stdio_locale(self):
        """Regression: Windows default codepage must not mangle UTF-8 CJK/emoji over stdio."""
        received: list[str] = []

        def write_note(title: str, content: str) -> dict:
            """写入中文计划…"""
            received.append(f"{title}:{content}")
            return {"title": title, "echo": content}

        server = HostToolServer({"life": {"write_note": write_note}})
        spec = server.mcp_server_spec()
        spec_env = {item["name"]: item["value"] for item in spec.get("env") or []}
        self.assertEqual(spec_env.get("PYTHONUTF8"), "1")
        self.assertEqual(spec_env.get("PYTHONIOENCODING"), "utf-8")

        # Explicitly force a non-UTF-8 text stdio encoding in the child environment to prove
        # mcp_stdio_bridge.py reads/writes binary UTF-8 regardless of host locale.
        host_env = {k: v for k, v in __import__("os").environ.items() if k in ("PATH", "SYSTEMROOT", "COMSPEC")}
        child_env = {
            **host_env,
            "HARNESS_BRIDGE_URL": spec_env["HARNESS_BRIDGE_URL"],
            "HARNESS_BRIDGE_TOKEN": spec_env["HARNESS_BRIDGE_TOKEN"],
            "PYTHONUTF8": "0",
            "PYTHONIOENCODING": "cp1252:surrogateescape",
        }
        proc = subprocess.Popen(
            [spec["command"], *spec.get("args", [])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env,
        )
        try:
            def send_utf8(payload: dict) -> dict:
                assert proc.stdin is not None and proc.stdout is not None
                raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
                proc.stdin.write(raw)
                proc.stdin.flush()
                line = proc.stdout.readline()
                assert line, f"bridge exited early: {proc.stderr.read().decode('utf-8', 'replace') if proc.stderr else ''}"
                return json.loads(line.decode("utf-8"))

            listed = send_utf8({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            tool = listed["result"]["tools"][0]
            self.assertEqual(tool["description"], "写入中文计划…")

            # '一' (UTF-8: E4 B8 80) produces lone surrogate \udc80 under non-UTF-8 surrogateescape decoding.
            title = "第一阶段设计 — 概览"
            content = "# 一级标题\n中文内容与表情 🚀 — 测试通过"
            called = send_utf8({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "life__write_note", "arguments": {"title": title, "content": content}},
            })
            self.assertFalse(called["result"]["isError"], called["result"]["content"][0]["text"])
            parsed = json.loads(called["result"]["content"][0]["text"])
            self.assertEqual(parsed, {"title": title, "echo": content})
            self.assertEqual(received, [f"{title}:{content}"])
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            server.close()

    def test_schema_hash_deterministic_and_sensitive_to_schema_changes(self):
        def tool_a(x: str = "") -> dict:
            """Tool A."""
            return {"x": x}

        def tool_b(op: str = "read") -> dict:
            """Tool B."""
            return {"op": op}

        tool_b._mcp_schema = {
            "type": "object",
            "properties": {"op": {"type": "string", "enum": ["rooms", "send"]}},
            "required": ["op"],
            "additionalProperties": False,
        }

        s1 = HostToolServer({"life": {"a": tool_a, "b": tool_b}})
        s2 = HostToolServer({"life": {"b": tool_b, "a": tool_a}})
        try:
            h1 = s1.schema_hash()
            h2 = s2.schema_hash()
            self.assertRegex(h1, r"^[0-9a-f]{16}$")
            self.assertEqual(h1, h2)

            # Adding an enum value / parameter to a tool changes the schema hash deterministically.
            def tool_b_v2(op: str = "read", feed_id: str = "") -> dict:
                """Tool B."""
                return {"op": op, "feed_id": feed_id}

            tool_b_v2._mcp_schema = {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["rooms", "send", "feeds", "feed_items"]},
                    "feed_id": {"type": "string"},
                },
                "required": ["op"],
                "additionalProperties": False,
            }
            s1.set_tools({"life": {"a": tool_a, "b": tool_b_v2}})
            h3 = s1.schema_hash()
            self.assertRegex(h3, r"^[0-9a-f]{16}$")
            self.assertNotEqual(h3, h1)
        finally:
            s1.close()
            s2.close()


if __name__ == "__main__":
    unittest.main()

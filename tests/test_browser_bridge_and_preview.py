"""Regression & contract tests for multimodal MCP image bridge, BrowserTools, and in-app preview."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from harness.host.environment_tools import BrowserTools, validate_http_url
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from harness_external_agents.tool_bridge import DEFAULT_MAX_SCHEMA_BYTES, HostToolServer
from harness.tui.agent import lines as tui_record_lines, preview_lines


_TINY_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


class _FakeBrowserEnv:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.closed = False
        self.url = "about:blank"
        self.title = ""
        self.step = 0

    def reset(self, task: str, seed: int):
        self.calls.append(("reset", {"task": task, "seed": seed}))
        self.step = 0
        return SimpleNamespace(episode_id="ep-1", step=0)

    def call(self, name: str, /, **kwargs):
        self.calls.append((name, dict(kwargs)))
        if name == "tick":
            cmd = kwargs["command"]
            self.step += 1
            if cmd["type"] == "navigate":
                self.url = cmd["url"]
                self.title = "Demo Preview"
            return {"state": {"step": self.step, "url": self.url, "active_window": self.title, "screen": [1280, 720]}}
        if name == "observe":
            return {
                "state": {"step": self.step, "url": self.url, "active_window": self.title, "screen": [1280, 720]},
                "images": {"screen": f"data:image/png;base64,{_TINY_PNG_B64}"},
            }
        if name == "page_text":
            return {
                "url": self.url,
                "title": self.title,
                "text": "Hello from preview page",
                "links": [{"text": "Docs", "url": "https://example.com/docs"}],
                "offset": kwargs.get("offset", 0),
                "total_chars": 23,
                "next_offset": None,
            }
        if name == "elements":
            return {
                "elements": [{"id": "e1", "role": "button", "name": "Run"}],
                "outline": "[e1] button Run",
                "more": 0,
            }
        raise AssertionError(f"unexpected env.call: {name}")

    def close(self):
        self.closed = True


class TestMultimodalMcpBridge(unittest.TestCase):
    def test_stdio_bridge_passes_image_and_text_content_and_strips_trace_blob(self):
        trace_outputs = []

        def look():
            return {
                "ok": True,
                "url": "http://127.0.0.1:8080",
                "_mcp_content": [
                    {"type": "text", "text": '{"url":"http://127.0.0.1:8080"}'},
                    {"type": "image", "data": _TINY_PNG_B64, "mimeType": "image/png"},
                    {"type": "image", "data": "PHN2Zz4=", "mimeType": "image/svg+xml"},  # disallowed mime
                ],
            }

        server = HostToolServer(
            {"browser": {"look": look}},
            on_call=lambda name, args, ok, out, err: trace_outputs.append((name, ok, out)),
        )
        try:
            spec = server.mcp_server_spec()
            env = {**os.environ, **{row["name"]: row["value"] for row in spec["env"]}}
            proc = subprocess.Popen(
                [spec["command"], *spec["args"]],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            try:
                reqs = [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "browser__look", "arguments": {}}},
                ]
                payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
                stdout, stderr = proc.communicate(payload.encode("utf-8"), timeout=15)
                self.assertEqual(proc.returncode, 0, stderr.decode("utf-8", errors="replace"))
                lines = [json.loads(line) for line in stdout.decode("utf-8").splitlines() if line.strip()]
                self.assertEqual(len(lines), 2)
                call_res = lines[1]["result"]
                self.assertFalse(call_res["isError"])
                self.assertEqual(len(call_res["content"]), 2)
                self.assertEqual(call_res["content"][0]["type"], "text")
                self.assertEqual(call_res["content"][1], {
                    "type": "image",
                    "data": _TINY_PNG_B64,
                    "mimeType": "image/png",
                })
                # Trace callback must not receive raw base64 _mcp_content.
                self.assertEqual(len(trace_outputs), 1)
                self.assertNotIn("_mcp_content", trace_outputs[0][2])
            finally:
                proc.kill()
        finally:
            server.close()


class TestBrowserTools(unittest.TestCase):
    def test_lazy_acquire_open_look_read_elements_act_and_close(self):
        acquired = []
        released = []
        previews = []

        def acquire():
            env = _FakeBrowserEnv()
            acquired.append(env)
            return env, (lambda: released.append(True))

        bridge = BrowserTools(acquire, on_preview=previews.append)
        self.assertFalse(bridge.active)
        self.assertEqual(len(acquired), 0)

        # Default preview=False stays silent.
        res = bridge.open("http://127.0.0.1:4173/demo")
        self.assertTrue(res["ok"])
        self.assertFalse(res["preview_opened"])
        self.assertEqual(len(previews), 0)
        self.assertEqual(len(acquired), 1)

        # preview=True triggers in-app preview callback.
        res2 = bridge.open("http://127.0.0.1:4173/demo?v=2", preview=True)
        self.assertTrue(res2["preview_opened"])
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["url"], "http://127.0.0.1:4173/demo?v=2")

        # look() produces valid MCP text + image blocks.
        looked = bridge.look()
        self.assertTrue(looked["ok"])
        self.assertEqual(len(looked["_mcp_content"]), 2)
        self.assertEqual(looked["_mcp_content"][1]["mimeType"], "image/png")
        self.assertEqual(looked["_mcp_content"][1]["data"], _TINY_PNG_B64)

        # read() and elements() forward to BrowserEnvironment.
        page = bridge.read()
        self.assertIn("Hello from preview page", page["text"])
        els = bridge.elements(role="button")
        self.assertEqual(els["elements"][0]["id"], "e1")

        # act() works with element ID and with coordinates/keys/scroll.
        acted = bridge.act(action="click", id="e1")
        self.assertTrue(acted["ok"])
        acted_xy = bridge.act(action="click", x=100, y=200)
        self.assertTrue(acted_xy["ok"])
        acted_scroll = bridge.act(action="scroll", direction="down", amount=3)
        self.assertTrue(acted_scroll["ok"])

        # close() closes env and releases lease cleanly.
        closed = bridge.close()
        self.assertTrue(closed["closed"])
        self.assertTrue(acquired[0].closed)
        self.assertEqual(len(released), 1)
        self.assertFalse(bridge.active)

    def test_url_validation_and_read_only_plan_mode(self):
        for bad in ("", "file:///etc/passwd", "javascript:alert(1)", "http://user:pass@example.com", "https://ex ample.com"):
            with self.assertRaises(ValueError):
                validate_http_url(bad)

        bridge = BrowserTools(lambda: (_FakeBrowserEnv(), lambda: None), read_only=True)
        tools = bridge.tools()
        self.assertNotIn("act", tools)
        with self.assertRaises(ValueError):
            bridge.act(action="click", id="e1")

    def test_browser_tools_fit_under_mcp_schema_budget(self):
        bridge = BrowserTools(lambda: (_FakeBrowserEnv(), lambda: None))
        server = HostToolServer({"browser": bridge.tools()})
        try:
            descs = server.list_descriptors()
            names = {d["name"] for d in descs}
            self.assertEqual(
                names,
                {"browser__open", "browser__look", "browser__read", "browser__elements", "browser__act", "browser__close"},
            )
            total_bytes = len(json.dumps({"tools": descs}, ensure_ascii=False).encode("utf-8"))
            self.assertLess(total_bytes, DEFAULT_MAX_SCHEMA_BYTES // 4)
        finally:
            server.close()


class TestLifeOpenPreviewAndTui(unittest.TestCase):
    def test_life_open_preview_records_event_and_validates_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("neon", root=Path(tmp))
            life = Life(identity, model=lambda: SimpleNamespace())
            try:
                res = life.open_preview("main", {"url": "http://127.0.0.1:5173", "title": "Vite Dev", "new_tab": True})
                self.assertTrue(res["ok"])
                self.assertEqual(res["url"], "http://127.0.0.1:5173")
                self.assertEqual(res["title"], "Vite Dev")
                self.assertTrue(res["new_tab"])

                records = Chats(identity).read("main")
                previews = [r for r in records if r.get("event") == "preview"]
                self.assertEqual(len(previews), 1)
                self.assertEqual(previews[0]["url"], "http://127.0.0.1:5173")
                self.assertEqual(previews[0]["title"], "Vite Dev")
                self.assertTrue(previews[0]["new_tab"])

                with self.assertRaises(ValueError):
                    life.open_preview("main", {"url": "file:///C:/secret.txt"})

                # TUI rendering parity for preview records.
                rendered = tui_record_lines(previews[0])
                self.assertEqual(rendered, preview_lines(previews[0]))
                self.assertIn("Vite Dev", rendered[0][0])
                self.assertIn("http://127.0.0.1:5173", rendered[1][0])

                # Authority boundary: owner gets browser + open_preview; other gets neither.
                sess = life._session("main")
                fake_run = SimpleNamespace(
                    native_agent=True,
                    browser_acquirer=lambda: (_FakeBrowserEnv(), lambda: None),
                )
                sess.authority = "owner"
                owner_tools = sess._host_tools(fake_run)
                self.assertIn("open_preview", owner_tools["life"])
                self.assertIn("browser", owner_tools)
                self.assertIn("look", owner_tools["browser"])

                sess.authority = "other"
                other_tools = sess._host_tools(fake_run)
                self.assertNotIn("open_preview", other_tools["life"])
                self.assertNotIn("browser", other_tools)
            finally:
                life.close()


if __name__ == "__main__":
    unittest.main()

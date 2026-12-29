"""Regression tests for host HTTP SSE stream termination and package api_aliases body limits."""

from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from harness.host import http as host_http


class _StubConversation:
    def __init__(self, directory: Path, status: str = "ERROR"):
        self.directory = directory
        self.status = status
        self.instruction = "stub"
        self.config = None


class HttpStreamAndAliasLimitsTests(unittest.TestCase):
    def test_get_stream_ends_when_host_conversation_is_terminal_without_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            conv_root = root / "conversations"
            conv_dir = conv_root / "conv-1"
            conv_dir.mkdir(parents=True)
            (conv_dir / "events.jsonl").write_text(
                '{"seq": 0, "event": "error", "message": "boom"}\n',
                encoding="utf-8",
            )

            server = host_http.Server(("127.0.0.1", 0), root, token="test-secret")
            server.app = types.SimpleNamespace(conversations_dir=conv_root)
            server.conversations.add("conv-1", _StubConversation(conv_dir, status="ERROR"))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                host, port = server.server_address[:2]
                req = Request(
                    f"http://{host}:{port}/api/stream?run=conv-1&after=-1",
                    headers={"X-Session-API-Key": "test-secret"},
                )
                with patch.object(host_http, "POLL_SECONDS", 0.05):
                    with urlopen(req, timeout=4.0) as resp:
                        body = resp.read().decode("utf-8")
                self.assertIn("event: record", body)
                self.assertIn("event: end", body)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2.0)

    def test_limit_honors_package_api_aliases(self):
        pkg = types.SimpleNamespace(name="agent")
        mod = types.SimpleNamespace(
            api_aliases=("ghost",),
            api_limits={"attach": 28 * 1024 * 1024, "take": 64 * 1024 * 1024},
        )
        handler = host_http.Handler.__new__(host_http.Handler)
        with patch("harness.extensions.hosts", return_value=[(pkg, mod)]):
            self.assertEqual(handler._limit("/api/agent/attach"), 28 * 1024 * 1024)
            self.assertEqual(handler._limit("/api/ghost/attach"), 28 * 1024 * 1024)
            self.assertEqual(handler._limit("/api/ghost/take"), 64 * 1024 * 1024)
            self.assertEqual(handler._limit("/api/ghost/unknown"), 1024 * 1024)

    def test_a_package_route_tells_a_get_from_a_post(self):
        seen = []
        pkg = types.SimpleNamespace(name="mine")
        mod = types.SimpleNamespace(api={"echo": lambda server, data: seen.append((dict(data), getattr(data, "read_only", False))) or {}})
        with tempfile.TemporaryDirectory() as tmp, patch("harness.extensions.hosts", return_value=[(pkg, mod)]):
            server = host_http.Server(("127.0.0.1", 0), Path(tmp), token="test-secret")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                host, port = server.server_address[:2]
                key = {"X-Session-API-Key": "test-secret", "Content-Type": "application/json"}
                urlopen(Request(f"http://{host}:{port}/api/mine/echo?value=2", headers=key), timeout=4.0).read()
                urlopen(Request(f"http://{host}:{port}/api/mine/echo", b'{"value": 2}', headers=key), timeout=4.0).read()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2.0)
        self.assertEqual(seen, [({"value": "2"}, True), ({"value": 2}, False)])


if __name__ == "__main__":
    unittest.main()

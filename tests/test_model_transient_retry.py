"""Regression tests for ChatModel transient HTTP/SSE disconnect, truncation, and empty-choice retries."""

from __future__ import annotations

from contextlib import contextmanager
from http.client import BadStatusLine, IncompleteRead, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from harness.runtime.decision.model import (
    MODEL_KEYS,
    ChatModel,
    _provider_errors,
    _read_sse,
    sse_transport,
)


def _valid_sse_bytes(text: str = "ok") -> bytes:
    chunks = [
        {"id": "resp-ok", "choices": [{"delta": {"content": text}, "finish_reason": "stop"}]},
        {"id": "resp-ok", "choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
    ]
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode("utf-8")


class ChatModelTransientRetryTests(unittest.TestCase):
    def test_provider_errors_wraps_http_exceptions(self):
        for exc in (
            IncompleteRead(b"partial-chunk", 42),
            BadStatusLine("HTTP/1.1 "),
            RemoteDisconnected("Remote end closed connection without response"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with self.assertRaisesRegex(RuntimeError, r"Provider request failed:"):
                    with _provider_errors():
                        raise exc

    def test_sse_transport_and_chat_model_retry_incomplete_read_and_bad_status_line(self):
        class _TruncatingStream:
            def __iter__(self):
                yield b'data: {"id": "r1", "choices": [{"delta": {"content": "hi"}}]}\n'
                yield b"\n"
                raise IncompleteRead(b"data: {", 16)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        @contextmanager
        def _fake_open_incomplete(*args, **kwargs):
            yield _TruncatingStream()

        with patch("harness.runtime.decision.model.open_url", _fake_open_incomplete):
            with self.assertRaisesRegex(RuntimeError, r"Provider request failed:.*IncompleteRead"):
                sse_transport("http://127.0.0.1/v1/chat/completions", {}, {}, 10.0)

        def _fake_open_bad_status(*args, **kwargs):
            raise BadStatusLine("''")

        with patch("harness.runtime.decision.model.open_url", _fake_open_bad_status):
            with self.assertRaisesRegex(RuntimeError, r"Provider request failed:"):
                sse_transport("http://127.0.0.1/v1/chat/completions", {}, {}, 10.0)

        calls = {"count": 0}

        @contextmanager
        def _flaky_open(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                yield _TruncatingStream()
                return
            if calls["count"] == 2:
                raise BadStatusLine("''")
            yield _valid_sse_bytes("recovered").splitlines(keepends=True)

        model = ChatModel({
            "backend": "openai_chat",
            "model": "demo",
            "base_url": "http://127.0.0.1:8000/v1",
            "stream": True,
            "retries": 3,
        })
        with patch("harness.runtime.decision.model.open_url", _flaky_open), \
             patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
            reply = model.complete("", [{"role": "user", "content": "hi"}])

        self.assertEqual(reply.text, "recovered")
        self.assertEqual(calls["count"], 3)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_remote_disconnected_mid_call_retries_and_succeeds(self):
        attempts = {"count": 0}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                attempts["count"] += 1
                if attempts["count"] == 1:
                    # Drop the socket without writing a status line -> real RemoteDisconnected.
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(_valid_sse_bytes("after-disconnect"))

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            model = ChatModel({
                "backend": "openai_chat",
                "model": "demo",
                "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                "stream": True,
                "retries": 2,
            })
            with patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
                reply = model.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(reply.text, "after-disconnect")
            self.assertEqual(attempts["count"], 2)
            self.assertEqual(mock_sleep.call_count, 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_truncated_sse_json_raises_clean_transport_error_and_retries(self):
        truncated = [b'data: {"id": "r1", "choices": [{"delta": {"content": "par\n', b"\n"]
        with self.assertRaisesRegex(OSError, r"stream returned truncated JSON chunk:"):
            _read_sse(truncated)

        attempts = {"count": 0}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                attempts["count"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if attempts["count"] == 1:
                    self.wfile.write(b'data: {"id": "r1", "choices": [{"delta": {"content": "cut')
                    return
                self.wfile.write(_valid_sse_bytes("clean-json"))

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            # Verify sse_transport wraps truncated SSE JSON into a clean provider RuntimeError.
            with self.assertRaisesRegex(RuntimeError, r"Provider request failed: stream returned truncated JSON chunk:"):
                sse_transport(f"{url}/chat/completions", {}, {"model": "demo", "messages": []}, 10.0)

            # Reset counter and verify ChatModel.complete retries truncated JSON to success.
            attempts["count"] = 0
            model = ChatModel({
                "backend": "openai_chat",
                "model": "demo",
                "base_url": url,
                "stream": True,
                "retries": 2,
            })
            with patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
                reply = model.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(reply.text, "clean-json")
            self.assertEqual(attempts["count"], 2)
            self.assertEqual(mock_sleep.call_count, 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_transient_empty_choices_retries_and_exhausted_raises_value_error(self):
        responses = [
            {"id": "r1", "choices": []},
            {"id": "r2", "choices": []},
            {"id": "r3", "choices": [{"message": {"content": "recovered"}, "finish_reason": "stop"}]},
        ]
        calls = {"count": 0}

        def flaky_transport(url, headers, payload, timeout):
            idx = calls["count"]
            calls["count"] += 1
            return responses[idx]

        model = ChatModel(
            {"backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1", "retries": 3},
            transport=flaky_transport,
        )
        with patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
            reply = model.complete("", [{"role": "user", "content": "hi"}])
        self.assertEqual(reply.text, "recovered")
        self.assertEqual(calls["count"], 3)
        self.assertEqual(mock_sleep.call_count, 2)

        # Permanently empty choices with retries=0 raises ValueError immediately without sleeping.
        zero_calls = {"count": 0}

        def always_empty(url, headers, payload, timeout):
            zero_calls["count"] += 1
            return {"id": "empty", "choices": []}

        no_retry = ChatModel(
            {"backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1", "retries": 0},
            transport=always_empty,
        )
        with patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
            with self.assertRaisesRegex(ValueError, r"Expected one completion choice, got 0"):
                no_retry.complete("", [{"role": "user", "content": "hi"}])
        self.assertEqual(zero_calls["count"], 1)
        self.assertEqual(mock_sleep.call_count, 0)

        # Exhausted retries on empty choices still raises ValueError (preserving caller contract).
        zero_calls["count"] = 0
        bounded = ChatModel(
            {"backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1", "retries": 2},
            transport=always_empty,
        )
        with patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
            with self.assertRaisesRegex(ValueError, r"Expected one completion choice, got 0"):
                bounded.complete("", [{"role": "user", "content": "hi"}])
        self.assertEqual(zero_calls["count"], 3)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_default_retries_is_four_and_jittered_backoff_bounds(self):
        model = ChatModel({"backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1"})
        self.assertEqual(model.retries, 4)
        self.assertIn("default 4", MODEL_KEYS["retries"])

        attempts = {"count": 0}

        def always_fail(url, headers, payload, timeout):
            attempts["count"] += 1
            raise OSError("connection reset by peer")

        default_model = ChatModel(
            {"backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1"},
            transport=always_fail,
        )
        slept = []
        with patch("harness.runtime.decision.model.time.sleep", side_effect=slept.append):
            with self.assertRaisesRegex(RuntimeError, r"connection reset by peer"):
                default_model.complete("", [{"role": "user", "content": "hi"}])

        # 1 initial call + 4 retries = 5 attempts, 4 backoff sleeps.
        self.assertEqual(attempts["count"], 5)
        self.assertEqual(len(slept), 4)
        expected_bases = [5, 10, 20, 30]
        for delay, base in zip(slept, expected_bases):
            self.assertGreaterEqual(delay, base * 0.8)
            self.assertLessEqual(delay, base * 1.2)

        # Explicit jitter verification against random.uniform(0.8, 1.2) and 60s cap when retry_seconds is set.
        capped_model = ChatModel(
            {
                "backend": "openai_chat",
                "model": "demo",
                "base_url": "http://127.0.0.1:8000/v1",
                "retries": 5,
                "retry_seconds": 0.0,
            },
            transport=always_fail,
        )
        slept_low = []
        with patch("harness.runtime.decision.model.random.uniform", return_value=0.8) as mock_uniform, \
             patch("harness.runtime.decision.model.time.sleep", side_effect=slept_low.append):
            with self.assertRaises(RuntimeError):
                capped_model.complete("", [{"role": "user", "content": "hi"}])
        self.assertEqual(slept_low, [5 * 0.8, 10 * 0.8, 20 * 0.8, 40 * 0.8, 60 * 0.8])
        mock_uniform.assert_called_with(0.8, 1.2)

        slept_high = []
        with patch("harness.runtime.decision.model.random.uniform", return_value=1.2), \
             patch("harness.runtime.decision.model.time.sleep", side_effect=slept_high.append):
            with self.assertRaises(RuntimeError):
                capped_model.complete("", [{"role": "user", "content": "hi"}])
        self.assertEqual(slept_high, [5 * 1.2, 10 * 1.2, 20 * 1.2, 40 * 1.2, 60 * 1.2])


if __name__ == "__main__":
    unittest.main()

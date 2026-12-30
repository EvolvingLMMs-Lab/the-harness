"""Regression tests for Issue #616: default SSE streaming on openai_chat and stream_options fallback."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from harness import model_list, onboarding, providers, settings
from harness.runtime.decision.model import ChatModel


class OpenAIChatStreamingTests(unittest.TestCase):
    def test_openai_chat_providers_default_to_streaming(self):
        for choice in (
            {"provider": "custom", "model": "local-qwen", "base_url": "http://127.0.0.1:8000/v1"},
            {"provider": "ollama", "model": "llama3.2", "base_url": None},
            {"provider": "openai", "model": "gpt-4o-mini", "base_url": None},
        ):
            with self.subTest(provider=choice["provider"]):
                role = providers.model_role(choice)
                self.assertEqual(role["backend"], "openai_chat")
                self.assertIs(role["stream"], True)

        or_role = providers.model_role({"provider": "openrouter", "model": "deepseek/deepseek-v4.1-flash"})
        self.assertEqual(or_role["backend"], "openrouter")
        self.assertIs(or_role["stream"], True)

        acp_role = providers.model_role({"provider": "acp:claude-acp", "model": "default"})
        self.assertEqual(acp_role["backend"], "acp")
        self.assertNotIn("stream", acp_role)

    def test_stream_setting_schema_and_precedence(self):
        spec = settings.SCHEMA["model"]["stream"]
        self.assertIs(spec.default, True)
        self.assertEqual(spec.kind, "bool")
        self.assertTrue(spec.advanced)
        self.assertTrue(spec.title and spec.title.get("en") and spec.title.get("zh"))
        self.assertTrue(spec.about and spec.about_zh)

        choice = {"provider": "custom", "model": "local-qwen", "base_url": "http://127.0.0.1:8000/v1"}
        self.assertIs(providers.model_role(choice, {"stream": False})["stream"], False)
        self.assertIs(providers.model_role({**choice, "stream": False}, {"stream": True})["stream"], False)
        self.assertIs(providers.model_role({**choice, "stream": True}, {"stream": False})["stream"], True)

        with self.assertRaises(ValueError):
            model_list.entry({**choice, "stream": "no"})

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            base_rows = model_list.models(directory, {"action": "save", **choice})
            saved = model_list.models(directory, {"action": "save", **choice, "stream": False})
            self.assertEqual(base_rows[0]["id"], saved[0]["id"])
            self.assertIs(saved[0]["stream"], False)
            reloaded = model_list.models(directory)
            self.assertIs(reloaded[0]["stream"], False)

    def test_one_shot_title_config_stays_non_streaming(self):
        from harness_agent.identity import titles

        role = providers.model_role({"provider": "custom", "model": "local-qwen", "base_url": "http://127.0.0.1:8000/v1"})
        built = titles.build_title_model_config(role)
        self.assertIsNotNone(built)
        self.assertIs(built["stream"], False)

    def test_payload_stream_options_injection_and_overrides(self):
        streaming_openai = ChatModel({
            "backend": "openai_chat",
            "model": "gpt-4o-mini",
            "base_url": "http://127.0.0.1:8000/v1",
            "stream": True,
        })
        payload = streaming_openai.payload("", [{"role": "user", "content": "hi"}])
        self.assertIs(payload["stream"], True)
        self.assertEqual(payload["stream_options"], {"include_usage": True})

        non_streaming_openai = ChatModel({
            "backend": "openai_chat",
            "model": "gpt-4o-mini",
            "base_url": "http://127.0.0.1:8000/v1",
            "stream": False,
        })
        non_stream_payload = non_streaming_openai.payload("", [{"role": "user", "content": "hi"}])
        self.assertNotIn("stream", non_stream_payload)
        self.assertNotIn("stream_options", non_stream_payload)

        custom_opts = ChatModel({
            "backend": "openai_chat",
            "model": "gpt-4o-mini",
            "base_url": "http://127.0.0.1:8000/v1",
            "stream": True,
            "extra_body": {"stream_options": {"include_usage": False}},
        })
        self.assertEqual(
            custom_opts.payload("", [{"role": "user", "content": "hi"}])["stream_options"],
            {"include_usage": False},
        )

        with patch.dict(os.environ, OPENROUTER_API_KEY="test-only"):
            openrouter_model = ChatModel({"backend": "openrouter", "model": "demo/model", "stream": True})
        or_payload = openrouter_model.payload("", [{"role": "user", "content": "hi"}])
        self.assertEqual(or_payload["usage"], {"include": True})
        self.assertNotIn("stream_options", or_payload)

    def test_sse_usage_accounting_and_strict_gateway_fallback(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(body)
                if "stream_options" in body and body.get("model") == "strict-model":
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "error": {"message": "Extra inputs are not permitted: stream_options"}
                    }).encode())
                    return
                if "stream_options" in body and body.get("model") == "strict-422-model":
                    self.send_response(422)
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "error": {"message": "Unprocessable entity: include_usage is not supported"}
                    }).encode())
                    return
                if "stream_options" in body and body.get("model") == "sse-error-param-model":
                    self.send_response(200)
                    self.end_headers()
                    err_chunk = {"error": {"message": "Invalid parameter", "param": "stream_options"}}
                    self.wfile.write(f"data: {json.dumps(err_chunk)}\n\n".encode())
                    return
                if body.get("model") == "flaky-strict-model":
                    if len(requests) == 1:
                        self.send_response(503)
                        self.end_headers()
                        self.wfile.write(b"temporarily overloaded")
                        return
                    if "stream_options" in body:
                        self.send_response(400)
                        self.end_headers()
                        self.wfile.write(json.dumps({
                            "error": {"message": "Unknown field stream_options"}
                        }).encode())
                        return
                if body.get("model") == "bad-model":
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": {"message": "Unknown model"}}).encode())
                    return
                if not body.get("stream"):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "id": "resp-sync",
                        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                    }).encode())
                    return
                self.send_response(200)
                self.end_headers()
                chunks = [
                    {"id": "resp-1", "choices": [{"delta": {"content": "Hello"}, "finish_reason": None}]},
                    {"id": "resp-1", "choices": [{"delta": {"content": " world"}, "finish_reason": "stop"}]},
                    {"id": "resp-1", "choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5}},
                ]
                body_bytes = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                self.wfile.write(body_bytes.encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"

            # 1. Standard SSE endpoint receives stream_options and reports final chunk usage.
            normal = ChatModel({"backend": "openai_chat", "model": "std-model", "base_url": url, "stream": True, "retries": 0})
            reply = normal.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(reply.text, "Hello world")
            self.assertEqual(reply.usage["input_tokens"], 12)
            self.assertEqual(reply.usage["output_tokens"], 5)
            self.assertEqual(requests[-1].get("stream_options"), {"include_usage": True})

            # 2. Strict gateway rejecting stream_options falls back immediately and remembers per instance.
            requests.clear()
            strict = ChatModel({"backend": "openai_chat", "model": "strict-model", "base_url": url, "stream": True, "retries": 0})
            first = strict.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(first.text, "Hello world")
            self.assertEqual(len(requests), 2)
            self.assertIn("stream_options", requests[0])
            self.assertNotIn("stream_options", requests[1])

            second = strict.complete("", [{"role": "user", "content": "again"}])
            self.assertEqual(second.text, "Hello world")
            self.assertEqual(len(requests), 3)
            self.assertNotIn("stream_options", requests[2])

            # 3. Unrelated 400 errors still fail immediately without stripping/retrying.
            requests.clear()
            bad = ChatModel({"backend": "openai_chat", "model": "bad-model", "base_url": url, "stream": True, "retries": 0})
            with self.assertRaisesRegex(RuntimeError, "Provider HTTP 400"):
                bad.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(len(requests), 1)

            # 4. HTTP 422 rejecting include_usage also falls back and remembers per instance.
            requests.clear()
            strict_422 = ChatModel({"backend": "openai_chat", "model": "strict-422-model", "base_url": url, "stream": True, "retries": 0})
            reply_422 = strict_422.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(reply_422.text, "Hello world")
            self.assertEqual(len(requests), 2)
            self.assertIn("stream_options", requests[0])
            self.assertNotIn("stream_options", requests[1])

            # 5. HTTP 200 SSE error chunk referencing stream_options in `param` falls back too.
            requests.clear()
            sse_err = ChatModel({"backend": "openai_chat", "model": "sse-error-param-model", "base_url": url, "stream": True, "retries": 0})
            reply_sse_err = sse_err.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(reply_sse_err.text, "Hello world")
            self.assertEqual(len(requests), 2)
            self.assertIn("stream_options", requests[0])
            self.assertNotIn("stream_options", requests[1])

            # 6. User-explicit extra_body.stream_options is never stripped automatically.
            requests.clear()
            explicit = ChatModel({
                "backend": "openai_chat",
                "model": "strict-model",
                "base_url": url,
                "stream": True,
                "retries": 0,
                "extra_body": {"stream_options": {"include_usage": True}},
            })
            with self.assertRaisesRegex(RuntimeError, "Provider HTTP 400"):
                explicit.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(len(requests), 1)

            # 7. Fallback does not consume retry budget and does not pollute other instances.
            requests.clear()
            flaky = ChatModel({"backend": "openai_chat", "model": "flaky-strict-model", "base_url": url, "stream": True, "retries": 1})
            with patch("harness.runtime.decision.model.time.sleep") as mock_sleep:
                flaky_reply = flaky.complete("", [{"role": "user", "content": "hi"}])
            self.assertEqual(flaky_reply.text, "Hello world")
            self.assertEqual(len(requests), 3)  # 503 -> 400 stream_options -> fallback 200
            self.assertEqual(mock_sleep.call_count, 1)  # only slept after 503, not after 400 fallback
            fresh = ChatModel({"backend": "openai_chat", "model": "std-model", "base_url": url, "stream": True, "retries": 0})
            self.assertIn("stream_options", fresh.payload("", [{"role": "user", "content": "hi"}]))

            # 8. onboarding.tryout respects config.toml model.stream and per-choice stream overrides.
            with tempfile.TemporaryDirectory() as root:
                directory = Path(root)
                choice = {"provider": "custom", "model": "std-model", "base_url": url}

                requests.clear()
                onboarding.tryout(directory, choice)
                self.assertIs(requests[-1].get("stream"), True)

                settings.Settings(directory).update({"model": {"stream": False}})
                requests.clear()
                res_non_stream = onboarding.tryout(directory, choice)
                self.assertEqual(res_non_stream["reply"], "ok")
                self.assertNotIn("stream", requests[-1])

                requests.clear()
                onboarding.tryout(directory, {**choice, "stream": True})
                self.assertIs(requests[-1].get("stream"), True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()

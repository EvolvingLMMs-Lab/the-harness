"""Provider failures retain their evidence and explain a useful next action."""
import io
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import helpers  # noqa: F401
from harness.runtime.decision.model import ChatModel, _provider_errors


class ProviderFeedbackTests(unittest.TestCase):
    def test_keyless_endpoint_receives_no_fabricated_authorization(self):
        received = []

        def transport(url, headers, body, timeout):
            received.append(headers)
            return {"choices": [{"message": {"content": "ok"}}]}

        with patch.dict(os.environ, {}, clear=True):
            model = ChatModel({"backend": "openai_chat", "model": "local",
                               "base_url": "http://localhost:1234/v1"}, transport)
            self.assertEqual(model.complete("", [{"role": "user", "content": "hello"}]).text, "ok")
        self.assertNotIn("authorization", received[0])

    def test_http_error_keeps_original_detail_and_adds_recovery_hint(self):
        for status, hint in ((401, "key"), (403, "access"), (429, "quota"), (503, "retry")):
            with self.subTest(status=status):
                with self.assertRaises(RuntimeError) as raised:
                    with _provider_errors():
                        raise HTTPError("https://example.invalid", status, "failed", {}, io.BytesIO(b"ORIGINAL_DETAIL"))
                message = str(raised.exception)
                self.assertIn(f"Provider HTTP {status}", message)
                self.assertIn("ORIGINAL_DETAIL", message)
                self.assertIn(hint, message.lower())

    def test_connection_failure_names_endpoint_and_network(self):
        with self.assertRaises(RuntimeError) as raised:
            with _provider_errors():
                raise URLError("connection refused")
        self.assertIn("connection refused", str(raised.exception))
        self.assertIn("endpoint", str(raised.exception).lower())

    def test_http_error_preserves_long_validation_detail_up_to_2000_chars(self):
        prefix = "x" * 700
        real_cause = "ChatCompletionUserMessageParam.content: invalid_part_here"
        tail = "y" * 2000
        body = (prefix + real_cause + tail).encode("utf-8")
        with self.assertRaises(RuntimeError) as raised:
            with _provider_errors():
                raise HTTPError("https://example.invalid/v1/chat/completions", 400, "Bad Request", {}, io.BytesIO(body))
        message = str(raised.exception)
        self.assertIn("Provider HTTP 400:", message)
        self.assertIn(real_cause, message)
        # Still bounded so giant HTML error pages do not blow up logs/context.
        self.assertLessEqual(len(message), 2100)

    def test_custom_openai_payload_flattens_text_parts_and_strips_empty_blocks(self):
        cm = ChatModel({
            "backend": "openai_chat",
            "base_url": "https://gateway.example/v1",
            "model": "deepseek-v4.1-flash",
        })
        payload = cm.payload("System prompt", [
            {"role": "user", "content": [{"type": "input_text", "text": "State: {}"}]},
            {"role": "system", "content": "Current time: 2026-12-08"},
            {"role": "user", "content": [
                {"type": "input_text", "text": "Message from the user: hello"},
                {"type": "input_text", "text": ""},
                {"type": "input_text", "text": "State: {}"},
            ]},
            {"role": "user", "content": []},
            {"role": "user", "content": [
                {"type": "input_text", "text": ""},
                {"type": "input_text", "text": "Look at this"},
                {"type": "input_image", "image_url": "data:image/png;base64,AAAA"},
            ]},
        ])
        msgs = payload["messages"]
        self.assertEqual(msgs[1]["content"], "State: {}")
        self.assertEqual(msgs[3]["content"], "Message from the user: hello\n\nState: {}")
        self.assertEqual(msgs[4]["content"], "")
        self.assertEqual(msgs[5]["content"], [
            {"type": "text", "text": "Look at this"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ])

    def test_openrouter_cache_marked_payload_keeps_parts_but_drops_empty_text(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test"}):
            cm = ChatModel({"backend": "openrouter", "model": "anthropic/claude-sonnet-4.6"})
        payload = cm.payload("System prompt", [
            {"role": "user", "content": [
                {"type": "input_text", "text": "hello"},
                {"type": "input_text", "text": ""},
            ]},
        ])
        self.assertEqual(payload["messages"][-1]["content"], [
            {"type": "text", "text": "hello", "cache_control": {"type": "ephemeral"}},
        ])


if __name__ == "__main__":
    unittest.main()

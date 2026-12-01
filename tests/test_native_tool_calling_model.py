"""Contract tests for ChatModel native tool calling, SSE tool_calls assembly,
intra-turn reasoning_details/reasoning_content passback, and OpenRouter cache_control safety."""
import json
import unittest

import helpers  # noqa: F401
from harness.runtime.decision.model import ChatModel, _read_sse


class NativeToolCallingModelTests(unittest.TestCase):
    def _model(self, **overrides) -> ChatModel:
        cfg = {
            "backend": "openai_chat",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "deepseek/deepseek-v4.1-flash",
            **overrides,
        }
        return ChatModel(cfg, transport=lambda *a, **k: {})

    def test_uses_native_tools_resolution_and_validation(self):
        self.assertTrue(self._model().uses_native_tools)
        self.assertTrue(self._model(tool_calling="native").uses_native_tools)
        self.assertFalse(self._model(tool_calling="text").uses_native_tools)
        with self.assertRaises(ValueError):
            self._model(tool_calling="invalid")

    def test_payload_preserves_tool_calls_reasoning_and_keeps_tool_content_string(self):
        m = self._model(model="anthropic/claude-sonnet-4")
        tools = [
            {"type": "function", "function": {"name": "python", "description": "run", "parameters": {"type": "object"}}},
        ]
        messages = [
            {"role": "user", "content": "check state"},
            {
                "role": "assistant",
                "content": None,
                "reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "thinking..."}],
                "tool_calls": [
                    {"id": "call_1", "type": "function", "function": {"name": "python", "arguments": '{"code":"1+1"}'}},
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "name": "python", "content": "2"},
        ]
        body = m.payload("System prompt", messages, tools=tools)
        self.assertEqual(body["tools"], tools)
        asst = body["messages"][2]
        self.assertEqual(asst["role"], "assistant")
        self.assertIsNone(asst["content"])
        self.assertEqual(asst["tool_calls"][0]["id"], "call_1")
        self.assertEqual(asst["reasoning_details"][0]["text"], "thinking...")
        tool_msg = body["messages"][3]
        self.assertEqual(tool_msg["role"], "tool")
        self.assertEqual(tool_msg["tool_call_id"], "call_1")
        # OpenRouter cache_control MUST NOT convert role="tool" string content into list-of-parts
        self.assertIsInstance(tool_msg["content"], str)
        self.assertEqual(tool_msg["content"], "2")

    def test_sse_assembles_streamed_tool_calls_ids_and_reasoning_details(self):
        chunks = [
            {"id": "gen-1", "choices": [{"delta": {"role": "assistant", "reasoning": "step ", "reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "step "}]}}]},
            {"choices": [{"delta": {"reasoning": "one", "reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "one"}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_abc", "type": "function", "function": {"name": "life__state", "arguments": "{"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}},
        ]
        raw_lines = [line for c in chunks for line in (f"data: {json.dumps(c)}\n".encode("utf-8"), b"\n")] + [b"data: [DONE]\n", b"\n"]
        streamed = []
        body = _read_sse(raw_lines, on_text=lambda k, p: streamed.append((k, p)))
        msg = body["choices"][0]["message"]
        self.assertEqual(msg["reasoning"], "step one")
        self.assertEqual(msg["reasoning_details"], [{"type": "reasoning.text", "index": 0, "text": "step one"}])
        self.assertEqual(msg["tool_calls"], [
            {"id": "call_abc", "type": "function", "function": {"name": "life__state", "arguments": "{}"}},
        ])
        self.assertEqual(streamed, [("reasoning", "step "), ("reasoning", "one")])

        # ChatModel.complete with tools=... populates reply.tool_calls and keeps reply.text clean (no XML block injection)
        seen_payloads = []

        def fake_transport(url, headers, payload, timeout, **kw):
            seen_payloads.append(payload)
            return body

        model = ChatModel(
            {"backend": "openai_chat", "base_url": "http://127.0.0.1:9999/v1", "model": "deepseek/deepseek-v4.1-flash"},
            transport=fake_transport,
        )
        reply = model.complete("sys", [{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "life__state", "parameters": {"type": "object"}}}])
        self.assertEqual(reply.text, "")
        self.assertEqual(len(reply.tool_calls), 1)
        self.assertEqual(reply.tool_calls[0]["id"], "call_abc")
        self.assertEqual(reply.tool_calls[0]["function"]["name"], "life__state")
        self.assertEqual(reply.reasoning, "step one")
        self.assertEqual(reply.reasoning_details, [{"type": "reasoning.text", "index": 0, "text": "step one"}])
        self.assertIn("tools", seen_payloads[0])

        # Without tools=..., legacy fallback still turns unexpected tool_calls into XML blocks
        reply_legacy = model.complete("sys", [{"role": "user", "content": "hi"}])
        self.assertEqual(reply_legacy.tool_calls, [])
        self.assertIn("<life__state>", reply_legacy.text)


if __name__ == "__main__":
    unittest.main()

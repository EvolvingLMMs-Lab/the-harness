"""Regression tests for effort-scaled default max_output_tokens and native-tool truncation notices."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


class _TruncatingChat:
    """Minimal scripted ChatModel returning a `finish_reason='length'` reply then a clean reply."""

    model = "scripted-truncation-test"
    backend = "openrouter"

    def __init__(self, replies, *, uses_native_tools: bool):
        self._replies = list(replies)
        self.uses_native_tools = uses_native_tools
        self.calls: list[dict] = []

    def complete(self, system, messages, **options):
        self.calls.append({
            "system": system,
            "messages": json.loads(json.dumps(messages, default=str)),
        })
        item = self._replies.pop(0) if self._replies else {"text": "done", "finish_reason": "stop"}
        return SimpleNamespace(
            text=item.get("text", ""),
            reasoning=item.get("reasoning", ""),
            reasoning_details=item.get("reasoning_details", []),
            tool_calls=item.get("tool_calls", []),
            usage={
                "input_tokens": 50,
                "output_tokens": item.get("output_tokens", 20),
                "cost_usd": 0.0,
                "finish_reason": item.get("finish_reason", "stop"),
            },
            response_id=None,
            seconds=0.01,
        )


def _message_text(msg: dict) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return ""


class OutputTokenDefaultsAndTruncationTests(unittest.TestCase):
    def test_default_max_output_tokens_scales_with_reasoning_effort(self):
        from harness.runtime.decision.model import (
            BUDGETS,
            ChatModel,
            default_max_output_tokens,
            effort_fields,
        )

        expected = {
            None: 16384,
            "": 16384,
            "default": 16384,
            "none": 16384,
            "minimal": 16384,
            "low": 16384,
            "medium": 32768,
            "high": 65536,
            "xhigh": 65536,
            "max": 65536,
        }
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            for effort, want in expected.items():
                self.assertEqual(default_max_output_tokens(effort), want, f"helper mismatch for effort={effort!r}")
                cfg = {"backend": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}
                if effort is not None:
                    cfg["reasoning_effort"] = effort
                cm = ChatModel(cfg)
                self.assertEqual(cm.max_output_tokens, want, f"ChatModel default mismatch for effort={effort!r}")
                payload = cm.payload("sys", [{"role": "user", "content": "hi"}])
                self.assertEqual(payload["max_tokens"], want)

                # Explicit 0 (settings.py sentinel for default) also resolves to the effort-scaled default.
                cm_zero = ChatModel({**cfg, "max_output_tokens": 0})
                self.assertEqual(cm_zero.max_output_tokens, want)

        # Verify effort_fields() NEVER clamps BUDGETS[effort] under default_max_output_tokens
        # for budget-based providers (Anthropic & DashScope).
        for effort in ("low", "medium", "high"):
            max_tok = default_max_output_tokens(effort)
            anthropic_fields = effort_fields(
                "openai_chat", "https://api.anthropic.com/v1", "claude-sonnet-4.6", effort, max_tok
            )
            self.assertEqual(
                anthropic_fields["thinking"]["budget_tokens"],
                BUDGETS[effort],
                f"Anthropic thinking budget clamped for effort={effort!r} at default max_output_tokens={max_tok}",
            )
            dashscope_fields = effort_fields(
                "openai_chat", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3-max", effort, max_tok
            )
            self.assertEqual(
                dashscope_fields["thinking_budget"],
                BUDGETS[effort],
                f"DashScope thinking budget clamped for effort={effort!r} at default max_output_tokens={max_tok}",
            )

            # End-to-end through ChatModel.payload() without explicit max_output_tokens
            cm_anth = ChatModel({
                "backend": "openai_chat",
                "base_url": "https://api.anthropic.com/v1",
                "model": "claude-sonnet-4.6",
                "reasoning_effort": effort,
            })
            anth_payload = cm_anth.payload("sys", [{"role": "user", "content": "hi"}])
            self.assertEqual(anth_payload["max_tokens"], max_tok)
            self.assertEqual(anth_payload["thinking"]["budget_tokens"], BUDGETS[effort])

    def test_explicit_positive_max_output_tokens_is_preserved_verbatim(self):
        from harness.runtime.decision.model import ChatModel

        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            for effort, explicit in (
                (None, 48),
                ("low", 2048),
                ("medium", 4096),
                ("high", 8192),
                ("high", 120000),
                ("max", 16000),
            ):
                cfg = {
                    "backend": "openrouter",
                    "model": "deepseek/deepseek-v4.1-flash",
                    "max_output_tokens": explicit,
                }
                if effort is not None:
                    cfg["reasoning_effort"] = effort
                cm = ChatModel(cfg)
                self.assertEqual(cm.max_output_tokens, explicit)
                payload = cm.payload("sys", [{"role": "user", "content": "hi"}])
                self.assertEqual(payload["max_tokens"], explicit)

    def test_deepseek_direct_effort_levels_and_fields_preserve_max(self):
        from harness.runtime.decision.model import (
            ChatModel,
            default_max_output_tokens,
            effort_fields,
            effort_levels,
        )

        for base_url in ("https://api.deepseek.com/v1", "https://api.deepseek.com"):
            self.assertEqual(
                effort_levels("openai_chat", base_url, "deepseek-flash"),
                ["none", "low", "high", "max"],
            )

        expected = {
            "none": {"thinking": {"type": "disabled"}},
            "low": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
            "medium": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
            "high": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
            "max": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"},
        }
        for effort, want in expected.items():
            got = effort_fields(
                "openai_chat",
                "https://api.deepseek.com/v1",
                "deepseek-flash",
                effort,
                default_max_output_tokens(effort),
            )
            self.assertEqual(got, want, f"DeepSeek effort_fields mismatch for effort={effort!r}")

        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-key"}):
            cm = ChatModel({
                "backend": "openai_chat",
                "base_url": "https://api.deepseek.com/v1",
                "model": "deepseek-flash",
                "api_key_env": "DEEPSEEK_API_KEY",
                "reasoning_effort": "max",
            })
            payload = cm.payload("sys", [{"role": "user", "content": "hi"}])
            self.assertEqual(payload["thinking"], {"type": "enabled"})
            self.assertEqual(payload["reasoning_effort"], "max")
            self.assertEqual(payload["max_tokens"], 65536)

    def _run_truncation_turn(self, *, uses_native_tools: bool) -> str:
        from harness.config.agent import TaskConfig
        from harness.runtime.execution.noenv import NoEnvironment
        from harness.runtime.task.run import TaskRun

        chat = _TruncatingChat(
            [
                {"text": "", "output_tokens": 16384, "finish_reason": "length"},
                {"text": "All done.", "output_tokens": 12, "finish_reason": "stop"},
            ],
            uses_native_tools=uses_native_tools,
        )
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            cfg = TaskConfig(
                path=run_dir / "chat.toml",
                environment={"endpoint": "http://127.0.0.1:1"},
                main={
                    "backend": "openrouter",
                    "model": "scripted-truncation-test",
                    "tool_calling": "native" if uses_native_tools else "text",
                },
                runtime={
                    "purpose": "optional",
                    "reflex_method": "optional",
                    "lazy_kernel": True,
                    "verifier": False,
                    "isolation": False,
                    "skills": [],
                },
                system_prompt="You are a test assistant.",
                task="Please complete the task.",
                seeds=[0],
                max_model_calls=4,
                max_wall_seconds=30,
                verifier={},
                embodiment="none",
            )
            run = TaskRun(cfg, 0, run_dir, chat=chat, environment=NoEnvironment())
            summary = run.run()
        self.assertEqual(summary["status"], "finished")
        self.assertEqual(len(chat.calls), 2)
        second_call_messages = chat.calls[1]["messages"]
        return "\n".join(_message_text(m) for m in second_call_messages if m.get("role") == "user")

    def test_out_invalid_length_nudge_matches_native_vs_xml_mode(self):
        native_prompt = self._run_truncation_turn(uses_native_tools=True)
        self.assertIn("16384 tokens", native_prompt)
        self.assertIn("nothing ran", native_prompt)
        self.assertNotIn("closing tag", native_prompt)
        self.assertNotIn("Write the program again", native_prompt)

        xml_prompt = self._run_truncation_turn(uses_native_tools=False)
        self.assertIn("16384 tokens", xml_prompt)
        self.assertIn("closing tag", xml_prompt)
        self.assertIn("Write the program again", xml_prompt)


if __name__ == "__main__":
    unittest.main()

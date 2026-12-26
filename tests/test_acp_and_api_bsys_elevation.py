"""Regression & contract tests for PR 2: ACP 3-tier B-sys elevation, unified isolated
AGENTS.md SSOT, clean framing without disk-filename / attachment alienation, and Native API
TaskRun mid-conversation B-sys with provider-aware wire folding."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest


def _minimal_config(run_dir: Path):
    from harness.sdk import TaskConfig

    return TaskConfig(
        path=run_dir / "chat.toml",
        task="chat",
        seeds=[0],
        embodiment="none",
        system_prompt="BASE_STATIC_SYSTEM_PROMPT",
        base_prompt="",
        main={"model": "openai/gpt-5", "backend": "openrouter"},
        verifier={},
        runtime={
            "purpose": "optional",
            "reflex_method": "optional",
            "lazy_kernel": True,
            "verifier": False,
            "isolation": False,
            "skills": [],
        },
        environment={"endpoint": "http://127.0.0.1:1"},
        max_model_calls=10,
        max_wall_seconds=60,
    )


class NativeApiMidConversationBSysTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_taskrun_emits_turn_context_as_chronological_system_message_and_deduplicates(self):
        from harness.runtime.decision.model import ChatReply, USAGE
        from harness.runtime.task.run import TaskRun
        from harness.sdk import NoEnvironment

        recorded: list[tuple[str, list[dict]]] = []

        class _FakeChat:
            model = "openai/gpt-5"
            uses_native_tools = True

            def complete(self, system, messages, **_kw):
                recorded.append((system, json.loads(json.dumps(messages))))
                return ChatReply(text="ack", usage=dict(USAGE))

            def close(self):
                pass

        run_dir = self.root / "taskrun-bsys"
        run = TaskRun(
            _minimal_config(run_dir),
            0,
            run_dir,
            chat=_FakeChat(),
            environment=NoEnvironment(),
            interactive=True,
            confirmation="never",
            instruction="",
        )
        clock = ["Current time: 2026-12-05 21:00 (Sat)"]
        body = ["Recent host-verified actions:\n- [self] ran check"]
        run.turn_context = lambda: f"{clock[0]}\n\n{body[0]}"

        import threading

        ready = threading.Event()
        done_count = [0]
        done_ev = threading.Event()

        def on_trace(rec):
            if rec.get("event") == "state" and rec.get("status") == "IDLE" and rec.get("reason") == "ready":
                ready.set()

        run.trace.subscribe(on_trace)
        run.on_turn_done = lambda *_a: (done_count.__setitem__(0, done_count[0] + 1), done_ev.set())
        th = threading.Thread(target=run.run, daemon=True)
        th.start()
        try:
            self.assertTrue(ready.wait(timeout=5.0))

            # Turn 1: full turn_context emitted as role="system" BEFORE role="user"
            done_ev.clear()
            run.send_message("hello turn 1")
            self.assertTrue(done_ev.wait(timeout=5.0))
            sys0_t1, msgs_t1 = recorded[0]
            self.assertIn("BASE_STATIC_SYSTEM_PROMPT", sys0_t1)
            self.assertNotIn("Recent host-verified actions", sys0_t1)
            sys_msgs_t1 = [m for m in msgs_t1 if m.get("role") == "system"]
            self.assertEqual(len(sys_msgs_t1), 1)
            self.assertIn("21:00", sys_msgs_t1[0]["content"])
            self.assertIn("Recent host-verified actions", sys_msgs_t1[0]["content"])
            self.assertEqual(msgs_t1[-1]["role"], "user")
            user_text_1 = json.dumps(msgs_t1[-1]["content"], ensure_ascii=False)
            self.assertIn("hello turn 1", user_text_1)
            self.assertNotIn("[Current context]", user_text_1)
            self.assertNotIn("Recent host-verified actions", user_text_1)

            # Turn 2 (1 minute later, unchanged body): 1-line clock update in role="system", message #0 unchanged!
            clock[0] = "Current time: 2026-12-05 21:01 (Sat)"
            done_ev.clear()
            run.send_message("hello turn 2")
            self.assertTrue(done_ev.wait(timeout=5.0))
            sys0_t2, msgs_t2 = recorded[1]
            self.assertEqual(sys0_t2, sys0_t1)
            sys_msgs_t2 = [m for m in msgs_t2 if m.get("role") == "system"]
            self.assertEqual(len(sys_msgs_t2), 2)
            self.assertEqual(sys_msgs_t2[1]["content"], "Current time: 2026-12-05 21:01 (Sat)")

            # Turn 3 (same minute, unchanged body): NO extra role="system" message emitted
            done_ev.clear()
            run.send_message("hello turn 3")
            self.assertTrue(done_ev.wait(timeout=5.0))
            sys_msgs_t3 = [m for m in recorded[2][1] if m.get("role") == "system"]
            self.assertEqual(len(sys_msgs_t3), 2)

            # Turn 4 (ledger delta): updated full turn_context emitted in role="system"
            body[0] = "Recent host-verified actions:\n- [self] merged PR #433"
            clock[0] = "Current time: 2026-12-05 21:02 (Sat)"
            done_ev.clear()
            run.send_message("hello turn 4")
            self.assertTrue(done_ev.wait(timeout=5.0))
            sys_msgs_t4 = [m for m in recorded[3][1] if m.get("role") == "system"]
            self.assertEqual(len(sys_msgs_t4), 3)
            self.assertIn("merged PR #433", sys_msgs_t4[2]["content"])
        finally:
            run.close()
            th.join(timeout=5.0)

    def test_chat_model_payload_preserves_mid_system_for_openai_and_folds_for_anthropic_gemini(self):
        from harness.runtime.decision.model import ChatModel, supports_mid_conversation_system

        self.assertTrue(supports_mid_conversation_system("openrouter", None, "openai/gpt-5"))
        self.assertTrue(supports_mid_conversation_system("openrouter", None, "deepseek/deepseek-chat"))
        self.assertTrue(supports_mid_conversation_system("openrouter", None, "x-ai/grok-4"))
        self.assertTrue(supports_mid_conversation_system("openai_chat", "https://api.openai.com/v1", "gpt-5"))
        self.assertFalse(supports_mid_conversation_system("openrouter", None, "anthropic/claude-sonnet-4.6"))
        self.assertFalse(supports_mid_conversation_system("openai_chat", "https://api.anthropic.com/v1", "claude-sonnet-4"))
        self.assertFalse(supports_mid_conversation_system("openrouter", None, "google/gemini-2.5-pro"))
        self.assertFalse(supports_mid_conversation_system("openrouter", None, "mistralai/mistral-large"))

        history = [
            {"role": "user", "content": [{"type": "input_text", "text": "State: {}"}]},
            {"role": "system", "content": "Current time: 2026-12-05 21:00\nLedger: [self] checked"},
            {"role": "user", "content": [{"type": "input_text", "text": "Message from the user: Hi"}]},
            {"role": "assistant", "content": "Hello!"},
            {"role": "system", "content": "Current time: 2026-12-05 21:01"},
            {"role": "user", "content": [{"type": "input_text", "text": "Message from the user: Next"}]},
        ]

        # OpenAI-compatible keeps message #0 immutable AND emits mid-conversation role="system"
        openai_chat = ChatModel({"backend": "openai_chat", "base_url": "https://api.openai.com/v1", "model": "gpt-5"})
        p_oai = openai_chat.payload("STATIC_SYS", history)
        self.assertEqual(p_oai["messages"][0], {"role": "system", "content": "STATIC_SYS"})
        mid_sys = [m for m in p_oai["messages"][1:] if m["role"] == "system"]
        self.assertEqual(len(mid_sys), 2)
        self.assertIn("Ledger: [self] checked", mid_sys[0]["content"])

        # Anthropic on OpenRouter folds mid-conversation system cleanly into user turns,
        # preserves message #0 immutability + cache_control, and never emits system after index 0
        import os

        old_key = os.environ.get("OPENROUTER_API_KEY")
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        try:
            claude_chat = ChatModel({"backend": "openrouter", "model": "anthropic/claude-sonnet-4.6"})
            p_claude = claude_chat.payload("STATIC_SYS", history)
        finally:
            if old_key is None:
                os.environ.pop("OPENROUTER_API_KEY", None)
            else:
                os.environ["OPENROUTER_API_KEY"] = old_key

        self.assertEqual(p_claude["messages"][0]["role"], "system")
        self.assertEqual(p_claude["messages"][0]["content"][0]["text"], "STATIC_SYS")
        self.assertEqual(p_claude["messages"][0]["content"][0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual([m for m in p_claude["messages"][1:] if m["role"] == "system"], [])
        # No consecutive user messages leaked from folding
        for prev, nxt in zip(p_claude["messages"][1:], p_claude["messages"][2:]):
            self.assertFalse(prev["role"] == "user" and nxt["role"] == "user")
        folded_text = json.dumps(p_claude["messages"][1:], ensure_ascii=False)
        self.assertIn("Ledger: [self] checked", folded_text)
        self.assertIn("Message from the user: Next", folded_text)


if __name__ == "__main__":
    unittest.main()

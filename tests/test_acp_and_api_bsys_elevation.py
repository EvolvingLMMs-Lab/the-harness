"""Regression & contract tests for PR 2: ACP 3-tier B-sys elevation, unified isolated
AGENTS.md SSOT, clean framing without disk-filename / attachment alienation, and Native API
TaskRun mid-conversation B-sys with provider-aware wire folding."""

from __future__ import annotations

from concurrent.futures import Future
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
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


class _RecordingPeer:
    """Fake ACP peer recording session/new, session/resume, and session/prompt calls."""

    def __init__(self, *, reject_system_prompt: bool = False, session_id: str = "sess-1"):
        self.calls: list[tuple[str, dict]] = []
        self.reject_system_prompt = reject_system_prompt
        self.session_id = session_id
        self.run = None

    def request(self, method: str, params: dict) -> Future:
        self.calls.append((method, json.loads(json.dumps(params))))
        fut: Future = Future()
        if method in ("session/new", "session/resume", "session/load"):
            if self.reject_system_prompt and (
                "systemPrompt" in params
                or isinstance((params.get("_meta") or {}).get("antigravity"), dict)
                and "systemPrompt" in (params.get("_meta") or {}).get("antigravity", {})
            ):
                from harness_external_agents.acp import AcpError

                fut.set_exception(AcpError(-32602, "invalid params: systemPrompt unsupported"))
                return fut
            fut.set_result({"sessionId": self.session_id, "configOptions": []})
            return fut
        if method == "session/prompt":
            if self.run is not None:
                self.run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "ok"},
                })
            fut.set_result({"stopReason": "end_turn"})
            return fut
        fut.set_result({})
        return fut


class _FakePool:
    def __init__(self, peer: _RecordingPeer, capabilities: dict):
        self.peer = peer
        self.capabilities = capabilities

    def get(self, *_args, **_kwargs):
        pool = self

        class _Shared:
            capabilities = pool.capabilities
            _peer = None

            def ensure_peer(self):
                return pool.peer

            def register(self, _sid, _run):
                pass

            def unregister(self, _sid, close_remote=False):
                pass

            def touch(self):
                pass

        return _Shared()


class AcpSystemPromptCapabilityTests(unittest.TestCase):
    def test_system_prompt_channel_detection(self):
        from harness_external_agents.acp_runtime import (
            system_prompt_channel,
            system_prompt_session_fields,
        )

        # Standard ACP (Claude Code + Codex)
        self.assertEqual(
            system_prompt_channel({"sessionCapabilities": {"systemPrompt": {"mode": {"override": {}}}}}),
            "standard",
        )
        self.assertEqual(
            system_prompt_channel({"sessionCapabilities": {"systemPrompt": {}}}),
            "standard",
        )
        # Antigravity ACP (_meta.antigravity.systemPrompt.append)
        self.assertEqual(
            system_prompt_channel({"_meta": {"antigravity": {"systemPrompt": {"append": True}}}}),
            "antigravity_meta",
        )
        # Adapters without protocol systemPrompt (Cursor, Gemini CLI)
        self.assertIsNone(system_prompt_channel({"sessionCapabilities": {"list": {}}}))
        self.assertIsNone(system_prompt_channel({}))
        self.assertIsNone(system_prompt_channel(None))

        # Payload builders
        std_params, std_meta = system_prompt_session_fields("standard", "You are Neon.")
        self.assertEqual(
            std_params,
            {"systemPrompt": {"mode": "append", "content": [{"type": "text", "text": "You are Neon."}]}},
        )
        self.assertEqual(std_meta, {})

        agy_params, agy_meta = system_prompt_session_fields("antigravity_meta", "You are Neon.")
        self.assertEqual(agy_params, {})
        self.assertEqual(agy_meta, {"antigravity": {"systemPrompt": {"append": "You are Neon."}}})


class AcpThreeTierDeliveryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_run(self, *, agent: str, capabilities: dict, cwd: Path, workspace_kind: str = "none",
                  static_ctx: str = "Your name is Neon.\n\nYour persona:\nDirect and curious.",
                  reject_system_prompt: bool = False):
        from harness_external_agents.conversation import AcpConversationRun

        run_dir = self.root / f"run-{agent.replace(':', '-')}-{workspace_kind}"
        peer = _RecordingPeer(reject_system_prompt=reject_system_prompt)
        pool = _FakePool(peer, capabilities)
        run = AcpConversationRun(
            config=SimpleNamespace(main={"agent": agent}, runtime={}),
            directory=run_dir,
            cwd=cwd,
            argv=[agent.removeprefix("acp:")],
            authority="owner",
            peer_pool=pool,
        )
        run.workspace_kind = workspace_kind
        run.system_extra = lambda: static_ctx
        peer.run = run
        return run, peer

    def test_tier1_standard_claude_and_codex_send_system_prompt_and_omit_from_user_text(self):
        for agent, caps in (
            ("acp:claude", {"sessionCapabilities": {"systemPrompt": {"mode": {"override": {}}}}}),
            ("acp:codex", {"sessionCapabilities": {"systemPrompt": {}}}),
        ):
            with self.subTest(agent=agent):
                run_dir = self.root / f"run-{agent.replace(':', '-')}-none"
                cwd = run_dir / "workspace"
                run, peer = self._make_run(agent=agent, capabilities=caps, cwd=cwd, workspace_kind="none")
                try:
                    run._open_session()
                    new_calls = [p for m, p in peer.calls if m == "session/new"]
                    self.assertEqual(len(new_calls), 1)
                    self.assertEqual(
                        new_calls[0].get("systemPrompt"),
                        {
                            "mode": "append",
                            "content": [{"type": "text", "text": "Your name is Neon.\n\nYour persona:\nDirect and curious."}],
                        },
                    )
                    # Zero files written in cwd when Tier 1 succeeds
                    self.assertFalse((cwd / "AGENTS.md").exists())
                    self.assertFalse((cwd / ".gemini").exists())

                    # Turn 1 prompt omits static identity and [Reference context]
                    run._run_turn("Hello world", ())
                    prompt_calls = [p for m, p in peer.calls if m == "session/prompt"]
                    self.assertEqual(len(prompt_calls), 1)
                    text = prompt_calls[0]["prompt"][0]["text"]
                    self.assertEqual(text, "Hello world")
                    self.assertNotIn("Direct and curious", text)
                    self.assertNotIn("[Reference context]", text)
                finally:
                    run.close()

    def test_tier1_antigravity_meta_sends_append_and_omits_from_user_text(self):
        run_dir = self.root / "run-acp-agy-none"
        cwd = run_dir / "workspace"
        caps = {"_meta": {"antigravity": {"systemPrompt": {"append": True}}}}
        run, peer = self._make_run(agent="acp:agy", capabilities=caps, cwd=cwd, workspace_kind="none")
        try:
            run._open_session()
            new_calls = [p for m, p in peer.calls if m == "session/new"]
            self.assertEqual(len(new_calls), 1)
            self.assertNotIn("systemPrompt", new_calls[0])
            self.assertEqual(
                new_calls[0].get("_meta", {}).get("antigravity", {}).get("systemPrompt"),
                {"append": "Your name is Neon.\n\nYour persona:\nDirect and curious."},
            )
            self.assertFalse((cwd / "AGENTS.md").exists())

            run._run_turn("Ping", ())
            prompt_text = [p for m, p in peer.calls if m == "session/prompt"][0]["prompt"][0]["text"]
            self.assertEqual(prompt_text, "Ping")
        finally:
            run.close()

    def test_tier1_rpc_error_falls_back_cleanly_to_tier2_in_isolated_cwd(self):
        run_dir = self.root / "run-acp-codex-none"
        cwd = run_dir / "workspace"
        caps = {"sessionCapabilities": {"systemPrompt": {}}}
        run, peer = self._make_run(
            agent="acp:codex",
            capabilities=caps,
            cwd=cwd,
            workspace_kind="none",
            reject_system_prompt=True,
        )
        try:
            run._open_session()
            new_calls = [p for m, p in peer.calls if m == "session/new"]
            self.assertEqual(len(new_calls), 2)
            self.assertIn("systemPrompt", new_calls[0])
            self.assertNotIn("systemPrompt", new_calls[1])
            # Degraded to Tier 2 unified AGENTS.md in isolated cwd
            self.assertTrue((cwd / "AGENTS.md").is_file())
            self.assertIn("Direct and curious.", (cwd / "AGENTS.md").read_text(encoding="utf-8"))
        finally:
            run.close()

    def test_tier2_cursor_writes_unified_agents_md_in_isolated_cwd_and_live_updates(self):
        run_dir = self.root / "run-acp-cursor-none"
        cwd = run_dir / "workspace"
        soul_box = ["Your name is Neon.\n\nYour persona:\nInitial soul."]
        run, peer = self._make_run(
            agent="acp:cursor",
            capabilities={"sessionCapabilities": {"list": {}}},
            cwd=cwd,
            workspace_kind="none",
        )
        run.system_extra = lambda: soul_box[0]
        try:
            run._open_session()
            agents_md = cwd / "AGENTS.md"
            self.assertTrue(agents_md.is_file())
            self.assertIn("Initial soul.", agents_md.read_text(encoding="utf-8"))
            self.assertFalse((cwd / ".cursor").exists())
            self.assertFalse((cwd / "GEMINI.md").exists())
            self.assertFalse((cwd / ".gemini").exists())

            # Turn 1 omits static identity from prompt
            run._run_turn("Hi Cursor", ())
            p1 = [p for m, p in peer.calls if m == "session/prompt"][0]["prompt"][0]["text"]
            self.assertEqual(p1, "Hi Cursor")
            self.assertNotIn("Initial soul.", p1)

            # Mid-session SOUL change rewrites AGENTS.md live without polluting user prompt
            soul_box[0] = "Your name is Neon.\n\nYour persona:\nUpdated soul."
            run._run_turn("Second turn", ())
            self.assertIn("Updated soul.", agents_md.read_text(encoding="utf-8"))
            p2 = [p for m, p in peer.calls if m == "session/prompt"][1]["prompt"][0]["text"]
            self.assertEqual(p2, "Second turn")
        finally:
            run.close()

    def test_tier2_gemini_uses_same_agents_md_via_settings_json_no_gemini_md(self):
        run_dir = self.root / "run-acp-gemini-none"
        cwd = run_dir / "workspace"
        run, peer = self._make_run(
            agent="acp:gemini",
            capabilities={},
            cwd=cwd,
            workspace_kind="none",
        )
        (cwd / ".gemini").mkdir(parents=True, exist_ok=True)
        (cwd / ".gemini" / "settings.json").write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        try:
            run._open_session()
            self.assertTrue((cwd / "AGENTS.md").is_file())
            self.assertIn("Direct and curious.", (cwd / "AGENTS.md").read_text(encoding="utf-8"))
            # Single SSOT: ZERO GEMINI.md created!
            self.assertFalse((cwd / "GEMINI.md").exists())
            settings = json.loads((cwd / ".gemini" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(settings.get("theme"), "dark")
            self.assertEqual((settings.get("context") or {}).get("fileName"), "AGENTS.md")

            run._run_turn("Hi Gemini", ())
            p1 = [p for m, p in peer.calls if m == "session/prompt"][0]["prompt"][0]["text"]
            self.assertEqual(p1, "Hi Gemini")
        finally:
            run.close()

    def test_hard_invariant_never_writes_files_in_user_project_folder_tier3_fallback(self):
        user_repo = self.root / "user-git-repo"
        (user_repo / ".git").mkdir(parents=True, exist_ok=True)
        for agent in ("acp:cursor", "acp:gemini"):
            with self.subTest(agent=agent):
                run, peer = self._make_run(
                    agent=agent,
                    capabilities={},
                    cwd=user_repo,
                    workspace_kind="project",
                )
                try:
                    run._open_session()
                    self.assertFalse((user_repo / "AGENTS.md").exists())
                    self.assertFalse((user_repo / "GEMINI.md").exists())
                    self.assertFalse((user_repo / ".gemini").exists())
                    self.assertFalse((user_repo / ".cursor").exists())

                    # Tier 3: sent once on turn 1 WITHOUT [Reference context], not repeated on turn 2
                    run._run_turn("Fix bug", ())
                    p1 = [p for m, p in peer.calls if m == "session/prompt"][0]["prompt"][0]["text"]
                    self.assertIn("Direct and curious.", p1)
                    self.assertIn("Fix bug", p1)
                    self.assertNotIn("[Reference context]", p1)

                    run._run_turn("Follow up", ())
                    p2 = [p for m, p in peer.calls if m == "session/prompt"][1]["prompt"][0]["text"]
                    self.assertEqual(p2, "Follow up")
                    self.assertNotIn("Direct and curious.", p2)
                finally:
                    run.close()


class GlobalFramingCleanupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_persona_static_system_and_turn_context_remove_alienating_framing(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        ident = Identity("neon-test", root=self.root)
        (ident.directory / "SOUL.md").write_text("# Soul\nConcise and curious.\n", encoding="utf-8")
        (ident.directory / "USER.md").write_text("# User\nCall them Boss.\n", encoding="utf-8")
        ident.remember("fav_editor", "Neovim", source="owner", scope="global")

        persona = ident.persona()
        self.assertIn("Your persona:\n", persona)
        self.assertIn("About your owner:\n", persona)
        self.assertNotIn("SOUL.md", persona)
        self.assertNotIn("USER.md", persona)

        life = Life(ident, model=lambda *a, **k: None, orient_on_start=False)
        life.start()
        try:
            sess = life._session("main")
            # Native ACP static system prompt has no dangling SOUL.md filename hints
            sess._task_run = SimpleNamespace(native_agent=True, uses_native_tools=False, _system_prompt_delivery="standard")
            static_acp = sess._static_system()
            self.assertNotIn("SOUL.md", static_acp)
            self.assertNotIn("USER.md", static_acp)
            self.assertIn("Concise and curious.", static_acp)

            # Turn context uses clean remembered-facts header (no "Reference memory")
            sess._job_kind = "owner"
            tctx_owner = sess._turn_context()
            self.assertNotIn("Reference memory", tctx_owner)
            self.assertIn("Remembered facts", tctx_owner)
            self.assertIn("Neovim", tctx_owner)

            # On wake turns when ACP already delivered static identity in B-sys,
            # persona is NOT duplicated back into user-side turn_context
            sess._job_kind = "wake"
            tctx_wake_bsys = sess._turn_context()
            self.assertNotIn("Concise and curious.", tctx_wake_bsys)

            # When NOT delivered in ACP B-sys (e.g. TaskRun), persona stays available on wake
            sess._task_run = SimpleNamespace(native_agent=False, uses_native_tools=True)
            tctx_wake_api = sess._turn_context()
            self.assertIn("Concise and curious.", tctx_wake_api)
        finally:
            life.close()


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

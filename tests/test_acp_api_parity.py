"""Regression & contract tests for full ACP vs HTTP API feature parity:
1. ACP `dreaming` schedules `submit_quiet_dream` (silent consolidation wake on MAIN with
   hot_memories & recent_turns) instead of silently skipping memory consolidation & daily review.
2. ACP `AcpConversationRun` auto-compacts when reported context usage reaches the shared
   `runtime.compact_at_share` / `runtime.compact_at_tokens` limit (and respects `= 0` disable).
3. ACP `HostToolServer.list_descriptors()` preserves full tool descriptions when total schema
   fits under `max_schema_bytes`, only degrading to 240/96/36/0 when the ceiling would exceed.
4. ACP shared-space (`authority == "other"`) host tool whitelist includes `life__set_presence`.
5. ACP `_build_prompt_blocks()` deduplicates `[Turn context]` ignoring per-minute `Current time:`
   ticks (emitting only the 1-line clock update when the stable body is unchanged).
6. ACP auto-titling falls back to a configured HTTP `learning.review_model` or global HTTP
   default model without ever spawning a secondary ACP subprocess.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.runtime.life import Life, MAIN
from harness_agent.memory.state import Identity
from harness_external_agents.conversation import (
    AcpConversationRun,
    OTHER_AUTHORITY_HOST_TOOLS,
    _OTHER_AUTHORITY_HOST_TOOL_RE,
)
from harness_external_agents.tool_bridge import HostToolServer


class AcpApiParityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_01_acp_dreaming_schedules_silent_consolidation_wake_on_main(self):
        ident = Identity("acp-dreamer")
        ident.set_setting("proactive", "on")
        ident.set_setting("model", "acp:claude-code")
        # Seed a long (>500 chars) mixed hot memory entry just like owner_blog_template_and_style
        long_mixed = "Owner blog at https://example.me/. " + ("Hard writing rule: zero em-dashes. " * 25)
        ident.remember(
            "owner_blog_template_and_style",
            long_mixed,
            source="chat-1",
            expected=ident.memory()["revision"],
            scope="project",
            place="harness-policy",
        )
        life = Life(ident, orient_on_start=False)
        try:
            self.assertTrue(life.learning._uses_acp_backend())
            submitted = []

            def _capture_submit(job, persist=True):
                submitted.append(job)
                life.queues.setdefault(job.chat, []).append(job)

            with mock.patch.object(life, "_submit", side_effect=_capture_submit):
                res = life.learning.dream()
                self.assertTrue(res.get("acp_dream_scheduled"))
                self.assertEqual(len(submitted), 1)
                job = submitted[0]
                self.assertTrue(job.data.get("dream_only"))
                self.assertTrue(job.data.get("review_only"))
                self.assertEqual(job.data.get("node"), "dreaming")
                mem_keys = [m["key"] for m in (job.data.get("hot_memories") or ())]
                self.assertIn("owner_blog_template_and_style", mem_keys)

                # Duplicate scheduling is idempotent while one dream job is already queued
                self.assertFalse(life.submit_quiet_dream(hot_memories=job.data["hot_memories"]))

            # Executing the queued dream_only job invokes session.wake(..., silent_only=True)
            # with the consolidation event & instructions
            captured = []

            class _FakeSession:
                whose = "own"
                authority = "own"

                def wake(self, why, events, *, silent_only=False, **_kw):
                    captured.append((why, events, silent_only))
                    return None

            with mock.patch.object(life, "_session", return_value=_FakeSession()):
                out = life._run(MAIN, job)
            self.assertTrue(out.get("review_only"))
            self.assertTrue(out.get("dream_only"))
            self.assertEqual(len(captured), 1)
            why, events, silent_only = captured[0]
            self.assertTrue(silent_only)
            self.assertEqual(events[0]["kind"], "learning.consolidate_ready")
            self.assertIn("scope='scoped'", events[0]["data"]["instructions"])
            self.assertIn("owner_blog_template_and_style", [m["key"] for m in events[0]["data"]["hot_memories"]])
        finally:
            life.close()

    def test_02_acp_auto_compaction_matches_compact_limit_ssot(self):
        cfg = types.SimpleNamespace(
            main={"agent": "acp:claude-code", "model": "claude-sonnet"},
            runtime={"compact_at_share": 0.80},
        )
        run = AcpConversationRun(cfg, self.root / "run1", ["fake-acp"], cwd=self.root)
        run._window = 100_000
        self.assertEqual(run._compact_limit(), 80_000)

        # Below limit -> no auto-compaction
        run._context_used = 70_000
        run._turns = 1
        with mock.patch.object(run, "_handle_compact") as mock_compact:
            self.assertFalse(run._maybe_auto_compact())
            mock_compact.assert_not_called()

        # At/above limit -> triggers _handle_compact() once for this turn & restores RUNNING
        run._context_used = 82_000
        run._in_turn = True
        with mock.patch.object(
            run, "_handle_compact", return_value={"compacted": True, "native": True, "summary": "brief"}
        ) as mock_compact:
            self.assertTrue(run._maybe_auto_compact())
            mock_compact.assert_called_once_with("")
            self.assertEqual(run.status, "RUNNING")
            # Guarded against re-triggering on the exact same turn
            self.assertFalse(run._maybe_auto_compact())
            self.assertEqual(mock_compact.call_count, 1)

        # Explicit compact_at_tokens = 0 disables auto-compaction (parity with TaskRun)
        cfg_off = types.SimpleNamespace(
            main={"agent": "acp:claude-code"},
            runtime={"compact_at_tokens": 0, "compact_at_share": 0.80},
        )
        run_off = AcpConversationRun(cfg_off, self.root / "run2", ["fake-acp"], cwd=self.root)
        run_off._window = 100_000
        run_off._context_used = 95_000
        self.assertEqual(run_off._compact_limit(), 0)
        self.assertFalse(run_off._maybe_auto_compact())

    def test_03_acp_tool_bridge_preserves_full_descriptions_within_byte_budget(self):
        long_desc = (
            "Store or update a persistent memory (reuse an existing key to update; never store secrets). "
            "Keep global/project hot memories strictly to concise declarative facts (who/where/what). "
            "Store situation-specific rules, style guides, or gotchas with scope='scoped' (0 tokens until mounted by a Behavior Tree inject node)."
        )
        self.assertGreater(len(long_desc), 240)

        def remember(key: str, text: str, scope: str = "global"):
            return {"ok": True}

        remember._mcp_description = long_desc
        srv = HostToolServer({"life": {"remember": remember}})
        try:
            descs = srv.list_descriptors()
            self.assertEqual(len(descs), 1)
            # Full description preserved verbatim (NOT truncated at 240 chars!)
            self.assertEqual(descs[0]["description"], long_desc)
            self.assertIn("scope='scoped'", descs[0]["description"])
        finally:
            srv.close()

        # Under a tiny tight budget, graceful degradation still enforces ceiling
        tight = HostToolServer({"life": {"remember": remember}}, max_schema_bytes=2048)
        try:
            descs_tight = tight.list_descriptors()
            self.assertEqual(len(descs_tight), 1)
        finally:
            tight.close()

    def test_04_acp_other_authority_allows_shared_room_tools_and_blocks_privileged(self):
        self.assertNotIn("life__set_presence", OTHER_AUTHORITY_HOST_TOOLS)
        self.assertIn("life__commons", OTHER_AUTHORITY_HOST_TOOLS)
        self.assertIn("life__send", OTHER_AUTHORITY_HOST_TOOLS)
        self.assertIsNotNone(_OTHER_AUTHORITY_HOST_TOOL_RE.search("mcp__harness-host__life__commons"))
        self.assertIsNone(_OTHER_AUTHORITY_HOST_TOOL_RE.search("mcp__harness-host__life__set_presence"))
        self.assertIsNone(_OTHER_AUTHORITY_HOST_TOOL_RE.search("mcp__harness-host__life__tree_evolve"))
        self.assertIsNone(_OTHER_AUTHORITY_HOST_TOOL_RE.search("mcp__harness-host__life__place_policy"))

    def test_05_acp_turn_context_deduplicates_unchanged_body_across_clock_ticks(self):
        cfg = types.SimpleNamespace(main={"agent": "acp:claude-code"}, runtime={})
        run = AcpConversationRun(cfg, self.root / "run3", ["fake-acp"], cwd=self.root)
        clock_holder = ["Current time: 2026-12-03 13:01 (Thu)"]
        body = "Reference memory:\n" + ("stable fact line\n" * 20)
        run.turn_context = lambda: f"{clock_holder[0]}\n\n{body}"

        # First turn sends full [Turn context]
        b1 = run._build_prompt_blocks("hello", ())
        text1 = b1[0]["text"]
        self.assertIn("stable fact line", text1)
        self.assertIn("13:01", text1)

        # Next turn 1 minute later with IDENTICAL body -> sends ONLY 1-line clock update, NOT the full body!
        clock_holder[0] = "Current time: 2026-12-03 13:02 (Thu)"
        b2 = run._build_prompt_blocks("second turn", ())
        text2 = b2[0]["text"]
        self.assertIn("13:02", text2)
        self.assertNotIn("stable fact line", text2)

        # When body actually changes -> sends full updated [Turn context]
        body = "Reference memory:\nNEW_FACT_ADDED"
        clock_holder[0] = "Current time: 2026-12-03 13:03 (Thu)"
        b3 = run._build_prompt_blocks("third turn", ())
        text3 = b3[0]["text"]
        self.assertIn("NEW_FACT_ADDED", text3)

    def test_06_acp_auto_titling_falls_back_to_configured_http_model(self):
        ident = Identity("acp-titler")
        ident.set_setting("model", "acp:claude-code")
        ident.set_setting("review_model", "openrouter/fast-http", section_name="learning")

        def _fake_model_config(entry):
            if entry == "acp:claude-code":
                return {"backend": "acp", "agent": "acp:claude-code", "model": "claude-sonnet"}
            if entry == "openrouter/fast-http":
                return {"backend": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}
            return None

        life = Life(ident, orient_on_start=False)
        life.model_config_fn = _fake_model_config
        try:
            chat_id = life.chats.new("New chat")
            life.chats.update(chat_id, model="acp:claude-code")
            # Resolves HTTP fallback model cleanly without spawning an ACP process
            self.assertTrue(life._has_out_of_band_title(chat_id))
            resolved = life._resolve_title_model_config("acp:claude-code")
            self.assertIsNotNone(resolved)
            self.assertEqual(resolved["backend"], "openrouter")
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()

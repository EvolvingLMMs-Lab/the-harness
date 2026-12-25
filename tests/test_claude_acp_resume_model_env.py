"""Regression and contract tests for pinning `ANTHROPIC_MODEL` on Claude Code ACP launches.

Prevents `@agentclientprotocol/claude-agent-acp` from overriding a resumed session's model
with a global `~/.claude/settings.json` `"model"` default during idle-hibernate `session/resume`
(which otherwise causes paired `/model <global>` -> `/model <configured>` ping-pong).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_external_agents import host as ext_host
from harness_external_agents.acp import AcpSession
from harness_external_agents.acp_runtime import (
    SharedPeerPool,
    apply_claude_model_env,
    claude_launch_model,
    is_claude_agent,
)


class TestClaudeAcpResumeModelEnv(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True)
        self.home_dir = self.root / "home"
        self.home_dir.mkdir(parents=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.data_dir),
                "HARNESS_HOME": str(self.home_dir),
                "HARNESS_TEST_INHERITED_SENTINEL": "keep-me",
            },
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self.pool = SharedPeerPool()
        self.addCleanup(self.pool.close_all)
        self.addCleanup(self._tmp.cleanup)

    def test_01_ssot_helpers_pin_only_explicit_non_default_claude_models(self):
        self.assertTrue(is_claude_agent("acp:claude-acp"))
        self.assertTrue(is_claude_agent("acp:claude-code"))
        self.assertTrue(is_claude_agent("ACP:CUSTOM/CLAUDE-DEV"))
        self.assertFalse(is_claude_agent("acp:codex-acp"))
        self.assertFalse(is_claude_agent("acp:antigravity"))
        self.assertFalse(is_claude_agent("acp:cursor"))
        self.assertFalse(is_claude_agent(None))

        self.assertEqual(claude_launch_model("acp:claude-acp", "opus"), "opus")
        self.assertEqual(claude_launch_model("acp:claude-acp", "  claude-opus-5-5[1m]  "), "claude-opus-5-5[1m]")
        for skipped in (None, "", "   ", "default", "DEFAULT", " Default "):
            self.assertIsNone(claude_launch_model("acp:claude-acp", skipped))
        for other_agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor", "acp:gemini"):
            self.assertIsNone(claude_launch_model(other_agent, "claude-opus-5-5[1m]"))

        # Explicit dict is never mutated and stale ANTHROPIC_MODEL is replaced on explicit Claude model.
        caller_env = {"PATH": "/usr/bin", "ANTHROPIC_MODEL": "claude-fable-5-2[1m]"}
        pinned_env = apply_claude_model_env("acp:claude-acp", caller_env, "claude-opus-5-5[1m]")
        self.assertEqual(caller_env["ANTHROPIC_MODEL"], "claude-fable-5-2[1m]")
        self.assertIsNot(pinned_env, caller_env)
        self.assertEqual(pinned_env["ANTHROPIC_MODEL"], "claude-opus-5-5[1m]")
        self.assertEqual(pinned_env["PATH"], "/usr/bin")

        # When env is None and pinning applies, inherited os.environ is preserved.
        from_none = apply_claude_model_env("acp:claude-acp", None, "opus")
        self.assertIsInstance(from_none, dict)
        self.assertEqual(from_none["ANTHROPIC_MODEL"], "opus")
        self.assertEqual(from_none["HARNESS_TEST_INHERITED_SENTINEL"], "keep-me")

        # default/empty/None and non-Claude adapters leave env untouched (and None stays None).
        for skipped in (None, "", "default", "DEFAULT"):
            self.assertIsNone(apply_claude_model_env("acp:claude-acp", None, skipped))
            unchanged = apply_claude_model_env("acp:claude-acp", caller_env, skipped)
            self.assertEqual(unchanged, caller_env)
            self.assertIsNot(unchanged, caller_env)
        for other_agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor"):
            self.assertIsNone(apply_claude_model_env(other_agent, None, "opus"))
            unchanged = apply_claude_model_env(other_agent, {"PATH": "/usr/bin"}, "opus")
            self.assertEqual(unchanged, {"PATH": "/usr/bin"})
            self.assertNotIn("ANTHROPIC_MODEL", unchanged)

    def test_03_host_session_adapter_pins_anthropic_model_for_claude_only(self):
        proj = self.root / "proj"
        proj.mkdir()
        fake_settings = {"argv": [sys.executable, "-c", "pass"], "env": []}

        with mock.patch.object(ext_host, "_acp_settings", return_value=fake_settings):
            s_explicit = ext_host.session_adapter(
                "acp:claude-acp",
                self.root / "sess-claude-explicit",
                cwd=proj,
                isolation=None,
                model="claude-opus-5-5[1m]",
                effort=None,
            )
            self.assertIsInstance(s_explicit, AcpSession)
            self.assertEqual(s_explicit.environment["ANTHROPIC_MODEL"], "claude-opus-5-5[1m]")

            s_alias = ext_host.session_adapter(
                "acp:claude-acp",
                self.root / "sess-claude-alias",
                cwd=proj,
                isolation=None,
                model="opus",
                effort=None,
            )
            self.assertEqual(s_alias.environment["ANTHROPIC_MODEL"], "opus")

            for idx, skipped in enumerate(("default", "", None)):
                s_skip = ext_host.session_adapter(
                    "acp:claude-acp",
                    self.root / f"sess-claude-skip-{idx}",
                    cwd=proj,
                    isolation=None,
                    model=skipped,
                    effort=None,
                )
                self.assertNotIn("ANTHROPIC_MODEL", s_skip.environment or {})

            for agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor"):
                s_other = ext_host.session_adapter(
                    agent,
                    self.root / f"sess-other-{agent.split(':')[1]}",
                    cwd=proj,
                    isolation=None,
                    model="claude-opus-5-5[1m]",
                    effort=None,
                )
                self.assertNotIn("ANTHROPIC_MODEL", s_other.environment or {})

if __name__ == "__main__":
    unittest.main()

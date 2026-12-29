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
from harness_external_agents.adapters import ClaudeAdapter, adapter_of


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
        self.addCleanup(self._tmp.cleanup)

    def test_01_only_an_explicit_model_of_claude_is_pinned(self):
        for agent in ("acp:claude-acp", "acp:claude-code", "ACP:CUSTOM/CLAUDE-DEV"):
            self.assertIsInstance(adapter_of(agent), ClaudeAdapter)
        for agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor", None):
            self.assertNotIsInstance(adapter_of(agent), ClaudeAdapter)

        # The dict of the caller is never mutated, and a stale ANTHROPIC_MODEL is replaced by an explicit model.
        given = {"PATH": "/usr/bin", "ANTHROPIC_MODEL": "claude-fable-5-2[1m]"}
        environment = adapter_of("acp:claude-acp").environment
        for model, pinned in (("opus", "opus"), ("  claude-opus-5-5[1m]  ", "claude-opus-5-5[1m]")):
            self.assertEqual(environment(["node"], given, model), {"PATH": "/usr/bin", "ANTHROPIC_MODEL": pinned})
            self.assertEqual(given["ANTHROPIC_MODEL"], "claude-fable-5-2[1m]")
        for skipped in (None, "", "   ", "default", "DEFAULT", " Default "):
            self.assertEqual(environment(["node"], given, skipped), given)
        for other_agent in ("acp:antigravity", "acp:cursor", "acp:gemini"):
            self.assertEqual(adapter_of(other_agent).environment(["node"], {"PATH": "/usr/bin"}, "opus"), {"PATH": "/usr/bin"})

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

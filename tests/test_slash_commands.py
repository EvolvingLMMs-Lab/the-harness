"""End-to-end contract tests for the unified slash command architecture."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from harness_agent.identity import commands as slash_commands
from harness_agent.memory.state import Identity


class SlashCommandsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.ident = Identity("cmdtest", root=self.root / "identities", create=True)
        self.project = self.root / "repo"
        self.project.mkdir()
        self.fake_home = self.root / "home"
        self.fake_home.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_discovery_precedence_custom_markdown_skills_and_acp_commands(self):
        # 1. Identity skills: one invocable, one marked user-invocable: false
        s1 = self.ident.directory / "skills" / "deploy-check"
        s1.mkdir(parents=True)
        (s1 / "SKILL.md").write_text(
            "---\nname: deploy-check\ndescription: Verify deploy health\nargument-hint: <env>\n---\nCheck $ARGUMENTS now.\n",
            encoding="utf-8",
        )
        s2 = self.ident.directory / "skills" / "internal-only"
        s2.mkdir(parents=True)
        (s2 / "SKILL.md").write_text(
            "---\nname: internal-only\ndescription: Hidden skill\nuser-invocable: false\n---\nSecret.\n",
            encoding="utf-8",
        )
        skills_meta = [
            {"name": "deploy-check", "description": "Verify deploy health", "evidence": "effective"},
            {"name": "internal-only", "description": "Hidden skill", "evidence": "effective"},
        ]

        # 2. User global .claude/commands + Project .claude/commands & .cursor/commands
        u_cmd = self.fake_home / ".claude" / "commands"
        u_cmd.mkdir(parents=True)
        (u_cmd / "triage.md").write_text("---\ndescription: User triage\n---\nUser body $ARGUMENTS", encoding="utf-8")

        p_claude = self.project / ".claude" / "commands" / "deploy"
        p_claude.mkdir(parents=True)
        (p_claude / "canary.md").write_text(
            "---\ndescription: Roll out canary\nargument-hint: <env> <ver>\nmode: ask\n---\nDeploy $2 to $1 ($ARGUMENTS).",
            encoding="utf-8",
        )
        p_cursor = self.project / ".cursor" / "commands"
        p_cursor.mkdir(parents=True)
        # Project overrides user triage
        (p_cursor / "triage.md").write_text("---\ndescription: Project triage\n---\nProject body", encoding="utf-8")
        # Dotfile & empty file must be safely skipped
        (p_cursor / ".hidden.md").write_text("hidden", encoding="utf-8")
        (p_cursor / "empty.md").write_text("   \n", encoding="utf-8")

        # 3. The commands an agent advertised in its session
        acp_cmds = [{"name": "cursor-fix", "description": "Fix lint issues in workspace", "input": {"hint": "<path>"}},
                    {"name": "review", "description": "Duplicate of builtin review"}]

        with patch.object(slash_commands, "harness_home", return_value=self.fake_home / ".harness"), \
             patch.object(slash_commands.Path, "home", return_value=self.fake_home):
            catalog = slash_commands.discover(
                self.ident,
                folder=self.project,
                skills=skills_meta,
                acp_commands=acp_cmds,
                agent_label="cursor",
            )
            by_name = {row["name"]: row for row in catalog}

            # Core built-in workflows & actions present
            for required in ("goal", "learn", "plan", "grill-me", "schedule", "review", "init", "boost", "teamwork",
                             "compact", "new", "rename", "rewind", "diff", "context", "usage", "status"):
                self.assertIn(required, by_name)

            # Skill filtering & metadata
            self.assertIn("deploy-check", by_name)
            self.assertNotIn("internal-only", by_name)
            self.assertTrue(by_name["deploy-check"]["needs_arg"])

            # Namespaced .claude/commands + project precedence over user
            self.assertIn("deploy:canary", by_name)
            self.assertEqual(by_name["deploy:canary"]["mode"], "ask")
            self.assertEqual(by_name["triage"]["description_en"], "Project triage")
            self.assertEqual(by_name["triage"]["source"], "project:cursor")
            self.assertNotIn(".hidden", by_name)
            self.assertNotIn("empty", by_name)

            # ACP command surfaced in its own group; duplicate `review` does not shadow builtin
            self.assertEqual(by_name["cursor-fix"]["group"], "acp")
            self.assertEqual(by_name["cursor-fix"]["arg_hint_en"], "<path>")
            self.assertEqual(by_name["review"]["group"], "workflow")

            # Expansion checks: positional args, fallback append, bare /plan stays None
            exp_canary = slash_commands.expand("/deploy:canary staging v2.1", identity=self.ident, folder=self.project, skills=skills_meta)
            self.assertIsNotNone(exp_canary)
            self.assertEqual(exp_canary.prompt, "Deploy v2.1 to staging (staging v2.1).")
            self.assertEqual(exp_canary.mode, "ask")

            exp_triage = slash_commands.expand("/triage login 500 error", identity=self.ident, folder=self.project, skills=skills_meta)
            self.assertEqual(exp_triage.prompt, "Project body\n\nUser request:\nlogin 500 error")

            self.assertIsNone(slash_commands.expand("/plan", identity=self.ident, folder=self.project, skills=skills_meta))
            exp_plan = slash_commands.expand("/plan migrate auth to OAuth2", identity=self.ident, folder=self.project, skills=skills_meta)
            self.assertEqual(exp_plan.mode, "plan")
            self.assertIn("migrate auth to OAuth2", exp_plan.prompt)

if __name__ == "__main__":
    unittest.main()

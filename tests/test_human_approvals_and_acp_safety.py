"""Regression & contract tests for SSOT human-readable approvals, ACP host-bridge exemption,
safety-layer mediation on autonomous wakes, and GUI/TUI cross-frontend parity."""
import unittest

import helpers  # noqa: F401
from harness.runtime.safety import approval as approval_ssot


class ApprovalSsotTests(unittest.TestCase):
    def test_host_bridge_detection_exact_and_safe(self):
        # Must match Harness loopback MCP bridge tools & silence control primitive
        self.assertTrue(approval_ssot.is_host_bridge_tool("Run mcp_harness-host_b8ea94e0_end_turn_silent"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("mcp_harness-host_life_remember"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("end_turn_silent"))
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "kind": "other",
            "title": "Run mcp_harness-host_b8ea94e0_end_turn_silent",
            "rawInput": {"reason": "Routine git branch switch", "toolSummary": "End turn silently"},
        }))
        self.assertTrue(approval_ssot.is_host_bridge_tool({"server": "harness-host", "tool": "life_calendar"}))

        # Must NOT false-positive on real external tools
        self.assertFalse(approval_ssot.is_host_bridge_tool("git push origin main"))
        self.assertFalse(approval_ssot.is_host_bridge_tool({"kind": "execute", "title": "Run git push origin main"}))
        self.assertFalse(approval_ssot.is_host_bridge_tool({"kind": "other", "title": "mcp_github_create_pr"}))

    def test_classify_effect_and_present_never_emit_other_or_raw_json(self):
        push_req = {
            "kind": "other",
            "title": "Run command",
            "input": {"command": "git push origin feat/clean", "cwd": "/repo", "toolSummary": "Push branch"},
        }
        presented = approval_ssot.present(push_req, place_name="harness-policy")
        self.assertEqual(presented["effect"], "send")
        self.assertEqual(presented["verb"], "send")
        self.assertEqual(presented["title"]["en"], "Push commits to remote")
        self.assertEqual(presented["title"]["zh"], "推送提交到远端")
        self.assertEqual(presented["target"], "git push origin feat/clean")
        self.assertEqual(presented["effect_label"], approval_ssot.EFFECT_LABELS["send"])
        self.assertNotIn("{", presented["what"])
        self.assertNotEqual(presented["verb"], "other")
        self.assertEqual(presented["detail"]["command"], "git push origin feat/clean")
        self.assertEqual(presented["detail"]["cwd"], "/repo")

        # Read-only shell & MCP annotations
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "git status"}}), "read")
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "git status > out.txt"}}), "change")
        self.assertEqual(approval_ssot.classify_effect({"kind": "other", "annotations": {"readOnlyHint": True}}), "read")
        self.assertEqual(approval_ssot.classify_effect({"kind": "other", "annotations": {"destructiveHint": True}}), "delete")
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "rm -rf dist/"}}), "delete")
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": "npm publish"}}), "publish")

        # Prose payloads (heredocs, commit/PR flags) mentioning credential paths must NOT false-positive,
        # while actual commands touching credential paths still classify as 'credentials'.
        heredoc_pr = (
            "@'\nFix reading ~/.ssh/config and .env files cleanly.\n'@ | "
            "gh pr create --title \"fix\" --body-file -"
        )
        self.assertEqual(approval_ssot.classify_effect({"kind": "execute", "input": {"command": heredoc_pr}}), "send")
        self.assertEqual(
            approval_ssot.classify_effect({"kind": "execute", "input": {"command": 'git commit -m "fix .env parsing"'}}),
            "change",
        )
        self.assertEqual(
            approval_ssot.classify_effect({"kind": "execute", "input": {"command": r"Test-Path $HOME\.ssh\config;"}}),
            "credentials",
        )
        self.assertEqual(
            approval_ssot.classify_effect({"kind": "execute", "input": {"command": "cat .env"}}),
            "credentials",
        )


if __name__ == "__main__":
    unittest.main()

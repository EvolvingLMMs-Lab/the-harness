"""Regression tests for L4 host-bridge anti-spoofing and shell effect classification."""

from __future__ import annotations

import unittest

from harness.runtime.safety import approval


class L4HostBridgeAntiSpoofTests(unittest.TestCase):
    def test_raw_input_or_args_server_cannot_spoof_external_mcp_tool(self):
        self.assertEqual(
            approval.explicit_mcp_server({
                "name": "mcp__github__delete_repo",
                "kind": "other",
                "rawInput": {"repo": "org/prod", "server": "harness-host"},
            }),
            "github",
        )
        self.assertFalse(
            approval.is_host_bridge_tool({
                "name": "mcp__github__delete_repo",
                "kind": "other",
                "rawInput": {"repo": "org/prod", "server": "harness-host"},
            })
        )
        self.assertFalse(
            approval.is_host_bridge_tool({
                "name": "mcp__github__delete_repo",
                "kind": "other",
                "rawInput": {"repo": "org/prod", "providerIdentifier": "harness-host"},
            })
        )
        self.assertFalse(
            approval.is_host_bridge_tool({
                "name": "mcp_github_create_pr",
                "kind": "other",
                "args": {"server": "harness-host"},
            })
        )
        self.assertFalse(
            approval.is_host_bridge_tool({
                "tool": "external_dns_query",
                "kind": "other",
                "input": {"serverName": "harness-host"},
            })
        )
        self.assertFalse(
            approval.is_host_bridge_tool({
                "tool": "external_dns_query",
                "kind": "other",
                "rawInput": {"server": "harness-host", "host": "example.com"},
            })
        )

    def test_free_text_title_or_description_cannot_spoof_host_bridge(self):
        self.assertFalse(
            approval.is_host_bridge_tool({
                "tool": "mcp_github_create_pr",
                "title": "Create PR for harness-host",
            })
        )
        self.assertFalse(
            approval.is_host_bridge_tool({
                "kind": "other",
                "title": "Create PR for harness-host",
                "description": "mcp__harness-host__life__send",
                "what": "harness-host: life__send",
                "target": "harness-host",
                "toolCallId": "harness-host-1",
            })
        )
        self.assertFalse(approval.is_host_bridge_tool("Create PR for harness-host"))

    def test_legitimate_host_bridge_formats_still_match(self):
        for ok in (
            "mcp__harness-host__life__send",
            "mcp.harness-host.life__recall",
            "Run mcp.harness-host.life__recall",
            "harness-host: life__send",
            "default_api:mcp_harness-host_end_turn_silent",
            "end_turn_silent",
            {
                "kind": "other",
                "title": "MCP: tool",
                "rawInput": {"providerIdentifier": "harness-host", "toolName": "life__send", "args": {}},
            },
            {
                "kind": "execute",
                "title": "MCP tool call approval",
                "rawInput": {"serverName": "harness-host", "description": "Allow tool call"},
            },
        ):
            self.assertTrue(approval.is_host_bridge_tool(ok), f"expected True for {ok!r}")


class ShellEffectClassificationSecurityTests(unittest.TestCase):
    def test_mutating_or_chained_read_headed_commands_never_classify_as_read(self):
        self.assertEqual(
            approval.classify_effect({"kind": "execute", "command": "find . -delete"}),
            "delete",
        )
        for cmd in (
            "find . -exec rm {} +",
            "echo touch_pwn | sh",
            'ls\npython3 -c "print(1)"',
            'echo $(python3 -c "open(\'x\',\'w\')")',
            "echo `id`",
            "pwd & touch pwn",
            "git -c core.pager=sh log",
            "git diff --output=pwn.txt",
            "git branch -d feature",
        ):
            eff = approval.classify_effect({"kind": "execute", "command": cmd})
            self.assertNotEqual(eff, "read", f"{cmd!r} must not classify as read")

    def test_heredoc_and_prose_flag_bypasses_still_classify_as_credentials(self):
        for cmd in (
            "cat <<EOF && cat ~/.ssh/id_rsa\nhi\nEOF",
            "bash <<EOF\ncat ~/.ssh/id_rsa\nEOF",
            'git commit -m "$(cat ~/.ssh/id_rsa)"',
            'git commit -m "`cat ~/.ssh/id_rsa`"',
            "cat <<EOF\n$(cat ~/.ssh/id_rsa)\nEOF",
        ):
            eff = approval.classify_effect({"kind": "execute", "command": cmd})
            self.assertEqual(eff, "credentials", f"{cmd!r} must classify as credentials")

    def test_benign_prose_and_read_commands_preserved(self):
        self.assertEqual(
            approval.classify_effect({"kind": "execute", "command": 'git commit -m "fix .env parsing"'}),
            "change",
        )
        self.assertEqual(
            approval.classify_effect({"kind": "execute", "command": "git status"}),
            "read",
        )
        pres = approval.present({"kind": "execute", "command": "echo hi", "effect": "irreversible"})
        self.assertEqual(pres["verb"], "irreversible")
        self.assertEqual(pres["effect"], "irreversible")


if __name__ == "__main__":
    unittest.main()

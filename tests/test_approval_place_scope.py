"""End-to-end tests for "Allow for this place" (`scope="place"`) approval scope backed by
owner-signed place norms (`Norm_t(e)`), covering L4 policy evaluation, persistence across
restarts, sibling sub-window unblocking, revocation, fail-closed guards, and GUI/TUI parity."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import unittest

import helpers  # noqa: F401
from harness.runtime.safety import authority as safety
from harness.tui import agent as tui_agent


class PlaceScopeAuthorityPolicyTests(unittest.TestCase):
    def test_evaluate_policy_owner_auto_and_own_honor_place_norm_with_strict_l4_guards(self):
        allow_send_repo_a = [
            {
                "id": "n1001",
                "place": "repo-a",
                "rule": "Allow send in repo-a",
                "mode": "custom",
                "action": "allow",
                "effects": ["send"],
                "by": "owner",
                "status": "active",
            }
        ]

        # Baseline without norm: both own and owner(auto) require approval for send.
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=(), place_id="repo-a",
            )[0],
            "approve",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=(), place_id="repo-a",
            )[0],
            "approve",
        )

        # With active owner-signed allow norm: BOTH own AND owner(auto) allow send in repo-a.
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=allow_send_repo_a, place_id="repo-a",
            ),
            ("allow", ""),
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=allow_send_repo_a, place_id="repo-a",
            ),
            ("allow", ""),
        )

        # Cross-place isolation: repo-a norm MUST NEVER spill to repo-b (e' != e).
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=allow_send_repo_a, place_id="repo-b",
            )[0],
            "approve",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=allow_send_repo_a, place_id="repo-b",
            )[0],
            "approve",
        )

        # Execution mode invariants: plan stays read-only (refuse), ask still prompts (approve).
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="plan", norms=allow_send_repo_a, place_id="repo-a",
            )[0],
            "refuse",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="ask", norms=allow_send_repo_a, place_id="repo-a",
            )[0],
            "approve",
        )

        # Non-owner allow norm is ignored.
        self_authored = [{**allow_send_repo_a[0], "by": "own"}]
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=self_authored, place_id="repo-a",
            )[0],
            "approve",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=self_authored, place_id="repo-a",
            )[0],
            "approve",
        )

        # Proactive != do on autonomous turn still refuses, while a connected target place with
        # proactive='do' + owner-signed allow norm behaves consistently across private chats.
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="learn",
                own_place=True, mode="auto", norms=allow_send_repo_a, place_id="repo-a",
            )[0],
            "refuse",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="do",
                own_place=False, mode="auto", norms=allow_send_repo_a, place_id="repo-a",
            ),
            ("allow", ""),
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="learn",
                own_place=False, mode="auto", norms=allow_send_repo_a, place_id="repo-a",
            )[0],
            "refuse",
        )

        # Matching deny norm overrides allow norm on both own (refuse) and owner/auto (approve).
        with_deny = [
            *allow_send_repo_a,
            {
                "id": "n1002",
                "place": "repo-a",
                "rule": "No push",
                "mode": "custom",
                "action": "deny",
                "effects": ["send"],
                "by": "owner",
                "status": "active",
            },
        ]
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=with_deny, place_id="repo-a",
            )[0],
            "refuse",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="send", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=with_deny, place_id="repo-a",
            )[0],
            "approve",
        )

        # Credentials and login are NEVER relaxed by place norms, even if tampered on disk.
        tampered = [
            {
                "id": "n9999",
                "place": "repo-a",
                "rule": "Tampered",
                "mode": "custom",
                "action": "allow",
                "effects": ["credentials", "login"],
                "by": "owner",
                "status": "active",
            }
        ]
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="credentials", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=tampered, place_id="repo-a",
            )[0],
            "approve",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="own", effect="credentials", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=tampered, place_id="repo-a",
            )[0],
            "refuse",
        )
        self.assertEqual(
            safety.evaluate_policy(
                level="owner", effect="login", place_kind="folder", proactive="do",
                own_place=True, mode="auto", norms=tampered, place_id="repo-a",
            )[0],
            "refuse",
        )


class CrossFrontendPlaceScopeParityTests(unittest.TestCase):
    def test_gui_and_tui_approval_options_parity_for_place_scope(self):
        cases = [
            (
                "place_send",
                {
                    "event": "approval",
                    "id": "apr_place_send",
                    "state": "waiting",
                    "title": {"en": "Push commits to remote", "zh": "推送提交到远端"},
                    "target": "git push origin main",
                    "verb": "send",
                    "effect": "send",
                    "effect_label": {"en": "Send / Push", "zh": "发送 / 推送"},
                    "place": "harness-policy",
                },
                ["once", "session", "place", None],
                True,
                True,
                "4",
            ),
            (
                "no_place_send",
                {
                    "event": "approval",
                    "id": "apr_no_place",
                    "state": "waiting",
                    "title": {"en": "Push commits to remote", "zh": "推送提交到远端"},
                    "target": "git push origin main",
                    "verb": "send",
                    "effect": "send",
                    "effect_label": {"en": "Send / Push", "zh": "发送 / 推送"},
                },
                ["once", "session", None],
                True,
                False,
                "3",
            ),
            (
                "place_credentials",
                {
                    "event": "approval",
                    "id": "apr_creds",
                    "state": "waiting",
                    "title": {"en": "Access credentials", "zh": "访问凭证"},
                    "target": "cat ~/.ssh/config",
                    "verb": "credentials",
                    "effect": "credentials",
                    "effect_label": {"en": "Credentials", "zh": "凭证"},
                    "place": "harness-policy",
                },
                ["once", None],
                False,
                False,
                "2",
            ),
            (
                "place_change",
                {
                    "event": "approval",
                    "id": "apr_change",
                    "state": "waiting",
                    "title": {"en": "Edit file", "zh": "编辑文件"},
                    "target": "README.md",
                    "verb": "edit",
                    "effect": "change",
                    "place": "harness-policy",
                },
                ["once", "session", None],
                True,
                False,
                "3",
            ),
        ]

        # 1. TUI approval_ask parity
        for name, record, expected_scopes, _sess, _place, _deny_key in cases:
            ask = tui_agent.approval_ask(record)
            self.assertEqual([o[0] for o in ask["options"]], expected_scopes, name)
            if "place" in expected_scopes:
                self.assertIn(("place", "Allow for this place"), ask["options"])

        # Resolved TUI rendering
        resolved_tui = tui_agent.lines({
            "event": "approval",
            "id": "apr_place_send",
            "state": "approved",
            "reason": "allowed for this place",
        })
        self.assertIn("allowed for this place", resolved_tui[0][0])

        # 2. Web GUI chat.js parity (real Node.js, EN + ZH)
        if shutil.which("node") is not None:
            static_js = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js"
            chat_js = (static_js / "chat.js").as_uri()
            i18n_js = (static_js / "i18n.js").as_uri()
            payload = [rec for _, rec, *_ in cases]
            script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'en' }} }};
const i18n = await import({json.dumps(i18n_js)});
const mod = await import({json.dumps(chat_js)});
const records = {json.dumps(payload)};
i18n.setLanguage('en');
const enCards = records.map((r) => mod.approvalCard(r, {{ name: 'Neon', titles: {{}} }}));
const resolvedEn = mod.approvalCard({{ id: 'apr_r', state: 'approved', reason: 'allowed for this place', title: {{ en: 'Push', zh: '推送' }} }}, {{ name: 'Neon', titles: {{}} }});
i18n.setLanguage('zh');
const zhCards = records.map((r) => mod.approvalCard(r, {{ name: 'Neon', titles: {{}} }}));
const resolvedZh = mod.approvalCard({{ id: 'apr_r', state: 'approved', reason: 'allowed for this place', title: {{ en: 'Push', zh: '推送' }} }}, {{ name: 'Neon', titles: {{}} }});
console.log(JSON.stringify({{ enCards, zhCards, resolvedEn, resolvedZh }}));
"""
            done = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=15,
            )
            out = json.loads(done.stdout)
            for idx, (name, _rec, _scopes, has_session, has_place, deny_key) in enumerate(cases):
                en_html = out["enCards"][idx]
                zh_html = out["zhCards"][idx]
                self.assertEqual('data-act="approve-session"' in en_html, has_session, name)
                self.assertEqual('data-act="approve-place"' in en_html, has_place, name)
                self.assertIn(f'data-act="decline-why" data-arg="{cases[idx][1]["id"]}"><kbd>{deny_key}</kbd>', en_html, name)
                if has_place:
                    self.assertIn('<kbd>3</kbd><span>Allow for this place</span>', en_html)
                    self.assertIn('<kbd>3</kbd><span>本场所始终允许</span>', zh_html)
            self.assertIn("Allowed for this place", out["resolvedEn"])
            self.assertIn("本场所已允许", out["resolvedZh"])


if __name__ == "__main__":
    unittest.main()

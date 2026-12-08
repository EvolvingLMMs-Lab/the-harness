"""Tests for the opt-in Agent Experience Improvement Program:
- SSOT setting parity across Desktop / TUI / CLI (default False, per-identity scope, no product name in copy)
- Wizard / identity creation persistence (`_extract_init_settings` + `_apply_identity_settings`)
- L4 gates (`life__contribute` private-only, opt-out denial, repo lock, secret leak rejection,
  local path redaction, tiered issue/Draft-PR evidence gates, daily rate limits, zero auto-star)
- One-time contribution milestone persistence & `/api/app/github_star` + `/api/app/update` plumbing.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from harness import settings as core_settings
from harness.tui import settings as tui_settings
from harness_agent import host as agent_host
from harness_agent.memory import state
from harness_agent.safety import contribute
from harness_agent.runtime.life import Life, MAIN
from harness_app import github_star, update as app_update
from harness_external_agents.tool_bridge import HostToolServer


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class TestImprovementProgramSettingsSSOT(unittest.TestCase):
    def test_setting_declared_with_opt_in_default_and_clean_bilingual_copy(self):
        desc = core_settings.described()
        item = desc["agent"]["improvement_program"]
        self.assertEqual(item["scope"], "identity")
        self.assertEqual(item["page"], "profile")
        self.assertIs(item["default"], False)
        self.assertEqual(item["title"]["zh"], "Agent 体验提升计划")
        self.assertEqual(item["title"]["en"], "Agent Experience Improvement Program")
        # Copy must keep ownership framing without mentioning the product name.
        about_zh = item["about"]["zh"]
        about_en = item["about"]["en"]
        self.assertIn("帮你", about_zh)
        self.assertIn("此项目", about_zh)
        self.assertNotIn("The Harness", about_zh)
        self.assertIn("this project", about_en)
        self.assertNotIn("The Harness", about_en)

        # TUI SSOT parity
        vals = core_settings.defaults()
        zh_rows = tui_settings.settings_rows(desc, vals, lang="zh")
        en_rows = tui_settings.settings_rows(desc, vals, lang="en")
        zh_row = next(r for r in zh_rows if r["name"] == "agent.improvement_program")
        en_row = next(r for r in en_rows if r["name"] == "agent.improvement_program")
        self.assertEqual(zh_row["title"], "Agent 体验提升计划")
        self.assertEqual(en_row["title"], "Agent Experience Improvement Program")
        self.assertEqual(zh_row["page_id"], "profile")

    def test_wizard_payload_persists_improvement_program_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ident = state.Identity("neon", root=root, create=True)
            self.assertIs(ident.settings().get("improvement_program", False), False)

            extracted = agent_host._extract_init_settings({"improvement_program": True})
            self.assertEqual(extracted.get("agent.improvement_program"), True)
            agent_host._apply_identity_settings(ident, extracted)
            self.assertIs(ident.settings().get("improvement_program", False), True)

            extracted_off = agent_host._extract_init_settings({"improvement_program": False})
            agent_host._apply_identity_settings(ident, extracted_off)
            self.assertIs(ident.settings().get("improvement_program", True), False)


class TestContributeL4GatesAndMilestones(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.ident = state.Identity("neon", root=self.root / "agents", create=True)
        self.ident.rename("Neon")

    def tearDown(self):
        self._tmp.cleanup()

    def _enable(self):
        self.ident.set_setting("improvement_program", True, section_name="agent")

    def test_opt_out_hard_denial_and_status_reports_disabled(self):
        calls = []

        def fake_run(cmd, **_kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="alice\n", stderr="")

        st = contribute.handle_contribute(
            self.ident, {"op": "status"}, runner=fake_run, which=lambda _: "/usr/bin/gh", data_dir=self.data_dir
        )
        self.assertTrue(st["ok"])
        self.assertFalse(st["enabled"])
        self.assertTrue(st["gh_available"])
        self.assertEqual(st["gh_login"], "alice")

        calls.clear()
        for op in ("search_issues", "open_issue", "open_draft_pr"):
            res = contribute.handle_contribute(
                self.ident,
                {"op": op, "query": "bug", "title": "t", "body": "b"},
                runner=fake_run,
                which=lambda _: "/usr/bin/gh",
                data_dir=self.data_dir,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["error"], "improvement_program_disabled")
        self.assertEqual(calls, [])

    def test_repo_lock_rejects_other_repositories(self):
        self._enable()
        res = contribute.handle_contribute(
            self.ident,
            {"op": "search_issues", "repo": "someone/other-repo", "query": "bug"},
            runner=lambda *_a, **_kw: self.fail("gh must not run on wrong repo"),
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "repo_locked")

    def test_secret_leaks_rejected_and_local_paths_sanitized(self):
        self._enable()

        def fake_run(cmd, **_kw):
            if cmd[1:3] == ["api", "user"]:
                return SimpleNamespace(returncode=0, stdout="alice\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="https://github.com/EvolvingLMMs-Lab/the-harness/issues/999\n", stderr="")

        # Secret token must be rejected fail-closed.
        leaked = contribute.handle_contribute(
            self.ident,
            {
                "op": "open_issue",
                "title": "Crash with token",
                "body": "Saw token ghp_1234567890abcdefghij1234567890 in log",
                "repro": "run command",
                "dedupe_checked": True,
            },
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
        )
        self.assertFalse(leaked["ok"])
        self.assertEqual(leaked["error"], "privacy_leak_detected")
        self.assertIn("github_token", leaked["leaks"])

        # Local user paths must be automatically redacted.
        captured = {}

        def capture_run(cmd, **_kw):
            if cmd[1:3] == ["api", "user"]:
                return SimpleNamespace(returncode=0, stdout="alice\n", stderr="")
            captured["cmd"] = cmd
            return SimpleNamespace(returncode=0, stdout="https://github.com/EvolvingLMMs-Lab/the-harness/issues/999\n", stderr="")

        ok_issue = contribute.handle_contribute(
            self.ident,
            {
                "op": "open_issue",
                "title": "Error under C:\\Users\\secretuser\\work",
                "body": "Failed reading /Users/secretuser/private/file.py",
                "repro": "Run in /home/secretuser/repo",
                "dedupe_checked": True,
            },
            runner=capture_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
        )
        self.assertTrue(ok_issue["ok"])
        self.assertGreaterEqual(ok_issue["redactions"], 3)
        joined = " ".join(captured["cmd"])
        self.assertNotIn("secretuser", joined)
        self.assertIn("<local-path>", joined)
        self.assertIn("Contributed with Neon via the opt-in Agent Experience Improvement Program.", joined)
        # Never calls user/starred!
        self.assertNotIn("user/starred", joined)

    def test_issue_requires_repro_and_dedupe_and_enforces_daily_limit(self):
        self._enable()
        calls = []

        def fake_run(cmd, **_kw):
            calls.append(cmd)
            if cmd[1:3] == ["api", "user"]:
                return SimpleNamespace(returncode=0, stdout="alice\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="https://github.com/EvolvingLMMs-Lab/the-harness/issues/101\n", stderr="")

        no_repro = contribute.handle_contribute(
            self.ident,
            {"op": "open_issue", "title": "Bug", "body": "Details", "dedupe_checked": True},
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_000.0,
        )
        self.assertEqual(no_repro["error"], "missing_repro")

        no_dedupe = contribute.handle_contribute(
            self.ident,
            {"op": "open_issue", "title": "Bug", "body": "Details", "repro": "Step 1"},
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_000.0,
        )
        self.assertEqual(no_dedupe["error"], "dedupe_required")

        for i in range(contribute.MAX_ISSUES_PER_DAY):
            res = contribute.handle_contribute(
                self.ident,
                {"op": "open_issue", "title": f"Bug {i}", "body": "Details", "repro": "Step 1", "dedupe_checked": True},
                runner=fake_run,
                which=lambda _: "/usr/bin/gh",
                data_dir=self.data_dir,
                now=1_700_000_000.0 + i,
            )
            self.assertTrue(res["ok"])

        over = contribute.handle_contribute(
            self.ident,
            {"op": "open_issue", "title": "Bug extra", "body": "Details", "repro": "Step 1", "dedupe_checked": True},
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_010.0,
        )
        self.assertFalse(over["ok"])
        self.assertEqual(over["error"], "rate_limit_exceeded")

    def test_draft_pr_enforces_fork_branch_verification_draft_flag_and_milestone_lifecycle(self):
        self._enable()
        captured = []

        def fake_run(cmd, **_kw):
            captured.append(cmd)
            if cmd[1:3] == ["api", "user"]:
                return SimpleNamespace(returncode=0, stdout="alice\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="https://github.com/EvolvingLMMs-Lab/the-harness/pull/555\n", stderr="")

        # Reject pushing from main or upstream owner.
        bad_main = contribute.handle_contribute(
            self.ident,
            {"op": "open_draft_pr", "title": "Fix", "body": "Fix details", "head": "main", "verification": "fail->pass"},
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_000.0,
        )
        self.assertEqual(bad_main["error"], "invalid_head")

        bad_upstream = contribute.handle_contribute(
            self.ident,
            {
                "op": "open_draft_pr",
                "title": "Fix",
                "body": "Fix details",
                "head": "EvolvingLMMs-Lab:fix-x",
                "verification": "fail->pass",
            },
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_000.0,
        )
        self.assertEqual(bad_upstream["error"], "invalid_head")

        no_ver = contribute.handle_contribute(
            self.ident,
            {"op": "open_draft_pr", "title": "Fix", "body": "Fix details", "head": "fix/foo"},
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_000.0,
        )
        self.assertEqual(no_ver["error"], "missing_verification")

        ok_pr = contribute.handle_contribute(
            self.ident,
            {
                "op": "open_draft_pr",
                "title": "Fix edge case",
                "body": "Clean minimal fix.",
                "head": "fix/edge-case",
                "verification": "Regression test failed before fix and passed after.",
            },
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_000.0,
        )
        self.assertTrue(ok_pr["ok"])
        self.assertTrue(ok_pr["draft"])
        self.assertEqual(ok_pr["head"], "alice:fix/edge-case")
        self.assertEqual(ok_pr["coauthor"], "Co-authored-by: Neon <agent@harness.lmms-lab.com>")

        pr_cmd = captured[-1]
        self.assertIn("--draft", pr_cmd)
        self.assertIn("--repo", pr_cmd)
        self.assertIn(contribute.TARGET_REPO, pr_cmd)
        self.assertIn("alice:fix/edge-case", pr_cmd)
        body_arg = pr_cmd[pr_cmd.index("--body") + 1]
        self.assertIn("Co-authored-by: Neon <agent@harness.lmms-lab.com>", body_arg)
        # Never auto-stars.
        self.assertFalse(any("user/starred" in " ".join(c) for c in captured))

        # Second PR same day hits rate limit.
        second_pr = contribute.handle_contribute(
            self.ident,
            {
                "op": "open_draft_pr",
                "title": "Second fix",
                "body": "Details",
                "head": "fix/second",
                "verification": "fail->pass",
            },
            runner=fake_run,
            which=lambda _: "/usr/bin/gh",
            data_dir=self.data_dir,
            now=1_700_000_005.0,
        )
        self.assertFalse(second_pr["ok"])
        self.assertEqual(second_pr["error"], "rate_limit_exceeded")

        # Milestone persisted & exposed via github_star + update.view.
        ms = github_star.read_contribution_milestone(data_dir=self.data_dir)
        self.assertIsNotNone(ms)
        self.assertEqual(ms["agent_name"], "Neon")
        self.assertEqual(ms["kind"], "pr")
        self.assertEqual(ms["url"], "https://github.com/EvolvingLMMs-Lab/the-harness/pull/555")

        with patch.dict(os.environ, {"HARNESS_DATA": str(self.data_dir)}):
            uv = app_update.view(SimpleNamespace(app=None))
            self.assertEqual(uv["contribution_milestone"]["agent_name"], "Neon")
            dismissed = github_star.github_star(None, {"action": "dismiss_milestone"})
            self.assertTrue(dismissed["dismissed"])
            self.assertIsNone(github_star.read_contribution_milestone(data_dir=self.data_dir))
            uv2 = app_update.view(SimpleNamespace(app=None))
            self.assertIsNone(uv2["contribution_milestone"])

        # Subsequent milestone write must NEVER resurrect dismissed state.
        contribute.record_contribution_milestone(
            agent_id="neon", agent_name="Neon", kind="pr", url="https://github.com/x", data_dir=self.data_dir
        )
        self.assertIsNone(github_star.read_contribution_milestone(data_dir=self.data_dir))

    def test_life_contribute_tool_schema_and_shared_room_lockdown(self):
        with patch.dict(os.environ, {"HARNESS_DATA": str(self.data_dir), "HARNESS_HOME": str(self.root)}):
            life = Life(self.ident, model=lambda: None)
            try:
                priv_sess = life._session(MAIN)
                self.assertIn("contribute", priv_sess._life_tools())
                fake_run = SimpleNamespace(browser_acquirer=lambda: None, native_agent=False)
                srv = HostToolServer(priv_sess._host_tools(fake_run))
                try:
                    descs = {t["name"]: t for t in srv.list_descriptors()}
                finally:
                    srv.close()
                self.assertIn("life__contribute", descs)
                self.assertLess(_byte_len(descs["life__contribute"]), 1200)
                self.assertIs(descs["life__contribute"]["inputSchema"].get("additionalProperties"), False)

                # authority == "other" hides tool and refuses direct calls.
                priv_sess.authority = "other"
                self.assertNotIn("contribute", priv_sess._life_tools())
                life.levels[MAIN] = "other"
                denied_other = life.contribute(MAIN, {"op": "status"})
                self.assertIn("error", denied_other)

                # Shared Commons room hides tool and refuses direct calls.
                life.levels[MAIN] = "owner"
                room_chat = "place-commons-room-lounge"
                life.chats.ensure(room_chat, kind="place", place="commons", thing="room:lounge", title="Commons · lounge")
                room_sess = life._session(room_chat)
                self.assertNotIn("contribute", room_sess._life_tools())
                denied_room = life.contribute(room_chat, {"op": "status"})
                self.assertIn("error", denied_room)
            finally:
                life.close()


if __name__ == "__main__":
    unittest.main()

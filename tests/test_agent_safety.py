"""The safety layer's fixed rules, authority by source, approvals that reach the owner (a card,
a notification, a short code in the owner's private chat) and end as cancelled when nobody
answers, and only four kinds of system notification."""
from unittest import TestCase

import helpers  # noqa: F401  (source paths)



class RulesTests(TestCase):
    def test_the_fixed_rules(self):
        from harness.runtime.safety.authority import check, in_mode, turn_level

        self.assertEqual(check(level="owner", effect="change")[0], "allow")
        self.assertEqual(check(level="owner", effect="send")[0], "approve")
        self.assertEqual(check(level="owner", effect="pay")[0], "approve")
        # Agent's own personal workspace: read, change, and delete are allowed without asking;
        # external send/publish/pay/irreversible still require approval.
        for level in ("owner", "own"):
            ws_given = {effect: check(level=level, effect=effect, place_kind="workspace")[0]
                        for effect in ("read", "change", "delete", "send", "publish", "pay", "irreversible")}
            self.assertEqual(ws_given, {"read": "allow", "change": "allow", "delete": "allow",
                                        "send": "approve", "publish": "approve", "pay": "approve",
                                        "irreversible": "approve"})
        # Owner-connected project folders / SSH workspaces: reversible local work runs freely,
        # while out-of-bounds effects (send/delete/publish/pay/irreversible) wait for approval
        # by default (orthogonal to owner chat mode and per-place owner norms).
        for level in ("owner", "own"):
            for kind in ("folder", "ssh"):
                given = {effect: check(level=level, effect=effect, place_kind=kind)[0]
                         for effect in ("read", "change", "send", "delete", "publish", "pay", "irreversible")}
                self.assertEqual(given, {"read": "allow", "change": "allow", "send": "approve",
                                         "delete": "approve", "publish": "approve", "pay": "approve",
                                         "irreversible": "approve"})
        self.assertEqual(check(level="owner", effect="delete", place_kind="folder", proactive="learn")[0], "approve")
        self.assertEqual(check(level="owner", effect="send", place_kind="browser")[0], "approve")
        self.assertEqual(check(level="owner", effect="login")[0], "refuse")
        # Credential access asks for approval on owner auto/ask turns, runs without prompts in
        # owner Full Access mode, is refused in Plan mode, and is always refused on own/other turns.
        self.assertEqual(check(level="owner", effect="credentials")[0], "approve")
        self.assertEqual(check(level="owner", effect="credentials", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(check(level="own", effect="credentials", place_kind="folder", proactive="do")[0], "refuse")
        self.assertEqual(check(level="other", effect="credentials", place_kind="space")[0], "refuse")
        self.assertEqual(in_mode("approve", "creds", mode="full", effect="credentials")[0], "allow")
        self.assertEqual(in_mode("approve", "creds", mode="auto", effect="credentials")[0], "approve")
        self.assertEqual(in_mode("approve", "creds", mode="ask", effect="credentials")[0], "approve")
        self.assertEqual(in_mode("approve", "creds", mode="plan", effect="credentials")[0], "refuse")
        self.assertEqual(check(level="owner", effect="change", place_kind="desktop", owner_active=True)[0], "refuse")
        # Someone else: only within their chat; never the owner's files or agent workspace; never an approval.
        self.assertEqual(check(level="other", effect="change", place_kind="space")[0], "allow")
        self.assertEqual(check(level="other", effect="change", verb="task")[0], "refuse")
        self.assertEqual(check(level="other", effect="change", place_kind="folder")[0], "refuse")
        self.assertEqual(check(level="other", effect="change", place_kind="ssh")[0], "refuse")
        self.assertEqual(check(level="other", effect="change", place_kind="workspace")[0], "refuse")
        self.assertEqual(check(level="other", effect="send", place_kind="space")[0], "refuse")
        # Its own work: consistent per-target-place policy across private chats
        # (connected proactive=do allows local reversible changes; learn/unconnected=read-only; off=refused).
        self.assertEqual(check(level="own", effect="read", place_kind="desktop", proactive="off")[0], "refuse")
        self.assertEqual(check(level="own", effect="change", place_kind="desktop", proactive="off")[0], "refuse")
        self.assertEqual(check(level="own", effect="read", place_kind="folder", proactive="do", own_place=False)[0], "allow")
        self.assertEqual(check(level="own", effect="change", place_kind="folder", proactive="do", own_place=False)[0], "allow")
        self.assertEqual(check(level="own", effect="change", place_kind="folder", proactive="learn", own_place=False)[0], "refuse")
        self.assertEqual(check(level="own", effect="read", place_kind="folder", proactive="off", own_place=False)[0], "refuse")
        self.assertEqual(check(level="own", effect="change", place_kind="desktop", proactive="learn")[0], "refuse")
        self.assertEqual(check(level="own", effect="change", place_kind="folder", proactive="do")[0], "allow")
        # Connected 'do' workspace allows local reversible changes directly, while out-of-bounds
        # effects wait for owner approval unless relaxed by an explicit owner-authored Norm_t(e).
        self.assertEqual(check(level="own", effect="send", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(check(level="own", effect="delete", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(check(level="own", effect="publish", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(check(level="own", effect="pay", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(check(level="own", effect="send", place_kind="folder", proactive="learn")[0], "refuse")
        self.assertEqual(turn_level(["owner", "other"]), "other")
        self.assertEqual(turn_level(["owner", "own"]), "own")

    def test_a_push_is_sending_in_a_project_folder(self):
        from fnmatch import fnmatchcase
        from pathlib import Path
        import tomllib

        declared = tomllib.loads((Path(__file__).resolve().parents[1] / "packages" / "workspace" / "spaces" /
                                  "workspace.toml").read_text(encoding="utf-8"))
        patterns = declared["sending"]["commands"]
        self.assertTrue(any(fnmatchcase("git push origin fix", p) for p in patterns))
        self.assertTrue(any(fnmatchcase("gh pr create --title x", p) for p in patterns))
        self.assertTrue(any(fnmatchcase("gh release create v1", p) for p in patterns))
        self.assertFalse(any(fnmatchcase("gh release list", p) for p in patterns))
        self.assertFalse(any(fnmatchcase("gh release view dev", p) for p in patterns))
        self.assertFalse(any(fnmatchcase("git status", p) for p in patterns))

    def test_workspace_sending_refusal_includes_executed_and_shield_and_respects_full_access(self):
        import sys
        from pathlib import Path
        ws_root = str(Path(__file__).resolve().parents[1] / "packages" / "workspace")
        if ws_root not in sys.path:
            sys.path.insert(0, ws_root)
        from harness_workspace.session import WorkspaceSession

        sess = object.__new__(WorkspaceSession)
        sess.state = {"step": 1}
        sess.sending = ["git push*", "gh pr create*"]
        sess.granted = set()
        reply = sess._tick({"type": "run", "command": ["gh", "pr", "create", "--title", "x"]}, action_id="a1")
        self.assertIs(reply["executed"], False)
        self.assertEqual(reply["action_id"], "a1")
        self.assertEqual(reply["shield"]["verdict"], "REFUSE")
        self.assertEqual(reply["result"]["error"], "approval_required")

        # Full access wildcard grant bypasses sending refusal.
        sess.granted = {"*"}
        self.assertFalse(sess._sends(["gh", "pr", "create", "--title", "x"]))

    def test_the_short_code(self):
        from harness_agent.safety.approvals import parse

        self.assertEqual(parse("A7 approve"), ("A7", True))
        self.assertEqual(parse("a12 同意"), ("A12", True))
        self.assertEqual(parse("A7 reject because"), ("A7", False))
        self.assertIsNone(parse("approve A7"))

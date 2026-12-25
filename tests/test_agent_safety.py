"""The fixed rules of what an agent does for its user, by effect and execution mode, and what counts as sending."""
from unittest import TestCase

import helpers  # noqa: F401  (source paths)



class RulesTests(TestCase):
    def test_the_fixed_rules(self):
        from harness.runtime.safety.authority import check, in_mode

        waits = ("send", "publish", "pay", "irreversible", "credentials")
        for place, delete in ((None, "approve"), ("project", "approve"), ("ssh", "approve"), ("workspace", "allow")):
            given = {effect: check(effect=effect, place_kind=place)[0] for effect in ("read", "change", "delete", "login", *waits)}
            self.assertEqual(given, {"read": "allow", "change": "allow", "delete": delete, "login": "refuse", **dict.fromkeys(waits, "approve")})
        for mode, credentials, change in (("full", "allow", "allow"), ("auto", "approve", "allow"), ("ask", "approve", "approve"),
                                          ("plan", "refuse", "refuse")):
            self.assertEqual(in_mode("approve", "", mode=mode, effect="credentials")[0], credentials)
            self.assertEqual(in_mode("allow", "", mode=mode, effect="change")[0], change)
            self.assertEqual(in_mode("refuse", "", mode=mode, effect="login")[0], "refuse")
            self.assertEqual(in_mode("allow", "", mode=mode, effect="read")[0], "allow")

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

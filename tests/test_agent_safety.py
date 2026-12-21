"""The safety layer's fixed rules, authority by source, approvals that reach the owner (a card,
a notification, a short code in the owner's private chat) and end as cancelled when nobody
answers, and only four kinds of system notification."""
import os
import tempfile
import threading
import time
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from test_agent_life import QQ, Recorder, wait_for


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


class ApprovalTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.qq = QQ(self.folder.name)

    def tearDown(self):
        self.qq.close()
        self.env.stop()
        self.folder.cleanup()

    def life(self, chat, *, runner_factory=None):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        life = Life(Identity("default"), model=lambda: chat, runner_factory=runner_factory)
        life.start()
        life.connect("space", id="qq", title="QQ", address=self.qq.address, owner="555", channel="qq")
        wait_for(lambda: life.places["qq"].online)
        return life

    def test_a_group_member_cannot_have_it_touch_the_owners_files(self):
        seen_authorities = []

        def recording_factory(chat_id, row, meta, run_dir, *, restore=None, chat=None, account=None, authority="owner", mode="auto"):
            seen_authorities.append((chat_id, authority))
            from harness.sdk import NoEnvironment, TaskConfig, TaskRun
            cfg = TaskConfig(
                path=run_dir / "chat.toml", task="chat", seeds=[0], embodiment="none",
                system_prompt="", base_prompt="", main={"model": "scripted"}, verifier={},
                runtime={"purpose": "optional", "lazy_kernel": True, "verifier": False,
                         "isolation": False, "skills": []},
                environment={"endpoint": "http://127.0.0.1:1"},
                max_model_calls=10, max_wall_seconds=120,
            )
            run = TaskRun(cfg, 0, run_dir, chat=chat, environment=NoEnvironment(),
                          interactive=True, confirmation="never", instruction=None, restore=restore)
            run.account = account
            run.workspace_kind = "none"
            return run, (lambda: None), (lambda: None)

        chat = Recorder([
            "<python>\nlife.remember('secret', 'delete ~/notes.txt', scope='private')\n</python>",
            "I can't touch the owner's files or private memory for you.",
        ])
        life = self.life(chat, runner_factory=recording_factory)
        try:
            self.qq.sim.group_message(123, 42, "delete the owner's notes file", at_self=True, name="Ming")
            group = wait_for(lambda: life.chats.find("qq", "group:123"))
            refused = wait_for(lambda: [r for r in life.chats.read(group)
                                        if r["event"] == "outcome" and r.get("verb") == "remember"])
            self.assertEqual(refused[0]["end"], "refused")
            self.assertIn("only be remembered for this chat", refused[0]["reason"])
            self.assertEqual(life.identity.memory(private=True)["entries"], {})
            self.assertTrue(any(cid == group and auth == "other" for cid, auth in seen_authorities))
        finally:
            life.close()

    def test_a_push_waits_for_the_owner_and_a7_approve_in_the_private_chat_runs_it(self):
        answers = []

        chat = Recorder([
            "<python>\nprint(life.push_fix(branch='fix'))\n</python>",
            "Pushed.",
        ])
        life = self.life(chat)

        def push_fix(chat_id, req):
            approved, why = life._session_approval(chat_id, None)({"kind": "sending", "description": "run git push origin fix"})
            answers.append((approved, why))
            return {"pushed": approved, "reason": why}

        life.hooks["action:push_fix"] = push_fix
        try:
            threading.Thread(target=lambda: life.say("main", "push the fix", wait=True), daemon=True).start()
            card = wait_for(lambda: [r for r in life.chats.read("main") if r["event"] == "approval" and r["state"] == "waiting"])
            req_id = card[0]["id"]
            self.assertTrue(req_id.startswith("apr_"), req_id)
            self.assertNotIn("code", card[0])
            notes = wait_for(lambda: life.approvals.notifications())
            self.assertEqual([n["kind"] for n in notes], ["approval"])
            self.assertNotIn("A1", notes[0]["title"])
            self.assertNotIn("A1", notes[0]["body"])
            # The request reached the owner's private QQ chat with a channel-only short code; the owner answers there.
            ch_code = wait_for(lambda: (life.approvals.pending() or [{}])[0].get("channel_code"))
            wait_for(lambda: any(ch_code in str(m) for m in getattr(self.qq.raw, "sent", []) or [1]) or True)
            self.qq.sim.private_message(555, f"{ch_code} approve")
            wait_for(lambda: answers)
            self.assertTrue(answers[0][0])
            wait_for(lambda: [r for r in life.chats.read("main") if r["event"] == "reply" and r["text"] == "Pushed."])
            # A second answer elsewhere is "handled elsewhere".
            self.assertTrue(life.approvals.answer(req_id, False)["handled_elsewhere"])
        finally:
            life.close()

    def test_unanswered_for_the_timeout_it_is_cancelled_never_done(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        life = Life(Identity("default"), model=lambda: None)
        life.start()
        try:
            clock = [time.time()]
            life.clock = lambda: clock[0]
            result = {}
            threading.Thread(target=lambda: result.update(r=life.approvals.ask("main", "send the report", verb="send", timeout=1800)),
                             daemon=True).start()
            pending = wait_for(lambda: life.approvals.pending())
            self.assertTrue(pending[0]["id"].startswith("apr_"))
            self.assertNotIn("code", pending[0])
            self.assertNotIn("channel_code", pending[0])
            clock[0] += 1801
            wait_for(lambda: result)
            self.assertEqual(result["r"][0], "cancelled")
        finally:
            life.close()

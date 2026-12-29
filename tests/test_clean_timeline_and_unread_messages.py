"""Regression & contract tests for:
1. SSOT `general.background_activity` setting (`hidden` default, `collapsed` opt-in).
2. Dialogue-first SQLite cursor pagination (`Chats.read_page(..., include_background=False)`):
   hundreds of silent background wakes never push earlier dialogue messages off the initial page,
   while substantive wake outputs (reply, approval, error, failed outcome) remain preserved.
3. TUI parity (`fold_quiet_records(..., mode='hidden')` and `lines(..., background_activity='hidden')`).
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest


class CleanTimelineAndUnreadBackendTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_ssot_background_activity_setting_schema_and_catalog(self):
        from harness import settings as settings_mod

        spec = settings_mod.SCHEMA["general"]["background_activity"]
        self.assertEqual(spec.default, "hidden")
        self.assertEqual(spec.kind, "choice")
        self.assertEqual(spec.bounds, ("hidden", "collapsed"))

        desc = settings_mod.described()["general"]["background_activity"]
        self.assertEqual(desc["default"], "hidden")
        self.assertEqual(desc["title"]["en"], "Background checks")
        self.assertEqual(desc["title"]["zh"], "后台观察")
        self.assertEqual(list(desc["choices"]), ["hidden", "collapsed"])

        general_page = next(p for p in settings_mod.catalog()["pages"] if p["id"] == "general")
        self.assertIn("general.background_activity", general_page["keys"])

    def test_dialogue_first_pagination_ignores_hundreds_of_silent_background_wakes(self):
        from harness_agent.places.chats import Chats
        from harness_agent.memory.state import Identity

        chats = Chats(Identity("bg-pag", root=self.root))
        try:
            # 10 early dialogue turns (20 visible anchor rows)
            for i in range(1, 11):
                chats.record("main", "user", text=f"early user {i}", time=100.0 + i * 2)
                chats.record("main", "reply", text=f"early reply {i}", time=101.0 + i * 2)

            # 161 silent background wakes (~805 raw rows in SQLite!)
            for w in range(161):
                t = 1000.0 + w * 10
                chats.record("main", "wake_queued", job=f"w{w}", time=t)
                chats.record("main", "reaction", node="active_idle", about="open quiet time", time=t + 0.1)
                chats.record("main", "woken", why=["open quiet time"], time=t + 0.2)
                chats.record("main", "task_step", kind="skill", skill="read", ok=True, args={"path": "a.py"}, time=t + 0.3)
                chats.record("main", "done", note="quiet", time=t + 0.5)

            # 1 recent dialogue turn
            chats.record("main", "user", text="latest question", time=5000.0)
            chats.record("main", "reply", text="latest answer", time=5002.0)

            # Trailing silent wakes after the last reply
            for w in range(5):
                t = 5100.0 + w * 10
                chats.record("main", "woken", why=["open quiet time"], time=t)
                chats.record("main", "done", note="quiet", time=t + 1)

            # Legacy raw pagination (include_background=True, limit=40) gets eaten by wakes!
            raw_page = chats.read_page("main", limit=40, include_background=True)
            self.assertTrue(raw_page["has_more"])
            raw_texts = [r.get("text") for r in raw_page["records"] if r.get("event") == "user"]
            self.assertNotIn("early user 1", raw_texts)

            # Dialogue-first pagination (include_background=False, limit=40) fits ALL 11 turns on page 1!
            clean_page = chats.read_page("main", limit=40, include_background=False)
            self.assertFalse(clean_page["has_more"])
            user_texts = [r.get("text") for r in clean_page["records"] if r.get("event") == "user"]
            reply_texts = [r.get("text") for r in clean_page["records"] if r.get("event") == "reply"]
            self.assertEqual(len(user_texts), 11)
            self.assertEqual(user_texts[0], "early user 1")
            self.assertEqual(user_texts[-1], "latest question")
            self.assertEqual(reply_texts[-1], "latest answer")
            # Zero silent wakes / reactions / done rows leaked
            self.assertFalse(any(r.get("event") in ("woken", "done", "reaction") for r in clean_page["records"]))
            # newest_seq advances to the real DB head (past trailing silent wakes)
            self.assertGreater(clean_page["newest_seq"], clean_page["records"][-1]["seq"])
        finally:
            chats.close()

    def test_dialogue_pagination_preserves_substantive_wake_outputs_and_multi_page_cursor(self):
        from harness_agent.places.chats import Chats
        from harness_agent.memory.state import Identity

        chats = Chats(Identity("bg-multi", root=self.root))
        try:
            # Create 15 real dialogue turns interleaved with silent wakes, plus 1 substantive wake reply and 1 error
            for i in range(1, 16):
                chats.record("main", "user", text=f"msg-{i}", time=100.0 + i * 10)
                chats.record("main", "task_step", kind="skill", skill="run", ok=True, args={"command": f"echo {i}"}, time=101.0 + i * 10)
                chats.record("main", "reply", text=f"ans-{i}", time=102.0 + i * 10)
                for _ in range(4):
                    chats.record("main", "woken", why=["active_idle"], time=103.0 + i * 10)
                    chats.record("main", "done", note="quiet", time=104.0 + i * 10)

            # Substantive autonomous wake that produced a real reply + tool step
            chats.record("main", "woken", why=["calendar.due"], time=900.0)
            chats.record("main", "task_step", kind="skill", skill="read", ok=True, args={"path": "README.md"}, time=901.0)
            chats.record("main", "reply", text="proactive heads-up", time=902.0)

            # Autonomous error must NEVER be hidden
            chats.record("main", "woken", why=["world.changed"], time=950.0)
            chats.record("main", "error", error="network timeout", time=951.0)

            # Page 1: limit=10 visible anchors
            p1 = chats.read_page("main", limit=10, include_background=False)
            self.assertTrue(p1["has_more"])
            p1_events = [r.get("event") for r in p1["records"]]
            self.assertIn("error", p1_events)
            self.assertIn("proactive heads-up", [r.get("text") for r in p1["records"]])
            # Tool step belonging to the substantive wake IS preserved
            self.assertTrue(any(r.get("event") == "task_step" and (r.get("args") or {}).get("path") == "README.md" for r in p1["records"]))

            # Walk backward to Page 2, 3, 4 until has_more is False; verify exact union of all 15 user msgs with 0 dupes
            all_users: list[str] = [r["text"] for r in p1["records"] if r.get("event") == "user"]
            cursor = p1["oldest_seq"]
            has_more = p1["has_more"]
            hops = 0
            while has_more and hops < 10:
                hops += 1
                pg = chats.read_page("main", before=cursor, limit=10, include_background=False)
                page_users = [r["text"] for r in pg["records"] if r.get("event") == "user"]
                all_users = page_users + all_users
                cursor = pg["oldest_seq"]
                has_more = pg["has_more"]

            self.assertFalse(has_more)
            self.assertEqual(all_users, [f"msg-{i}" for i in range(1, 16)])
        finally:
            chats.close()

    def test_a_messages_page_reads_only_what_was_said(self):
        from harness_agent.places.chats import Chats
        from harness_agent.memory.state import Identity

        chats = Chats(Identity("said", root=self.root))
        try:
            for i in range(6):
                chats.record("main", "user", text=f"u{i}", time=100.0 + i * 10)
                chats.record("main", "task_step", kind="skill", skill="read", ok=True, time=101.0 + i * 10)
                chats.record("main", "outcome", verb="run", text="x" * 5000, time=102.0 + i * 10)
                reply = chats.record("main", "reply", text=f"r{i}", time=103.0 + i * 10)
            chats.record("main", "msg_reaction", target_seq=reply["seq"], reaction="+1", sender="owner", time=170.0)
            last = chats.record("main", "done", time=171.0)["seq"]

            page = chats.read_page("main", limit=5, dialogue=True)
            self.assertEqual([r["text"] for r in page["records"]], ["r3", "u4", "r4", "u5", "r5"])
            self.assertEqual(page["records"][-1]["reactions"][0]["reaction"], "+1")
            # The cursor passes what was left out, so a stream after it does not read it again.
            self.assertEqual((page["has_more"], page["newest_seq"]), (True, last))
            older = chats.read_page("main", before=page["oldest_seq"], limit=50, dialogue=True)
            self.assertEqual([r["text"] for r in older["records"]], ["u0", "r0", "u1", "r1", "u2", "r2", "u3"])
            self.assertFalse(older["has_more"])

            chats.record("main", "task_step", kind="skill", skill="read", ok=True, time=180.0)
            chats.record("main", "reply", text="new", time=181.0)
            fresh = chats.read_page("main", after=last, limit=0, dialogue=True)
            self.assertEqual([r["text"] for r in fresh["records"]], ["new"])
        finally:
            chats.close()

    def test_tui_hidden_mode_omits_background_runs_and_preserves_dialogue(self):
        from harness.tui import agent as tui_agent

        records = [
            {"seq": 1, "event": "event", "kind": "folder.changed", "data": {}, "time": 10.0},
            {"seq": 2, "event": "woken", "why": ["active_idle"], "time": 11.0},
            {"seq": 3, "event": "done", "note": "quiet", "time": 12.0},
            {"seq": 4, "event": "user", "text": "hello", "time": 20.0},
            {"seq": 5, "event": "reply", "text": "hi", "time": 21.0},
            {"seq": 6, "event": "error", "error": "boom", "time": 22.0},
        ]
        # Default collapsed keeps quiet_cluster
        collapsed = tui_agent.fold_quiet_records(records, mode="collapsed")
        self.assertEqual([r["event"] for r in collapsed], ["quiet_cluster", "user", "reply", "error"])
        # Hidden mode omits quiet_cluster completely
        hidden = tui_agent.fold_quiet_records(records, mode="hidden")
        self.assertEqual([r["event"] for r in hidden], ["user", "reply", "error"])
        # lines(..., background_activity="hidden") omits live quiet_cluster / woken / reaction
        self.assertEqual(tui_agent.lines(collapsed[0], background_activity="hidden"), [])
        self.assertEqual(tui_agent.lines(records[1], background_activity="hidden"), [])
        self.assertTrue(len(tui_agent.lines(records[4], background_activity="hidden")) > 0)
        self.assertTrue(len(tui_agent.lines(records[5], background_activity="hidden")) > 0)


if __name__ == "__main__":
    unittest.main()

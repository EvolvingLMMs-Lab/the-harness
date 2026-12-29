"""Contract tests for unified Inbox & approval state in Chats.listing(), Approvals, and host.chats()."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


class InboxStateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        from harness_agent.places.chats import close_chats_under

        close_chats_under(self._tmp.name)
        self._tmp.cleanup()

    def _make_identity(self):
        from types import SimpleNamespace
        d = self.root / "inbox-test"
        d.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(id="inbox-test", name="inbox-test", directory=d)

    def test_listing_derives_waiting_approval_count_and_restores_waiting(self):
        from harness_agent.places.chats import Chats

        with patch("harness.sdk.data", return_value=self.root):
            chats = Chats(self._make_identity())
            c1 = chats.new("Deploy script")
            chats.update(c1, waiting="desktop")
            chats.record(c1, "reply", text="Ready to deploy.")

            pending = [
                {"code": "A1", "chat": c1, "what": "git push origin main", "verb": "send"},
                {"code": "A2", "chat": c1, "what": "npm publish", "verb": "publish"},
            ]
            rows = {r["chat"]: r for r in chats.listing(busy={c1}, pending_approvals=pending)}
            self.assertEqual(rows[c1]["waiting"], "approval")
            self.assertEqual(rows[c1]["approval_count"], 2)
            self.assertEqual(rows[c1]["preview"], "git push origin main")
            # Main conversation is not falsely marked waiting when approval belongs to c1.
            self.assertIsNone(rows["main"]["waiting"])
            self.assertEqual(rows["main"]["approval_count"], 0)

            # Once approvals clear, underlying waiting ("desktop") and reply preview restore.
            rows_after = {r["chat"]: r for r in chats.listing(pending_approvals=[])}
            self.assertEqual(rows_after[c1]["waiting"], "desktop")
            self.assertEqual(rows_after[c1]["approval_count"], 0)
            self.assertEqual(rows_after[c1]["preview"], "Ready to deploy.")

    def test_record_tracks_preview_plan_approval_and_last_error(self):
        from harness_agent.places.chats import Chats

        with patch("harness.sdk.data", return_value=self.root):
            chats = Chats(self._make_identity())
            c1 = chats.new("Feature work")

            chats.record(c1, "reply", text="## Plan ready\nPlease review the steps.")
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertEqual(row["preview"], "Plan ready Please review the steps.")
            self.assertFalse(row["needs_plan_approval"])
            self.assertIsNone(row["last_error"])

            chats.record(c1, "artifact", name="implementation_plan.md", title="Inbox Redesign", request_approval=True)
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertTrue(row["needs_plan_approval"])
            self.assertEqual(row["preview"], "Inbox Redesign")

            chats.record(c1, "user", text="Approved, go ahead")
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertFalse(row["needs_plan_approval"])

            chats.record(c1, "error", job="j1", error="Model quota exceeded")
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertEqual(row["last_error"], "Model quota exceeded")
            self.assertEqual(row["preview"], "Model quota exceeded")

            chats.record(c1, "reply", text="Recovered after retry.")
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertIsNone(row["last_error"])
            self.assertEqual(row["preview"], "Recovered after retry.")

    def test_opened_clears_unread_and_last_error_without_dropping_plan_approval(self):
        from harness_agent.places.chats import Chats

        with patch("harness.sdk.data", return_value=self.root):
            chats = Chats(self._make_identity())
            c1 = chats.new("Failed chat")
            c2 = chats.new("Plan + error chat")

            chats.record(c1, "error", job="j1", error="[Errno 13] Permission denied: 'meta.json'")
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertEqual(row["unread"], 1)
            self.assertEqual(row["last_error"], "[Errno 13] Permission denied: 'meta.json'")

            ver_before = chats._version
            chats.opened(c1)
            row_after = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertEqual(row_after["unread"], 0)
            self.assertIsNone(row_after["last_error"])
            self.assertGreater(chats._version, ver_before)

            # Opening an already-clean chat is a no-op (no redundant version bump).
            ver_clean = chats._version
            chats.opened(c1)
            self.assertEqual(chats._version, ver_clean)

            # Plan approval still requires an explicit owner decision even after viewing.
            chats.record(c2, "artifact", name="plan.md", title="Refactor", request_approval=True)
            chats.record(c2, "error", job="j2", error="Transient failure")
            chats.opened(c2)
            row_c2 = {r["chat"]: r for r in chats.listing()}[c2]
            self.assertEqual(row_c2["unread"], 0)
            self.assertIsNone(row_c2["last_error"])
            self.assertTrue(row_c2["needs_plan_approval"])

    def test_rewind_clears_last_error_and_recomputes_plan_and_preview(self):
        from harness_agent.places.chats import Chats

        with patch("harness.sdk.data", return_value=self.root):
            chats = Chats(self._make_identity())
            c1 = chats.new("Rewind chat")

            chats.record(c1, "user", text="First prompt")
            chats.record(c1, "reply", text="First answer")
            second = chats.record(c1, "user", text="Second prompt")
            chats.record(c1, "artifact", name="plan.md", title="Bad plan", request_approval=True)
            chats.record(c1, "error", job="j1", error="Worker crashed")

            chats.rewind(c1, second["seq"])
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertEqual(row["unread"], 0)
            self.assertIsNone(row["last_error"])
            self.assertFalse(row["needs_plan_approval"])
            self.assertEqual(row["preview"], "First answer")

    def test_legacy_preview_fallback_reads_existing_events_jsonl(self):
        from harness_agent.places.chats import Chats

        with patch("harness.sdk.data", return_value=self.root):
            chats = Chats(self._make_identity())
            c1 = chats.new("Legacy chat")
            # Simulate a pre-upgrade chat with events.jsonl but no preview key in meta.json.
            events = chats.folder(c1) / "events.jsonl"
            events.write_text(
                json.dumps({"seq": 1, "event": "user", "time": 100.0, "text": "hello"}) + "\n"
                + json.dumps({"seq": 2, "event": "reply", "time": 101.0, "text": "Legacy reply line"}) + "\n",
                encoding="utf-8",
            )
            row = {r["chat"]: r for r in chats.listing()}[c1]
            self.assertEqual(row["preview"], "Legacy reply line")

    def test_approvals_ask_attaches_authority_from_life_levels(self):
        from harness_agent.safety.approvals import Approvals
        from harness_agent.places.chats import Chats

        with patch("harness.sdk.data", return_value=self.root):
            ident = self._make_identity()
            chats = Chats(ident)
            c1 = chats.new("Auto run")

            class StubLife:
                def __init__(self):
                    self.identity = ident
                    self.chats = chats
                    self.levels = {c1: "own"}
                    self.places = {}
                    self.channel_kinds = {}
                    self.closing = threading.Event()
                def clock(self):
                    return 1000.0
                def stopping(self, chat):
                    return False
                def tell(self, place, ev):
                    pass

            life = StubLife()
            approvals = Approvals(life)
            done = {}
            t = threading.Thread(
                target=lambda: done.update(r=approvals.ask(c1, "rm -rf build", verb="execute", timeout=10)),
                daemon=True,
            )
            t.start()
            # Wait until pending appears
            for _ in range(100):
                if approvals.pending():
                    break
                threading.Event().wait(0.02)
            pending = approvals.pending()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["authority"], "own")
            rows = {r["chat"]: r for r in chats.listing(pending_approvals=pending)}
            self.assertEqual(rows[c1]["waiting"], "approval")
            self.assertEqual(rows[c1]["approval_count"], 1)
            approvals.answer(pending[0]["id"], True)
            t.join(timeout=3)
            self.assertEqual(done["r"][0], "approved")


if __name__ == "__main__":
    unittest.main()

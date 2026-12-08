"""After a rewind the next turn knows what was kept and nothing that was taken back: the kept
messages are carried (the model's checkpoint is cleared), and a compaction's summary of what
was taken back does not come back."""

import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)


class RewindTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        self.life = Life(Identity("default"), model=lambda *a, **k: None, orient_on_start=False)
        chats = self.life.chats
        chats.ensure("c", kind="new", title="c")
        chats.record("c", "user", text="My cat is called Mochi.", msg_index=0)
        chats.record("c", "reply", text="Noted: Mochi.")
        self.second = chats.record("c", "user", text="My secret code is 4471.", msg_index=2)["seq"]
        chats.record("c", "reply", text="I will remember 4471.")
        chats.record("c", "compacted", summary="Earlier: the owner's code is 4471 and the cat is Mochi.", messages=4)
        from harness_agent.memory.state import save

        self.state = chats.folder("c") / "state.json"
        self.save = save
        save(self.state, {"schema": 1, "messages": [{"role": "user", "content": "x"}] * 4,
                          "summary": "Earlier: the owner's code is 4471 and the cat is Mochi.", "pending": None})

    def tearDown(self):
        self.life.closing.set()
        self.env.stop()
        self.folder.cleanup()

    def summary(self):
        from harness_agent.memory.state import read

        return read(self.state, {}).get("summary") or ""

    def test_the_kept_conversation_is_carried_and_the_rewound_part_is_not(self):
        self.life.chat_change("c", "rewind", seq=self.second)
        summary = self.summary()
        self.assertIn("My cat is called Mochi.", summary)
        self.assertIn("Noted: Mochi.", summary)
        self.assertNotIn("4471", summary)

    def test_a_closing_session_does_not_bring_the_old_state_back(self):
        old = {"schema": 1, "messages": [{"role": "user", "content": "x"}] * 4,
               "summary": "Earlier: the owner's code is 4471.", "pending": None}
        self.life.sessions["c"] = SimpleNamespace(close=lambda: self.save(self.state, old))
        self.life.chat_change("c", "rewind", seq=self.second)
        self.assertNotIn("4471", self.summary())
        self.assertIn("Mochi", self.summary())


class RewindAfterPruningTests(RewindTests):
    def test_a_summary_from_before_every_kept_record_stays_when_the_records_were_pruned(self):
        from harness_agent.places.chats import rewound_summary
        from harness_agent.memory.state import save

        chats = self.life.chats
        chats.ensure("p", kind="new", title="p")
        first = chats.record("p", "user", text="Now about the trip.", msg_index=0)["seq"]
        chats.record("p", "reply", text="Sure.")
        later = chats.record("p", "user", text="Book it for May.", msg_index=2)["seq"]
        chats.update("p", pruned_before=1.0)
        save(chats.folder("p") / "state.json", {"schema": 1, "messages": [], "pending": None,
                                                 "summary": "The owner lives in Pittsburgh."})
        self.life.chat_change("p", "rewind", seq=later)
        from harness_agent.memory.state import read

        summary = read(chats.folder("p") / "state.json", {})["summary"]
        self.assertIn("Pittsburgh", summary)
        self.assertIn("Now about the trip.", summary)
        self.assertNotIn("May", summary)
        self.assertGreater(later, first)
        self.assertLessEqual(len(rewound_summary([{"event": "user", "text": "x" * 1492}] * 8)), 12000)

    def test_a_record_that_is_not_there_closes_nothing(self):
        from types import SimpleNamespace

        closed = []
        self.life.sessions["c"] = SimpleNamespace(close=lambda: closed.append(True))
        with self.assertRaises(Exception):
            self.life.chat_change("c", "rewind", seq=9999)
        self.assertEqual(closed, [])
        self.assertIn("c", self.life.sessions)


if __name__ == "__main__":
    unittest.main()


class RewindSummaryTests(unittest.TestCase):
    def test_the_exchange_a_compaction_kept_and_attachments_stay(self):
        from harness_agent.places.chats import rewound_summary

        rows = [{"event": "user", "text": "old one"}, {"event": "reply", "text": "old answer"},
                {"event": "user", "text": "kept question"}, {"event": "reply", "text": "kept answer"},
                {"event": "compacted", "summary": "They talked about the old one."},
                {"event": "user", "text": "", "files": [{"name": "plan.pdf"}]},
                {"event": "reply", "text": "y" * 3000}]
        summary = rewound_summary(rows)
        self.assertIn("They talked about the old one.", summary)
        self.assertIn("kept question", summary)
        self.assertIn("kept answer", summary)
        self.assertNotIn("old answer", summary)
        self.assertIn("(attached: plan.pdf)", summary)
        self.assertIn("y" * 3000, summary)


class RewindTwiceTests(RewindTests):
    def test_a_second_rewind_after_pruning_does_not_keep_the_first_rewinds_summary(self):
        from harness_agent.memory.state import read

        chats = self.life.chats
        chats.update("c", pruned_before=1.0)
        third = chats.record("c", "user", text="Third: about Paris.", msg_index=4)["seq"]
        chats.record("c", "reply", text="Paris noted.")
        self.life.chat_change("c", "rewind", seq=third)
        self.life.chat_change("c", "rewind", seq=self.second)
        summary = read(self.state, {})["summary"]
        self.assertIn("Mochi", summary)
        self.assertNotIn("4471", summary)
        self.assertNotIn("Paris", summary)

    def test_a_run_that_cannot_be_removed_takes_nothing_back(self):
        run = self.life.chats.folder("c") / "run"
        run.mkdir()
        with mock.patch("shutil.rmtree"):
            with self.assertRaises(Exception):
                self.life.chat_change("c", "rewind", seq=self.second)
        texts = [row.get("text") for row in self.life.chats.read("c", limit=0)]
        self.assertIn("My secret code is 4471.", texts, "the transcript is untouched: it can be tried again")

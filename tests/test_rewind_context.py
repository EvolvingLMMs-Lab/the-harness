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
        from harness_agent.life import Life
        from harness_agent.state import Identity

        self.life = Life(Identity("default"), model=lambda *a, **k: None, orient_on_start=False)
        chats = self.life.chats
        chats.ensure("c", kind="new", title="c")
        chats.record("c", "user", text="My cat is called Mochi.", msg_index=0)
        chats.record("c", "reply", text="Noted: Mochi.")
        self.second = chats.record("c", "user", text="My secret code is 4471.", msg_index=2)["seq"]
        chats.record("c", "reply", text="I will remember 4471.")
        from harness_agent.state import save

        self.state = chats.folder("c") / "state.json"
        self.save = save
        save(self.state, {"schema": 1, "messages": [{"role": "user", "content": "x"}] * 4,
                          "summary": "Earlier: the owner's code is 4471 and the cat is Mochi.", "pending": None})

    def tearDown(self):
        self.life.closing.set()
        self.env.stop()
        self.folder.cleanup()

    def summary(self):
        from harness_agent.state import read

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


if __name__ == "__main__":
    unittest.main()

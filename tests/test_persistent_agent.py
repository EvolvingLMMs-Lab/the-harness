"""Persistent single-brain identity dialogue: memory isolation across identities, session
restoration, compaction, and revision conflict protection."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401
sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))

from harness.runtime.decision.model import ChatReply, ScriptedChat
from harness_agent.runtime.session import Session
from harness_agent.memory.state import Identity


class PersistentAgentTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.tmp.name, "HARNESS_DATA": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_identity_memory_survives_sessions_but_not_between_identities(self):
        root = Path(self.tmp.name) / "agents"
        first = Identity("one", root=root)
        session = Session(first, ScriptedChat([
            '<python>\nlife.remember("PR language", "English")\n</python>',
            "Saved",
        ]))
        try:
            self.assertEqual(session.turn("Remember English PRs"), "Saved")
        finally:
            session.close()
        self.assertEqual(Identity("one", root=root).memory()["entries"]["PR language"]["text"], "English")
        self.assertEqual(Identity("two", root=root).memory()["entries"], {})
        resumed = Session(first, ScriptedChat(["English"]), session=session.id)
        try:
            self.assertEqual(resumed.turn("Which language?"), "English")
            self.assertGreater(len(resumed.state["messages"]), 2)
        finally:
            resumed.close()

    def test_identity_keeps_separate_learning_library(self):
        root = Path(self.tmp.name) / "agents"
        identity = Identity("one", root=root)
        self.assertTrue(identity.library.is_dir())
        session = Session(identity, ScriptedChat(["Checked directly without separate task proxy."]))
        try:
            self.assertEqual(session.turn("Fix it"), "Checked directly without separate task proxy.")
        finally:
            session.close()
        self.assertEqual(identity.memory()["entries"], {})

    def test_explicit_compaction_retains_raw_history_and_tail(self):
        root = Path(self.tmp.name) / "agents"
        identity = Identity("one", root=root)

        class Dialogue(ScriptedChat):
            def complete(self, system, messages, **options):
                text = ("Earlier messages establish English PRs." if system.startswith("Summarize") else "English")
                return ChatReply(text=text, usage={})

        session = Session(identity, Dialogue([]))
        try:
            for i in range(4):
                session.turn("Use English for PRs " + str(i))
            done = session.compact("keep PR language")
            self.assertTrue(done["compacted"])
            self.assertEqual(session.state["summary"], "Earlier messages establish English PRs.")
            self.assertEqual(session.turn("What language?"), "English")
            events = session.chats.read(session.id, limit=None)
            self.assertEqual(len([r for r in events if r["event"] == "user"]), 5)
            self.assertGreaterEqual(len([r for r in events if r["event"] == "compacted"]), 1)
        finally:
            session.close()

    def test_memory_revision_conflict_preserves_other_writer(self):
        root = Path(self.tmp.name) / "agents"
        identity = Identity("one", root=root)
        identity.remember("first", "A", source="session-a", expected=0)
        # Per-key concurrency: unrelated key succeeds without a false global-revision conflict.
        identity.remember("second", "B", source="session-b", expected=0)
        # Writing the SAME key with a stale expected revision still raises and preserves writer A.
        with self.assertRaisesRegex(ValueError, "memory changed"):
            identity.remember("first", "stale overwrite", source="session-b", expected=0)
        entries = identity.memory()["entries"]
        self.assertEqual(set(entries), {"first", "second"})
        self.assertEqual(entries["first"]["text"], "A")

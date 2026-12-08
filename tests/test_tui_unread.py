"""A chat on screen does not count what it shows as new: a turn that ends while it is open
marks it read (the list said "4 new" of a chat just read in full)."""

import unittest

import helpers  # noqa: F401  (source paths)
from test_tui_wave3 import FakeHost, make_agent_chat


class UnreadTests(unittest.TestCase):
    def test_a_turn_that_ends_while_the_chat_is_shown_marks_it_read(self):
        host = FakeHost()
        conversation = make_agent_chat(host).conversation
        before = len(host.posted("/api/agent/opened"))
        list(conversation._apply_frame({"records": [{"seq": 5, "event": "turn_started"}]}, [0]))
        self.assertEqual(len(host.posted("/api/agent/opened")), before, "a turn that only started is not the end")
        list(conversation._apply_frame({"records": [{"seq": 6, "event": "reply", "text": "done"}]}, [5]))
        self.assertEqual(len(host.posted("/api/agent/opened")), before + 1)

    def test_it_says_how_far_it_showed_and_an_approval_shown_is_seen(self):
        host = FakeHost()
        conversation = make_agent_chat(host).conversation
        before = len(host.posted("/api/agent/opened"))
        list(conversation._apply_frame({"records": [{"seq": 7, "event": "approval", "id": "a1",
                                                     "text": "run it?"}]}, [6]))
        posted = host.posted("/api/agent/opened")
        self.assertEqual(len(posted), before + 1, "an approval on screen is seen")
        self.assertEqual(posted[-1].get("through"), 7)


class ThroughTests(unittest.TestCase):
    def test_a_record_after_what_was_shown_keeps_the_chat_unread(self):
        import os
        import tempfile
        from unittest import mock

        import harness  # noqa: F401  (a checkout's packages on the import path)

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {"HARNESS_HOME": folder, "HARNESS_DATA": folder}):
            from harness_agent.places.chats import Chats
            from harness_agent.memory.state import Identity

            chats = Chats(Identity("default"))
            chats.ensure("c", kind="new", title="c")
            chats.record("c", "reply", text="shown")
            shown = chats._seq["c"]
            chats.record("c", "error", text="not shown yet")
            chats.opened("c", through=shown)
            self.assertTrue(chats.meta("c").get("unread"), "the error written after it stays new")
            chats.opened("c", through=chats._seq["c"])
            self.assertFalse(chats.meta("c").get("unread"))


if __name__ == "__main__":
    unittest.main()


class RestartTests(unittest.TestCase):
    def test_after_a_restart_a_newer_record_still_keeps_it_unread(self):
        import os
        import tempfile
        from unittest import mock

        import harness  # noqa: F401  (a checkout's packages on the import path)

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {"HARNESS_HOME": folder, "HARNESS_DATA": folder}):
            from harness_agent.places.chats import Chats
            from harness_agent.memory.state import Identity

            chats = Chats(Identity("default"))
            chats.ensure("c", kind="new", title="c")
            chats.record("c", "reply", text="shown")
            shown = chats._seq["c"]
            chats.record("c", "error", text="not shown yet")
            restarted = Chats(Identity("default"))
            restarted.opened("c", through=shown)
            self.assertTrue(restarted.meta("c").get("unread"))

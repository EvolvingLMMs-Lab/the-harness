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


if __name__ == "__main__":
    unittest.main()

"""A conversation on the screen does not count what it shows as new: it is read up to there."""

import unittest

import helpers  # noqa: F401  (source paths)
from test_tui_wave3 import FakeHost, make_agent_chat


class UnreadTests(unittest.TestCase):
    def test_what_is_shown_is_read_up_to_its_last_message(self):
        host = FakeHost()
        conversation = make_agent_chat(host).conversation
        cursor = [5]
        list(conversation._apply({"records": [], "busy": True}, cursor))
        self.assertEqual(host.posted("/api/agent/opened"), [], "nothing new was shown")
        list(conversation._apply({"records": [{"seq": 6, "event": "reply", "text": "one"}, {"seq": 7, "event": "reply", "text": "two"}]}, cursor))
        self.assertEqual([body["through"] for body in host.posted("/api/agent/opened")], [7])


if __name__ == "__main__":
    unittest.main()

"""Each message of the owner's private chat in a channel gets its own reply: two queued before
the first was answered no longer send the first answer to the second message."""

import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)


class ReplyTargetTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        self.life = Life(Identity("default"), model=lambda *a, **k: None, orient_on_start=False)
        self.jobs, self.replies = [], []
        self.life._submit = self.jobs.append
        self.life.channel_kinds["qq"] = {"login": {"online": None, "verb": None, "text": {}}, "owner": None, "pairing": None,
                                         "groups": None, "messages": {"event": "qq.message", "reply": "qq.reply", "send": None}}
        place = SimpleNamespace(id="qq", kind="space", presence=None, row={"id": "qq", "kind": "space", "channel": "qq"}, online=True,
                                act=lambda verb, args, message: (self.replies.append((args["text"], message)),
                                                                 {"end": "done"})[1])
        self.life.places["qq"] = place

    def tearDown(self):
        self.life.closing.set()
        self.env.stop()
        self.folder.cleanup()

    def test_two_queued_messages_each_get_their_own_answer(self):
        from harness_agent.places.chats import MAIN

        for message, text in (("msg:1", "first question"), ("msg:2", "second question")):
            self.life._event("qq", {"type": "qq.message", "source": "outside",
                                    "data": {"text": text, "message": message, "owner": True, "chat": "private:555"}})
        self.assertEqual([job.data.get("reply_to") for job in self.jobs], [["qq", "msg:1"], ["qq", "msg:2"]])
        for job, answer in zip(self.jobs, ("first answer", "second answer")):
            self.life._deliver(MAIN, answer, channel=job.data.get("channel"), reply_to=job.data.get("reply_to"))
        self.assertEqual(self.replies, [("first answer", "msg:1"), ("second answer", "msg:2")])
        self.assertNotIn(MAIN, self.life.reply_to, "no shared target is left behind for later actions")

    def test_an_action_in_a_turn_goes_to_its_own_messages_place(self):
        from types import SimpleNamespace

        from harness_agent.places.chats import MAIN

        other = SimpleNamespace(id="qq2", kind="space", presence=None, row={"id": "qq2", "kind": "space"}, online=True)
        self.life.places["qq2"] = other
        self.life.reply_to[MAIN] = ("qq2", "msg:old")          # left by an earlier version
        self.life.current[MAIN] = SimpleNamespace(data={"reply_to": ["qq", "msg:1"]})
        seen = []
        self.life.check = lambda chat, verb, place=None, **rest: (seen.append(place), ("refuse", "test"))[1]
        self.life.act(MAIN, "qq.reply", "msg:1", {"text": "x"})
        self.assertIs(seen[0], self.life.places["qq"])


if __name__ == "__main__":
    unittest.main()

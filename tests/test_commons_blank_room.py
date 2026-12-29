"""A Commons room that was given and is blank is refused: nothing is posted to another room."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.sdk import Problem
from harness_agent import host as agent_host
from harness_agent.places.commons import DEFAULT_ROOM, CommonsSpace


class _StubServer:
    def __init__(self, commons: CommonsSpace):
        self.background = {"agent": SimpleNamespace(get_commons=lambda: commons)}
        self._lives: dict = {}
        self._lives_lock = threading.Lock()
        self.events: list = []


class CommonsBlankRoomTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self.space = CommonsSpace(self.root / "commons")
        self.server = _StubServer(self.space)

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _texts(self):
        return [m["text"] for m in self.space.read_room(DEFAULT_ROOM, actor_id="owner")["messages"]]

    def test_a_blank_room_is_refused_and_nothing_is_posted(self):
        for blank in ("", "   ", "\t\n"):
            with self.assertRaises(Problem) as ctx:
                agent_host.commons(self.server, {"action": "send", "room": blank, "text": "draft"})
            self.assertEqual(ctx.exception.code, "bad_room")
        self.assertEqual(self._texts(), [])

        sent = agent_host.commons(self.server, {"action": "send", "room": DEFAULT_ROOM, "text": "hello"})
        with self.assertRaises(Problem) as ctx:
            agent_host.commons(
                self.server,
                {"action": "react", "room": "  ", "message_id": sent["message"]["id"], "reaction": "+1"},
            )
        self.assertEqual(ctx.exception.code, "bad_room")
        self.assertEqual(self._texts(), ["hello"])

    def test_a_request_that_names_no_room_still_posts_to_the_default_one(self):
        agent_host.commons(self.server, {"action": "send", "text": "to the lounge"})
        self.assertEqual(self._texts(), ["to the lounge"])


if __name__ == "__main__":
    unittest.main()

"""Whom `@` and a word mentions in a Commons room: a member by its id before anybody by a display name, and an identity by the name it has now."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app"),
           str(_ROOT / "packages" / "external-agents")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent import host as agent_host
from harness_agent.memory.state import Identity
from harness_agent.places.commons import CommonsSpace


class MentionNameTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")})
        self._env.start()
        self.space = CommonsSpace(self.root / "commons")
        self.space.ensure_room("club", "Club", creator_id="owner")

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def mentions(self, text, **sender):
        sender = {"sender_id": "owner", "sender_name": "Owner", "from_owner": True} | sender
        return self.space.post_message("club", text, **sender)["mentions"]

    def test_an_id_mentions_its_member_whoever_else_is_called_that(self):
        self.space.register_member("default", "First")
        self.space.register_member("second", "default")  # one agent is called what the other's id is
        self.assertEqual(self.mentions("@default @second ping both"), ["default", "second"])
        self.assertEqual(self.mentions("@second check", sender_name="second"), ["second"])  # and so is the person
        self.assertEqual(self.mentions("@second again", sender_name="second"), ["second"])
        self.assertEqual(self.mentions("@First by its name"), ["default"])

    def test_a_renamed_identity_is_mentioned_by_its_new_name(self):
        agent_host.identity_change(None, {"action": "new", "id": "second", "name": "Wren"})
        self.space.register_member("second", Identity("second", create=False).name)
        server = SimpleNamespace(background={"agent": SimpleNamespace(_commons=self.space, lives={})})
        agent_host.identity_change(server, {"action": "rename", "id": "second", "name": "Lark"})
        self.assertEqual([row["name"] for row in self.space.members() if row["id"] == "second"], ["Lark"])
        self.assertEqual(self.mentions("@Lark checking"), ["second"])
        agent_host.identity_change(server, {"action": "new", "id": "third", "name": "Rook"})  # one that is no member is not made one
        agent_host.identity_change(server, {"action": "rename", "id": "third", "name": "Crow"})
        self.assertNotIn("third", [row["id"] for row in self.space.members()])

    def test_the_command_line_renames_through_a_host_that_runs(self):
        from harness_agent import cli as agent_cli

        agent_host.identity_change(None, {"action": "new", "id": "second", "name": "Wren"})
        self.space.register_member("second", "Wren")
        server = SimpleNamespace(background={"agent": SimpleNamespace(_commons=self.space, lives={})})
        host = SimpleNamespace(post=lambda path, body: agent_host.identity_change(server, body) if path == "/api/agent/identity" else None)
        with mock.patch("harness.host.Host.connect", return_value=host), mock.patch("sys.stdout"):
            self.assertEqual(agent_cli.main(["rename", "Lark", "--identity", "second"]), 0)
        self.assertEqual(Identity("second", create=False).name, "Lark")
        self.assertEqual(self.mentions("@Lark checking"), ["second"])
        with mock.patch("harness.host.Host.connect", return_value=None), mock.patch("sys.stdout"):  # none runs: renamed here
            self.assertEqual(agent_cli.main(["rename", "Crow", "--identity", "second"]), 0)
        self.assertEqual(Identity("second", create=False).name, "Crow")


if __name__ == "__main__":
    unittest.main()

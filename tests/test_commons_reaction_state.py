"""One current reaction per sender, token and message, including legacy logs."""
import json
import tempfile
import unittest
from pathlib import Path

from harness_agent.places.commons import CommonsSpace


class ReactionStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.space = CommonsSpace(self.root)
        self.log = self.root / "rooms" / "lounge.jsonl"
        self.msg = self.space.post_message("lounge", "topic", sender_id="a", sender_name="A")
        self.key = dict(message_id=self.msg["id"], sender_id="a", sender_name="A")

    def legacy(self):
        row = dict(record="reaction", message_id=self.msg["id"], room="lounge", reaction="tap",
                   sender="a", name="A", time=5)
        rows = [row] * 562 + [
            dict(row, name="new"), dict(row, name="older", time=2),
            dict(row, name="unknown", time=None), dict(row, name="latest"),
            dict(row, sender="b", name="latest"),
        ]
        with self.log.open("a", encoding="utf-8") as out:
            for r in rows:
                out.write(json.dumps(r) + "\n")

    def test_legacy_adds_fold_by_identity_on_startup_and_resync(self):
        self.legacy()
        before = self.log.read_bytes()
        for space in (CommonsSpace(self.root), self.space):
            result = space.read_room(limit=1)["messages"]
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["reactions"], [
                dict(sender="a", name="latest", reaction="tap", time=5),
                dict(sender="b", name="latest", reaction="tap", time=5),
            ])
            self.assertEqual(space.read_room()["messages"], result)
        self.assertEqual(self.log.read_bytes(), before)

    def test_inline_reactions_and_page_boundaries(self):
        tap = dict(sender="a", name="A", reaction="tap", time=None)
        inline = {**self.msg, "reactions": [tap, tap, dict(tap, reaction="ok")]}
        self.log.write_text(json.dumps(inline) + "\n", encoding="utf-8")
        space = CommonsSpace(self.root)
        later = space.post_message("lounge", "stop", sender_id="b", sender_name="B")
        self.assertEqual(len(space.read_room()["messages"][0]["reactions"]), 2)
        self.assertEqual(space.read_room(after_seq=self.msg["seq"])["messages"], [later])

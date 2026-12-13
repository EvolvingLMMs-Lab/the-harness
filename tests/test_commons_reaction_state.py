"""One current reaction per sender, token and message, including legacy logs."""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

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

    def test_concurrent_legacy_adds_write_and_emit_only_once(self):
        spaces = [self.space, CommonsSpace(self.root)]
        events = []
        for space in spaces:
            space._emit_asp = lambda kind, data, **kw: events.append((kind, data))

        def add(i):
            return spaces[i % 2].add_reaction("lounge", "tap", **self.key)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(add, range(24)))
        self.assertEqual(len(events), 1)
        self.assertEqual(len(self.log.read_text().splitlines()), 2)
        self.assertEqual(sum(r["changed"] for r in results), 1)
        for space in spaces:
            self.assertEqual(len(space.read_room()["messages"][0]["reactions"]), 1)

    def test_remove_clears_all_legacy_adds_by_one_sender_and_rejects_delayed_retries(self):
        self.legacy()
        with mock.patch.object(self.space, "_emit_asp") as emit:
            remove = dict(**self.key, active=False, expected_reaction_rev=0)
            self.assertTrue(self.space.set_reaction("lounge", "tap", **remove)["changed"])
            self.assertFalse(self.space.set_reaction("lounge", "tap", **remove)["changed"])
            emit.assert_called_once()
            self.assertIs(emit.call_args.args[1]["active"], False)
        reopened = CommonsSpace(self.root)
        row = reopened.read_room()["messages"][0]
        self.assertEqual([r["sender"] for r in row["reactions"]], ["b"])
        self.assertEqual(row["reaction_rev"], 1)
        with self.assertRaisesRegex(ValueError, "stale"):
            reopened.set_reaction("lounge", "tap", active=True, expected_reaction_rev=0, **self.key)
        restored = reopened.set_reaction("lounge", "tap", active=True, expected_reaction_rev=1, **self.key)
        self.assertEqual(restored["reaction_rev"], 2)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.space.set_reaction("lounge", "tap", **remove)
        self.assertEqual(len(self.space.read_room()["messages"][0]["reactions"]), 2)

    def test_message_token_and_room_are_independent_and_rewrite_keeps_revision(self):
        self.space.add_reaction("lounge", "tap", **self.key)
        self.space.add_reaction("lounge", "ok", **self.key)
        for room in ("lounge", "other"):
            self.space.ensure_room(room)
            m = self.space.post_message(room, "more", sender_id="a", sender_name="A")
            self.space.add_reaction(room, "tap", sender_id="a", sender_name="A", target_seq=m["seq"])
        self.space.set_reaction("lounge", "tap", active=False, **self.key)
        one, two = self.space.read_room()["messages"]
        self.assertEqual([r["reaction"] for r in one["reactions"]], ["ok"])
        self.assertEqual(len(two["reactions"]), 1)
        self.assertEqual(len(self.space.read_room("other")["messages"][0]["reactions"]), 1)
        self.space.delete_message("lounge", two["id"])
        self.assertEqual(CommonsSpace(self.root).read_room()["messages"], [one])

    def test_invalid_or_failed_write_does_not_publish(self):
        with mock.patch.object(self.space, "_emit_asp") as emit:
            for params in (dict(active="false"), dict(active=True, expected_reaction_rev=-1)):
                with self.assertRaises(ValueError):
                    self.space.set_reaction("lounge", "tap", **self.key, **params)
            with mock.patch.object(self.space, "_append_room_row", side_effect=OSError("write failed")):
                with self.assertRaises(OSError):
                    self.space.add_reaction("lounge", "tap", **self.key)
            self.assertEqual(self.space.read_room()["messages"][0]["reactions"], [])
            emit.assert_not_called()

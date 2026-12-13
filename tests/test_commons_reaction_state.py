"""One current reaction per sender, token and message, including legacy logs."""
import asyncio
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from harness.sdk import Problem
from harness_agent import host
from harness_agent.memory.state import Identity
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life
from test_commons_room_and_message_mgmt import _StubServer


class ReactionStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(mock.patch.dict(os.environ, {"HARNESS_HOME": tmp.name, "HARNESS_DATA": tmp.name}))
        self.space = CommonsSpace(self.root)
        self.addCleanup(self.space.close)
        self.log = self.root / "rooms" / "lounge.jsonl"
        self.msg = self.space.post_message("lounge", "topic", sender_id="a", sender_name="A")
        self.key = dict(message_id=self.msg["id"], sender_id="a", sender_name="A")

    def test_lost_ack_retry_and_late_replay_through_owner_endpoint(self):
        server = _StubServer(self.space)
        def read():
            return host.commons(server, {"room": "lounge"})["messages"][0]
        req = dict(action="react", room="lounge", reaction="tap", message_id=self.msg["id"],
                   expected_reaction_rev=read()["reaction_rev"])
        with mock.patch.object(self.space, "_emit_asp") as emit:
            host.commons(server, req)  # simulate lost acknowledgement
            retry = host.commons(server, req)["reaction"]
            self.assertEqual((retry["active"], retry["changed"], retry["reaction_rev"]), (True, False, 1))
            host.commons(server, dict(req, active=False, expected_reaction_rev=1))
            self.assertEqual(emit.call_count, 2)
        self.space.close()
        reopened = CommonsSpace(self.root)
        self.addCleanup(reopened.close)
        server = _StubServer(reopened)
        with mock.patch.object(reopened, "_emit_asp") as emit:
            with self.assertRaises(Problem):
                host.commons(server, req)
            self.assertEqual((read()["reaction_rev"], read()["reactions"]), (2, []))
            emit.assert_not_called()

    def test_protocol_uses_bound_actor_and_cannot_clear_a_peer(self):
        self.space.add_reaction("lounge", "tap", **self.key)
        self.space.bind_presence("p", "b", "B")
        ctx = SimpleNamespace(presence="p", args=dict(room="lounge", reaction="tap", **self.key))
        result = asyncio.run(self.space._verb_react(ctx))["result"]
        self.assertEqual(result["sender"], "b")
        ctx.args.update(active=False, expected_reaction_rev=result["reaction_rev"])
        asyncio.run(self.space._verb_react(ctx))
        self.assertEqual([r["sender"] for r in self.space.read_room()["messages"][0]["reactions"]], ["a"])

    def test_two_agent_paths_share_actor_and_relay_state(self):
        life = Life(Identity("actor"), orient_on_start=False)
        self.addCleanup(life.close)
        life.attach_commons(self.space, connect_place=False)
        chat = "place-commons-room-lounge"
        life.chats.ensure(chat, kind="place", title="Lounge", place="commons", thing="room:lounge")
        req = dict(room="lounge", op="react", message_id=self.msg["id"], reaction="ok")
        self.assertIn("error", life.commons_action("main", req))
        self.assertIn("error", life.react_message("main", dict(req, active=False)))
        added = life.react_message(chat, req)
        self.assertTrue(added["active"])
        self.assertFalse(life.commons_action(chat, req)["reaction"]["changed"])
        removed = life.commons_action(chat, dict(req, active=False, expected_reaction_rev=added["reaction_rev"]))
        self.assertFalse(removed["reaction"]["active"])
        self.assertEqual(self.space.read_room()["messages"][0]["reactions"], [])
        def pending():
            return life.chats.agent_relay_state(chat, identity_id="actor")["new_after_me"]
        life.chats.record(chat, "event", kind="commons.message", data=self.msg)
        event = dict(req, sender="actor")
        for active, count in ((True, 0), (False, 1)):
            life.chats.record(chat, "event", kind="commons.reaction", data=dict(event, active=active))
            self.assertEqual(pending(), count)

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

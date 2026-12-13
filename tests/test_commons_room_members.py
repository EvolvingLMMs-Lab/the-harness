"""Room membership, join boundaries and per-recipient Commons delivery."""
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from harness_agent.places.commons import CommonsSpace


class RoomMembersTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(mock.patch.dict(os.environ, {"HARNESS_HOME": tmp.name, "HARNESS_DATA": tmp.name}))
        self.space = self.reopen()

    def reopen(self):
        space = CommonsSpace(self.root / "commons", clock=lambda: 100.0)
        self.addCleanup(space.close)
        for uid in ("first", "late", "other"):
            space.register_member(uid, uid.title())
        return space

    def create(self):
        return self.space.create_member_room("Notes", ["first"])["id"]

    def post(self, room, text, **opts):
        return self.space.post_message(room, text, sender_id="first", sender_name="First", **opts)

    def test_selection_is_explicit_and_public_rooms_stay_public(self):
        self.space.ensure_room("open")
        for invalid in ([], None, "first", [""], ["first", "missing"], ["owner"]):
            with self.assertRaises(ValueError):
                self.space.create_member_room("Notes", invalid)
        room = self.create()
        self.assertEqual({r["id"] for r in self.space.list_rooms()}, {"open", "lounge"})
        self.assertEqual(self.space.read_room(room, viewer="owner")["room"]["member_ids"], ["first"])
        self.assertEqual(self.space.read_room(room, viewer="first")["messages"], [])
        with self.assertRaises(ValueError):
            self.space.invite_members("open", ["late"])
        with self.assertRaises(ValueError):
            self.space.read_room(room, viewer="other")
        with self.assertRaises(ValueError):
            self.space.ensure_room("Notes")

    def test_first_join_at_same_timestamp_survives_retries_reopen_and_deleted_tail(self):
        room = self.create()
        old = self.post(room, "old draft")
        deleted = self.post(room, "deleted")
        self.space.delete_message(room, deleted["id"])
        self.assertEqual(self.space.invite_members(room, ["first", "late", "late"])["added"], ["late"])
        new = self.post(room, "new reply", reply_to=old["id"])
        self.assertGreater(new["seq"], deleted["seq"])
        self.assertEqual(self.space.invite_members(room, ["late", "first"])["added"], [])
        for space in (self.space, self.reopen()):
            self.assertEqual(len(space.read_room(room, viewer="first")["messages"]), 2)
            page = space.read_room(room, viewer="late")
            self.assertEqual([m["id"] for m in page["messages"]], [new["id"]])
            self.assertNotIn("old draft", json.dumps(page))
            self.assertNotIn("reply_to", page["messages"][0])
            self.assertEqual(space.read_room(room, viewer="first")["messages"][1]["reply_preview"]["id"], old["id"])
            self.assertEqual(space.read_room(room, viewer="late", after_seq=new["seq"])["messages"], [])
            listing = next(r for r in space.list_rooms(viewer="late") if r["id"] == room)
            self.assertEqual(listing["message_count"], 1)
            self.assertNotIn(room, str(space.list_rooms(viewer="other")))

    def test_parallel_invites_do_not_overwrite_each_other_or_initial_zero(self):
        room = self.create()
        self.post(room, "first")
        other = self.reopen()
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(s.invite_members, room, [uid]) for s, uid in
                    [(self.space, "late"), (other, "other")]]
            for job in jobs:
                self.assertEqual(len(job.result()["added"]), 1)
        space = self.reopen()
        for uid in ("late", "other"):
            self.assertEqual(space.read_room(room, viewer=uid)["messages"], [])
        self.assertEqual(len(space.read_room(room, viewer="first")["messages"]), 1)

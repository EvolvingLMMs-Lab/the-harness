"""Room membership, join boundaries and per-recipient Commons delivery."""
import asyncio
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from harness_agent.places.commons import CommonsSpace
from agent_space.space import Refused
from harness_agent.memory.state import Identity
from harness_agent.runtime.life import Life
from harness_agent import host
from harness.sdk import Problem
from test_commons_room_and_message_mgmt import _StubServer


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
            self.space.members(room=room, viewer="other")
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

    def test_old_targets_are_indistinguishable_from_missing_and_have_no_side_effects(self):
        room = self.create()
        old = self.post(room, "old draft", idempotency_key="hidden")
        self.space.invite_members(room, ["late"])
        self.post(room, "hello")
        sender = dict(sender_id="late", sender_name="Late")
        log = self.space.rooms_dir / f"{room}.jsonl"
        before = log.read_bytes()
        for operation in (
            lambda mid: self.space.post_message(room, "bad", reply_to=mid, **sender),
            lambda mid: self.space.add_reaction(room, "x", message_id=mid, **sender),
        ):
            errors = []
            for mid in (old["id"], "missing"):
                with self.assertRaises(ValueError) as err:
                    operation(mid)
                errors.append(str(err.exception))
            self.assertEqual(*errors)
        with self.assertRaises(ValueError):
            self.space.add_reaction(room, "x", target_seq=old["seq"], **sender)
        with self.assertRaises(ValueError):
            self.space.post_message(room, "bad", idempotency_key="hidden", **sender)
        self.assertIsNone(self.space.get_message(old["id"], viewer="late"))
        self.assertIsNone(self.space.find_by_idempotency_key(room, "hidden", viewer="late"))
        self.assertEqual(log.read_bytes(), before)
        with self.assertRaises(ValueError):
            self.space.post_message(room, "bad", sender_id="other", sender_name="Other")
        self.assertEqual(self.space.room_relay_state(room, identity_id="late")["new_after_me"], 1)

    def test_callbacks_run_unlocked_and_deletion_cannot_fall_back_to_a_public_event(self):
        def check_unlocked(event):
            with ThreadPoolExecutor(max_workers=1) as pool:
                lock = self.space._lock
                acquired = pool.submit(lock.acquire, True, 0.5).result()
                self.assertTrue(acquired, event["type"])
                pool.submit(lock.release).result()
            seen.append(event["type"])

        seen = []
        self.space.listen_member("first", check_unlocked)
        loop = mock.Mock()
        loop.is_closed.return_value = False
        loop.call_soon_threadsafe.side_effect = lambda cb: cb()
        with mock.patch.object(self.space, "_loop", loop), mock.patch.object(self.space.space, "emit") as emit:
            room = self.create()
            msg = self.post(room, "one")
            self.space.add_reaction(room, "x", message_id=msg["id"], sender_id="first", sender_name="First")
            self.space.delete_room(room)
            self.assertEqual(seen, ["commons.message", "commons.reaction", "commons.room_deleted"])
            self.space._emit_asp("commons.message", msg)
            room = self.create()
            self.space._member_path(room).unlink()
            self.space.delete_room(room)
            self.assertEqual(len(seen), 3)
            emit.assert_not_called()

    def test_selected_delivery_never_broadcasts_or_replays_old_references(self):
        inbox = {uid: [] for uid in ("first", "late", "other")}
        for uid in inbox:
            self.space.listen_member(uid, inbox[uid].append)
        loop = mock.Mock()
        loop.is_closed.return_value = False
        loop.call_soon_threadsafe.side_effect = lambda cb: cb()
        with mock.patch.object(self.space, "_loop", loop), mock.patch.object(self.space.space, "emit") as emit:
            room = self.create()
            old = self.post(room, "old draft")
            self.space.invite_members(room, ["late"])
            self.space.invite_members(room, ["first", "late"])
            self.space.add_reaction(room, "ok", message_id=old["id"], sender_id="first", sender_name="First")
            self.post(room, "new", reply_to=old["id"])
            self.space.delete_message(room, old["id"])
            self.assertEqual([e["type"] for e in inbox["late"]], ["commons.message"])
            self.assertNotIn(old["id"], json.dumps(inbox["late"]))
            self.assertNotIn("old draft", json.dumps(inbox["late"]))
            self.assertIn("old draft", json.dumps(inbox["first"]))
            self.assertEqual(inbox["other"], [])
            emit.assert_not_called()
            self.post("lounge", "public")
            emit.assert_called_once()

    def test_local_inbox_only_wakes_admitted_identities_even_for_mentions(self):
        from test_autonomy_phase3_4_commons_feeds_showcase import _StubChat, _wait_for

        self.space.start()
        bots = {}
        room = self.create()
        for uid in ("late", "other"):
            bot = bots[uid] = _StubChat(["<done>quiet</done>"])
            life = Life(Identity(uid), model=lambda *a, bot=bot, **kw: bot, orient_on_start=False)
            self.addCleanup(life.close)
            life.start()
            life.attach_commons(self.space)
            _wait_for(lambda: life.places["commons"].online)
        old = self.post(room, "prejoin-222 @late @other")
        self.space.invite_members(room, ["late"])
        self.post(room, "after-333 @late @other", reply_to=old["id"])
        _wait_for(lambda: bool(bots["late"].calls))
        self.assertIn("after-333", str(bots["late"].calls))
        self.assertNotIn("prejoin-222", str(bots["late"].calls))
        self.assertFalse(bots["other"].calls)
        with self.assertRaises(ValueError):
            self.space.set_room_presence(room, "other", "Other", "bad")

    def test_shared_protocol_cannot_use_caller_provided_identity_for_restricted_rooms(self):
        room = self.create()
        old = self.post(room, "old draft")
        ctx = SimpleNamespace(presence="unbound", args={
            "room": room, "sender_id": "first", "message_id": old["id"], "reaction": "ok", "text": "bad",
        })
        for method in (self.space._verb_read, self.space._verb_send, self.space._verb_react):
            with self.assertRaises(Refused):
                asyncio.run(method(ctx))
        self.assertNotIn(room, str(self.space._observe(ctx)))
        self.assertNotIn(room, str(asyncio.run(self.space._verb_list_rooms(ctx))))
        self.assertEqual(self.space.read_room(room, viewer="first")["messages"], [old])

    def test_owner_host_selects_members_and_keeps_invalid_requests_closed(self):
        server = _StubServer(self.space)
        create = dict(action="create_room", room="Notes")
        for bad in (None, [], ["missing"]):
            with self.assertRaises(Problem):
                host.commons(server, dict(create, member_ids=bad))
        room = host.commons(server, dict(create, member_ids=["first"]))["room"]["id"]
        self.post(room, "before")
        result = host.commons(server, dict(action="invite_members", room=room, member_ids=["late"]))
        self.assertEqual(result["added"], ["late"])
        data = host.commons(server, dict(room=room))
        self.assertEqual(data["messages"][0]["text"], "before")
        self.assertIn("other", {m["id"] for m in data["available_members"]})
        self.assertNotIn("other", {m["id"] for m in data["members"]})
        self.assertNotIn("restricted", host.commons(server, dict(create, room="Open"))["room"])

    def test_identity_views_history_search_and_shared_context_follow_join_boundary(self):
        room = self.create()
        chat = f"place-commons-room-{room}"
        lives = {}
        for uid in ("first", "late", "other"):
            life = Life(Identity(uid), orient_on_start=False)
            self.addCleanup(life.close)
            life.attach_commons(self.space, connect_place=False)
            life.paused = True
            # Run normal event processing synchronously instead of starting workers.
            life.tell = life._event
            lives[uid] = life
        old = self.space.post_message(room, "hidden-123", from_owner=True, sender_id="owner", sender_name="Owner")
        self.space.invite_members(room, ["late"])
        self.post(room, "visible-456", reply_to=old["id"])
        req = dict(op="read", room=room, viewer="first")
        first, late, other = lives.values()
        self.assertIn("error", other.commons_action("main", req))
        self.assertNotIn(room, str(other.commons_action("main", {"op": "rooms"})))
        self.assertIn("hidden-123", str(first.commons_action("main", req)))
        self.assertNotIn("hidden-123", str(late.commons_action("main", req)))
        self.assertEqual(late.commons_action("main", req)["messages"][0]["text"], "visible-456")
        self.assertIsNone(late._verify_commons_owner_message(chat, old["id"]))
        self.assertIsNotNone(first._verify_commons_owner_message(chat, old["id"]))
        self.assertFalse(other.chats.search_history("visible-456"))
        self.assertFalse(late.chats.search_history("hidden-123"))
        self.assertTrue(late.chats.search_history("visible-456"))
        self.assertNotIn("hidden-123", str(host._merge_commons_room_history(late, chat, [])))
        self.assertNotIn("hidden-123", str(late.waiting))
        self.assertNotIn(room, str(other.waiting))
        late.chats.ensure("public", kind="place", title="Public", place="commons", thing="room:lounge")
        self.assertIn("error", late.commons_action("public", req))
        status = dict(op="set_presence", room=room, text="room-status-789")
        self.assertIn("error", late.commons_action("public", status))
        self.assertIn("error", other.commons_action("main", status))
        self.assertTrue(late.commons_action(chat, status)["ok"])
        self.assertIn("room-status-789", str(self.space.read_room(room, viewer="first")["members"]))
        self.assertNotIn("room-status-789", str(self.space.members()))
        self.assertNotIn("room-status-789", str(late.identity.presence()))
        self.assertIn("error", late.commons_action("main", {**req, "op": "invite_members", "member_ids": ["other"]}))
        self.assertIn("error", late.commons_action("main", {"op": "create_room", "room": "bad", "member_ids": []}))
        records = [json.loads(line) for line in first.experience.path.read_text().splitlines()]
        hidden = [e for e in records if "hidden-123" in str(e)]
        self.assertTrue(hidden)
        self.assertTrue(all(e["visibility"] == "private" for e in hidden))

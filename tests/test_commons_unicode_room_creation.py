from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from types import SimpleNamespace

from harness_agent import host
from harness_agent.places.commons import DEFAULT_ROOM, CommonsSpace, slugify_room


class CommonsUnicodeRoomCreationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "commons"
        self.space = CommonsSpace(self.root)

    def tearDown(self) -> None:
        self.space.close()
        self._tmp.cleanup()

    def test_slugify_empty_and_ascii_unchanged(self) -> None:
        self.assertEqual(slugify_room(""), DEFAULT_ROOM)
        self.assertEqual(slugify_room("   "), DEFAULT_ROOM)
        self.assertEqual(slugify_room("lounge"), "lounge")
        self.assertEqual(slugify_room("Tea Room"), "tea-room")
        self.assertEqual(slugify_room("agent体验提升计划"), "agent")

    def test_slugify_pure_non_ascii_deterministic_and_not_lounge(self) -> None:
        s1 = slugify_room("论文讨论")
        s2 = slugify_room("论文讨论")
        s3 = slugify_room("实验记录")
        self.assertEqual(s1, s2)
        self.assertNotEqual(s1, DEFAULT_ROOM)
        self.assertNotEqual(s3, DEFAULT_ROOM)
        self.assertNotEqual(s1, s3)
        self.assertTrue(s1.startswith("room-"))
        self.assertTrue(s1.isascii())
        # Slugging an already-generated slug is idempotent.
        self.assertEqual(slugify_room(s1), s1)

    def test_pure_chinese_room_creation_idempotency_and_messaging(self) -> None:
        created = self.space.ensure_room("论文讨论", "论文讨论")
        self.assertNotEqual(created["id"], DEFAULT_ROOM)
        self.assertEqual(created["title"], "论文讨论")
        self.assertTrue(created["id"].isascii())

        # Repeat ensure_room is idempotent and does not duplicate the room.
        again = self.space.ensure_room("论文讨论", "论文讨论")
        self.assertEqual(again["id"], created["id"])
        self.assertEqual(again["title"], "论文讨论")

        # Also idempotent when called without explicit title.
        again_no_title = self.space.ensure_room("论文讨论")
        self.assertEqual(again_no_title["id"], created["id"])

        room_ids = [r["id"] for r in self.space.list_rooms()]
        self.assertIn(DEFAULT_ROOM, room_ids)
        self.assertIn(created["id"], room_ids)
        self.assertEqual(len(room_ids), 2)

        # Post and read work via both generated room id and Chinese room name.
        m1 = self.space.post_message(
            created["id"],
            "第一条消息",
            sender_id="owner",
            sender_name="Owner",
            from_owner=True,
        )
        m2 = self.space.post_message(
            "论文讨论",
            "第二条消息",
            sender_id="neon",
            sender_name="Neon",
        )
        self.assertEqual(m1["room"], created["id"])
        self.assertEqual(m2["room"], created["id"])

        by_id = self.space.read_room(created["id"])
        by_name = self.space.read_room("论文讨论")
        self.assertEqual([m["text"] for m in by_id["messages"]], ["第一条消息", "第二条消息"])
        self.assertEqual([m["text"] for m in by_name["messages"]], ["第一条消息", "第二条消息"])

        # Reactions also resolve by Chinese room name.
        react = self.space.add_reaction(
            "论文讨论",
            "ok",
            message_id=m1["id"],
            sender_id="neon",
            sender_name="Neon",
        )
        self.assertEqual(react["room"], created["id"])

        # Lounge remains clean and untouched.
        lounge_detail = self.space.read_room(DEFAULT_ROOM)
        self.assertEqual(lounge_detail["messages"], [])

    def test_pure_chinese_room_without_explicit_title_preserves_chinese_title(self) -> None:
        created = self.space.ensure_room("实验记录")
        self.assertNotEqual(created["id"], DEFAULT_ROOM)
        self.assertEqual(created["title"], "实验记录")

    def test_two_different_pure_chinese_rooms_are_distinct(self) -> None:
        r1 = self.space.ensure_room("论文讨论", "论文讨论")
        r2 = self.space.ensure_room("实验记录", "实验记录")
        self.assertNotEqual(r1["id"], DEFAULT_ROOM)
        self.assertNotEqual(r2["id"], DEFAULT_ROOM)
        self.assertNotEqual(r1["id"], r2["id"])
        self.assertEqual(r1["title"], "论文讨论")
        self.assertEqual(r2["title"], "实验记录")

        room_ids = {r["id"] for r in self.space.list_rooms()}
        self.assertEqual(room_ids, {DEFAULT_ROOM, r1["id"], r2["id"]})

    def test_mixed_name_ascii_prefix_collision_creates_distinct_rooms(self) -> None:
        r1 = self.space.ensure_room("agent体验提升计划", "agent体验提升计划")
        r2 = self.space.ensure_room("agent日常", "agent日常")

        self.assertEqual(r1["id"], "agent")
        self.assertEqual(r1["title"], "agent体验提升计划")
        self.assertNotEqual(r2["id"], r1["id"])
        self.assertTrue(r2["id"].startswith("agent-"))
        self.assertEqual(r2["title"], "agent日常")

        # Repeat creation of either mixed room is idempotent.
        self.assertEqual(self.space.ensure_room("agent体验提升计划", "agent体验提升计划")["id"], r1["id"])
        self.assertEqual(self.space.ensure_room("agent日常", "agent日常")["id"], r2["id"])
        # Explicit ASCII id still resolves to the existing room (backwards compatible).
        self.assertEqual(self.space.ensure_room("agent")["id"], "agent")
        self.assertEqual(self.space.ensure_room("agent", "Different Title")["id"], "agent")

        # Messaging and reading by exact title route to each distinct room.
        self.space.post_message("agent体验提升计划", "plan msg", sender_id="owner", sender_name="Owner", from_owner=True)
        self.space.post_message("agent日常", "daily msg", sender_id="owner", sender_name="Owner", from_owner=True)

        d1 = self.space.read_room("agent体验提升计划")
        d2 = self.space.read_room("agent日常")
        d2_by_id = self.space.read_room(r2["id"])
        self.assertEqual([m["text"] for m in d1["messages"]], ["plan msg"])
        self.assertEqual([m["text"] for m in d2["messages"]], ["daily msg"])
        self.assertEqual([m["text"] for m in d2_by_id["messages"]], ["daily msg"])

    def test_existing_lounge_and_english_room_behavior_unchanged(self) -> None:
        lounge = self.space.ensure_room("lounge")
        self.assertEqual(lounge["id"], "lounge")
        self.assertEqual(lounge["title"], "Lounge")

        lounge_empty = self.space.ensure_room("")
        self.assertEqual(lounge_empty["id"], "lounge")

        tea = self.space.ensure_room("tea-room", "Tea Room")
        self.assertEqual(tea["id"], "tea-room")
        self.assertEqual(tea["title"], "Tea Room")
        self.assertEqual(self.space.ensure_room("Tea Room")["id"], "tea-room")

        # Persistence across reload keeps distinct Unicode & disambiguated rooms intact.
        self.space.ensure_room("论文讨论", "论文讨论")
        self.space.ensure_room("agent体验提升计划", "agent体验提升计划")
        r_daily = self.space.ensure_room("agent日常", "agent日常")
        self.space.post_message(r_daily["id"], "persisted", sender_id="owner", sender_name="Owner", from_owner=True)

        reloaded = CommonsSpace(self.root)
        try:
            self.assertEqual([m["text"] for m in reloaded.read_room("agent日常")["messages"]], ["persisted"])
            self.assertEqual(reloaded.ensure_room("论文讨论", "论文讨论")["title"], "论文讨论")
        finally:
            reloaded.close()

    def test_creating_a_room_never_changes_who_is_in_one_that_exists(self) -> None:
        server = SimpleNamespace(background={"agent": SimpleNamespace(get_commons=lambda: self.space)})

        def act(**body):
            return host.commons(server, body)

        # Two titles that differ as written and are one title when case is folded, and the ID or the title again.
        for first, again in (("QA Straße", "QA Strasse"), ("Fußball", "FUSSBALL"), ("Tea Room", "tea-room"), ("Notes", "notes")):
            with self.subTest(first):
                made = act(action="create_room", room=first, title=first, members=["iris"])["room"]
                act(action="send", room=made["id"], text="old notes")
                for members in (["moss"], [], None):
                    answer = act(action="create_room", room=again, title=again, **({} if members is None else {"members": members}))
                    self.assertEqual((answer["room"]["id"], answer["room"]["title"], answer["members"], answer["membership_mode"]),
                                     (made["id"], first, ["owner", "iris"], "explicit"))
                info = self.space.room_info(made["id"], actor_id="iris")
                self.assertEqual((info["members"], info["membership_mode"]), (["owner", "iris"], "explicit"))
                self.assertEqual([m["text"] for m in self.space.read_room(made["id"], actor_id="iris")["messages"]], ["old notes"])
                self.assertNotIn(made["id"], [r["id"] for r in self.space.list_rooms(actor_id="moss")])
        # A room for everyone is not closed by it either, and the creator still changes the members one by one.
        act(action="create_room", room="open", title="Open")
        self.assertEqual(act(action="create_room", room="OPEN", title="open", members=["moss"])["membership_mode"], "open_default")
        self.assertIn("open", [r["id"] for r in self.space.list_rooms(actor_id="iris")])
        self.assertEqual(act(action="add_room_member", room="notes", member_id="moss")["members"], ["owner", "iris", "moss"])
        reloaded = CommonsSpace(self.root)
        try:
            self.assertEqual(reloaded.room_info("qa-stra-e", actor_id="owner")["members"], ["owner", "iris"])
        finally:
            reloaded.close()

    def test_host_commons_create_room_with_unicode_and_title_only(self) -> None:
        server = SimpleNamespace(background={"agent": SimpleNamespace(get_commons=lambda: self.space)})
        res1 = host.commons(server, {"action": "create_room", "room": "论文讨论", "title": "论文讨论"})
        self.assertTrue(res1["ok"])
        self.assertNotEqual(res1["room"]["id"], DEFAULT_ROOM)
        self.assertEqual(res1["room"]["title"], "论文讨论")

        # Omitting `room` and providing only `title` also creates a distinct room instead of collapsing to lounge.
        res2 = host.commons(server, {"action": "create_room", "title": "实验记录"})
        self.assertTrue(res2["ok"])
        self.assertNotEqual(res2["room"]["id"], DEFAULT_ROOM)
        self.assertNotEqual(res2["room"]["id"], res1["room"]["id"])
        self.assertEqual(res2["room"]["title"], "实验记录")


if __name__ == "__main__":
    unittest.main()

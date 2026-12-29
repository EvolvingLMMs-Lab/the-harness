"""Regression & contract tests for Commons room rename/delete and message delete
across CommonsSpace persistence, ASP events, and Host HTTP `/api/agent/commons`."""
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
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.sdk import Problem
from harness_agent import host as agent_host
from harness_agent.places.commons import CommonsAccessError, CommonsSpace, DEFAULT_ROOM


class _StubServer:
    def __init__(self, commons: CommonsSpace):
        self.background = {"agent": SimpleNamespace(get_commons=lambda: commons)}
        self._lives: dict = {}
        self._lives_lock = threading.Lock()
        self.events: list = []


class CommonsRoomAndMessageMgmtTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_01_rename_room_persists_emits_and_validates(self):
        space = CommonsSpace(self.root / "commons")
        space.ensure_room("design-lab", "Design Lab", creator_id="owner")
        emitted: list[tuple[str, dict]] = []
        space._emit_asp = lambda ev, data, source=None: emitted.append((ev, dict(data)))

        updated = space.rename_room("design-lab", "  Design Studio  ", actor_id="owner")
        self.assertEqual(updated["id"], "design-lab")
        self.assertEqual(updated["title"], "Design Studio")
        self.assertEqual(emitted[-1][0], "commons.room_renamed")
        self.assertEqual(emitted[-1][1]["room"], "design-lab")
        self.assertEqual(emitted[-1][1]["title"], "Design Studio")

        # Nobody created the default room, so nobody renames it
        with self.assertRaises(CommonsAccessError):
            space.rename_room(DEFAULT_ROOM, "Main Lounge", actor_id="owner")

        # Validation errors: empty, too long, missing room, invalid room name must not alias lounge
        with self.assertRaises(ValueError):
            space.rename_room("design-lab", "   ", actor_id="owner")
        with self.assertRaises(ValueError):
            space.rename_room("design-lab", "x" * 121, actor_id="owner")
        with self.assertRaises(ValueError):
            space.rename_room("missing-room", "New Name", actor_id="owner")
        with self.assertRaises(ValueError):
            space.rename_room("", "New Name", actor_id="owner")
        with self.assertRaises(ValueError):
            space.rename_room("###", "New Name", actor_id="owner")

        # Survives restart / reload from disk
        reloaded = CommonsSpace(self.root / "commons")
        by_id = {r["id"]: r for r in reloaded.list_rooms()}
        self.assertEqual(by_id["design-lab"]["title"], "Design Studio")
        self.assertEqual(by_id[DEFAULT_ROOM]["title"], "Lounge")

    def test_02_delete_room_removes_log_refuses_default_and_persists(self):
        space = CommonsSpace(self.root / "commons")
        space.ensure_room("temp-room", "Temp Room", creator_id="owner")
        space.post_message(
            "temp-room",
            "hello temp",
            sender_id="owner",
            sender_name="Owner",
            from_owner=True,
            idempotency_key="ik-temp-1",
        )
        log_path = space.rooms_dir / "temp-room.jsonl"
        self.assertTrue(log_path.is_file())

        emitted: list[tuple[str, dict]] = []
        space._emit_asp = lambda ev, data, source=None: emitted.append((ev, dict(data)))

        # Refuses default room and unknown rooms
        with self.assertRaisesRegex(ValueError, "cannot delete default room 'lounge'"):
            space.delete_room(DEFAULT_ROOM, actor_id="owner")
        with self.assertRaises(ValueError):
            space.delete_room("does-not-exist", actor_id="owner")
        with self.assertRaises(ValueError):
            space.delete_room("", actor_id="owner")
        with self.assertRaises(ValueError):
            space.delete_room("###", actor_id="owner")

        res = space.delete_room("temp-room", actor_id="owner")
        self.assertEqual(res["deleted"], "temp-room")
        self.assertNotIn("temp-room", [r["id"] for r in res["rooms"]])
        self.assertFalse(log_path.exists())
        self.assertIsNone(space.find_by_idempotency_key("temp-room", "ik-temp-1"))
        self.assertEqual(emitted[-1][0], "commons.room_deleted")
        self.assertEqual(emitted[-1][1]["room"], "temp-room")

        # Reloading from disk does not resurrect the deleted room
        reloaded = CommonsSpace(self.root / "commons")
        self.assertNotIn("temp-room", [r["id"] for r in reloaded.list_rooms()])

    def test_03_delete_message_rewrites_jsonl_preserves_other_reactions_and_drops_idem(self):
        space = CommonsSpace(self.root / "commons")
        space.ensure_room("notes", "Notes")
        m1 = space.post_message(
            "notes",
            "first message",
            sender_id="owner",
            sender_name="Owner",
            from_owner=True,
            idempotency_key="ik-1",
        )
        m2 = space.post_message(
            "notes",
            "second message to remove",
            sender_id="neon",
            sender_name="Neon",
            idempotency_key="ik-2",
        )
        m3 = space.post_message(
            "notes",
            "third message stays",
            sender_id="fable",
            sender_name="Fable",
            idempotency_key="ik-3",
        )
        space.add_reaction("notes", "👍", message_id=m1["id"], sender_id="neon", sender_name="Neon")
        space.add_reaction("notes", "🔥", message_id=m2["id"], sender_id="owner", sender_name="Owner")
        space.add_reaction("notes", "✨", message_id=m3["id"], sender_id="owner", sender_name="Owner")

        emitted: list[tuple[str, dict]] = []
        space._emit_asp = lambda ev, data, source=None: emitted.append((ev, dict(data)))

        with self.assertRaises(ValueError):
            space.delete_message("notes", "no-such-mid")
        with self.assertRaises(ValueError):
            space.delete_message("missing-room", m1["id"])
        with self.assertRaises(ValueError):
            space.delete_message("notes", "")

        res = space.delete_message("notes", m2["id"])
        self.assertEqual(res, {"deleted": m2["id"], "room": "notes"})
        self.assertEqual(emitted[-1][0], "commons.message_deleted")
        self.assertEqual(emitted[-1][1]["message_id"], m2["id"])

        # Idempotency entry for deleted message is dropped; surviving ones remain
        self.assertIsNone(space.find_by_idempotency_key("notes", "ik-2"))
        self.assertIsNotNone(space.find_by_idempotency_key("notes", "ik-1"))
        self.assertIsNotNone(space.find_by_idempotency_key("notes", "ik-3"))

        # Persisted reload keeps m1 & m3 with their reactions, excludes m2 and its reaction
        reloaded = CommonsSpace(self.root / "commons")
        detail = reloaded.read_room("notes", limit=20)
        ids = [m["id"] for m in detail["messages"]]
        self.assertEqual(ids, [m1["id"], m3["id"]])
        self.assertEqual([r["reaction"] for r in detail["messages"][0]["reactions"]], ["👍"])
        self.assertEqual([r["reaction"] for r in detail["messages"][1]["reactions"]], ["✨"])
        self.assertIsNone(reloaded.find_by_idempotency_key("notes", "ik-2"))

        # Deleting the newest (tail) message keeps seq strictly monotonic across restarts
        # so read cursors (after_seq / last_read_seq) never miss subsequent posts.
        reloaded.delete_message("notes", m3["id"])
        reloaded2 = CommonsSpace(self.root / "commons")
        m4 = reloaded2.post_message(
            "notes",
            "reused key message",
            sender_id="owner",
            sender_name="Owner",
            from_owner=True,
            idempotency_key="ik-2",
        )
        self.assertNotEqual(m4["id"], m2["id"])
        self.assertFalse(m4.get("deduplicated", False))
        self.assertGreater(int(m4["seq"]), int(m3["seq"]))
        self.assertEqual(
            [m["id"] for m in reloaded2.read_room("notes", after_seq=int(m3["seq"]))["messages"]],
            [m4["id"]],
        )

    def test_04_host_commons_endpoint_actions_and_problem_errors(self):
        space = CommonsSpace(self.root / "commons")
        server = _StubServer(space)

        created = agent_host.commons(server, {"action": "create_room", "room": "ops", "title": "Ops"})
        self.assertTrue(created["ok"])

        renamed = agent_host.commons(server, {"action": "rename_room", "room": "ops", "title": "Operations"})
        self.assertTrue(renamed["ok"])
        self.assertEqual(renamed["room"]["title"], "Operations")
        self.assertIn("Operations", [r["title"] for r in renamed["rooms"]])

        sent = agent_host.commons(server, {"action": "send", "room": "ops", "text": "status check"})
        mid = sent["message"]["id"]

        deleted_msg = agent_host.commons(server, {"action": "delete_message", "room": "ops", "message_id": mid})
        self.assertTrue(deleted_msg["ok"])
        self.assertEqual(deleted_msg["deleted"], mid)
        self.assertEqual(deleted_msg["room"], "ops")
        self.assertEqual(space.read_room("ops")["messages"], [])

        # Missing message -> Problem
        with self.assertRaises(Problem):
            agent_host.commons(server, {"action": "delete_message", "room": "ops", "message_id": mid})

        # Deleting default room -> Problem
        with self.assertRaises(Problem):
            agent_host.commons(server, {"action": "delete_room", "room": DEFAULT_ROOM})

        # Missing room on rename/delete -> Problem (must not silently target lounge)
        with self.assertRaises(Problem):
            agent_host.commons(server, {"action": "rename_room", "title": "Should Fail"})
        with self.assertRaises(Problem):
            agent_host.commons(server, {"action": "delete_room"})

        # Deleting non-default room -> ok
        deleted_room = agent_host.commons(server, {"action": "delete_room", "room": "ops"})
        self.assertTrue(deleted_room["ok"])
        self.assertEqual(deleted_room["deleted"], "ops")
        self.assertNotIn("ops", [r["id"] for r in deleted_room["rooms"]])

        # Unknown action hint advertises new actions
        with self.assertRaises(Problem) as ctx:
            agent_host.commons(server, {"action": "bogus_action"})
        hint = str(ctx.exception.fix)
        for name in ("rename_room", "delete_room", "delete_message"):
            self.assertIn(name, hint)

    def test_05_reading_a_room_that_does_not_exist_is_refused(self):
        space = CommonsSpace(self.root / "commons")
        server = _StubServer(space)
        agent_host.commons(server, {"action": "create_room", "room": "ops", "title": "Ops Desk"})
        agent_host.commons(server, {"action": "send", "room": DEFAULT_ROOM, "text": "lounge-only"})

        # A room that was named and is not there is never answered with another one.
        for missing in ("lougne", "opz"):
            with self.assertRaises(Problem) as ctx:
                agent_host.commons(server, {"room": missing})
            self.assertEqual(ctx.exception.code, "bad_room")
            self.assertIn(missing, str(ctx.exception))

        # No room named: the default one. A room by its id, its title or another case: that room.
        self.assertEqual(agent_host.commons(server, {})["room"]["id"], DEFAULT_ROOM)
        self.assertEqual(agent_host.commons(server, {"room": DEFAULT_ROOM})["messages"][-1]["text"], "lounge-only")
        for named in ("ops", "Ops Desk", "OPS"):
            found = agent_host.commons(server, {"room": named})
            self.assertEqual((found["room"]["id"], found["messages"]), ("ops", []))

        # A shared file is read whatever room the frontend has open.
        agent_host.commons(server, {"action": "write_file", "path": "note.md", "content": "hi"})
        self.assertEqual(agent_host.commons(server, {"room": "lougne", "path": "note.md"})["file"]["content"], "hi")


    def test_06_a_message_over_the_limit_is_refused_whole_and_never_cut(self):
        from harness_agent.places.commons import MESSAGE_MAX_LEN

        space = CommonsSpace(self.root / "commons")
        server = _StubServer(space)
        most = "x" * (MESSAGE_MAX_LEN - 3) + "END"
        sent = agent_host.commons(server, {"action": "send", "room": DEFAULT_ROOM, "text": f"  {most}\n"})
        self.assertEqual(sent["message"]["text"], most)  # the limit is of the text without the space around it

        for long in ("x" + most, "中" * (3 * MESSAGE_MAX_LEN) + "END"):
            with self.assertRaises(Problem) as ctx:
                agent_host.commons(server, {"action": "send", "room": DEFAULT_ROOM, "text": long})
            self.assertEqual(ctx.exception.code, "message_too_long")
            self.assertIn(f"{len(long)} characters", str(ctx.exception))
            self.assertIn(str(MESSAGE_MAX_LEN), str(ctx.exception))
            # The same for an agent or whoever else posts: there is one place that takes messages.
            with self.assertRaisesRegex(ValueError, f"{len(long)} characters"):
                space.post_message(DEFAULT_ROOM, long, sender_id="a", sender_name="A")
        self.assertEqual([m["text"] for m in space.read_room(DEFAULT_ROOM, actor_id="owner")["messages"]], [most])

    def test_07_a_room_title_over_the_limit_is_refused_whole_and_never_cut(self):
        space = CommonsSpace(self.root / "commons")
        server = _StubServer(space)
        most = "字" * 117 + "🇨🇳" + "1"
        made = agent_host.commons(server, {"action": "create_room", "room": "v1", "title": most})
        self.assertEqual((made["room"]["id"], made["room"]["title"]), ("v1", most))

        for room, title in (("v2", "v" + most), ("v3", "v" + "字" * 117 + "🇨🇳" + "2")):
            with self.assertRaises(Problem) as ctx:
                agent_host.commons(server, {"action": "create_room", "room": room, "title": title})
            self.assertEqual(ctx.exception.code, "bad_room")
            self.assertIn(f"{len(title)} characters", str(ctx.exception))
            # A room named only in another script is titled by its name: the same limit holds for it.
            with self.assertRaisesRegex(ValueError, "121 characters"):
                space.create_room("字" * 121, creator_id="a")
        self.assertEqual(
            sorted((r["id"], r["title"]) for r in space.list_rooms(actor_id="owner") if r["id"] != DEFAULT_ROOM),
            [("v1", most)],
        )


if __name__ == "__main__":
    unittest.main()

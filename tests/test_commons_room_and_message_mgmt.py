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
from harness_agent.places.commons import CommonsSpace, DEFAULT_ROOM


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

    def test_reading_an_unknown_room_does_not_return_the_lounge(self):
        space = CommonsSpace(self.root / "commons")
        self.addCleanup(space.close)
        server = _StubServer(space)
        space.ensure_room("design", "Design Studio", creator_id="owner")
        self.assertEqual(agent_host.commons(server, {})["room"]["id"], DEFAULT_ROOM)
        self.assertEqual(agent_host.commons(server, {"room": "Design Studio"})["room"]["id"], "design")
        with self.assertRaises(Problem) as error:
            agent_host.commons(server, {"room": "desgin"})
        self.assertEqual(error.exception.code, "bad_room")
        self.assertIn("desgin", str(error.exception))
        space.add_room_member(DEFAULT_ROOM, "ada", has_manage_override=True)
        with self.assertRaises(Problem) as denied:
            agent_host.commons(server, {"actor_id": "bo", "room": DEFAULT_ROOM})
        self.assertEqual(denied.exception.code, "forbidden")
        self.assertEqual(agent_host.commons(server, {"actor_id": "bo"})["room"]["id"], "design")

    def test_01_rename_room_persists_emits_and_validates(self):
        space = CommonsSpace(self.root / "commons")
        space.ensure_room("design-lab", "Design Lab")
        emitted: list[tuple[str, dict]] = []
        space._emit_asp = lambda ev, data, source=None: emitted.append((ev, dict(data)))

        updated = space.rename_room("design-lab", "  Design Studio  ")
        self.assertEqual(updated["id"], "design-lab")
        self.assertEqual(updated["title"], "Design Studio")
        self.assertEqual(emitted[-1][0], "commons.room_renamed")
        self.assertEqual(emitted[-1][1]["room"], "design-lab")
        self.assertEqual(emitted[-1][1]["title"], "Design Studio")

        # Default room can also be renamed
        lounge = space.rename_room(DEFAULT_ROOM, "Main Lounge")
        self.assertEqual(lounge["title"], "Main Lounge")

        # Validation errors: empty, too long, missing room, invalid room name must not alias lounge
        with self.assertRaises(ValueError):
            space.rename_room("design-lab", "   ")
        with self.assertRaises(ValueError):
            space.rename_room("design-lab", "x" * 121)
        with self.assertRaises(ValueError):
            space.rename_room("missing-room", "New Name")
        with self.assertRaises(ValueError):
            space.rename_room("", "New Name")
        with self.assertRaises(ValueError):
            space.rename_room("###", "New Name")

        # Survives restart / reload from disk
        reloaded = CommonsSpace(self.root / "commons")
        by_id = {r["id"]: r for r in reloaded.list_rooms()}
        self.assertEqual(by_id["design-lab"]["title"], "Design Studio")
        self.assertEqual(by_id[DEFAULT_ROOM]["title"], "Main Lounge")

    def test_02_delete_room_removes_log_refuses_default_and_persists(self):
        space = CommonsSpace(self.root / "commons")
        space.ensure_room("temp-room", "Temp Room")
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
            space.delete_room(DEFAULT_ROOM)
        with self.assertRaises(ValueError):
            space.delete_room("does-not-exist")
        with self.assertRaises(ValueError):
            space.delete_room("")
        with self.assertRaises(ValueError):
            space.delete_room("###")

        res = space.delete_room("temp-room")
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

    def test_05_room_and_message_mgmt_events_are_internal_no_spurious_wakes(self):
        from harness_agent.runtime.life import Life

        for ev in ("commons.room_renamed", "commons.room_deleted", "commons.message_deleted"):
            self.assertIn(ev, Life._INTERNAL_KINDS)


if __name__ == "__main__":
    unittest.main()

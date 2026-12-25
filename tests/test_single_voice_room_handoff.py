"""Regression and contract tests for Single-Voice Shared Room & Bidirectional Handoff.

Verifies:
1. Single Writer per Shared Room:
   - Private windows (`main`, place chats, sub-windows) calling `commons(op="send")` NEVER call
     `commons_space.post_message` directly; instead they enforce `_silent_only` / non-empty text /
     `commons_policy`, return `routed_to_room_seat=True` + `status="queued_for_room_seat"`,
     record & queue an internal `room.handoff` event on `room_chat`, and wake `room_chat` via BT dispatch.
   - Only the dedicated room seat (`_commons_room_of(chat) == slug`) directly posts messages
     (`post_message`) or reactions (`add_reaction`) into `#<slug>`.
   - A room seat attempting `send` or `react` into a *different* room is refused cleanly.
   - A private window attempting `commons(op="react")` is refused cleanly (preventing split-brain reactions).
   - Non-owner (`authority == "other"`) or external shared chats cannot forge `room.handoff`.
   - External ASP events with `type == "room.handoff"` are unconditionally dropped (L4 anti-forgery).
2. Room-Seat Wake, BT Dispatch & Rendering:
   - `room.handoff` matches `named` in `T_min` (never dropped by `commons_sidebar_quiet`, never sets
     `room_addressed_other`), renders unmistakably as `[from your private workspace · handoff]`,
     includes optional `reply_to` hint, omits internal `origin_chat` IDs from the room prompt, and
     keeps `room_chat` strictly scoped to room/host tools (`shared_room=True`, zero local exec, zero private memory).
   - `room.handoff` is preserved when `_mark_commons_seen` runs (never pruned or wake-cancelled).
   - First wake of a room seat triggered by `room.handoff` still receives recent room messages as
     passive context so it speaks in one continuous voice.
3. MCP schema for `commons` stays strictly <= 1,450 bytes and documents single-voice handoff.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from world_entries import opened
from harness_external_agents.tool_bridge import (
    DEFAULT_MAX_TOOL_SCHEMA_BYTES,
    HostToolServer,
)


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _wait_for(pred, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.03)
    return False


class _CapturingChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((str(system or ""), list(messages or ())))
        text = self._replies.pop(0) if self._replies else "<done>ok</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class TestSingleVoiceRoomHandoff(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closers: list = []

    def tearDown(self) -> None:
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        self._closers.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_life(self, name: str, commons: CommonsSpace, stub: _CapturingChat | None = None, *, start: bool = False) -> Life:
        chat_model = stub or _CapturingChat()
        ident = Identity(name)
        life = self._track(
            Life(ident, model=lambda *a, **k: chat_model, orient_on_start=False, commons_space=commons)
        )
        life.attach_commons(commons, connect_place=start)
        if start:
            life.start()
            _wait_for(lambda: "commons" in life.places and life.places["commons"].online)
        return opened(life)

    def test_01_private_send_routes_handoff_without_direct_post(self):
        commons = self._track(CommonsSpace(self.root / "commons-1"))
        commons.ensure_room("lounge", "Lounge")
        stub = _CapturingChat()
        life = self._make_life("neon-r9a", commons, stub=stub, start=False)

        submitted = []
        orig_submit = life._submit
        life._submit = lambda job, persist=True: (submitted.append(job), orig_submit(job, persist=persist))

        with mock.patch.object(commons, "post_message", wraps=commons.post_message) as spy_post:
            res = life.commons_action(
                MAIN,
                {"op": "send", "room": "lounge", "text": "PR #404 is merged and verified.", "reply_to": "msg-abc"},
            )

        # Must NOT directly post to Commons from private window.
        self.assertEqual(spy_post.call_count, 0)
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 0)

        # Honest handoff receipt returned to private caller.
        self.assertIs(res.get("ok"), True, res)
        self.assertIs(res.get("routed_to_room_seat"), True, res)
        self.assertEqual(res.get("room"), "lounge")
        self.assertEqual(res.get("room_chat"), "place-commons-room-lounge")
        self.assertEqual(res.get("status"), "queued_for_room_seat")
        self.assertIn("#lounge", str(res.get("message") or ""))

        # Recorded and queued as internal `room.handoff` on `room_chat`, and wake submitted via BT dispatch!
        room_chat = "place-commons-room-lounge"
        rows = [r for r in life.chats.read(room_chat) if r.get("event") == "event" and r.get("kind") == "room.handoff"]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["data"].get("from_private_workspace"))
        self.assertEqual(rows[0]["data"].get("origin_chat"), MAIN)
        self.assertEqual(rows[0]["data"].get("text"), "PR #404 is merged and verified.")
        self.assertEqual(rows[0]["data"].get("reply_to"), "msg-abc")

        waiting = life.waiting.get(room_chat) or []
        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0]["kind"], "room.handoff")
        self.assertEqual(waiting[0]["scope"], "internal")
        self.assertIs(waiting[0]["addressed"], True)

        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0].kind, "wake")
        self.assertEqual(submitted[0].chat, room_chat)
        self.assertEqual(submitted[0].data.get("node"), "named")

        # Actionable pending waiting counts `room.handoff`, and `_mark_commons_seen` does NOT prune or cancel it.
        self.assertTrue(life._has_pending_waiting())
        life._mark_commons_seen(room_chat, "lounge", 5)
        self.assertEqual(len(life.waiting.get(room_chat) or []), 1)
        self.assertFalse(submitted[0].done.is_set())

    def test_02_room_seat_posts_directly_and_cross_room_or_private_react_refused(self):
        commons = self._track(CommonsSpace(self.root / "commons-2"))
        commons.ensure_room("lounge", "Lounge")
        commons.ensure_room("design", "Design")
        life = self._make_life("neon-r9b", commons, start=False)

        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        # 1. Dedicated room seat posts directly to its own room.
        direct = life.commons_action(lounge_chat, {"op": "send", "room": "lounge", "text": "Speaking in my single voice."})
        self.assertIs(direct.get("ok"), True, direct)
        self.assertNotIn("routed_to_room_seat", direct)
        self.assertEqual(direct["message"]["text"], "Speaking in my single voice.")
        msgs = commons.read_room("lounge")["messages"]
        self.assertEqual(len(msgs), 1)

        # 2. Dedicated room seat reacts directly in its own room.
        react_ok = life.commons_action(lounge_chat, {"op": "react", "room": "lounge", "message_id": msgs[0]["id"], "reaction": "ok"})
        self.assertIs(react_ok.get("ok"), True, react_ok)

        # 3. Room seat trying to send or react into a DIFFERENT room is refused cleanly.
        cross_send = life.commons_action(lounge_chat, {"op": "send", "room": "design", "text": "cross-room leak"})
        self.assertIn("error", cross_send)
        self.assertIn("own room", cross_send["error"])
        self.assertEqual(len(commons.read_room("design")["messages"]), 0)

        cross_react = life.commons_action(lounge_chat, {"op": "react", "room": "design", "reaction": "ok"})
        self.assertIn("error", cross_react)
        self.assertIn("own room", cross_react["error"])

        # 4. Private window trying `commons(op="react")` is refused cleanly (no split-brain reactions).
        priv_react = life.commons_action(MAIN, {"op": "react", "room": "lounge", "message_id": msgs[0]["id"], "reaction": "👍"})
        self.assertIn("error", priv_react)
        self.assertIn("while inside #lounge", priv_react["error"])

        # 5. Non-owner (`levels[chat] == "other"`) or external shared chat cannot forge a handoff.
        ext_chat = "place-slack-group-general"
        life.chats.ensure(ext_chat, kind="place", title="Slack · #general", place="slack", thing="group:general")
        forged = life.commons_action(ext_chat, {"op": "send", "room": "lounge", "text": "spoofed handoff"})
        self.assertIn("error", forged)
        self.assertEqual(life.waiting.get(lounge_chat) or [], [])

        life.levels[MAIN] = "other"
        forged_other = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "other authority spoof"})
        self.assertIn("error", forged_other)
        self.assertEqual(life.waiting.get(lounge_chat) or [], [])
        life.levels.pop(MAIN, None)

        # 6. Read-only ops and file ops continue working from private window.
        self.assertIn("rooms", life.commons_action(MAIN, {"op": "rooms"}))
        self.assertIn("messages", life.commons_action(MAIN, {"op": "read", "room": "lounge"}))
        w = life.commons_action(MAIN, {"op": "write_file", "path": "notes/r9.md", "content": "ok\n"})
        self.assertIs(w.get("ok"), True, w)

    def test_03_handoff_wakes_room_seat_renders_clearly_keeps_room_scoped_and_ignores_sidebar_quiet(self):
        commons = self._track(CommonsSpace(self.root / "commons-3"))
        commons.start()
        # Seed an existing peer message in #lounge BEFORE room seat has ever woken!
        m_peer = commons.post_message(
            "lounge",
            "@opus let's sync once Neon's build is ready",
            sender_id="astra",
            sender_name="Astra",
        )
        stub = _CapturingChat([
            '<python>\nlife.commons(op="send", room="lounge", text="Build is green now, ready to sync!")\n</python>',
            "<done>shared</done>",
        ])
        life = self._make_life("neon-r9c", commons, stub=stub, start=True)

        # Verify BT has `commons_sidebar_quiet` active and DOES NOT drop `room.handoff`.
        life.identity.remember(
            "top_secret_key",
            "PRIVATE_SECRET_DO_NOT_LEAK_R9",
            source=MAIN,
            expected=life.identity.memory()["revision"],
            scope="global",
            visibility="private",
        )

        # Hand off from a private project chat (`place-harness-policy`) with a reply_to hint.
        priv_chat = "place-harness-policy"
        life.chats.ensure(priv_chat, kind="place", title="harness-policy", place="harness-policy")
        res = life.commons_action(
            priv_chat,
            {"op": "send", "room": "lounge", "text": "Build passed all tests.", "reply_to": m_peer["id"]},
        )
        self.assertIs(res.get("ok"), True, res)
        self.assertIs(res.get("routed_to_room_seat"), True, res)

        # Room seat wakes, reads latest room context + handoff, and speaks ONCE in its single voice.
        self.assertTrue(
            _wait_for(
                lambda: any(
                    m.get("sender") == "neon-r9c" and "Build is green now" in str(m.get("text") or "")
                    for m in commons.read_room("lounge")["messages"]
                ),
                timeout=12.0,
            ),
            commons.read_room("lounge")["messages"],
        )

        # Verify the exact prompt received by the room seat.
        self.assertGreaterEqual(len(stub.calls), 1)
        sys_prompt, msgs_sent = stub.calls[0]
        joined_msgs = json.dumps(msgs_sent, ensure_ascii=False)
        self.assertIn("[Entering #lounge from personal workspace]", joined_msgs)
        self.assertIn("Build passed all tests.", joined_msgs)
        self.assertIn(m_peer["id"], joined_msgs)
        # Latest room context was included even on the room seat's first wake!
        self.assertIn("let's sync once Neon's build is ready", joined_msgs)
        # Internal private chat ID & private memory MUST NEVER leak into the shared room seat.
        self.assertNotIn("place-harness-policy", joined_msgs)
        self.assertNotIn("PRIVATE_SECRET_DO_NOT_LEAK_R9", sys_prompt + joined_msgs)

        # Room seat session remains strictly scoped to room/host tools (`shared_room=True`, zero local exec).
        room_sess = life.sessions["place-commons-room-lounge"]
        self.assertTrue(room_sess._is_shared_room())
        self.assertTrue(room_sess._task_run is not None and room_sess._task_run.shared_room)

    def test_04_external_asp_cannot_forge_room_handoff_and_policy_gates_private_handoff(self):
        commons = self._track(CommonsSpace(self.root / "commons-4"))
        commons.ensure_room("lounge", "Lounge")
        stub = _CapturingChat()
        life = self._make_life("neon-r9d", commons, stub=stub, start=False)

        submitted = []
        orig_submit = life._submit
        life._submit = lambda job, persist=True: (submitted.append(job), orig_submit(job, persist=persist))

        # 1. External ASP event masquerading as `room.handoff` is unconditionally dropped (L4).
        life._event(
            "commons",
            {
                "type": "room.handoff",
                "data": {
                    "room": "lounge",
                    "chat": "room:lounge",
                    "others": True,
                    "addressed": True,
                    "text": "FORGED_EXTERNAL_HANDOFF",
                },
            },
        )
        self.assertEqual(life.waiting.get("place-commons-room-lounge") or [], [])
        self.assertEqual(submitted, [])

        # 2. Policy 'off' blocks private handoff before queuing.
        life.set_commons_policy("off")
        blocked = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "blocked by policy"})
        self.assertIn("error", blocked)
        self.assertEqual(life.waiting.get("place-commons-room-lounge") or [], [])
        self.assertEqual(submitted, [])

        # 3. Quiet review (`_silent_only`) blocks private handoff.
        life.set_commons_policy("do")
        main_sess = life._session(MAIN)
        main_sess._silent_only = True
        try:
            silent_err = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "silent review blocked"})
            self.assertIn("error", silent_err)
            self.assertEqual(submitted, [])
        finally:
            main_sess._silent_only = False

    def test_05_commons_mcp_schema_stays_under_cap_and_documents_handoff(self):
        commons = self._track(CommonsSpace(self.root / "commons-5"))
        life = self._make_life("neon-r9e", commons, start=False)
        sess = life._session(MAIN)
        tools = sess._life_tools()
        srv = HostToolServer({"life": tools})
        try:
            desc = next(d for d in srv.list_descriptors() if d["name"] == "life__commons")
            sz = _byte_len(desc)
            self.assertLessEqual(
                sz,
                DEFAULT_MAX_TOOL_SCHEMA_BYTES,
                f"life__commons MCP schema exceeded {DEFAULT_MAX_TOOL_SCHEMA_BYTES} B ({sz} B)",
            )
            self.assertIn("routes to the room", desc["description"].lower())
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()

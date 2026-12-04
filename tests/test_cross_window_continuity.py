"""Regression tests for Module 4 (PR C1):
1. Unidirectional semi-permeable memory read membrane: private `recall` can read the
   agent's own `chat`-scoped notes across rooms (with mandatory untrusted provenance tags),
   while shared rooms (`private=False`) remain strictly L4-isolated.
2. `Identity.history()` / `Chats.search_history()` indexes participated Commons room
   messages (both query search and recent listing) with `shared_room` & untrusted peer tags.
3. Cross-window `life__commons(op="send")` records same-origin provenance into the target
   room timeline & passive waiting context immediately, deduplicates echoed events, and
   never triggers a secondary self-wake.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.chats import MAIN
from harness_agent.commons import CommonsSpace
from harness_agent.life import Life
from harness_agent.state import Identity


class _FakeModel:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


class TestCrossWindowContinuity(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self.commons = CommonsSpace(self.root / "commons")
        self.commons.start()
        self._lives: list[Life] = []

    def tearDown(self):
        for life in self._lives:
            try:
                life.close()
            except Exception:
                pass
        try:
            self.commons.close()
        except Exception:
            pass
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _make_life(self, name: str = "neon") -> Life:
        life = Life(
            Identity(name),
            model=lambda *a, **k: _FakeModel(),
            orient_on_start=False,
            commons_space=self.commons,
        )
        life.start()
        life.attach_commons(self.commons)
        self._lives.append(life)
        return life

    def test_semi_permeable_read_membrane_tags_cross_chat_notes_and_preserves_l4_isolation(self):
        ident = Identity("neon")
        room_a = "place-commons-room-lounge"
        room_b = "place-commons-room-dev"

        # Room A note (chat scope) + private secret (global, visibility=private).
        ident.remember(
            "lounge_plan",
            "Astra suggested splitting Module 4 and Module 5 into two clean PRs.",
            source=room_a,
            expected=0,
            scope="chat",
            chat=room_a,
            visibility="shared",
        )
        ident.remember(
            "owner_api_hint",
            "Private owner secret token hint.",
            source=MAIN,
            expected=0,
            scope="private",
            visibility="private",
        )

        # Private main chat can recall Room A's chat note with explicit untrusted provenance.
        hits_main = ident.recall("splitting Module 4", chat=MAIN, place=None, private=True)
        self.assertEqual(len(hits_main), 1)
        hit = hits_main[0]
        self.assertEqual(hit["key"], "lounge_plan")
        self.assertTrue(hit.get("cross_chat"))
        self.assertEqual(hit.get("source_chat"), room_a)
        self.assertTrue(hit.get("untrusted_source"))
        self.assertIn("untrusted", str(hit.get("provenance_note") or "").lower())

        # Hot memory_context in main does NOT spill Room A's chat note into hot context.
        hot_main = ident.memory_context(chat=MAIN, place=None, private=True)
        self.assertNotIn("lounge_plan", hot_main.get("chat") or {})

        # Shared Room B (private=False) CANNOT read Room A's chat note or main's private secret!
        self.assertEqual(ident.recall("splitting Module 4", chat=room_b, place="commons", private=False), [])
        self.assertEqual(ident.recall("owner secret", chat=room_b, place="commons", private=False), [])

        # Room A reading its OWN chat note does NOT get marked cross_chat.
        hits_self = ident.recall("splitting Module 4", chat=room_a, place="commons", private=False)
        self.assertEqual(len(hits_self), 1)
        self.assertNotIn("cross_chat", hits_self[0])

    def test_history_indexes_commons_room_conversations_with_provenance(self):
        life = self._make_life("neon")
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")

        # Record a peer message and an own message in the Commons room timeline.
        life.chats.record(
            room_chat,
            "event",
            kind="commons.message",
            place="commons",
            data={"room": "lounge", "sender": "astra", "sender_name": "Astra", "text": "Can we verify the semi-permeable read membrane?"},
            addressed=True,
        )
        life.chats.record(
            room_chat,
            "event",
            kind="commons.message",
            place="commons",
            data={"room": "lounge", "sender": "neon", "sender_name": "Neon", "text": "Yes, PR C1 adds cross-room recall and history indexing."},
            own=True,
        )

        # Query search finds both Commons messages with room & provenance tags.
        matches = life.identity.history("semi-permeable", limit=8)
        self.assertTrue(any(m["session"] == room_chat and m.get("room") == "lounge" and m.get("shared_room") for m in matches), matches)
        peer_hit = next(m for m in matches if "Astra" in m.get("role", ""))
        self.assertTrue(peer_hit.get("untrusted_source"))

        own_matches = life.identity.history("PR C1 adds", limit=8)
        self.assertTrue(own_matches)
        self.assertEqual(own_matches[0]["role"], "assistant")
        self.assertTrue(own_matches[0].get("shared_room"))
        self.assertFalse(own_matches[0].get("untrusted_source"))

        # Empty-query recent listing also surfaces Commons room activity.
        recent = life.identity.history("", limit=8)
        self.assertTrue(any(m["session"] == room_chat for m in recent), recent)

        # Non-owner (`authority == "other"`) is still strictly blocked from calling life__history.
        sess = life._session(MAIN)
        sess.authority = "other"
        self.assertNotIn("history", sess._life_tools())

    def test_cross_window_commons_send_is_same_origin_deduped_and_never_self_wakes(self):
        life = self._make_life("neon")
        # Ensure Commons proactive policy allows sending cleanly in test.
        life.commons_space.ensure_room("lounge", "Lounge")
        if "commons" in life.places:
            life.places["commons"].row["proactive"] = "do"

        submitted = []
        orig_submit = life._submit
        life._submit = lambda job, persist=True: (submitted.append(job), orig_submit(job, persist=persist))

        # Post to #lounge from private MAIN (different window than room-lounge!).
        res = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "Background build finished cleanly."})
        self.assertTrue(res.get("ok"), res)
        msg = res["message"]
        self.assertTrue(msg.get("id"))

        # Room chat timeline immediately has the same-origin message tagged with origin_chat='main'.
        room_chat = life.chats.find(place="commons", thing="room:lounge")
        self.assertIsNotNone(room_chat)
        rows = [
            r for r in life.chats.read(room_chat)
            if r.get("event") == "event" and r.get("kind") == "commons.message"
        ]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].get("own"))
        self.assertTrue(rows[0]["data"].get("from_other_window"))
        self.assertEqual(rows[0]["data"].get("origin_chat"), MAIN)

        # Passive waiting context contains the same-origin message, and NO wake job was submitted!
        waiting = life.waiting.get(room_chat) or []
        self.assertTrue(any(w.get("own") and w["data"].get("id") == msg["id"] for w in waiting), waiting)
        self.assertEqual(submitted, [])

        # Simulating the echoed watcher event arriving later deduplicates cleanly (no duplicate row, no wake!).
        life._event("commons", {"type": "commons.message", "data": msg})
        rows_after = [
            r for r in life.chats.read(room_chat)
            if r.get("event") == "event" and r.get("kind") == "commons.message"
        ]
        self.assertEqual(len(rows_after), 1)
        self.assertEqual(submitted, [])


if __name__ == "__main__":
    unittest.main()

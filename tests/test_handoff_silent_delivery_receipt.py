"""Fail-before / pass-after contract & regression tests for silent private->room
handoff delivery receipts (`event == "handoff_status"`).

Covers:
1. Private `commons(op="send")` returns `status == "queued_for_room_seat"` AND
   `delivery_status == "queued"`, and records `source_chat` in `handoff_data` and
   `_pending_handoff_meta`.
2. Room-seat delivery pushes silent `handoff_status` (`status="delivered"`, `action_id`,
   `resolved_at`, `msg_id`; omits `room` when same room) to `source_chat` with:
   - zero unread increment,
   - zero sidebar preview overwrite,
   - zero `_route` / LLM wake on `source_chat`,
   - live SSE catch-up (`after=seq`) delivery.
3. Cross-room / redirected landing includes `room` when target room != original room.
4. Room-seat review without posting emits `status="skipped"` (no `msg_id`) at end of a
   clean `room.handoff` wake while preserving F5 cross-turn explicit `handoff_id`
   reconciliation, which subsequently emits `status="delivered"` with the same `action_id`.
5. Task `auth_rev` drift / revocation invalidation emits `status="invalidated"`
   (no `msg_id`, with `reason`).
6. Cross-restart fallback resolves `source_chat` from `experience.jsonl` when
   `_pending_handoff_meta` has been cleared, and still emits `status="delivered"`.
7. Safety boundary: `_emit_handoff_status_receipt` never writes into a shared/room chat
   or non-existent ghost chat folder.
8. `Chats.read_page(..., include_background=False)` preserves `handoff_status` even inside
   a silent background wake without flushing the wake, does not count `handoff_status` as
   a dialogue anchor, and carries later-page `handoff_status` receipts when paginating
   older pages (`before=seq`).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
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
from harness_agent import host as agent_host
from harness_agent.places.chats import MAIN, Chats
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.memory.state import Identity
from world_entries import opened


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((str(system or ""), list(messages or ())))
        text = self._replies.pop(0) if self._replies else "<done>reviewed</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class TestHandoffSilentDeliveryReceipt(unittest.TestCase):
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

    def _make_life(self, name: str, commons: CommonsSpace, stub: _StubChat | None = None) -> Life:
        chat_model = stub or _StubChat()
        ident = Identity(name)
        life = self._track(
            Life(ident, model=lambda *a, **k: chat_model, orient_on_start=False, commons_space=commons)
        )
        life.attach_commons(commons, connect_place=False)
        return opened(life)

    def _handoff_receipts(self, life: Life, chat: str) -> list[dict]:
        return [r for r in life.chats.read(chat, limit=0) if r.get("event") == "handoff_status"]

    def test_01_private_send_returns_queued_delivery_status_and_records_source_chat(self):
        commons = self._track(CommonsSpace(self.root / "commons-1"))
        commons.ensure_room("ghost-in-the-shell", "Ghost in the Shell")
        life = self._make_life("neon-hr-1", commons)
        src_chat = life.chats.new(title="Core dev")

        with mock.patch.object(life, "_route"):
            res = life.commons_action(
                src_chat,
                {"op": "send", "room": "ghost-in-the-shell", "text": "Core contract is ready."},
            )

        self.assertIs(res.get("ok"), True, res)
        self.assertEqual(res.get("status"), "queued_for_room_seat")
        self.assertEqual(res.get("delivery_status"), "queued")
        aid = str(res.get("action_id") or "")
        self.assertTrue(aid.startswith("#handoff-"), res)

        # `handoff_data` persisted on room_chat carries `source_chat`
        room_chat = "place-commons-room-ghost-in-the-shell"
        room_events = [
            r for r in life.chats.read(room_chat, limit=0)
            if r.get("event") == "event" and r.get("kind") == "room.handoff"
        ]
        self.assertEqual(len(room_events), 1)
        self.assertEqual(room_events[0]["data"].get("source_chat"), src_chat)

        # `_pending_handoff_meta` carries `source_chat`
        self.assertEqual(life._pending_handoff_meta[aid].get("source_chat"), src_chat)

    def test_02_delivered_emits_silent_receipt_without_unread_preview_or_wake(self):
        commons = self._track(CommonsSpace(self.root / "commons-2"))
        commons.ensure_room("ghost-in-the-shell", "Ghost in the Shell")
        life = self._make_life("neon-hr-2", commons)
        src_chat = life.chats.new(title="Private work")
        life.chats.record(src_chat, "user", text="Please sync with grok", from_owner=True)
        life.chats.record(src_chat, "reply", text="Handed off to the room.")
        life.chats.opened(src_chat)
        meta_before = life.chats.meta(src_chat)
        self.assertEqual(int(meta_before.get("unread") or 0), 0)
        preview_before = meta_before.get("preview")
        ver_before = life.chats.chat_version(src_chat)
        seq_before = life.chats.last_seq(src_chat)

        with mock.patch.object(life, "_route") as spy_route:
            res = life.commons_action(
                src_chat,
                {"op": "send", "room": "ghost-in-the-shell", "text": "Contract fields finalized."},
            )
            aid = res["action_id"]
            self.assertEqual(spy_route.call_count, 1)  # only the room_chat handoff wake
            spy_route.reset_mock()

            room_chat = "place-commons-room-ghost-in-the-shell"
            room_sess = life._session(room_chat)
            room_sess._pending_handoff_action_ids = [aid]

            sent = life.commons_action(
                room_chat,
                {"op": "send", "room": "ghost-in-the-shell", "text": "Contract fields finalized.", "handoff_id": aid},
            )
            self.assertIs(sent.get("ok"), True, sent)
            # Zero LLM wake / zero `_route` call on `source_chat`
            for call in spy_route.call_args_list:
                self.assertNotEqual(call.args[0], src_chat)

        # SSE version bumped so live stream wakes immediately, and `after=seq_before` returns receipt
        self.assertNotEqual(life.chats.chat_version(src_chat), ver_before)
        delta = life.chats.read(src_chat, after=seq_before, limit=0)
        receipts = [r for r in delta if r.get("event") == "handoff_status"]
        self.assertEqual(len(receipts), 1, delta)
        rec = receipts[0]
        self.assertEqual(rec["action_id"], aid)
        self.assertEqual(rec["status"], "delivered")
        self.assertIsInstance(rec["resolved_at"], float)
        self.assertEqual(rec.get("msg_id"), sent["message"]["id"])
        self.assertNotIn("room", rec)
        self.assertNotIn("reason", rec)

        # Unread stays 0, preview unchanged
        meta_after = life.chats.meta(src_chat)
        self.assertEqual(int(meta_after.get("unread") or 0), 0)
        self.assertEqual(meta_after.get("preview"), preview_before)

    def test_03_cross_room_landing_includes_room_field(self):
        commons = self._track(CommonsSpace(self.root / "commons-3"))
        commons.ensure_room("lounge", "Lounge")
        commons.ensure_room("design", "Design")
        life = self._make_life("neon-hr-3", commons)

        with mock.patch.object(life, "_route"):
            res = life.commons_action(
                MAIN,
                {"op": "send", "room": "lounge", "text": "UI layout update for review."},
            )
        aid = res["action_id"]
        design_chat = "place-commons-room-design"
        life._session(design_chat)._pending_handoff_action_ids = [aid]

        msg = commons.post_message(
            "design",
            "UI layout update for review.",
            sender_id=life.identity.id,
            sender_name=life.identity.name,
        )
        completed = life._complete_pending_room_handoffs(design_chat, "design", msg, explicit_handoff_id=aid)
        self.assertEqual(completed, [aid])

        receipts = self._handoff_receipts(life, MAIN)
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["status"], "delivered")
        self.assertEqual(receipts[0]["msg_id"], msg["id"])
        self.assertEqual(receipts[0].get("room"), "design")

    def test_04_skipped_on_silent_review_then_idempotent_delivered_on_f5_explicit_resend(self):
        commons = self._track(CommonsSpace(self.root / "commons-4"))
        commons.ensure_room("ghost-in-the-shell", "Ghost in the Shell")
        stub = _StubChat(replies=["<done>not needed right now</done>"])
        life = self._make_life("neon-hr-4", commons, stub=stub)

        with mock.patch.object(life, "_route"):
            res = life.commons_action(
                MAIN,
                {"op": "send", "room": "ghost-in-the-shell", "text": "Draft note waiting for room context."},
            )
        aid = res["action_id"]
        room_chat = "place-commons-room-ghost-in-the-shell"

        # Execute the queued room.handoff wake cleanly; room seat reviews and chooses not to post.
        job = Job("wake", room_chat, why=["room.handoff"], node="named")
        with mock.patch.object(life, "_route") as spy_route:
            life._run(room_chat, job)
            for call in spy_route.call_args_list:
                self.assertNotEqual(call.args[0], MAIN)

        receipts = self._handoff_receipts(life, MAIN)
        self.assertEqual(len(receipts), 1, receipts)
        self.assertEqual(receipts[0]["action_id"], aid)
        self.assertEqual(receipts[0]["status"], "skipped")
        self.assertIsInstance(receipts[0]["resolved_at"], float)
        self.assertNotIn("msg_id", receipts[0])
        self.assertNotIn("room", receipts[0])

        # F5 invariant: queued handoff remains pending in `_pending_room_handoffs` and `experience.jsonl`
        self.assertIn(aid, life._pending_room_handoffs.get(room_chat) or [])
        exp_row = next(
            r for r in reversed(life.experience.entries())
            if r.get("kind") == "self_action" and r.get("action_id") == aid
        )
        self.assertEqual(exp_row.get("status"), "queued")

        # Later turn in room_chat explicitly reconciles via `handoff_id=aid` -> emits `delivered` with same `action_id`
        sent = life.commons_action(
            room_chat,
            {"op": "send", "room": "ghost-in-the-shell", "text": "Posting the rewritten update now.", "handoff_id": aid},
        )
        self.assertIs(sent.get("ok"), True, sent)
        self.assertIn(aid, sent.get("completed_handoffs") or [])

        receipts2 = self._handoff_receipts(life, MAIN)
        self.assertEqual([r["status"] for r in receipts2], ["skipped", "delivered"])
        self.assertEqual(receipts2[1]["action_id"], aid)
        self.assertEqual(receipts2[1]["msg_id"], sent["message"]["id"])

    def test_05_invalidated_on_auth_rev_drift_emits_reason_without_msg_id(self):
        commons = self._track(CommonsSpace(self.root / "commons-5"))
        commons.ensure_room("ghost-in-the-shell", "Ghost in the Shell")
        life = self._make_life("neon-hr-5", commons)

        life.task_board.upsert(
            task_id="t-auth-1",
            task_name="Sync contract",
            state="running",
            audience="room:ghost-in-the-shell",
            outline="sync contract",
            origin_chat=MAIN,
        )
        with mock.patch.object(life, "_route"):
            res = life.commons_action(
                MAIN,
                {
                    "op": "send",
                    "room": "ghost-in-the-shell",
                    "text": "Task update v1",
                    "task_id": "t-auth-1",
                    "expected_auth_rev": 1,
                },
            )
        aid = res["action_id"]

        # Revoke task auth -> bumps auth_rev and makes pinned expected_auth_rev=1 stale
        life.task_board.revoke("t-auth-1", reason="owner revoked")

        room_chat = "place-commons-room-ghost-in-the-shell"
        life._session(room_chat)._pending_handoff_action_ids = [aid]
        out = life.commons_action(
            room_chat,
            {"op": "send", "room": "ghost-in-the-shell", "text": "Task update v1", "handoff_id": aid},
        )
        self.assertIs(out.get("ok"), False, out)

        receipts = self._handoff_receipts(life, MAIN)
        self.assertEqual(len(receipts), 1, receipts)
        rec = receipts[0]
        self.assertEqual(rec["action_id"], aid)
        self.assertEqual(rec["status"], "invalidated")
        self.assertIsInstance(rec["resolved_at"], float)
        self.assertTrue(str(rec.get("reason") or "").strip())
        self.assertNotIn("msg_id", rec)

    def test_06_restart_fallback_resolves_source_chat_from_experience_jsonl(self):
        commons = self._track(CommonsSpace(self.root / "commons-6"))
        commons.ensure_room("ghost-in-the-shell", "Ghost in the Shell")
        life = self._make_life("neon-hr-6", commons)
        src_chat = life.chats.new(title="Worktree chat")

        with mock.patch.object(life, "_route"):
            res = life.commons_action(
                src_chat,
                {"op": "send", "room": "ghost-in-the-shell", "text": "Restart-safe handoff payload."},
            )
        aid = res["action_id"]

        # Simulate process restart: wipe in-memory pending dicts
        life._pending_handoff_meta.clear()
        life._pending_room_handoffs.clear()

        room_chat = "place-commons-room-ghost-in-the-shell"
        sent = life.commons_action(
            room_chat,
            {
                "op": "send",
                "room": "ghost-in-the-shell",
                "text": "Delivered after restart.",
                "handoff_id": aid,
            },
        )
        self.assertIs(sent.get("ok"), True, sent)
        self.assertIn(aid, sent.get("completed_handoffs") or [])

        receipts = self._handoff_receipts(life, src_chat)
        self.assertEqual(len(receipts), 1, receipts)
        self.assertEqual(receipts[0]["action_id"], aid)
        self.assertEqual(receipts[0]["status"], "delivered")
        self.assertEqual(receipts[0]["msg_id"], sent["message"]["id"])
        self.assertNotIn("room", receipts[0])

    def test_07_safety_boundary_never_writes_receipt_to_shared_room_or_missing_chat(self):
        commons = self._track(CommonsSpace(self.root / "commons-7"))
        commons.ensure_room("lounge", "Lounge")
        life = self._make_life("neon-hr-7", commons)
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="#Lounge", place="commons", thing="room:lounge")

        # Must refuse writing into a shared room
        r1 = life._emit_handoff_status_receipt(
            "#handoff-shared-test",
            status="delivered",
            source_chat=room_chat,
            msg_id="m-1",
        )
        self.assertIsNone(r1)
        self.assertEqual(self._handoff_receipts(life, room_chat), [])

        # Must refuse writing into a deleted / non-existent chat (and not create a ghost folder)
        r2 = life._emit_handoff_status_receipt(
            "#handoff-ghost-test",
            status="delivered",
            source_chat="chat-deleted-ghost",
            msg_id="m-2",
        )
        self.assertIsNone(r2)
        self.assertFalse(life.chats.folder("chat-deleted-ghost").exists())

    def test_08_read_page_preserves_handoff_status_in_silent_wake_and_pagination(self):
        chats = self._track(Chats(Identity("bg-handoff", root=self.root)))

        # Early turn with a handoff tool call on an older page
        chats.record("main", "user", text="turn 1", time=100.0)
        chats.record(
            "main",
            "task_step",
            kind="skill",
            skill="commons",
            ok=True,
            args={"op": "send", "room": "ghost-in-the-shell"},
            result={"ok": True, "action_id": "#handoff-old111", "status": "queued_for_room_seat", "delivery_status": "queued"},
            time=101.0,
        )
        chats.record("main", "reply", text="reply 1", time=102.0)

        # Several newer turns so turn 1 falls onto an older page when limit=4
        for i in range(2, 6):
            chats.record("main", "user", text=f"turn {i}", time=100.0 + i * 10)
            chats.record("main", "reply", text=f"reply {i}", time=102.0 + i * 10)

        # Silent background wake during which TWO handoff_status receipts arrive
        chats.record("main", "woken", why=["active_idle"], time=500.0)
        chats.record("main", "task_step", kind="skill", skill="read", ok=True, args={"path": "x.py"}, time=500.5)
        chats.record(
            "main",
            "handoff_status",
            quiet=True,
            action_id="#handoff-old111",
            status="delivered",
            resolved_at=501.0,
            msg_id="msg-old111",
            time=501.0,
        )
        chats.record(
            "main",
            "handoff_status",
            quiet=True,
            action_id="#handoff-cur222",
            status="skipped",
            resolved_at=501.5,
            time=501.5,
        )
        chats.record("main", "done", note="quiet", time=502.0)

        # Initial page (limit=4 visible anchors = turns 4 and 5):
        # - handoff_status does NOT count as a dialogue anchor (all 4 anchors are user/reply)
        # - silent wake (woken/task_step/done) is NOT flushed by handoff_status
        # - both handoff_status rows are preserved!
        p1 = chats.read_page("main", limit=4, include_background=False)
        self.assertTrue(p1["has_more"])
        p1_users = [r["text"] for r in p1["records"] if r.get("event") == "user"]
        self.assertEqual(p1_users, ["turn 4", "turn 5"])
        self.assertFalse(any(r.get("event") in ("woken", "done") for r in p1["records"]))
        self.assertFalse(
            any(r.get("event") == "task_step" and (r.get("args") or {}).get("path") == "x.py" for r in p1["records"])
        )
        p1_hs = [r for r in p1["records"] if r.get("event") == "handoff_status"]
        self.assertEqual([r["action_id"] for r in p1_hs], ["#handoff-old111", "#handoff-cur222"])

        # Paginate backward to the oldest page containing turn 1 (before=p2["oldest_seq"]):
        p2 = chats.read_page("main", before=p1["oldest_seq"], limit=4, include_background=False)
        p3 = chats.read_page("main", before=p2["oldest_seq"], limit=4, include_background=False)
        self.assertFalse(p3["has_more"])
        self.assertEqual([r["text"] for r in p3["records"] if r.get("event") == "user"], ["turn 1"])
        # Later-page handoff_status matching `#handoff-old111` on page 3 is carried along,
        # while unrelated `#handoff-cur222` is NOT needlessly attached, and newest_seq stays < before!
        p3_hs = [r for r in p3["records"] if r.get("event") == "handoff_status"]
        self.assertEqual([r["action_id"] for r in p3_hs], ["#handoff-old111"])
        self.assertEqual(p3_hs[0]["msg_id"], "msg-old111")
        self.assertLess(p3["newest_seq"], p2["oldest_seq"])

    def test_09_tui_ignores_handoff_status_without_breaking_silent_wake(self):
        from harness.tui import agent as tui_agent

        rows = [
            {"seq": 1, "event": "woken", "why": ["active_idle"], "time": 10.0},
            {
                "seq": 2,
                "event": "handoff_status",
                "action_id": "#handoff-tui1",
                "status": "delivered",
                "resolved_at": 10.5,
                "msg_id": "m-tui",
                "time": 10.5,
            },
            {"seq": 3, "event": "done", "note": "quiet", "time": 11.0},
            {"seq": 4, "event": "user", "text": "hi", "time": 12.0},
        ]
        self.assertEqual([r["event"] for r in tui_agent.fold_quiet_records(rows, mode="hidden")], ["user"])
        self.assertEqual(tui_agent.lines(rows[1]), [])

    def test_10_host_stream_pushes_handoff_status_over_sse_immediately(self):
        commons = self._track(CommonsSpace(self.root / "commons-10"))
        commons.ensure_room("ghost-in-the-shell", "Ghost in the Shell")
        life = self._make_life("neon-hr-10", commons)
        life.alive = True
        src_chat = life.chats.new(title="Live SSE chat")
        life.chats.record(src_chat, "user", text="Send to room", from_owner=True)

        with mock.patch.object(life, "_route"):
            res = life.commons_action(
                src_chat,
                {"op": "send", "room": "ghost-in-the-shell", "text": "SSE receipt test."},
            )
        aid = res["action_id"]
        after_seq = life.chats.last_seq(src_chat)

        got_initial = threading.Event()
        got_receipt = threading.Event()
        frames: list[dict] = []

        class _FakeWFile:
            def __init__(self):
                self._buf = bytearray()

            def write(self, data: bytes):
                self._buf.extend(data)
                while b"\n\n" in self._buf:
                    raw, rest = self._buf.split(b"\n\n", 1)
                    self._buf = bytearray(rest)
                    text = raw.decode("utf-8", errors="replace")
                    for line in text.splitlines():
                        if line.startswith("data: "):
                            payload = json.loads(line[6:])
                            frames.append(payload)
                            got_initial.set()
                            if any(
                                r.get("event") == "handoff_status" and r.get("action_id") == aid
                                for r in (payload.get("records") or ())
                            ):
                                got_receipt.set()
                                raise BrokenPipeError("done")

            def flush(self):
                pass

        class _FakeHandler:
            answered = False
            wfile = _FakeWFile()

            def send_response(self, _code):
                pass

            def send_header(self, _k, _v):
                pass

            def end_headers(self):
                pass

        class _FakeService:
            def life(self, _ident_id):
                return life

        class _FakeServer:
            def __init__(self):
                self.background = {"agent": _FakeService()}

        serve_fn = agent_host.stream(
            _FakeServer(),
            {"identity": life.identity.id, "chat": src_chat, "after": str(after_seq)},
        )
        t = threading.Thread(target=serve_fn, args=(_FakeHandler(),), daemon=True)
        t.start()
        self.assertTrue(got_initial.wait(timeout=5.0), "SSE stream did not emit initial frame")

        room_chat = "place-commons-room-ghost-in-the-shell"
        life._session(room_chat)._pending_handoff_action_ids = [aid]
        sent = life.commons_action(
            room_chat,
            {"op": "send", "room": "ghost-in-the-shell", "text": "SSE receipt test.", "handoff_id": aid},
        )
        self.assertIs(sent.get("ok"), True, sent)
        self.assertTrue(got_receipt.wait(timeout=5.0), f"SSE stream never pushed handoff_status: {frames}")
        t.join(timeout=3.0)

        hs_recs = [
            r
            for f in frames
            for r in (f.get("records") or ())
            if r.get("event") == "handoff_status" and r.get("action_id") == aid
        ]
        self.assertEqual(len(hs_recs), 1)
        self.assertEqual(hs_recs[0]["status"], "delivered")
        self.assertEqual(hs_recs[0]["msg_id"], sent["message"]["id"])


if __name__ == "__main__":
    unittest.main()

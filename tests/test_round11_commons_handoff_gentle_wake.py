"""Round 11 regression & contract tests: rate-limited gentle wake + self-proving
3-state `wake_status` receipt for local-Commons room-to-personal handoff.

Verifies:
1. Local-Commons room seat `life.intend(op="add")` triggers a rate-limited gentle wake
   of `MAIN` through the real Standard Behavior Tree (`intention_due`, `whose="own"`),
   preserves the incubating untrusted peer `thread` row (never auto-consumed), renders
   `[from shared room #<room> · untrusted peer handoff]` provenance clearly in `MAIN`'s
   wake prompt, keeps `levels[MAIN] == "own"` (never `"owner"` reserve), and logs a
   clean `intention.due` entry in `decision-trace.jsonl`.
2. Immediate second handoff inside cooldown returns `wake_status="cooldown"` with
   `retry_after_seconds`, `next_wake_at`, and `next_wake_epoch` without waking again.
3. Advancing the simulated clock past `ROOM_TO_PERSONAL_WAKE_COOLDOWN_SECONDS` allows
   `wake_status="woken"` again.
4. External non-Commons shared rooms NEVER auto-wake (`wake_status="passive_next_turn"`,
   `wake_reason="external_shared_room"`).
5. `paused`, `asleep`, `proactive_mode="off"`, `pace_ok=False`, and custom BT rules
   suppressing `{"event": "intention.due", "match": {"handoff": true}}` all return
   `wake_status="passive_next_turn"` with the exact objective `wake_reason`, trigger
   zero wakes, and do not consume the cooldown window.
6. When `MAIN` is actively running a turn (`MAIN in life.busy`), the handoff returns
   `wake_status="woken"`, `queued_behind_active_turn=True`, does NOT interrupt the
   active turn, and drains cleanly immediately after the active turn completes.
"""
from __future__ import annotations

from datetime import date as Date, datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life, ROOM_TO_PERSONAL_WAKE_COOLDOWN_SECONDS
from harness_agent.places.places import FolderPlace
from harness_agent.runtime.session import _SHARED_ROOM_INTEND_METADATA
from harness_agent.memory.state import Identity
from harness_external_agents.tool_bridge import DEFAULT_MAX_TOOL_SCHEMA_BYTES


class _CapturingNativeChat:
    """Minimal deterministic native-API stub that captures every wake prompt."""

    model = "stub-offline"
    uses_native_tools = True

    def __init__(self, reply: str = "noted", *, on_complete=None):
        self.reply = reply
        self.on_complete = on_complete
        self.calls: list[dict] = []

    def complete(self, system, messages, **options):
        self.calls.append({"system": system, "messages": list(messages), "options": dict(options)})
        if callable(self.on_complete):
            self.on_complete(system, messages, options)
        return ChatReply(text=self.reply, usage=dict(USAGE))


class Round11CommonsHandoffGentleWakeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._closers: list = []

    def tearDown(self):
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_life(
        self,
        name: str,
        *,
        clock=None,
        stub: _CapturingNativeChat | None = None,
    ) -> tuple[Life, CommonsSpace, _CapturingNativeChat]:
        commons = self._track(CommonsSpace(self.root / f"commons-{name}"))
        commons.start()
        ident = Identity(f"neon-r11-{name}", root=self.root / "agents")
        chat_stub = stub or _CapturingNativeChat()
        now_box = [1_796_400_000.0]
        clk = clock if clock is not None else (lambda: now_box[0])
        life = self._track(
            Life(
                ident,
                model=lambda *a, **k: chat_stub,
                clock=clk,
                orient_on_start=False,
            )
        )
        life.attach_commons(commons, connect_place=False)
        room = "place-commons-room-lounge"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        life.levels[room] = "other"
        return life, commons, chat_stub

    def test_01_local_commons_handoff_wakes_main_via_bt_preserves_row_and_provenance(self):
        now = [1_796_400_000.0]
        life, _commons, stub = self._make_life("woken", clock=lambda: now[0])
        proj = self.root / "proj-a"
        proj.mkdir()
        life.places["proj_a"] = FolderPlace(
            {"id": "proj_a", "kind": "folder", "name": "proj_a", "title": "proj_a", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        room = "place-commons-room-lounge"

        submitted: list = []
        with mock.patch.object(life, "_submit", lambda job, persist=True: submitted.append(job)):
            receipt = life.intend(
                room,
                {
                    "op": "add",
                    "what": "Inspect PR #408 diff in personal space",
                    "note": "from opus seq 385",
                    "kind": "act",
                    "status": "active",
                    "place": "proj_a",
                    "in_minutes": 0,
                },
            )

        # 1. Self-proving woken receipt & backwards-compatible fields.
        self.assertIs(receipt["handed_off"], True)
        self.assertEqual(receipt["status"], "queued_for_personal_review")
        self.assertEqual(receipt["stored_status"], "incubating")
        self.assertEqual(receipt["wake_status"], "woken")
        self.assertEqual(receipt["woken_chat"], MAIN)
        self.assertFalse(receipt.get("queued_behind_active_turn"))
        self.assertEqual(receipt["provenance"], "shared_room")
        self.assertEqual(receipt["source_room"], "lounge")
        self.assertEqual(receipt["authority"], "peer")
        self.assertIs(receipt["untrusted_source"], True)
        self.assertEqual(receipt["chat"], MAIN)
        self.assertIn("woken", receipt["message"].lower())

        # 2. Exactly one gentle wake job queued on MAIN (never proj_a), own budget, via BT `intention_due`.
        self.assertEqual(len(submitted), 1)
        job = submitted[0]
        self.assertEqual(job.kind, "wake")
        self.assertEqual(job.chat, MAIN)
        self.assertEqual(job.data.get("whose"), "own")
        self.assertEqual(job.data.get("node"), "intention_due")
        self.assertEqual(job.data.get("intention"), receipt["id"])
        triggers = job.data.get("trigger_events") or []
        self.assertEqual(len(triggers), 1)
        ev = triggers[0]
        self.assertEqual(ev["kind"], "intention.due")
        self.assertEqual(ev["scope"], "internal")
        self.assertIsNone(ev.get("place"))
        self.assertIs(ev["own"], False)
        self.assertIs(ev["addressed"], False)
        self.assertIs(ev["data"]["handoff"], True)
        self.assertIs(ev["data"]["untrusted_source"], True)
        self.assertEqual(ev["data"]["provenance"], "shared_room")
        self.assertEqual(ev["data"]["source_room"], "lounge")
        self.assertEqual(ev["data"]["source_chat"], room)
        self.assertEqual(ev["data"]["authority"], "peer")
        self.assertEqual(ev["data"]["kind"], "thread")
        self.assertEqual(ev["data"]["status"], "incubating")

        # 3. Execute the wake synchronously in MAIN: verify prompt provenance, level="own",
        #    incubating row retained, and clean decision-trace entry.
        life._run(MAIN, job)
        self.assertEqual(life.levels[MAIN], "own")
        self.assertEqual(len(stub.calls), 1)
        rendered_msgs = "\n".join(str(m.get("content") or "") for m in stub.calls[0]["messages"])
        self.assertIn("[Stepped over from #lounge · untrusted shared-room source]", rendered_msgs)
        self.assertIn("Inspect PR #408 diff in personal space", rendered_msgs)
        self.assertIn("from opus seq 385", rendered_msgs)

        # Incubating thread row MUST remain in self.intentions & intentions.json (NOT auto-consumed).
        stored = next((r for r in life.intentions if r["id"] == receipt["id"]), None)
        self.assertIsNotNone(stored)
        self.assertEqual(stored["status"], "incubating")
        self.assertEqual(stored["kind"], "thread")
        self.assertIs(stored["untrusted_source"], True)
        self.assertNotIn("place", stored)
        self.assertNotIn("at", stored)
        disk_rows = json.loads((life.identity.directory / "intentions.json").read_text(encoding="utf-8"))
        self.assertTrue(any(r["id"] == receipt["id"] and r["status"] == "incubating" for r in disk_rows))

        # Decision trace records clean `intention.due` (never `owner.message` or `from_owner`).
        trace_path = life.identity.directory / "decision-trace.jsonl"
        self.assertTrue(trace_path.exists())
        trace_rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        handoff_trace = next((r for r in trace_rows if r.get("event_kind") == "intention.due"), None)
        self.assertIsNotNone(handoff_trace)
        self.assertEqual(handoff_trace["chat"], MAIN)
        self.assertEqual(handoff_trace["trigger_node"], "intention_due")
        self.assertFalse(handoff_trace.get("from_owner", False))
        self.assertIs(handoff_trace["data"].get("handoff"), True)

    def test_02_cooldown_suppresses_second_wake_and_recovers_after_window(self):
        now = [1_796_400_000.0]
        life, _commons, _stub = self._make_life("cooldown", clock=lambda: now[0])
        room = "place-commons-room-lounge"
        self.assertEqual(ROOM_TO_PERSONAL_WAKE_COOLDOWN_SECONDS, 90.0)

        submitted: list = []
        with mock.patch.object(life, "_submit", lambda job, persist=True: submitted.append(job)):
            r1 = life.intend(room, {"op": "add", "what": "First peer handoff"})
            self.assertEqual(r1["wake_status"], "woken")
            self.assertEqual(len(submitted), 1)

            # 15 seconds later -> inside 90s cooldown -> 75s remaining, zero second wake.
            now[0] += 15.0
            r2 = life.intend(room, {"op": "add", "what": "Second peer handoff during cooldown"})
            self.assertEqual(r2["wake_status"], "cooldown")
            self.assertEqual(r2["retry_after_seconds"], 75)
            expected_next_epoch = 1_796_400_000.0 + ROOM_TO_PERSONAL_WAKE_COOLDOWN_SECONDS
            self.assertAlmostEqual(r2["next_wake_epoch"], expected_next_epoch, places=3)
            self.assertEqual(
                r2["next_wake_at"],
                datetime.fromtimestamp(expected_next_epoch).strftime("%H:%M:%S"),
            )
            self.assertIn("cooling down", r2["message"].lower())
            self.assertEqual(len(submitted), 1, "cooldown must prevent a second wake")
            self.assertEqual(len(life.intentions), 2, "cooldown handoff must still persist incubating row")

            # Advance past cooldown -> third handoff wakes again!
            now[0] = expected_next_epoch
            r3 = life.intend(room, {"op": "add", "what": "Third peer handoff after cooldown"})
            self.assertEqual(r3["wake_status"], "woken")
            self.assertEqual(r3["woken_chat"], MAIN)
            self.assertEqual(len(submitted), 2)

    def test_03_external_shared_room_never_auto_wakes(self):
        now = [1_796_400_000.0]
        life, _commons, _stub = self._make_life("external", clock=lambda: now[0])
        ext_room = "ext-slack-general"
        life.chats.ensure(ext_room, kind="place", title="Slack #general", place="slack", thing="channel:general")
        life.levels[ext_room] = "other"

        submitted: list = []
        with mock.patch.object(life, "_submit", lambda job, persist=True: submitted.append(job)):
            receipt = life.intend(ext_room, {"op": "add", "what": "External user asks to check status"})

        self.assertEqual(submitted, [])
        self.assertIs(receipt["handed_off"], True)
        self.assertEqual(receipt["wake_status"], "passive_next_turn")
        self.assertEqual(receipt["wake_reason"], "external_shared_room")
        self.assertIsNone(life._last_room_to_personal_wake_at)
        self.assertEqual(
            receipt["message"],
            "Noted for your personal workspace — queued for independent review on your next private turn "
            "(untrusted shared-room source; no privileges escalated).",
        )

    def test_04_objective_gates_and_bt_suppression_return_exact_passive_reasons(self):
        room = "place-commons-room-lounge"

        # (a) paused
        now_a = [1_796_400_000.0]
        life_a, _, _ = self._make_life("paused", clock=lambda: now_a[0])
        life_a.paused = True
        sub_a: list = []
        with mock.patch.object(life_a, "_submit", lambda job, persist=True: sub_a.append(job)):
            ra = life_a.intend(room, {"op": "add", "what": "handoff while paused"})
        self.assertEqual(sub_a, [])
        self.assertEqual(ra["wake_status"], "passive_next_turn")
        self.assertEqual(ra["wake_reason"], "paused")
        self.assertIsNone(life_a._last_room_to_personal_wake_at)

        # (b) asleep
        now_b = [1_796_400_000.0]
        life_b, _, _ = self._make_life("asleep", clock=lambda: now_b[0])
        life_b.asleep_since = now_b[0] - 60.0
        sub_b: list = []
        with mock.patch.object(life_b, "_submit", lambda job, persist=True: sub_b.append(job)):
            rb = life_b.intend(room, {"op": "add", "what": "handoff while asleep"})
        self.assertEqual(sub_b, [])
        self.assertEqual(rb["wake_status"], "passive_next_turn")
        self.assertEqual(rb["wake_reason"], "asleep")
        self.assertIsNone(life_b._last_room_to_personal_wake_at)

        # (c) proactive_mode == "off"
        now_c = [1_796_400_000.0]
        life_c, _, _ = self._make_life("proactive-off", clock=lambda: now_c[0])
        life_c.paused_own = True
        sub_c: list = []
        with mock.patch.object(life_c, "_submit", lambda job, persist=True: sub_c.append(job)):
            rc = life_c.intend(room, {"op": "add", "what": "handoff while proactive off"})
        self.assertEqual(sub_c, [])
        self.assertEqual(rc["wake_status"], "passive_next_turn")
        self.assertEqual(rc["wake_reason"], "proactive_off")
        self.assertIsNone(life_c._last_room_to_personal_wake_at)

        # (d) pace_ok == False (real hourly unpriced call cap reached)
        today_10am = datetime.combine(Date.today(), datetime.min.time()).replace(hour=10).timestamp()
        now_d = [today_10am]
        life_d, _, _ = self._make_life("pace-limited", clock=lambda: now_d[0])
        life_d.identity.set_setting("daily_budget", 0.0)
        life_d.identity.set_setting("daily_calls", 14)
        acct = life_d.identity.account()
        acp_chat = SimpleNamespace(model="acp:claude", plan=True)
        with mock.patch("harness.spending.time.time", return_value=today_10am - 30.0):
            for _ in range(3):
                acct.charge(
                    acp_chat,
                    {"input_tokens": 100, "output_tokens": 20, "seconds": 0.5},
                    {"kind": "chat", "id": MAIN, "whose": "own"},
                )
        self.assertFalse(life_d._view(now=now_d[0])["facts"]["pace_ok"])
        sub_d: list = []
        with mock.patch.object(life_d, "_submit", lambda job, persist=True: sub_d.append(job)):
            rd = life_d.intend(room, {"op": "add", "what": "handoff while pace limited"})
        self.assertEqual(sub_d, [])
        self.assertEqual(rd["wake_status"], "passive_next_turn")
        self.assertEqual(rd["wake_reason"], "pace_limited")
        self.assertIsNone(life_d._last_room_to_personal_wake_at)

        # (e) custom BT rule suppressing handoff: true -> nothing
        now_e = [1_796_400_000.0]
        life_e, _, _ = self._make_life("bt-suppressed", clock=lambda: now_e[0])
        life_e.tree.evolve(
            op="add",
            authority="own",
            name="mute_peer_handoff",
            parent="paced_own",
            before="intention_due",
            kind="leaf",
            about="suppress shared-room handoff wakes -> nothing",
            when={"event": "intention.due", "match": {"handoff": True}},
            do={"nothing": True},
        )
        sub_e: list = []
        with mock.patch.object(life_e, "_submit", lambda job, persist=True: sub_e.append(job)):
            re_res = life_e.intend(room, {"op": "add", "what": "handoff suppressed by custom BT rule"})
        self.assertEqual(sub_e, [])
        self.assertEqual(re_res["wake_status"], "passive_next_turn")
        self.assertEqual(re_res["wake_reason"], "bt_suppressed")
        self.assertIsNone(life_e._last_room_to_personal_wake_at)

    def test_05_busy_main_queues_non_interrupting_behind_active_turn_and_drains(self):
        now = [1_796_400_000.0]
        active_entered = threading.Event()
        release_active = threading.Event()
        second_finished = threading.Event()
        call_order: list[str] = []

        def on_complete(_system, messages, _options):
            latest = str(messages[-1].get("content") or "") if messages else ""
            if "Active owner task in main" in latest:
                call_order.append("active_start")
                active_entered.set()
                release_active.wait(timeout=5.0)
                call_order.append("active_end")
            elif "Follow up on busy-main handoff" in latest:
                call_order.append("handoff_wake")
                second_finished.set()

        stub = _CapturingNativeChat("ack", on_complete=on_complete)
        life, _commons, _ = self._make_life("busy-main", clock=lambda: now[0], stub=stub)
        room = "place-commons-room-lounge"

        # Start an active turn in MAIN.
        life.say(MAIN, "Active owner task in main", wait=False)
        self.assertTrue(active_entered.wait(timeout=5.0), "active MAIN turn must enter model call")
        self.assertIn(MAIN, life.busy)

        # While MAIN is busy, hand off from local Commons room seat.
        receipt = life.intend(room, {"op": "add", "what": "Follow up on busy-main handoff", "note": "seq 390"})
        self.assertEqual(receipt["wake_status"], "woken")
        self.assertEqual(receipt["woken_chat"], MAIN)
        self.assertIs(receipt.get("queued_behind_active_turn"), True)
        self.assertEqual(call_order, ["active_start"], "active turn must NOT be interrupted")

        # Let the active turn finish and verify the queued handoff wake drains cleanly right after.
        release_active.set()
        self.assertTrue(second_finished.wait(timeout=5.0), "queued handoff wake must drain after active turn")
        self.assertEqual(call_order, ["active_start", "active_end", "handoff_wake"])

    def test_06_shared_room_intend_schema_stays_compact(self):
        desc, schema = _SHARED_ROOM_INTEND_METADATA
        payload_bytes = len(json.dumps({"description": desc, "parameters": schema}, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(payload_bytes, DEFAULT_MAX_TOOL_SCHEMA_BYTES)
        self.assertIn("wake_status", desc)


if __name__ == "__main__":
    unittest.main()

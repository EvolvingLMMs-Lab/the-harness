"""Contracts for continuous open-slot calendar agency, Blackboard calendar facts,
due-before-idle tick priority, calendar block outcome writeback, daily_calls pacing,
and zero-guidance end_turn_silent semantics."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import settings as harness_settings
from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.life import CALENDAR, CALENDAR_NATIVE, WAKE, WAKE_NATIVE, Life
from harness_agent.state import Identity


def _wait(cond, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


class _ScriptedChat:
    model = "stub-offline"

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        text = self._replies.pop(0) if self._replies else "<done>ok</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class TestContinuousCalendarAgency(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        if hasattr(harness_settings, "reload"):
            harness_settings.reload()

    def tearDown(self):
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _make_life(self, chat, *, now_ref):
        ident = Identity("default")
        ident.set_setting("proactive", "on")
        lf = Life(ident, model=lambda *a, **k: chat, clock=lambda: now_ref[0], orient_on_start=False)
        lf.start()
        return lf

    def test_blackboard_calendar_facts_active_block_early_finish_and_open_slot(self):
        # 2026-12-01 10:00:00 local time
        base = time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))
        now = [base]
        lf = self._make_life(_ScriptedChat([]), now_ref=now)
        try:
            # 1. Empty calendar -> open slot with remaining minutes of day.
            f0 = lf._view(now=now[0])["facts"]
            self.assertFalse(f0["calendar_active_block"])
            self.assertEqual(f0["upcoming_blocks_today"], 0)
            self.assertGreater(f0["free_slot_minutes"], 600)
            self.assertTrue(f0["idle_backoff_ok"])

            # 2. Schedule an upcoming block 45 minutes from now -> free_slot_minutes == 45.
            blk = lf.calendar.add("Block A", base + 45 * 60, until=base + 75 * 60, kind="plan", by="agent")
            f1 = lf._view(now=now[0])["facts"]
            self.assertFalse(f1["calendar_active_block"])
            self.assertEqual(f1["upcoming_blocks_today"], 1)
            self.assertEqual(f1["free_slot_minutes"], 45)

            # 3. Advance inside Block A (10:50) -> calendar_active_block=True, free_slot_minutes=0.
            now[0] = base + 50 * 60
            f2 = lf._view(now=now[0])["facts"]
            self.assertTrue(f2["calendar_active_block"])
            self.assertEqual(f2["free_slot_minutes"], 0)

            # active_idle MUST NOT fire while inside an active scheduled block.
            sits = lf.tree.judge_situations(lf._view(now=now[0]), set())
            self.assertNotIn("active_idle", [s["node"] for s in sits])

            # 4. Agent completes Block A early via update(outcome=...) -> slot opens immediately!
            lf.calendar.update(blk["id"], by="agent", outcome="finished early")
            f3 = lf._view(now=now[0])["facts"]
            self.assertFalse(f3["calendar_active_block"])
            self.assertGreater(f3["free_slot_minutes"], 0)

            # Calendar context provider reports objective open-slot fact (zero guidance).
            cal_ctx = lf._resolve_context_provider("calendar", "main", native_agent=True)
            self.assertIn("Current calendar slot: open", cal_ctx)
        finally:
            lf.close()

    def test_continuous_open_slot_agency_silent_work_no_backoff_and_empty_spin_breaker(self):
        base = time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))
        now = [base]
        # Turn 1 (introverted/silent real work): calls life.remember silently, ends with <done> (no owner message).
        # Turn 2 (continues immediately after 10s without 30m/2h lock!): zero-action empty spin -> triggers circuit breaker.
        chat = _ScriptedChat([
            "<python>\nlife.remember('note1', 'worked silently in personal space')\n</python>",
            "<done>saved note silently</done>",
            "<done>nothing</done>",
        ])
        lf = self._make_life(chat, now_ref=now)
        try:
            # Verify seed active_idle has NO 1800s idle lock and NO 7200s cooldown.
            node = lf.tree.node("active_idle")
            self.assertIsNotNone(node)
            self.assertFalse((node.get("decorator") or {}).get("cooldown"))

            # Advance 15s -> active_idle fires immediately (no 30-min wait!).
            now[0] += 15.0
            lf._tick()
            _wait(lambda: len(chat.calls) >= 2 and not lf.busy)

            # Silent substantive work (remember + <done>) must NOT trigger backoff!
            self.assertEqual(lf._empty_wake_streak, 0)
            self.assertTrue(lf._view(now=now[0])["facts"]["idle_backoff_ok"])

            # Advance just 15s again -> fires again immediately (no 2-hour cooldown!).
            now[0] += 15.0
            lf._tick()
            _wait(lambda: len(chat.calls) >= 3 and not lf.busy)

            # Turn 2 was a true zero-action empty spin -> backoff pauses further idle pokes for 3 min.
            self.assertEqual(lf._empty_wake_streak, 1)
            self.assertFalse(lf._view(now=now[0])["facts"]["idle_backoff_ok"])
            self.assertFalse(lf._view(now=now[0] + 60.0)["facts"]["idle_backoff_ok"])
            self.assertTrue(lf._view(now=now[0] + 185.0)["facts"]["idle_backoff_ok"])
        finally:
            lf.close()

    def test_quiet_thought_momentum_triggers_idle_backoff_and_prevents_spin(self):
        base = time.mktime((2026, 12, 1, 14, 0, 0, 0, 0, -1))
        now = [base]
        chat = _ScriptedChat([
            "哈哈，真猜中了！",
            "<done>quiet</done>",
            "<done>quiet</done>",
        ])
        lf = self._make_life(chat, now_ref=now)
        try:
            # Owner turn settles -> thought_momentum wakes once and exits quietly with no work.
            lf.say("main", "？你怎么猜到的", wait=True)
            _wait(lambda: len(chat.calls) >= 2 and not lf.busy)
            self.assertEqual(lf._empty_wake_streak, 1)
            self.assertFalse(lf._view(now=now[0] + 15.0)["facts"]["idle_backoff_ok"])
            self.assertFalse(lf._view(now=now[0] + 120.0)["facts"]["idle_backoff_ok"])

            # Ticking repeatedly over the next 2 minutes must NOT burn extra active_idle LLM calls!
            for dt in (15.0, 30.0, 60.0, 120.0):
                now[0] = base + dt
                lf._tick()
            time.sleep(0.2)
            self.assertEqual(len(chat.calls), 2)

            # After 3+ minutes, active_idle may check in once; if still quiet, backoff doubles to 6 min.
            now[0] = base + 190.0
            lf._tick()
            _wait(lambda: len(chat.calls) >= 3 and not lf.busy)
            self.assertEqual(lf._empty_wake_streak, 2)
            self.assertFalse(lf._view(now=now[0] + 240.0)["facts"]["idle_backoff_ok"])
            self.assertTrue(lf._view(now=now[0] + 365.0)["facts"]["idle_backoff_ok"])
        finally:
            lf.close()

    def test_calendar_due_beats_open_slot_and_auto_writes_outcome(self):
        base = time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))
        now = [base]
        chat = _ScriptedChat([
            "<done>completed scheduled work</done>",
        ])
        lf = self._make_life(chat, now_ref=now)
        try:
            row = lf.calendar.add("Focus Block", base + 60, until=base + 1860, kind="plan", by="agent")
            # Jump past block start (65s >= 10s so active_idle would also want to fire if tick order were wrong).
            now[0] = base + 65
            lf._tick()
            _wait(lambda: len(chat.calls) >= 1 and not lf.busy)

            # Verify calendar.due fired (not active_idle) and outcome was written back onto the block.
            updated = next(r for r in lf.calendar.entries if r["id"] == row["id"])
            self.assertEqual(updated.get("outcome"), "completed scheduled work")
            self.assertIsNotNone(updated.get("completed_at"))
            woken_rows = [r for r in lf.chats.read("main") if r.get("event") == "woken"]
            self.assertTrue(woken_rows)
            self.assertIn("on the calendar: Focus Block", " ".join(woken_rows[0].get("why") or []))
        finally:
            lf.close()

    def test_daily_calls_hourly_pacing_and_sleep_exhaustion(self):
        from datetime import date as Date, datetime
        import json as _json

        today_10am = datetime.combine(Date.today(), datetime.min.time()).replace(hour=10).timestamp()
        now = [today_10am]
        lf = self._make_life(_ScriptedChat([]), now_ref=now)
        try:
            # 14 hours left today, cap = 14 unpriced calls -> hourly pace is ~1 call/hour.
            lf.identity.set_setting("daily_calls", 14)
            ledger = lf.identity.directory / "usage" / f"{Date.today().isoformat()}.jsonl"
            ledger.parent.mkdir(parents=True, exist_ok=True)

            def _append_calls(count: int, when: float) -> None:
                with ledger.open("a", encoding="utf-8") as fh:
                    for _ in range(count):
                        fh.write(_json.dumps({
                            "time": when,
                            "model": "local/llama",
                            "cost_usd": 0.0,
                            "priced": False,
                            "basis": "local",
                            "source": {"kind": "chat", "id": "main", "whose": "own"},
                        }) + "\n")

            self.assertTrue(lf._view(now=now[0])["facts"]["pace_ok"])
            self.assertFalse(lf._view(now=now[0])["facts"]["asleep"])

            # Record 1 own unpriced call in the current hour -> pace_ok drops to False (smoothly paced).
            _append_calls(1, now[0] - 10)
            self.assertFalse(lf._view(now=now[0])["facts"]["pace_ok"])
            self.assertEqual(lf.may_wake("own", paced=True), "pace")

            # After an hour passes, pace_ok returns True.
            self.assertTrue(lf._view(now=now[0] + 3700)["facts"]["pace_ok"])

            # Exhaust all 14 calls -> _sleep_check puts agent asleep.
            _append_calls(13, now[0] - 10)
            lf._sleep_check()
            self.assertTrue(bool(lf.asleep_since))
            self.assertEqual(lf.may_wake("own"), "asleep")
        finally:
            lf.close()

    def test_wake_prompts_decouple_silence_from_inaction_without_guidance(self):
        for blob in (WAKE, WAKE_NATIVE):
            self.assertNotIn("not a mandatory command", blob)
            self.assertIn("without messaging this conversation", blob)
        for blob in (CALENDAR, CALENDAR_NATIVE):
            self.assertIn('op="update"', blob)
            self.assertIn("outcome", blob)


if __name__ == "__main__":
    unittest.main()

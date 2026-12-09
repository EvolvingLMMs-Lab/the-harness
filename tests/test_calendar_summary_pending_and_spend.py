"""Regression tests for Calendar.summary() pending approval formatting and multi-day spending."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import settings as harness_settings
from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life


class _StubChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="<done>ok</done>", usage=dict(USAGE))


class TestCalendarSummaryPendingAndSpend(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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

    def _make_life(self, now_ref):
        ident = Identity("default")
        lf = Life(ident, model=lambda *a, **k: _StubChat(), clock=lambda: now_ref[0], orient_on_start=False)
        lf.start()
        return lf

    def test_summary_does_not_crash_with_pending_approvals(self):
        base = time.mktime((2026, 12, 4, 9, 0, 0, 0, 0, -1))
        now = [base]
        lf = self._make_life(now)
        try:
            # Ask for approval in a background thread so a real waiting row exists (no legacy 'code' key).
            started = threading.Event()
            result_holder = {}

            def _ask():
                started.set()
                result_holder["res"] = lf.approvals.ask(
                    MAIN,
                    what="push branch to origin",
                    verb="git.push",
                    target="origin/main",
                    effect="external_write",
                    timeout=5.0,
                )

            t = threading.Thread(target=_ask, daemon=True)
            t.start()
            started.wait(2.0)
            deadline = time.monotonic() + 3.0
            while not lf.approvals.pending() and time.monotonic() < deadline:
                time.sleep(0.01)

            pending = lf.approvals.pending()
            self.assertEqual(len(pending), 1)
            req_id = pending[0]["id"]
            self.assertNotIn("code", pending[0])

            # 1. Row with id only (no channel_code / legacy code)
            digest = lf.calendar.summary(since=base - 3600)
            self.assertIn(f"{req_id} push branch to origin", digest["text"])
            self.assertEqual(len(digest["waiting_approval"]), 1)

            # 2. Row with channel_code prefers channel_code
            with lf.approvals._lock:
                for row in lf.approvals.rows:
                    if row.get("id") == req_id:
                        row["channel_code"] = "A7"
            digest_ch = lf.calendar.summary(since=base - 3600)
            self.assertIn("A7 push branch to origin", digest_ch["text"])

            # Release waiting thread cleanly
            lf.approvals.answer(req_id, False)
            t.join(timeout=3.0)
        finally:
            lf.close()

    def test_summary_sums_intermediate_days_spending(self):
        import json

        day1 = time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))
        day4 = time.mktime((2026, 12, 4, 10, 0, 0, 0, 0, -1))
        now = [day4]
        lf = self._make_life(now)
        try:
            acct = lf.identity.account()
            acct.directory.mkdir(parents=True, exist_ok=True)
            for day_str, usd in (("2026-12-01", 1.00), ("2026-12-02", 5.00), ("2026-12-03", 7.00), ("2026-12-04", 2.00)):
                (acct.directory / f"{day_str}.jsonl").write_text(
                    json.dumps({"model": "stub", "cost_usd": usd, "priced": True}) + "\n",
                    encoding="utf-8",
                )

            digest = lf.calendar.summary(since=day1)
            self.assertAlmostEqual(digest["spent"], 15.0, places=4)
            self.assertIn("- Spent: $15.00", digest["text"])
        finally:
            lf.close()


if __name__ == "__main__":
    unittest.main()

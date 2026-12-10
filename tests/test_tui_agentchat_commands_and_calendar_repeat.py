"""Regression tests for TUI AgentChat /merge & /steer availability and /calendar repeat contract."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.tui import agent as tui_agent
from harness.tui import calendar as tui_calendar
from harness.tui.chat import SESSION, Chat
from harness_agent.places.calendar import REPEATS as BACKEND_REPEATS


class TestTuiAgentChatCommandsAndCalendarRepeat(unittest.TestCase):
    def test_agent_chat_allows_merge_and_steer_while_blocking_session_only_commands(self):
        self.assertNotIn("merge", SESSION)
        self.assertNotIn("steer", SESSION)
        self.assertEqual(set(SESSION), {"terminal", "answer", "handoff"})

        chat = Chat.__new__(Chat)
        chat.conversation = tui_agent.AgentChat.__new__(tui_agent.AgentChat)
        chat.host = SimpleNamespace()
        chat.identity = {"id": "default", "name": "Ghost"}
        chat._agent_mode = lambda: True

        self.assertIsNone(chat.available("merge"))
        self.assertIsNone(chat.available("steer"))
        self.assertIsNotNone(chat.available("terminal"))
        self.assertIsNotNone(chat.available("answer"))
        self.assertIsNotNone(chat.available("handoff"))

    def test_tui_calendar_repeats_match_backend_and_clear_sends_none(self):
        # Every TUI repeat option coerced via (opt or None) must be accepted by backend Calendar.
        coerced = tuple((opt or None) for opt in tui_calendar.REPEATS)
        self.assertEqual(coerced, BACKEND_REPEATS)

        # Exercise edit flow selecting "does not repeat" ("") -> must POST {"repeat": None}, not "".
        import time as _time

        now_ts = _time.time()
        posted = []

        class _FakeClient:
            def get(self, path, **_kw):
                if path == "usage":
                    return {"today": {"daily_budget": 0, "own_usd": 0, "reserve": 0}}
                return {
                    "entries": [
                        {
                            "id": "cal-1",
                            "title": "Standup",
                            "kind": "reminder",
                            "start": now_ts,
                            "end": now_ts + 1800,
                            "repeat": "daily",
                            "planned": True,
                        }
                    ]
                }

            def post(self, path, body):
                posted.append((path, body))
                return {"ok": True}

        # Pick the first non-header row returned to browse (our planned entry), press 'e', then Esc.
        first_call = [True]

        async def _fake_browse(title, listed, headers=(), **_kw):
            if first_call[0]:
                first_call[0] = False
                idx = next(i for i in range(len(listed)) if i not in headers)
                return ("e", idx)
            return None

        # First choose: select field index 4 ("repeat"); second choose: select option 0 ("does not repeat" -> "").
        choose_results = iter([4, 0])

        async def _fake_choose(*_a, **_kw):
            return next(choose_results)

        with (
            patch.object(tui_calendar.views, "browse", side_effect=_fake_browse),
            patch.object(tui_calendar.views, "choose", side_effect=_fake_choose),
            patch.object(tui_calendar.views, "failed", new=AsyncMock()),
        ):
            asyncio.run(tui_calendar.calendar_view(_FakeClient(), note=lambda *_a, **_kw: None))

        self.assertEqual(len(posted), 1)
        path, body = posted[0]
        self.assertEqual(path, "calendar")
        self.assertEqual(body, {"action": "update", "id": "cal-1", "repeat": None})


if __name__ == "__main__":
    unittest.main()

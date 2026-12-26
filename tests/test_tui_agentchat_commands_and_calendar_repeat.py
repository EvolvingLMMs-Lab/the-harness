"""Which commands the terminal chat has, and the /calendar repeat contract."""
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
from harness.terminal import ALIASES, COMMANDS
from harness.tui.chat import OWN, SESSION, Chat
from harness.tui.keymap import ACTIONS
from harness_agent.app.calendar import REPEATS


class TestTuiAgentChatCommandsAndCalendarRepeat(unittest.TestCase):
    def test_what_an_identity_no_longer_has_has_no_command_and_no_key(self):
        gone = {"rename", "project", "where", "context", "compact", "artifacts", "artifact", "rewind", "undo", "rules", "access",
                "customizations", "queue", "q", "bg", "background", "fork", "optimize", "personality"}
        self.assertEqual(gone & (set(COMMANDS) | set(ALIASES)), set())
        self.assertNotIn("chat:sendNow", ACTIONS)
        # Every command of the chat's own has its method, and every method is a command's.
        own = {name.replace("-", "_") for name, found in COMMANDS.items() if not found.method}
        self.assertEqual({name.removeprefix("do_") for name in dir(Chat) if name.startswith("do_")} - own, {"agent"})
        self.assertEqual([name for name in own if not hasattr(Chat, f"do_{name}")], [])

    def test_the_commands_of_a_session_are_not_those_of_an_identitys_conversation(self):
        chat = Chat.__new__(Chat)
        chat.conversation, chat.identity = tui_agent.AgentChat(SimpleNamespace(), {"id": "default"}), {"id": "default", "name": "Ghost"}
        self.assertTrue(set(SESSION) | set(OWN) <= set(COMMANDS))
        self.assertEqual([name for name in (*SESSION, *OWN) if chat.available(name) is None], [])
        self.assertEqual([chat.available(name) for name in ("tree", "memory", "stop", "sessions", "calendar", "model")], [None] * 6)
        chat.conversation, chat.identity = SimpleNamespace(), None
        self.assertEqual([name for name in (*SESSION, *OWN) if chat.available(name) is not None], [])
        self.assertIsNotNone(chat.available("tree"))

    def test_tui_calendar_repeats_match_backend_and_clear_sends_none(self):
        # Every TUI repeat option coerced via (opt or None) must be accepted by the calendar.
        coerced = tuple((opt or None) for opt in tui_calendar.REPEATS)
        self.assertEqual(coerced, (None, *REPEATS))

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

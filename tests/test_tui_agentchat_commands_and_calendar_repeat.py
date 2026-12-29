"""Which commands and keys the terminal chat has, that /help, the ? panel and the documentation say the same, and the /calendar repeat contract."""
from __future__ import annotations

import asyncio
import re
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
from harness.tui.chat import IDENTITY, OWN, SESSION, Chat, Completions
from harness.tui.keymap import ACTIONS, DEFAULTS, Keymap, defaults
from harness_agent.app.calendar import REPEATS


DOCS = [(_ROOT / "docs/src/content/docs" / part / "use/terminal.md").read_text(encoding="utf-8") for part in ("", "zh-cn")]


def tables(text: str, heading: str) -> list[list[list[str]]]:
    """The tables under a heading of a page, each its rows, each the cells of it."""
    part = re.split(r"^## ", text.split(f"\n## {heading}\n", 1)[1], maxsplit=1, flags=re.MULTILINE)[0]
    return [[[cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]] for line in block.splitlines()[2:]] for block in re.findall(r"(?:^\|.*\n)+", part, re.MULTILINE)]


def opened(identity: bool) -> Chat:
    """A chat with the conversation of an identity open, or a session."""
    chat = Chat.__new__(Chat)
    chat._eval, chat.skills, chat.keymap = True, (), Keymap(defaults())
    chat.identity = {"id": "default", "name": "Ghost"} if identity else None
    chat.conversation = tui_agent.AgentChat(SimpleNamespace(), chat.identity) if identity else SimpleNamespace()
    return chat


class TestTuiAgentChatCommandsAndCalendarRepeat(unittest.TestCase):
    def test_what_an_identity_no_longer_has_has_no_command_and_no_key(self):
        gone = {"project", "where", "context", "compact", "artifacts", "artifact", "rewind", "undo", "rules", "access",
                "customizations", "queue", "q", "bg", "background", "fork", "optimize", "personality"}
        self.assertEqual(gone & (set(COMMANDS) | set(ALIASES)), set())
        self.assertNotIn("chat:sendNow", ACTIONS)
        # Every command of the chat's own has its method, and every method is a command's.
        own = {name.replace("-", "_") for name, found in COMMANDS.items() if not found.method}
        self.assertEqual({name.removeprefix("do_") for name in dir(Chat) if name.startswith("do_")} - own, {"agent"})
        self.assertEqual([name for name in own if not hasattr(Chat, f"do_{name}")], [])

    def test_the_commands_of_a_session_are_not_those_of_an_identitys_conversation(self):
        chat = opened(True)
        self.assertTrue({*SESSION, *OWN, *IDENTITY} <= set(COMMANDS))
        self.assertEqual([name for name in (*SESSION, *OWN) if chat.available(name) is None], [])
        self.assertEqual([chat.available(name) for name in ("tree", "memory", "stop", "sessions", "calendar", "model", "approve", "deny", *IDENTITY)], [None] * 10)
        chat = opened(False)
        self.assertEqual([name for name in (*SESSION, *OWN) if chat.available(name) is not None], [])
        self.assertEqual([name for name in ("tree", *IDENTITY) if chat.available(name) is None], [])

    def test_a_command_that_an_identitys_conversation_has_not_is_answered_with_what_there_is(self):
        chat, notes = opened(True), []
        chat.note = lambda text, *_: notes.append(text)
        for name in ("clear", "new", "reset"):
            self.assertTrue(chat.run_command(name))
        self.assertEqual(notes, ["An identity has one main conversation: /branch begins another from one of its messages, /workspaces opens a workspace"] * 3)
        for name in (*SESSION, *OWN):
            chat.run_command(name)
        self.assertFalse([note for note in notes if "not for this conversation" in note])

    def test_a_command_is_listed_with_what_it_takes_where_it_is(self):
        def listed(chat, name):
            return next((words, note) for known, words, note in Completions(chat).commands(name) if known == name)

        self.assertEqual([listed(opened(True), name) for name in ("approve", "deny")], [("[always]", "Allow what waits: this once, or always"), ("", "Refuse what waits")])
        self.assertEqual([listed(opened(False), name)[0] for name in ("approve", "deny")], ["[app | session | always]", "[why]"])
        self.assertEqual([Completions(opened(identity)).words("approve") for identity in (True, False)], [["always"], ["app", "session", "always"]])

    def test_the_documentation_lists_the_commands_there_are(self):
        words = {}
        for identity in (True, False):
            offered = opened(identity).offered()
            words[identity] = {*offered, *(alias for found in offered.values() for alias in found.aliases)}
        for text, heading in zip(DOCS, ("Commands", "命令")):
            here, session = ([set(re.findall(r"`/([\w-]+)", row[0])) for row in rows] for rows in tables(text, heading))
            self.assertEqual(set().union(*here), words[True])
            self.assertEqual(set().union(*session) - {"approve", "deny", "reject"}, words[False] - words[True])

    def test_the_documentation_and_the_panel_have_the_keys_there_are(self):
        spelled = {"meta": "Alt", "up": "Up", "down": "Down", "escape": "Esc"}
        for text, heading in zip(DOCS, ("Keyboard shortcuts", "快捷键")):
            keys = " ".join(row[0] for row in tables(text, heading)[0]).replace("上", "Up").replace("下", "Down")
            for chord in (chord for context in ("Global", "Chat", "Autocomplete") for chord in DEFAULTS[context] if chord != "ctrl+shift+-"):  # Ctrl+_ as some terminals send it
                said = " ".join("+".join(spelled.get(part, part.capitalize()) for part in stroke.split("+")) for stroke in chord.split())
                self.assertIn(said, keys)
        for identity in (True, False):
            chat = opened(identity)
            panel = "\n".join(line for column in chat.shortcuts() for line in column)
            missing = [action for action, (context, _) in ACTIONS.items() if context in ("Global", "Chat") and action != "chat:newline"
                       and (key := chat.keymap.key(action)) and not re.search(rf"(?:^|\s){re.escape(key)} ", panel, re.MULTILINE)]
            self.assertEqual(missing, ["app:toggleTimeline"] if identity else [])
            for room in (120, 80, 60, 40):
                rows = chat.shortcut_rows(room)
                self.assertLessEqual(max(map(len, rows)), room)
                self.assertTrue(all(any(text in row for row in rows) for column in chat.shortcuts() for text in column), room)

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

"""What went wrong in a conversation that was left is not said; the connectors' states; /status."""
import threading
import time
import unittest
from types import SimpleNamespace

import helpers  # noqa: F401
from harness.tui import agent as life, connectors
from harness.tui.chat import Chat


class _StubHost:
    def get(self, path):
        return {}


def _bare_chat(**attrs):
    chat = Chat.__new__(Chat)
    chat.generation = 1
    chat.status = "IDLE"
    chat.level = "ask_each"
    chat.exec_mode = "auto"
    chat.model = "claude-sonnet"
    chat.model_effort = None
    chat.model_options = None
    chat.identity = {"id": "default", "name": "Default"}
    chat.host = None
    chat.conversation = None
    chat.start = None
    chat.ask = None
    chat.live = None
    chat.since = None
    chat.seen = []
    chat.answers = []
    chat.interrupted = False
    chat.starting = None
    chat.lanes = SimpleNamespace(add=lambda _r: None)
    chat.notes = []
    chat.problems = []
    chat.printed = []
    chat.note = lambda text, style="dim": chat.notes.append((text, style))
    chat.problem = lambda error, lead="": chat.problems.append((error, lead))
    chat._print = lambda *items: chat.printed.extend(items)
    chat._later = lambda fn, *args: fn(*args)
    chat.app = SimpleNamespace(invalidate=lambda: None)
    chat.keymap = SimpleNamespace(key=lambda action: "esc" if action == "chat:cancel" else "shift+tab" if action == "chat:cycleMode" else None,
                                  of=lambda _action: [])
    for key, value in attrs.items():
        setattr(chat, key, value)
    return chat


class GenerationGuardTests(unittest.TestCase):
    def test_background_error_suppressed_after_generation_change(self):
        chat = _bare_chat(generation=5)
        started = threading.Event()
        proceed = threading.Event()

        def failing():
            started.set()
            proceed.wait(2)
            raise RuntimeError("stale boom")

        chat._background(failing)
        self.assertTrue(started.wait(2))
        chat.generation = 6
        proceed.set()
        time.sleep(0.05)
        self.assertEqual(chat.problems, [])


class ConnectorsAndStatusTests(unittest.TestCase):
    def test_connectors_listing_handles_unexpected_signed_in_values(self):
        rows, _, _ = connectors.listing({
            "channels": None,
            "mcp": {"servers": []},
            "acp": {"agents": [
                {"id": "a1", "name": "Weird", "source": "found", "state": "connected", "signed_in": "unknown"},
                {"id": "a2", "name": "NoHint", "source": "found", "state": "connected", "signed_in": False},
            ]},
        })
        joined = "\n".join(rows)
        self.assertIn("Weird", joined)
        self.assertIn("not signed in", joined)
        self.assertIn("the-harness --identity ID", joined)

    def test_leaving_a_session_names_it_when_continue_would_open_the_identitys_conversation(self):
        said = []
        chat = _bare_chat(conversation=SimpleNamespace(session="15fddf"), host=object())
        chat.console = SimpleNamespace(print=lambda line: said.append(line.plain))
        chat._farewell()
        self.assertEqual(said[1:], ["  the-harness -r 15fddf   come back to it",
                                    "  the-harness host stop   stop the session host (and what runs in it)"])
        del said[:]
        chat.identity = None       # no agent identity: -c is the last session
        chat._farewell()
        self.assertEqual(said[1], "  the-harness -c          come back to it")

    def test_the_status_of_an_identitys_conversation_has_no_approval_level(self):
        chat = _bare_chat(conversation=life.AgentChat(_StubHost(), {"id": "default", "name": "Default"}), host=None)
        chat._host = lambda start=False: None
        self.assertFalse(any("Approvals" in line or "/mode" in line for line in chat._status_lines()))
        chat.conversation, chat.identity = SimpleNamespace(), None
        self.assertTrue(any("Approvals" in line for line in chat._status_lines()))

    def test_config_refuses_a_switch_that_is_neither_true_nor_false(self):
        chat = _bare_chat()
        saved = []
        chat._agent_mode = lambda: False
        chat._update_settings = saved.append
        chat._read_settings = lambda: None
        chat.do_config("general.notifications=ture")
        self.assertEqual(saved, [])
        self.assertIn("a switch is true or false, not 'ture'", str(chat.problems[0][0]))
        self.assertEqual(chat.notes, [])
        chat.do_config("general.notifications=off")
        chat.do_config("general.notifications=On")
        self.assertEqual(saved, [{"general": {"notifications": False}}, {"general": {"notifications": True}}])

    def test_config_keeps_a_value_with_spaces_whole(self):
        chat = _bare_chat()
        saved = []
        chat._agent_mode = lambda: False
        chat._update_settings = saved.append
        chat._read_settings = lambda: None
        chat.do_config("instructions.files=AGENTS.md, CLAUDE.md")
        self.assertEqual(saved, [{"instructions": {"files": "AGENTS.md, CLAUDE.md"}}])
        self.assertEqual([note[0] for note in chat.notes], ["set instructions.files = AGENTS.md, CLAUDE.md"])
        self.assertEqual(chat.problems, [])
        # Several settings in one line are still told apart by their names.
        del saved[:]
        chat.do_config("instructions.files=AGENTS.md, CLAUDE.md general.notifications=off  instructions.root_markers=.git, .hg")
        self.assertEqual(saved, [{"instructions": {"files": "AGENTS.md, CLAUDE.md"}}, {"general": {"notifications": False}},
                                 {"instructions": {"root_markers": ".git, .hg"}}])


if __name__ == "__main__":
    unittest.main()

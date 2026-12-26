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

    def test_the_status_of_an_identitys_conversation_has_no_approval_level(self):
        chat = _bare_chat(conversation=life.AgentChat(_StubHost(), {"id": "default", "name": "Default"}), host=None)
        chat._host = lambda start=False: None
        self.assertFalse(any("Approvals" in line or "/mode" in line for line in chat._status_lines()))
        chat.conversation, chat.identity = SimpleNamespace(), None
        self.assertTrue(any("Approvals" in line for line in chat._status_lines()))


if __name__ == "__main__":
    unittest.main()

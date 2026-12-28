"""The command line's own flags."""

import contextlib
import io
import unittest
from unittest.mock import patch

import helpers  # noqa: F401  (the repository on sys.path)

from types import SimpleNamespace

from harness import __version__  # noqa: E402
from harness.cli import _identity, _the_chat, main  # noqa: E402


class VersionTest(unittest.TestCase):
    def test_version_prints_the_core_version_and_exits_cleanly(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        self.assertEqual(out.getvalue(), f"the-harness {__version__}\n")


class ChatIdentityTest(unittest.TestCase):
    def test_external_agents_alone_provides_no_chat_identity(self):
        from harness_external_agents import host

        with patch("harness.extensions.modules", return_value=[host]):
            self.assertIsNone(_identity(SimpleNamespace()))

    def test_an_empty_identity_is_refused_and_not_read_as_the_current_one(self):
        from harness.cli import UsageError, _answer_as_identity, _as_identity

        asked = []

        class Host:
            def get(self, path):
                asked.append(path)
                return [{"id": "work", "current": True}, {"id": "play", "current": False}]

            def post(self, path, *given):
                asked.append(path)
                return {"text": "", "outcome": "answered"}

        def hook(name, ask):
            asked.append(name)
            return {"id": "work", "name": "work", "runtime": {"identity": "work"}}

        for blank in ("", "  "):
            args = SimpleNamespace(identity=blank, session=None, model=None, output_format="text")
            with patch("harness.extensions.first", return_value=hook), patch("harness.packages.activate"), \
                    patch("harness.host.Host.connect", return_value=Host()):
                for run in (lambda: _identity(args), lambda: _as_identity(args), lambda: _answer_as_identity(args, "hello")):
                    with self.assertRaisesRegex(UsageError, "--identity needs the ID of an identity"):
                        run()
        self.assertEqual(asked, [])


class _Host:
    def get(self, path):
        return {"chats": [{"chat": "main", "title": "Main conversation", "updated": 1},
                          {"chat": "c-1", "title": "Echo · Lin", "updated": 5}]}


class ConversationTest(unittest.TestCase):
    def test_continue_goes_on_with_the_main_conversation(self):
        self.assertIsNone(_the_chat(_Host(), "default", SimpleNamespace(continue_last=True, session=None), ask=False))

    def test_a_conversation_is_named_by_its_id_or_title(self):
        for name in ("c-1", "Echo · Lin", "lin"):
            self.assertEqual(_the_chat(_Host(), "default", SimpleNamespace(continue_last=False, session=name), ask=False), "c-1")


class CommandTest(unittest.TestCase):
    def said(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(list(words)), 0)
        return out.getvalue()

    def test_what_an_identity_no_longer_has_is_not_offered(self):
        from harness.cli import AGENT_LIBRARY, FIRST_USE

        self.assertNotIn("skills", FIRST_USE)
        self.assertEqual(AGENT_LIBRARY, ("tree", "memory"))
        sessions = self.said("sessions", "--help")
        for gone in ("new [TITLE]", "rename", "archive", "unpin", "delete CHAT"):
            self.assertNotIn(gone, sessions)
        completion = self.said("completion", "bash")
        for line in completion.splitlines():
            if line.strip().startswith(("agent)", "ghost)", "library)", "sessions)")):
                for gone in ("queue", "compact", "skills", "undo", "rename CHAT", "archive", "pin"):
                    self.assertNotIn(gone, line)


if __name__ == "__main__":
    unittest.main()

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

    def test_resume_opens_a_session_of_the_session_host_by_its_id_when_no_chat_has_it(self):
        from harness import cli, tui
        from harness.host import Host
        from harness.problems import Problem

        host = _Host()
        host.sessions = lambda all=False, limit=50: [SimpleNamespace(row={"id": "15fddf", "title": "a task"})]
        opened = []

        def open_with(session):
            start = SimpleNamespace(named=False, model_entry=None)
            args = SimpleNamespace(continue_last=False, session=session)
            with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), \
                    patch.object(cli, "_as_identity", return_value=True), patch.object(cli, "_starter", return_value=start), \
                    patch.object(cli, "_ready_model", return_value=None), \
                    patch.object(cli, "_identity", return_value={"id": "default", "name": "default"}), \
                    patch.object(Host, "connect", return_value=host), \
                    patch.object(cli, "_continued", side_effect=lambda given: (host, f"session {given.session}", 3)), \
                    patch.object(tui, "chat", side_effect=lambda *given, **options: opened.append((given, options))):
                self.assertEqual(cli._default(args), 0)
            return start

        start = open_with("15fddf")
        self.assertEqual(opened[-1], (("session 15fddf",), {"host": host, "start": start}))
        self.assertTrue(start.named)        # a session's chat, not the identity's
        self.assertIsNone(start.chat)
        start = open_with("c-1")            # a chat of the identity is still the chat
        self.assertEqual((opened[-1][0], start.chat, start.named), ((), "c-1", False))
        with self.assertRaises(Problem) as refused:
            open_with("nothing")
        self.assertEqual(refused.exception.code, "no_chat")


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

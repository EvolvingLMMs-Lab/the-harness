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


class LibraryWordTest(unittest.TestCase):
    """harness library tree | memory are the identity's, wherever the options stand."""

    def test_options_before_tree_and_memory_reach_the_identity_library(self):
        for words in (["tree"], ["--json", "tree"], ["--json", "memory"], ["--identity", "work", "tree"],
                      ["--identity", "work", "--json", "memory", "-q", "tree"], ["memory", "--json"]):
            with self.subTest(words=words), patch("harness.cli._agent_library", return_value=0) as agent, \
                    patch("harness.cli._library_command", return_value=0) as core:
                self.assertEqual(main(["library", *words]), 0)
                agent.assert_called_once_with(words)
                core.assert_not_called()

    def test_ls_and_show_stay_the_core_library(self):
        for words in (["--json"], ["--json", "ls"], ["show", "tree"], ["--json", "show", "memory"]):
            with self.subTest(words=words), patch("harness.cli._agent_library", return_value=0) as agent, \
                    patch("harness.cli._library_command", return_value=0) as core:
                self.assertEqual(main(["library", *words]), 0)
                agent.assert_not_called()
                core.assert_called_once()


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

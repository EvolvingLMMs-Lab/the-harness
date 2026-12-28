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


class StatusTest(unittest.TestCase):
    """`the-harness status` says of each identity how it is, also of one that cannot be opened or whose world is not open."""

    ROWS = [{"id": "a", "name": "Alice", "current": False, "error": "/home/agents/a/identity.json cannot be read: no JSON object"},
            {"id": "b", "name": "Bob", "current": True},
            {"id": "c", "name": "Cy", "current": False}]
    LIVES = {"b": {"paused": False, "busy": [], "state": "not open", "quota": {"left": 100},
                   "problem": {"state": "not open", "error": "the work directory /disk is not there", "fix": "put it back"}},
             "c": {"paused": False, "busy": [], "state": "running", "quota": {"left": 100}, "problem": None}}

    def report(self, host):
        from harness import cli

        with patch.object(cli, "_host_now", return_value=host), patch("harness.host.connectors.mcp_servers", return_value=[]), \
                patch("harness.host.connectors.agents", return_value=[]), patch("harness.host.login.status", return_value={"on": False}), \
                patch("harness.extensions.first", return_value=SimpleNamespace(list=lambda: self.ROWS)), patch("harness.packages.activate"):
            return cli.status_report()

    def host(self):
        asked = []

        def get(path):
            asked.append(path)
            if path == "/api/agent/identities":
                return self.ROWS
            if path.startswith("/api/agent/life?identity="):
                return self.LIVES[path.rpartition("=")[2]]  # a KeyError for the one that cannot be opened, as the host refuses it
            return {"channels": []}

        return SimpleNamespace(url="http://127.0.0.1:1", info=lambda: {"pid": 1, "started": 0}, get=get, asked=asked)

    def test_an_identity_that_cannot_be_opened_is_shown_with_the_others(self):
        from harness.cli import status_lines

        for host in (None, self.host()):
            with self.subTest(host=host is not None):
                report = self.report(host)
                self.assertEqual([row["id"] for row in report["identities"]], ["a", "b", "c"])
                self.assertEqual(report["identities"][0]["error"], self.ROWS[0]["error"])
                lines = [line for line in status_lines(report) if line.startswith("  identity")]
                self.assertEqual(len(lines), 3, lines)
                self.assertIn("a (Alice) · /home/agents/a/identity.json cannot be read: no JSON object", lines[0])
                self.assertIn("*b (Bob)", lines[1])
                self.assertFalse(any("none yet" in line for line in lines))

    def test_a_world_that_is_not_open_is_not_called_idle(self):
        from harness.cli import status_lines

        report = self.report(self.host())
        bob, cy = report["identities"][1:]
        self.assertEqual((bob["state"], bob["problem"], cy["state"]), ("not open", "the work directory /disk is not there", "running"))
        lines = [line for line in status_lines(report) if line.startswith("  identity")]
        self.assertTrue(lines[1].endswith("b (Bob) · not open: the work directory /disk is not there"), lines[1])
        self.assertTrue(lines[2].endswith("c (Cy) · idle"), lines[2])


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

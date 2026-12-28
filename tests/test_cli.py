"""The command line's own flags."""

import contextlib
import io
import json
import threading
import unittest
from unittest.mock import Mock, patch

import helpers  # noqa: F401  (the repository on sys.path)

from types import SimpleNamespace

from harness import __version__  # noqa: E402
from harness import cli  # noqa: E402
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


class RunJsonTest(unittest.TestCase):
    def run_task(self, turn, *flags):
        """the-harness run "task" over a conversation whose turn is `turn` and whose close writes
        the records of its end: (the status, what it printed, the conversation)."""
        args = cli.parser(packages=False).parse_args(["run", "task", "--model", "offline:test", *flags])
        closed, conversation = threading.Event(), Mock()

        def records(after=-1):
            yield from turn
            if closed.wait(5):
                yield {"event": "state", "status": "FINISHED", "reason": "closed"}

        conversation.records.side_effect = records
        conversation.close.side_effect = closed.set
        with patch.object(cli, "_starter", return_value=lambda *a, **kw: (Mock(), conversation)), \
                patch.object(cli, "_watch_sub_agents", return_value=threading.Event()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            status = cli._run_task(args)
        return status, out.getvalue(), conversation

    def test_json_prints_the_records_of_the_end_after_the_turn(self):
        answer = {"event": "agent_message", "text": "YES"}
        idle = {"event": "state", "status": "IDLE", "reason": "message"}
        turns = {"another agent": [answer, {"event": "external_turn_end", "stop_reason": "end_turn"}, idle],
                 "its own agent": [answer, {"event": "turn_result", "reason": "answer"},
                                   {"event": "state", "status": "IDLE", "reason": "answer"}]}
        for name, turn in turns.items():
            with self.subTest(agent=name):
                status, out, conversation = self.run_task(turn, "--json")
                self.assertEqual(status, 0)
                self.assertEqual([json.loads(line) for line in out.splitlines()],
                                 [*turn, {"event": "state", "status": "FINISHED", "reason": "closed"}])
                conversation.close.assert_called_once()
                # Without --json the command still ends with the turn, and closes once.
                status, out, conversation = self.run_task(turn, "-p")
                self.assertEqual((status, out), (0, "YES\n"))
                conversation.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

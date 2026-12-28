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


class RpcTest(unittest.TestCase):
    def drive(self, *lines):
        """run rpc fed `lines`: (what it wrote, the calls that started a conversation, the conversation)."""
        args = cli.parser(packages=False).parse_args(["run", "rpc", "--model", "offline:test"])
        ended, conversation, start = threading.Event(), Mock(run="r1"), Mock()

        def records():
            ended.wait(5)
            yield {"event": "state", "status": "FINISHED"}

        conversation.records.side_effect = records
        conversation.close.side_effect = ended.set
        start.return_value = (Mock(), conversation)
        text = "".join(json.dumps(line) + "\n" for line in lines)
        with patch.object(cli, "_starter", return_value=start), \
                patch.object(cli, "_watch_sub_agents", return_value=threading.Event()), \
                patch("sys.stdin", io.StringIO(text)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli._rpc(args), 0)
        return [json.loads(line) for line in out.getvalue().splitlines()], start, conversation

    def test_files_that_are_not_a_list_of_paths_are_a_line_error(self):
        refused = {"type": "error", "message": "ValueError: files must be a list of paths"}
        wrote, start, conversation = self.drive(
            {"type": "prompt", "text": "one", "files": 42},
            {"type": "prompt", "text": "two", "files": "notes.txt"},
            {"type": "prompt", "text": "three", "files": ["notes.txt"]},
            {"type": "message", "text": "four", "files": 42},
            {"type": "steer", "text": "five", "files": [7]},
            {"type": "message", "text": "six", "files": ["more.txt"]},
            {"type": "message", "text": "seven", "files": None})
        self.assertEqual(wrote[:6], [refused, refused, {"type": "started", "run": "r1"}, refused, refused,
                                     {"type": "record", "record": {"event": "state", "status": "FINISHED"}}])
        start.assert_called_once()
        self.assertEqual((start.call_args.args[0], start.call_args.kwargs["files"]), ("three", ["notes.txt"]))
        conversation.steer.assert_not_called()
        self.assertEqual([(call.args, call.kwargs) for call in conversation.send_message.call_args_list],
                         [(("six",), {"files": ["more.txt"]}), (("seven",), {})])


if __name__ == "__main__":
    unittest.main()

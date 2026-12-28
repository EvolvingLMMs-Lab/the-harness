"""The command line's own flags."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import helpers  # noqa: F401  (the repository on sys.path)

from types import SimpleNamespace

from harness import __version__  # noqa: E402
from harness import cli  # noqa: E402
from harness.cli import _identity, _the_chat, main  # noqa: E402
from harness.core.episodes import Follow, read_records  # noqa: E402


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


class ReplayTest(unittest.TestCase):
    def failed(self, *words):
        """(exit status, stderr) of a command that fails, as a program reads it."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            status = cli._guarded(lambda: cli._replay(cli.parser(packages=False).parse_args(list(words))))
        return status, err.getvalue()

    @unittest.skipIf(os.name == "nt", "Windows drops the blanks at the end of a folder's name")
    def test_a_directory_whose_name_ends_in_a_blank_is_not_its_sibling(self):
        from harness.host import resolve_run

        with tempfile.TemporaryDirectory() as temporary:
            for name, text in (("copy", "YES"), ("copy ", "BLUE")):
                run = Path(temporary) / name
                run.mkdir()
                (run / "events.jsonl").write_text(json.dumps({"seq": 0, "event": "agent_message", "text": text}) + "\n")
            for typed, text in ((f"{temporary}/copy", "YES"), (f"{temporary}/copy ", "BLUE"), (f"{temporary}/copy /.", "BLUE")):
                with self.subTest(typed):
                    self.assertEqual(read_records(resolve_run(typed, sessions=False))[0]["text"], text)

    def test_a_trace_line_that_is_no_record_is_an_error_a_program_reads(self):
        with tempfile.TemporaryDirectory() as temporary:
            for line in ("null", "[]", "3"):
                Path(temporary, "events.jsonl").write_text('{"seq":0,"event":"reset","turn":0,"time":1}\n' + line + "\n")
                with self.subTest(line):
                    status, said = self.failed("replay", temporary, "--json")
                    self.assertEqual(status, 1)
                    self.assertEqual(json.loads(said), {"error": f"ValueError: a trace line is not a record: {line}"})
                    with self.assertRaises(ValueError):
                        Follow(Path(temporary)).next()


if __name__ == "__main__":
    unittest.main()

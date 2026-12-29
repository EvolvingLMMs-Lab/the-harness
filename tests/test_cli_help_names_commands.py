"""The commands that the-harness run --help sends people to exist."""
from __future__ import annotations

import contextlib
import io
import unittest

import helpers  # noqa: F401  (the repository on sys.path)

from harness.cli import core_commands, main  # noqa: E402


class RunHelpTest(unittest.TestCase):
    def help(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stopped:
            main(["run", "--help"])
        self.assertEqual(stopped.exception.code, 0)
        return " ".join(out.getvalue().split())

    def test_workspace_kinds_are_listed_by_a_command_there_is(self):
        text = self.help()
        self.assertNotIn("harness packages", text)
        self.assertIn("the-harness list shows them", text)
        self.assertIn("list", core_commands())

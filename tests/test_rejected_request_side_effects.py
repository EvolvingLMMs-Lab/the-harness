"""A request that is refused changes nothing: a usage query with a wrong stretch leaves the 24 hour
limit as it was."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness_agent import cli, host


class Home(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        patch = mock.patch.dict(os.environ, {"HARNESS_HOME": folder.name, "HARNESS_DATA": str(Path(folder.name) / "data")})
        patch.start()
        self.addCleanup(patch.stop)

    def limit(self, identity="work"):
        return host.usage(None, {"identity": identity})["quota"]["limit"]

    def command(self, run, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = run(list(arguments))
        return code, out.getvalue(), err.getvalue()


class UsageTests(Home):
    def setUp(self):
        super().setUp()
        host.identity_change(None, {"action": "new", "id": "work", "limit": 10})
        self.assertEqual(self.limit(), 10.0)

    def test_the_command_line_keeps_the_limit_when_the_days_are_wrong(self):
        code, _out, err = self.command(cli.usage, "--identity", "work", "--limit", "none", "--from", "2026-02-30")
        self.assertEqual((code, self.limit()), (2, 10.0))
        self.assertIn("YYYY-MM-DD", err)
        code, _out, _err = self.command(cli.usage, "--identity", "work", "--limit", "5", "--from", "2026-13-01")
        self.assertEqual((code, self.limit()), (2, 10.0))
        code, _out, _err = self.command(cli.usage, "--identity", "work", "--fill", "--limit", "none",
                                        "--from", "2026-03-02", "--to", "2026-03-01")
        self.assertEqual((code, self.limit()), (2, 10.0))

    def test_the_command_line_still_changes_the_limit_with_a_stretch_that_is_right(self):
        code, _out, _err = self.command(cli.usage, "--identity", "work", "--limit", "5", "--range", "week")
        self.assertEqual((code, self.limit()), (0, 5.0))
        code, _out, _err = self.command(cli.usage, "--identity", "work", "--limit", "none", "--from", "2026-02-01")
        self.assertEqual((code, self.limit()), (0, None))

    def test_the_host_keeps_the_limit_when_the_stretch_is_wrong(self):
        with self.assertRaisesRegex(ValueError, "today, week, month"):
            host.usage(None, {"identity": "work", "range": "yesterday", "limit": None})
        self.assertEqual(self.limit(), 10.0)
        with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
            host.usage(None, {"identity": "work", "from": "2026-02-30", "limit": 5})
        self.assertEqual(self.limit(), 10.0)

    def test_the_host_still_changes_the_limit_with_a_stretch_that_is_right(self):
        self.assertEqual(host.usage(None, {"identity": "work", "range": "week", "limit": 5})["quota"]["limit"], 5.0)
        self.assertEqual(host.usage(None, {"identity": "work", "limit": None})["quota"]["limit"], None)

"""A request that is refused changes nothing: a usage query with a wrong stretch leaves the 24 hour
limit as it was, and an identity that is not created leaves no identity and no owner name behind."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness.problems import Problem
from harness_agent import cli, host
from harness_agent.identity import presets
from harness_agent.memory import state
from harness_agent.memory.state import IdentityError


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


class NewIdentityTests(Home):
    def ids(self):
        return sorted(state.identities())

    def test_a_limit_that_cannot_be_set_creates_no_identity(self):
        for wrong in (0, 5000, "ten", True):
            with self.assertRaises(Problem) as refused:
                host.identity_change(None, {"action": "new", "id": "capped", "name": "Quota", "limit": wrong})
            self.assertEqual(refused.exception.code, "quota_limit")
            self.assertEqual(self.ids(), [])
        rows = host.identity_change(None, {"action": "new", "id": "capped", "name": "Quota", "limit": 3})
        self.assertEqual(([row["id"] for row in rows], self.limit("capped")), (["capped"], 3.0))

    def test_the_first_run_with_a_limit_that_cannot_be_set_creates_no_identity_either(self):
        host.identity_change(None, {"action": "new", "id": "work"})
        with self.assertRaises(Problem) as refused:
            host.identity_change(None, {"action": "setup", "id": "work", "new_id": "other", "name": "Other", "limit": 0})
        self.assertEqual((refused.exception.code, self.ids()), ("quota_limit", ["work"]))

    def test_an_identity_that_is_not_created_leaves_the_owner_name_as_it_was(self):
        host.identity_change(None, {"action": "new", "id": "gold", "owner_name": "Ada"})
        self.assertEqual(presets.read_owner_profile().get("owner_name"), "Ada")
        with self.assertRaises(IdentityError):
            host.identity_change(None, {"action": "new", "id": "gold", "name": "Taken", "owner_name": "Mallory"})
        with self.assertRaises(Problem):
            host.identity_change(None, {"action": "new", "id": "silver", "owner_name": "Mallory", "limit": 0})
        with self.assertRaises(Problem):
            host.identity_change(None, {"action": "steal", "id": "gold", "owner_name": "Mallory"})
        self.assertEqual(presets.read_owner_profile().get("owner_name"), "Ada")
        host.identity_change(None, {"action": "new", "id": "silver", "owner_name": "Grace"})
        self.assertEqual(presets.read_owner_profile().get("owner_name"), "Grace")

    def test_the_command_line_leaves_the_owner_name_too(self):
        code, _out, _err = self.command(cli.main, "new", "gold", "--owner-name", "Ada")
        self.assertEqual((code, presets.read_owner_profile().get("owner_name")), (0, "Ada"))
        code, _out, err = self.command(cli.main, "new", "gold", "--owner-name", "Mallory")
        self.assertNotEqual(code, 0)
        self.assertIn("exists already", err)
        self.assertEqual(presets.read_owner_profile().get("owner_name"), "Ada")

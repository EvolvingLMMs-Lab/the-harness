"""the-harness agents: what it adds is what it lists, tests and runs."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "external-agents"))

from harness.host import connectors  # noqa: E402
from harness_external_agents import cli  # noqa: E402


def run(*words):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(words))
    return status, out.getvalue(), err.getvalue()


class AgentsCliTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        # Codex is on this computer, as its registry name says; nothing is asked of a real agent.
        found = [{"kind": "agent", "provider": "acp:codex-acp", "name": "Codex", "plan": "", "installed": True,
                  "signed_in": True, "sign_in": "", "model": "default"}]
        mock.patch("harness.onboarding.agent_sources", lambda wait=True: found).start()

    def tearDown(self):
        mock.patch.stopall()
        self.env.stop()
        self.folder.cleanup()

    def kept(self):
        return json.loads((Path(self.folder.name) / "external-agents.json").read_text(encoding="utf-8"))

    def test_a_command_keeps_the_two_hyphens_that_are_its_own(self):
        self.assertEqual(run("add", "same", "--", sys.executable, "first", "--", "last")[0], 0)
        self.assertEqual(self.kept()["acp:custom/same"]["argv"], [sys.executable, "first", "--", "last"])
        self.assertEqual(run("add", "--env", "SOME_KEY", "plain", "--", sys.executable, "-c", "pass")[0], 0)
        self.assertEqual(self.kept()["acp:custom/plain"], {"argv": [sys.executable, "-c", "pass"], "env": ["SOME_KEY"]})

    def test_an_editor_file_whose_args_are_one_text_installs_nothing_for_that_server(self):
        editor = Path(self.folder.name) / "acp.json"
        editor.write_text(json.dumps({"acpServers": {"bad": {"command": sys.executable, "args": "--verbose"},
                                                     "good": {"command": sys.executable, "args": ["--", "x"]},
                                                     "bare": {"command": sys.executable}}}), encoding="utf-8")
        status, out, err = run("import-editor", "jetbrains", str(editor), "--trust")
        self.assertEqual(status, 0)
        self.assertIn("Skipped bad", err)
        self.assertEqual(self.kept(), {"acp:custom/good": {"argv": [sys.executable, "--", "x"]},
                                       "acp:custom/bare": {"argv": [sys.executable]}})
        self.assertEqual(json.loads(out), self.kept())

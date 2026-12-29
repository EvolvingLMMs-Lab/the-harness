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

    def test_a_terminal_agent_and_a_cloud_provider_that_were_saved_are_listed_and_got(self):
        self.assertEqual(run("add", "--terminal", "localterm", "--", sys.executable, "-c", "pass")[0], 0)
        cloud = Path(self.folder.name) / "cloud.json"
        cloud.write_text('{"project": "qa"}', encoding="utf-8")
        self.assertEqual(run("configure-cloud", "openai", str(cloud))[0], 0)
        status, out, _ = run("list", "--json")
        rows = {row["id"]: row for row in json.loads(out)}
        self.assertEqual({key: (rows[key]["kind"], rows[key]["state"]) for key in rows if not key.startswith("acp:")},
                         {"terminal:localterm": ("terminal", "connected"), "cloud:openai": ("cloud", "connected")})
        self.assertIn("acp:codex-acp", rows)
        out = run("list")[1]
        self.assertRegex(out, r"terminal:localterm +localterm +connected")
        self.assertRegex(out, r"cloud:openai +openai +connected")
        status, out, err = run("get", "terminal:localterm", "--json")
        self.assertEqual((status, json.loads(out)["id"]), (0, "terminal:localterm"), err)
        self.assertEqual(run("get", "cloud:openai")[0], 0)
        # One that was not set up is not listed, and one removed is gone.
        self.assertNotIn("terminal:aider", rows)
        self.assertNotIn("cloud:anthropic", rows)
        self.assertEqual(run("rm", "terminal:localterm")[0], 0)
        self.assertEqual(run("get", "terminal:localterm")[0], 1)

    def test_the_test_that_add_suggests_is_of_the_agent_just_added(self):
        status, out, _ = run("add", "codex-acp", "--", sys.executable, "-c", "pass")
        self.assertEqual(status, 0)
        suggested = out.split("the-harness agents test ")[1].split()[0]
        self.assertEqual(connectors._agent_id(suggested), "acp:custom/codex-acp")
        self.assertEqual(connectors._agent_id("codex-acp"), "acp:codex-acp")   # the short name is the registry's
        with mock.patch.object(connectors, "_hook", return_value=lambda *args, **kwargs: None):
            out = run("add", "gemini")[1]
        self.assertIn("the-harness agents test gemini tries it", out)

    def test_a_tested_agent_is_said_to_be_connected_not_to_have_answered(self):
        with mock.patch.object(connectors, "agent_test", return_value={"id": "acp:custom/mine", "seconds": 0.2,
                                                                       "reply": "ok"}):
            status, out, _ = run("test", "mine")
        self.assertEqual((status, out.strip()), (0, "✓ acp:custom/mine connected in 0.2 s"))

    def test_a_tested_agent_has_no_reply_as_json_since_nothing_was_asked(self):
        from harness import onboarding

        with mock.patch.object(onboarding, "prepare_agent"), mock.patch.object(onboarding, "_declared", return_value={}), \
                mock.patch.object(onboarding, "_cache_offered"):
            status, out, _ = run("test", "acp:codex-acp", "--json")
        self.assertEqual(status, 0)
        self.assertEqual((json.loads(out)["id"], json.loads(out)["reply"]), ("acp:codex-acp", ""))

    def test_an_editor_file_that_is_no_object_is_refused_with_its_usage(self):
        editor = Path(self.folder.name) / "editor.json"
        editor.write_text("[]\n", encoding="utf-8")
        for kind in ("zed", "jetbrains"):
            with self.subTest(kind):
                with self.assertRaises(SystemExit) as refused:
                    run("import-editor", "--trust", kind, str(editor))
                self.assertEqual(refused.exception.code, 2)
        self.assertFalse((Path(self.folder.name) / "external-agents.json").exists())

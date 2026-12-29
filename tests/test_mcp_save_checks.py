"""What is saved for an MCP server is checked first: what cannot work is refused with its
reason, and an import says what it added before it says what it could not add."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness import cli
from harness.host import connectors
from harness.problems import Problem


def run(*words):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cli.main(list(words))
    return status, out.getvalue(), err.getvalue()


class SaveCheckTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        mock.patch.object(connectors, "_wants_sign_in", return_value=False).start()

    def tearDown(self):
        mock.patch.stopall()
        self.env.stop()
        self.folder.cleanup()

    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(Problem) as refused:
            call(*args, **kwargs)
        self.assertEqual(refused.exception.code, code)
        return refused.exception

    def test_an_import_says_what_it_added_when_a_later_server_cannot_be_added(self):
        config = Path(self.folder.name) / "mcp.json"
        config.write_text(json.dumps({"servers": {"good": {"command": "files-server"},
                                                  "bad": {"url": "ftp://127.0.0.1/"},
                                                  "last": {"command": "other-server"}}}), encoding="utf-8")
        status, out, err = run("mcp", "import", str(config))
        self.assertEqual(status, 1)
        self.assertIn("Added 2 MCP servers: good, last", out)
        self.assertIn("Not added bad: 'ftp://127.0.0.1/' is not an http(s) address", err)
        self.assertEqual([row["name"] for row in connectors.mcp_servers()], ["good", "last"])

    def test_two_names_that_differ_only_by_case_or_punctuation_are_not_kept_as_one_secret(self):
        problem = self.refused("mcp_value", connectors.mcp_add, "cases", command="files-server",
                               env={"QA": "red", "qa": "blue"})
        self.assertIn("QA and qa", problem.reason)
        self.assertNotIn("blue", str(problem))
        self.refused("mcp_value", connectors.mcp_add, "heads", url="https://mcp.example.com/mcp",
                     headers={"X-QA": "red", "X_QA": "blue"})
        self.assertEqual(connectors.mcp_servers(), [])
        self.assertEqual(run("mcp", "add", "--env", "QA=red", "--env", "qa=blue", "cases", "--", "files-server")[0], 1)
        connectors.mcp_add("cases", command="files-server", env={"QA": "red"})
        self.refused("mcp_value", connectors.mcp_update, "cases", env={"QA": None, "qa": "blue"})
        self.assertEqual(connectors.mcp_servers()[0]["env"], ["QA"])

    def test_arguments_given_as_one_text_are_not_saved_letter_by_letter(self):
        problem = self.refused("mcp_target", connectors.mcp_add, "badargs", command="/usr/bin/true", args="--verbose")
        self.assertIn("list", problem.reason)
        self.assertEqual(connectors.mcp_servers(), [])
        connectors.mcp_add("files", command="files-server", args=["--root", "/data"])
        self.refused("mcp_target", connectors.mcp_update, "files", args="--verbose")
        self.refused("mcp_target", connectors.mcp_update, "files", command="other", args="--verbose")
        row = connectors.mcp_update("files", args=("--root", "/srv"))
        self.assertEqual((row["command"], row["args"]), ("files-server", ["--root", "/srv"]))

    def test_a_timeout_that_no_server_can_meet_is_not_saved(self):
        for timeout in (0, -5, "0", float("inf"), float("nan"), "soon", True, 10**400, 10**5000):
            self.refused("mcp_value", connectors.mcp_add, "zero", command="files-server", timeout=timeout)
        self.assertEqual(connectors.mcp_servers(), [])
        connectors.mcp_add("files", command="files-server", timeout="30")
        self.refused("mcp_value", connectors.mcp_update, "files", timeout=0)
        connectors.mcp_update("files", timeout=1.5)
        from harness.settings import Settings

        self.assertEqual(Settings(self.folder.name).get()["connectors"][0]["timeout_seconds"], 1.5)

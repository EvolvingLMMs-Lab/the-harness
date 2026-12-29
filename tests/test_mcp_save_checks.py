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

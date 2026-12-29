"""What a test of an MCP server keeps: a failure when the server lists what is no tool."""
import contextlib
import io
import os
from pathlib import Path
import sys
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


# An MCP server over stdio that answers tools/list with the JSON given as its argument.
SERVER = '''import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    result = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "t", "version": "1"}}
    if message["method"] == "tools/list":
        result = json.loads(sys.argv[1])
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
'''
TOOLS = '{"tools": [{"name": "convert", "description": "Convert a value", "inputSchema": {}}]}'


class TestResultTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.server = Path(self.folder.name) / "server.py"
        self.server.write_text(SERVER, encoding="utf-8")

    def tearDown(self):
        mock.patch.stopall()
        self.env.stop()
        self.folder.cleanup()

    def row(self, name):
        return next(row for row in connectors.mcp_servers() if row["name"] == name)

    def test_a_server_that_lists_what_is_no_tool_fails_its_test(self):
        for number, answer in enumerate(('{"tools": [null]}', "null", '{"tools": "read"}', '{"tools": [{"title": "x"}]}')):
            name = f"broken-{number}"
            connectors.mcp_add(name, command=sys.executable, args=[str(self.server), answer])
            with self.assertRaises(Problem) as failed:
                connectors.mcp_test(name)
            self.assertEqual(failed.exception.code, "mcp_failed", answer)
            self.assertIn("not a list of tools", failed.exception.reason)
            self.assertEqual((self.row(name)["state"], self.row(name)["checked"]["ok"]), ("failed", False))
        status, out, err = run("mcp", "test", "broken-0")
        self.assertEqual(status, 1)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("mcp_failed", err)

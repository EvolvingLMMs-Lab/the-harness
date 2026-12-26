"""Regression tests enforcing the per-tool MCP schema byte cap (<= 1,800 B) so ACP clients
never silently drop host tools like `life__chat` or `life__tree_evolve` at their 2 KB limit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_external_agents.tool_bridge import (
    HostToolServer,
)


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class TestMcpToolSchemaCap(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")

    def tearDown(self):
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_progressive_trimming_preserves_structure_within_per_tool_cap(self):
        def verbose_tool(**kwargs):
            return {"ok": True}

        verbose_tool._mcp_description = "Very long top-level tool description. " * 25
        verbose_tool._mcp_schema = {
            "type": "object",
            "properties": {
                "op": {
                    "type": "string",
                    "enum": ["open", "send", "read", "list", "stop", "archive"],
                    "description": "Operation description " * 20,
                },
                "items_arg": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Items list explanation " * 20,
                },
                "flag": {
                    "type": "boolean",
                    "description": "Boolean toggle explanation " * 20,
                },
            },
            "required": ["op"],
            "additionalProperties": False,
        }

        srv = HostToolServer({"life": {"verbose": verbose_tool}}, max_tool_schema_bytes=600)
        try:
            descs = srv.list_descriptors()
            self.assertEqual(len(descs), 1)
            d = descs[0]
            self.assertLessEqual(_byte_len(d), 600)
            schema = d["inputSchema"]
            self.assertEqual(set(schema["properties"].keys()), {"op", "items_arg", "flag"})
            self.assertEqual(schema["properties"]["op"]["type"], "string")
            self.assertEqual(schema["properties"]["op"]["enum"], ["open", "send", "read", "list", "stop", "archive"])
            self.assertEqual(schema["properties"]["items_arg"]["items"], {"type": "string"})
            self.assertEqual(schema["properties"]["flag"]["type"], "boolean")
            self.assertEqual(schema["required"], ["op"])
            self.assertIs(schema["additionalProperties"], False)
        finally:
            srv.close()

if __name__ == "__main__":
    unittest.main()

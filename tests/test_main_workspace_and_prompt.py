"""Contracts for the agent personal workspace bound to MAIN chat, L4 disk quota
enforcement, and zero-prior main-chat / native_agent system prompt framing."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import settings as harness_settings
from harness_agent import host as agent_host
from harness_agent.memory import state as agent_state


class TestMainWorkspaceAndPrompt(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        harness_settings.reload() if hasattr(harness_settings, "reload") else None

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

    def test_custom_workspace_path_creation_and_isolation_validation(self):
        custom_ws = (self.root / "custom-home-space").resolve()
        created = agent_state.create(
            "custom-bot",
            display="Custom Bot",
            settings={"agent.workspace_path": str(custom_ws), "agent.workspace_quota_mb": 256},
        )
        self.assertEqual(created.workspace_dir(create=False), custom_ws)
        self.assertTrue(custom_ws.is_dir())
        self.assertEqual(created.workspace_quota_mb(), 256)

        # Reject relative path, identity runtime directory, ancestor containing identity dir, and internal subdirs.
        for bad in (
            "relative/path",
            str(created.directory),
            str(created.directory.parent),
            str(created.directory / "tree"),
            str(created.directory / "memory"),
        ):
            with self.assertRaises(ValueError, msg=f"expected rejection for {bad!r}"):
                created.set_setting("workspace_path", bad)

        # Host init settings extraction supports workspace_path and workspace_quota_mb.
        extracted = agent_host._extract_init_settings({
            "workspace_path": str(custom_ws),
            "workspace_quota_mb": 0,
        })
        self.assertEqual(extracted["agent.workspace_path"], str(custom_ws))
        self.assertEqual(extracted["agent.workspace_quota_mb"], 0)

if __name__ == "__main__":
    unittest.main()

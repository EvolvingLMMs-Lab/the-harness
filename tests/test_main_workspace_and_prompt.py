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

    def test_a_chosen_work_directory_and_where_none_can_be(self):
        chosen = (self.root / "custom-home-space").resolve()
        created = agent_state.create("custom-bot", display="Custom Bot", work_directory=str(chosen))
        self.assertEqual((created.world_directory, created.world_storage), (chosen, chosen / agent_state.STORAGE))
        self.assertTrue(chosen.is_dir())
        self.assertFalse((created.directory / "world").exists())

        # A relative path, the data of The Harness and what is around it, and any place where the host writes itself.
        for bad in ("relative/path", str(created.directory), str(created.root), str(created.root.parent), str(self.root), str(created.directory / "tree"),
                    str(created.root / "new")):
            with self.assertRaises(agent_state.WorkspaceError, msg=f"expected rejection for {bad!r}"):
                agent_state.create("other", work_directory=bad)
        self.assertEqual(agent_state.identities(), ["custom-bot"])
        self.assertEqual(agent_host._chosen({"work_directory": str(chosen)})["settings"], {})


if __name__ == "__main__":
    unittest.main()

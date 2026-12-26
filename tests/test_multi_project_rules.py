"""/api/app/rules lists the instruction files of the connected folders and writes one of them."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


class WorkspaceRulesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home_dir = self.root / "home"
        self.data_dir = self.root / "data"
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._prev_env = {
            "HARNESS_DATA": os.environ.get("HARNESS_DATA"),
            "HARNESS_HOME": os.environ.get("HARNESS_HOME"),
        }
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.home_dir)

    def tearDown(self):
        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _make_server(self, *, proj_a: Path, proj_b: Path):
        from harness_agent.memory.state import Identity

        ident = Identity("default", root=self.data_dir / "agents", create=True)
        rows = [{"workspace": name, "place": place, "title": title, "state": state} for name, place, title, state in (
            ("a", {"folder": str(proj_a)}, "Alpha", "connected"), ("b", {"folder": str(proj_b)}, "Beta", "connected"),
            ("gone", {"folder": str(self.root)}, "Gone", "disconnected"), ("far", {"ssh": {"target": "ada@far", "folder": "/srv"}}, "Far", "connected"))]
        life = SimpleNamespace(identity=ident, world_terminal=SimpleNamespace(rows=lambda: rows))
        agent_svc = SimpleNamespace(
            life=lambda _id=None: life if (_id in (None, "default")) else None,
            list=lambda: [{"id": "default", "folder": str(ident.directory), "name": "Ghost", "current": True}],
        )
        return SimpleNamespace(
            background={"agent": agent_svc},
            app=SimpleNamespace(directory=self.data_dir),
        )

    def test_lists_the_connected_folders_the_open_one_first_and_writes_each(self):
        from harness_app import host as app_host

        proj_a = self.root / "alpha"
        proj_b = self.root / "beta"
        proj_a.mkdir()
        proj_b.mkdir()
        (proj_a / "AGENTS.md").write_text("# Alpha rules\n", encoding="utf-8")
        (proj_b / "CLAUDE.md").write_text("# Beta claude\n", encoding="utf-8")

        srv = self._make_server(proj_a=proj_a, proj_b=proj_b)
        res = app_host.rules(srv, {"identity": "default", "workspace": "b"})
        self.assertEqual([(one["workspace"], one["title"], one["active"]) for one in res["workspaces"]], [("b", "Beta", True), ("a", "Alpha", False)])
        self.assertEqual([(one["name"], one["exists"]) for one in res["workspaces"][0]["files"]], [("AGENTS.md", False), ("CLAUDE.md", True)])

        # One is written, the other stays
        app_host.rules(srv, {
            "identity": "default",
            "workspace": "b",
            "scope": "workspace",
            "file": "AGENTS.md",
            "text": "# Updated Beta\n",
        })
        self.assertEqual((proj_b / "AGENTS.md").read_text(encoding="utf-8"), "# Updated Beta\n")
        self.assertEqual((proj_a / "AGENTS.md").read_text(encoding="utf-8"), "# Alpha rules\n")

    def test_rejects_what_is_not_connected(self):
        from harness_app import host as app_host

        proj_a, proj_b = self.root / "alpha", self.root / "beta"
        proj_a.mkdir()
        proj_b.mkdir()
        (proj_a / "AGENTS.md").write_text("# Alpha\n", encoding="utf-8")
        srv = self._make_server(proj_a=proj_a, proj_b=proj_b)
        with self.assertRaisesRegex(ValueError, "no connected folder"):
            app_host.rules(srv, {
                "identity": "default",
                "workspace": "gone",
                "scope": "workspace",
                "file": "AGENTS.md",
                "text": "# Should not overwrite Alpha\n",
            })
        self.assertEqual((proj_a / "AGENTS.md").read_text(encoding="utf-8"), "# Alpha\n")

    def test_rejects_a_symlink_out_of_the_folder(self):
        from harness_app import host as app_host

        folder, outside = self.root / "beta", self.root / "outside.md"
        folder.mkdir()
        outside.write_text("original\n", encoding="utf-8")
        try:
            (folder / "AGENTS.md").symlink_to(outside)
        except OSError:
            self.skipTest("this user may not create symlinks")
        srv = self._make_server(proj_a=self.root, proj_b=folder)
        with self.assertRaisesRegex(ValueError, "outside the folder"):
            app_host.rules(srv, {
                "identity": "default",
                "workspace": "b",
                "scope": "workspace",
                "file": "AGENTS.md",
                "text": "# Symlink escape\n",
            })
        self.assertEqual(outside.read_text(encoding="utf-8"), "original\n")

if __name__ == "__main__":
    unittest.main()

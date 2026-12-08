"""Regression tests for deleting identities and Git behavior-tree dirs containing read-only objects on Windows."""
import os
from pathlib import Path
import stat
import tempfile
from unittest import TestCase

import helpers  # noqa: F401  (source paths)

from harness_agent.memory import state
from harness_agent.tree import tree_git


class IdentityDeleteReadOnlyTests(TestCase):
    def test_delete_identity_removes_readonly_git_tree_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agents"
            ident = state.create("fable", root=root)
            repo = ident.directory / "tree"
            tree_git.init_tree_repo(repo)
            # Ensure a read-only file exists under tree/.git/objects/info/commit-graph across all OSes
            # (on Windows git gc already marks it read-only).
            cg = repo / ".git" / "objects" / "info" / "commit-graph"
            if not cg.exists():
                cg.parent.mkdir(parents=True, exist_ok=True)
                cg.write_bytes(b"CGPH")
            os.chmod(cg, stat.S_IREAD)
            state.delete("fable", root=root)
            self.assertFalse(ident.directory.exists())
            self.assertNotIn("fable", state.identities(root=root))

    def test_init_tree_repo_overwrites_partial_readonly_git_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "tree"
            cg = repo / ".git" / "objects" / "info" / "commit-graph"
            cg.parent.mkdir(parents=True, exist_ok=True)
            cg.write_bytes(b"CGPH")
            os.chmod(cg, stat.S_IREAD)
            try:
                tree_git.init_tree_repo(repo)
                self.assertTrue((repo / "manifest.json").is_file())
                self.assertTrue((repo / "nodes").is_dir())
            finally:
                state.rmtree_force(repo, ignore_errors=True)

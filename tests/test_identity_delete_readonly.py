"""Regression tests for deleting identities whose folder contains read-only objects on Windows."""
import os
from pathlib import Path
import stat
import tempfile
from unittest import TestCase

import helpers  # noqa: F401  (source paths)

from harness_agent.memory import state


class IdentityDeleteReadOnlyTests(TestCase):
    def test_delete_identity_removes_readonly_git_tree_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agents"
            ident = state.create("fable", root=root)
            repo = ident.directory / "tree"
            # A repository that an earlier version made; git marks some of its files read-only.
            cg = repo / ".git" / "objects" / "info" / "commit-graph"
            cg.parent.mkdir(parents=True)
            cg.write_bytes(b"CGPH")
            os.chmod(cg, stat.S_IREAD)
            state.delete("fable", root=root)
            self.assertFalse(ident.directory.exists())
            self.assertNotIn("fable", state.identities(root=root))

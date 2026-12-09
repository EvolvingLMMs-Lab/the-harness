"""Regression tests blocking Git option/argument injection in TreeGitRepo."""

from pathlib import Path
import tempfile
import unittest

from harness_agent.tree import tree_git


class TreeGitOptionInjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo_dir = self.root / "tree"
        tree_git.init_tree_repo(self.repo_dir)
        self.repo = tree_git.TreeGitRepo(self.repo_dir)

    def test_diff_rejects_output_flag_injection_without_touching_external_file(self):
        victim = self.root / "SOUL.md"
        victim.write_text("KEEP_INTACT", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.repo.diff(ref_a=f"--output={victim}")
        with self.assertRaises(ValueError):
            self.repo.diff(ref_a="HEAD", ref_b=f"--output={victim}")
        self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP_INTACT")

    def test_branch_rejects_flag_injection_and_preserves_existing_branches(self):
        self.repo.branch("feature-safe")
        self.assertIn("feature-safe", self.repo.branches())
        with self.assertRaises(ValueError):
            self.repo.branch("-D", start_point="feature-safe", delete=False)
        with self.assertRaises(ValueError):
            self.repo.branch("feature-2", start_point="--force")
        self.assertIn("feature-safe", self.repo.branches())

    def test_other_git_ops_reject_leading_dash_and_ext_remote(self):
        with self.assertRaises(ValueError):
            self.repo.checkout("--orphan")
        with self.assertRaises(ValueError):
            self.repo.checkout("ok-branch", create=True, start_point="--track")
        with self.assertRaises(ValueError):
            self.repo.merge("--allow-unrelated-histories")
        with self.assertRaises(ValueError):
            self.repo.rebase("--exec=id")
        with self.assertRaises(ValueError):
            self.repo.cherry_pick("--strategy=ours")
        with self.assertRaises(ValueError):
            self.repo.revert("--no-commit")
        with self.assertRaises(ValueError):
            self.repo.reset("--soft")
        with self.assertRaises(ValueError):
            self.repo.create_tag("-d")
        with self.assertRaises(ValueError):
            self.repo.list_tags("-l")
        with self.assertRaises(ValueError):
            self.repo.pull(remote="--upload-pack=id")
        with self.assertRaises(ValueError):
            self.repo.pull(remote="ext::sh -c id")
        with self.assertRaises(ValueError):
            self.repo.pull(remote="origin", branch="--rebase")

    def test_valid_git_operations_still_work(self):
        created = self.repo.branch("exp/test-1")
        self.assertEqual(created["created"], "exp/test-1")
        tag = self.repo.create_tag("backup-v1", message="snapshot")
        self.assertTrue(tag["ok"])
        self.assertIn("backup-v1", self.repo.list_tags("backup-"))
        self.assertIsInstance(self.repo.diff("HEAD"), str)
        self.assertIsInstance(self.repo.diff("HEAD", "exp/test-1"), str)
        deleted = self.repo.branch("exp/test-1", delete=True)
        self.assertEqual(deleted["deleted"], "exp/test-1")


if __name__ == "__main__":
    unittest.main()

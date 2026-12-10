"""Regression tests blocking Git option/argument injection in TreeGitRepo."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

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


class TreeGitDiscoveryTests(unittest.TestCase):
    def test_git_is_discovered_after_initial_miss(self):
        git = shutil.which("git")
        if git is None:
            self.skipTest("Git is required for the recovery integration test")
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            with mock.patch.object(tree_git.shutil, "which", side_effect=[None, git, git]):
                self.assertFalse(tree_git.git_available())
                self.assertTrue(tree_git.git_available())
                result = tree_git._run_git(repo, "--version")
            self.assertEqual(result.returncode, 0)
            self.assertIn("git version", result.stdout)

    def test_explicit_unavailable_override_does_not_probe(self):
        with (
            mock.patch.object(tree_git, "_GIT_BIN", None),
            mock.patch.object(tree_git.shutil, "which") as which,
        ):
            self.assertFalse(tree_git.git_available())
            with self.assertRaisesRegex(RuntimeError, "git executable not found on PATH"):
                tree_git._run_git(Path("."), "--version")
            which.assert_not_called()

    def test_explicit_executable_override_does_not_probe(self):
        fake_proc = mock.Mock()
        fake_proc.communicate.return_value = ("git version stub", "")
        fake_proc.returncode = 0
        with (
            mock.patch.object(tree_git, "_GIT_BIN", "git-stub"),
            mock.patch.object(tree_git.shutil, "which") as which,
            mock.patch.object(tree_git.subprocess, "Popen", return_value=fake_proc) as popen,
        ):
            self.assertTrue(tree_git.git_available())
            tree_git._run_git(Path("."), "--version")
            which.assert_not_called()
            self.assertEqual(popen.call_args.args[0], ["git-stub", "--version"])

    def test_run_git_recovers_after_path_changes(self):
        git = shutil.which("git")
        if git is None:
            self.skipTest("Git is required for the recovery integration test")
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            with mock.patch.dict(os.environ, {"PATH": directory}):
                with self.assertRaisesRegex(RuntimeError, "git executable not found on PATH"):
                    tree_git._run_git(repo, "--version")
                os.environ["PATH"] = str(Path(git).parent)
                result = tree_git._run_git(repo, "--version")
            self.assertEqual(result.returncode, 0)
            self.assertIn("git version", result.stdout)

if __name__ == "__main__":
    unittest.main()

"""End-to-end contract tests for immutable workspace binding and git worktree selection."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import helpers  # noqa: F401
from harness.sdk import Problem
from harness_agent.places import places as places_module
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return done.stdout.strip()


class _StubModel:
    model = "fake-model"
    images = True

    def complete(self, system, messages, **_kw):
        class _Reply:
            text = "ok"
            reasoning = ""
            usage = {"input_tokens": 60, "output_tokens": 10, "cost_usd": 0.0}
            seconds = 0.01
            response_id = None

        return _Reply()


class WorkspaceBindingAndWorktreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.ident = Identity("wttest", root=self.root / "identities", create=True)
        # Create two real git repos + one pre-existing user worktree
        self.repo_a = self.root / "repo-a"
        self.repo_b = self.root / "repo-b"
        self.existing_wt = self.root / "repo-a-wt"
        self.outside_dir = self.root / "outside"
        for d in (self.repo_a, self.repo_b, self.outside_dir):
            d.mkdir(parents=True)

        for repo in (self.repo_a, self.repo_b):
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.email", "test@example.com")
            _git(repo, "config", "user.name", "Test")
            (repo / "README.md").write_text("hello\n", encoding="utf-8")
            _git(repo, "add", "README.md")
            _git(repo, "commit", "-m", "init")

        # Add a second branch and a pre-existing user worktree in repo-a
        _git(self.repo_a, "checkout", "-b", "release")
        (self.repo_a / "RELEASE.txt").write_text("v1\n", encoding="utf-8")
        _git(self.repo_a, "add", "RELEASE.txt")
        _git(self.repo_a, "commit", "-m", "release branch")
        _git(self.repo_a, "checkout", "main")
        _git(self.repo_a, "worktree", "add", "-b", "user-feature", str(self.existing_wt))

    def tearDown(self):
        self.tmp.cleanup()

    def test_unstarted_worktree_selection_base_branch_existing_wt_safety_and_lock_on_first_turn(self):
        # 1. git_workspace_info discovers branches and registered worktrees
        info = places_module.git_workspace_info(self.repo_a)
        self.assertTrue(info["git"])
        self.assertEqual(info["current_branch"], "main")
        self.assertIn("main", info["branches"])
        self.assertIn("release", info["branches"])
        self.assertEqual(len(info["worktrees"]), 2)
        wt_paths = {Path(w["path"]).resolve() for w in info["worktrees"]}
        self.assertIn(self.existing_wt.resolve(), wt_paths)

        life = Life(self.ident, model=lambda *_a, **_kw: _StubModel(), tasks=lambda row=None: None)
        try:
            place_a = life.project(str(self.repo_a))
            place_b = life.project(str(self.repo_b))
            chat_id = life.chats.new("Worktree flow")

            # 2. Before starting: bind to Local, then managed Worktree from `release`, then back to Local (cleans orphan)
            life.work_in(chat_id, place_a["id"])
            self.assertFalse(life.chats.has_started(chat_id))
            meta_wt = life.work_in(chat_id, place_a["id"], "worktree", base_branch="release")
            self.assertEqual(meta_wt["isolation"], "worktree")
            self.assertTrue(meta_wt["copy"]["managed"])
            self.assertEqual(meta_wt["copy"]["base_branch"], "release")
            managed_root = Path(meta_wt["copy"]["root"])
            self.assertTrue((managed_root / "RELEASE.txt").is_file())

            # Switching back to Local before first message cleans up unused managed worktree
            life.work_in(chat_id, place_a["id"], None)
            self.assertFalse(managed_root.exists())

            # 3. Path outside repo must be rejected as existing worktree_path
            with self.assertRaises(Problem) as bad:
                life.work_in(chat_id, place_a["id"], "worktree", worktree_path=str(self.outside_dir))
            self.assertEqual(bad.exception.code, "no_repository")

            # 4. Bind to pre-existing user worktree -> managed=False, discard refused, deleting chat preserves user worktree
            meta_ext = life.work_in(chat_id, place_a["id"], "worktree", worktree_path=str(self.existing_wt))
            self.assertFalse(meta_ext["copy"]["managed"])
            self.assertEqual(Path(meta_ext["copy"]["root"]).resolve(), self.existing_wt.resolve())
            self.assertEqual(meta_ext["copy"]["branch"], "user-feature")
            with self.assertRaises(ValueError):
                places_module.discard_copy(meta_ext)

            # 5. Once first message is sent, workspace binding is IMMUTABLE
            res = life.say(chat_id, "hello workspace", wait=True, timeout=15)
            self.assertEqual(res.get("answer"), "ok")
            self.assertTrue(life.chats.has_started(chat_id))
            listing = {r["chat"]: r for r in life.chats.listing()}
            self.assertTrue(listing[chat_id]["workspace_locked"])
            self.assertFalse(listing[chat_id]["worktree_managed"])

            # Switching to another project, to Local, or to No project must all fail with workspace_locked
            for call in (
                lambda: life.work_in(chat_id, place_b["id"]),
                lambda: life.work_in(chat_id, place_a["id"], None),
                lambda: life.work_in(chat_id, None),
            ):
                with self.assertRaises(Problem) as locked_err:
                    call()
                self.assertEqual(locked_err.exception.code, "workspace_locked")

            # Original binding stays intact
            self.assertEqual(life.chats.meta(chat_id)["place"], place_a["id"])
            self.assertEqual(life.chats.meta(chat_id)["isolation"], "worktree")

            # Deleting chat bound to pre-existing unmanaged worktree NEVER deletes user's directory
            life.chat_change(chat_id, "delete")
            self.assertTrue(self.existing_wt.is_dir())
            self.assertTrue((self.existing_wt / "README.md").is_file())
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()

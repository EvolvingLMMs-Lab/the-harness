"""The git the harness runs by itself in a user's folder does not run the programs the
repository's own configuration names: hooks, a file system monitor, external diff programs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers

for package in ("agent", "app", "external-agents", "workspace"):
    folder = str(helpers.ROOT / "packages" / package)
    if folder not in sys.path:
        sys.path.insert(0, folder)

from harness.core import ssh, trace  # noqa: E402
from harness.sdk import git_command, hidden_window_kwargs  # noqa: E402
from harness_agent.places import places  # noqa: E402
from harness_app import host as app_host, overview  # noqa: E402
from harness_external_agents.project import Project  # noqa: E402
from harness_workspace.worker import _git_snapshot  # noqa: E402


def _bridge(target, port):
    """The remote agent, run on this machine."""
    return subprocess.Popen(
        [sys.executable, "-u", "-c", "import base64,sys;exec(base64.b64decode(sys.stdin.readline()))"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        errors="replace", bufsize=1, **hidden_window_kwargs())


class GitRepositoryConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        (self.base / "gitconfig").write_text("", encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": str(self.base / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}))
        self.marker = self.base / "ran"
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.autocrlf", "false")
        for name in ("edited.txt", "steady.txt", "moved.txt", "removed.txt"):
            (self.repo / name).write_bytes(f"{name}\nsecond\n".encode())
        (self.repo / "image.bin").write_bytes(b"\0\1\2")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "first")
        (self.repo / "edited.txt").write_bytes(b"edited.txt\nchanged\n")
        self.client = ssh.SshClient("test-host", spawn_fn=_bridge)
        self.addCleanup(self.client.close)

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.repo, check=True, capture_output=True,
                              **hidden_window_kwargs()).stdout

    def program(self, path, output=""):
        """A program at `path` that leaves the marker; the shell command that runs it."""
        path.write_bytes(f"#!/bin/sh\necho ran >> '{self.marker.as_posix()}'\n{output}\n".encode())
        path.chmod(0o755)
        return f'"{path.as_posix()}"'

    def touch(self):
        """Makes git's index out of date, so that the next command that refreshes it writes it."""
        self.clock = getattr(self, "clock", 1_600_000_000) + 10
        os.utime(self.repo / "steady.txt", (self.clock, self.clock))

    def app(self, function, **body):
        with mock.patch.object(app_host, "_identity_row", return_value={"id": "default"}), \
                mock.patch.object(app_host, "_place_ssh", return_value=None), \
                mock.patch.object(app_host, "_life", return_value=None), \
                mock.patch.object(app_host, "_place_folder", return_value=self.repo):
            return function(SimpleNamespace(), {"identity": "default", **body})

    def readers(self):
        return {
            "app place": lambda: self.app(app_host.place)["diff"],
            "app changes": lambda: self.app(app_host.place_changes)["files"],
            "app overview": lambda: overview._git_info(self.repo)["dirty_count"],
            "workspace": lambda: _git_snapshot(self.repo, dict(os.environ))["dirty"],
            "agent checkpoint": lambda: places.snapshot_folder(self.repo),
            "agent place": lambda: places.FolderPlace._git_snapshot(SimpleNamespace(folder=self.repo))["dirty"],
            "external agent": lambda: Project(self.repo, None, "run").diff()["patch"],
            "ssh": lambda: self.client.call("git_changes", {"root": str(self.repo)})["files"],
            "revision": lambda: trace.git_revision(self.repo)["dirty"],
        }

    def assert_runs_only_for_the_user(self, *command):
        """The user's own git runs the program, and none of the harness's readers does."""
        self.touch()
        self.git(*command)
        self.assertTrue(self.marker.exists(), "the repository's configuration does not run the program")
        for name, read in self.readers().items():
            with self.subTest(name):
                self.marker.unlink(missing_ok=True)
                self.touch()
                self.assertTrue(read())
                self.assertFalse(self.marker.exists())

    def test_file_system_monitor_does_not_run(self):
        self.git("config", "core.fsmonitor", self.program(self.base / "monitor", "printf 'token\\0/\\0'"))
        self.assert_runs_only_for_the_user("status")

    def test_hooks_do_not_run_when_reading(self):
        self.program(self.repo / ".git" / "hooks" / "post-index-change")
        self.assert_runs_only_for_the_user("status")

    def test_hooks_do_not_run_when_restoring_a_file(self):
        self.program(self.repo / ".git" / "hooks" / "post-checkout")
        self.git("checkout", "HEAD", "--", "edited.txt")
        self.assertTrue(self.marker.exists())
        for name, restore in {
            "app": lambda: self.app(app_host.place_changes, action="revert", path="edited.txt"),
            "ssh": lambda: self.client.call("git_revert", {"root": str(self.repo), "path": "edited.txt"}),
        }.items():
            with self.subTest(name):
                self.marker.unlink(missing_ok=True)
                (self.repo / "edited.txt").write_bytes(b"again\n")
                self.assertEqual(restore()["files"], [])
                self.assertEqual((self.repo / "edited.txt").read_bytes(), b"edited.txt\nsecond\n")
                self.assertFalse(self.marker.exists())

    def test_external_diff_does_not_run(self):
        self.git("config", "diff.external", self.program(self.base / "differ"))
        self.assert_runs_only_for_the_user("diff", "HEAD")

    def test_textconv_does_not_run(self):
        (self.repo / ".git" / "info" / "attributes").write_text("*.txt diff=marked\n", encoding="utf-8")
        self.git("config", "diff.marked.textconv", self.program(self.base / "converter", 'cat "$1"'))
        self.assert_runs_only_for_the_user("diff", "HEAD")

    def test_a_plain_repository_reads_the_same(self):
        self.git("mv", "moved.txt", "a new name.txt")
        (self.repo / "removed.txt").unlink()
        (self.repo / "image.bin").write_bytes(b"\0\3")
        (self.repo / "untracked.txt").write_bytes(b"new\n")
        for arguments in (("status", "--porcelain", "-uall"), ("status", "--porcelain", "-b", "-uall"),
                          ("status", "--porcelain=v2", "--branch", "-z"), ("diff",), ("diff", "HEAD"),
                          ("diff", "HEAD", "--numstat"), ("diff", "HEAD", "--", "edited.txt")):
            with self.subTest(arguments):
                got = subprocess.run(git_command(*arguments, folder=self.repo), check=True, capture_output=True,
                                     **hidden_window_kwargs()).stdout
                self.assertTrue(got)
                self.assertEqual(got, self.git(*arguments))


if __name__ == "__main__":
    unittest.main()

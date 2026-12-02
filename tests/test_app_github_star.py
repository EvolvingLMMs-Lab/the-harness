"""Unit tests for /api/app/github_star (packages/app/harness_app/github_star.py)."""
from __future__ import annotations

import subprocess
import unittest
from types import SimpleNamespace

from harness_app import github_star as gs


class TestGithubStar(unittest.TestCase):
    def test_check_starred_when_gh_missing(self):
        res = gs.check_starred(which=lambda _name: None)
        self.assertEqual(res["repo"], gs.REPO)
        self.assertEqual(res["url"], gs.REPO_URL)
        self.assertFalse(res["available"])
        self.assertFalse(res["starred"])

    def test_check_starred_returns_true_on_exit_zero(self):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["env"] = kwargs.get("env") or {}
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        res = gs.check_starred(which=lambda _n: "/usr/bin/gh", runner=fake_run)
        self.assertTrue(res["available"])
        self.assertTrue(res["starred"])
        self.assertEqual(seen["cmd"], ["/usr/bin/gh", "api", f"user/starred/{gs.REPO}"])
        self.assertEqual(seen["env"].get("GH_PROMPT_DISABLED"), "1")

    def test_check_starred_returns_available_false_starred_on_404(self):
        def fake_run(_cmd, **_kwargs):
            return SimpleNamespace(returncode=1, stdout='{"message":"Not Found"}', stderr="gh: Not Found (HTTP 404)")

        res = gs.check_starred(which=lambda _n: "/usr/bin/gh", runner=fake_run)
        self.assertTrue(res["available"])
        self.assertFalse(res["starred"])

    def test_check_starred_degrades_on_auth_error(self):
        def fake_run(_cmd, **_kwargs):
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="To get started with GitHub CLI, please run:  gh auth login",
            )

        res = gs.check_starred(which=lambda _n: "/usr/bin/gh", runner=fake_run)
        self.assertFalse(res["available"])
        self.assertFalse(res["starred"])

    def test_check_starred_degrades_on_timeout(self):
        def fake_run(_cmd, **_kwargs):
            raise subprocess.TimeoutExpired(cmd="gh", timeout=5)

        res = gs.check_starred(which=lambda _n: "/usr/bin/gh", runner=fake_run)
        self.assertFalse(res["available"])
        self.assertFalse(res["starred"])

    def test_star_repository_succeeds_with_put(self):
        seen = {}

        def fake_run(cmd, **_kwargs):
            seen["cmd"] = cmd
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        res = gs.star_repository(which=lambda _n: "/usr/bin/gh", runner=fake_run)
        self.assertTrue(res["available"])
        self.assertTrue(res["starred"])
        self.assertEqual(seen["cmd"], ["/usr/bin/gh", "api", "-X", "PUT", f"user/starred/{gs.REPO}"])

    def test_star_repository_degrades_on_failure(self):
        def fake_run(_cmd, **_kwargs):
            return SimpleNamespace(returncode=1, stdout="", stderr="gh: HTTP 403")

        res = gs.star_repository(which=lambda _n: "/usr/bin/gh", runner=fake_run)
        self.assertFalse(res["available"])
        self.assertFalse(res["starred"])


if __name__ == "__main__":
    unittest.main()

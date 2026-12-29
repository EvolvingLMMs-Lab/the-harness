"""Unit tests for /api/app/github_star (packages/app/harness_app/github_star.py)."""
from __future__ import annotations

import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from harness_app import github_star as gs


def found(_name):
    return "/usr/bin/gh"


class TestGithubStar(unittest.TestCase):
    def test_it_is_starred_with_the_account_of_gh(self):
        seen = {}

        def run(cmd, **options):
            seen.update(cmd=cmd, **options)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        self.assertEqual(gs.star_repository(which=found, runner=run), {"starred": True})
        self.assertEqual(seen["cmd"], ["/usr/bin/gh", "api", "-X", "PUT", f"user/starred/{gs.REPO}"])
        self.assertEqual(seen["env"].get("GH_PROMPT_DISABLED"), "1")

    def test_it_is_not_where_gh_is_missing_refuses_or_does_not_answer(self):
        def slow(_cmd, **_options):
            raise subprocess.TimeoutExpired(cmd="gh", timeout=8)

        self.assertEqual(gs.star_repository(which=lambda _name: None), {"starred": False})
        self.assertEqual(gs.star_repository(which=found, runner=slow), {"starred": False})
        self.assertEqual(gs.star_repository(which=found, runner=lambda *_, **__: SimpleNamespace(returncode=1, stdout="", stderr="gh: HTTP 403")), {"starred": False})

    def test_nothing_is_asked_of_github_but_by_the_button(self):
        with mock.patch.object(gs.subprocess, "run") as run, mock.patch.object(gs.shutil, "which", found):
            for body in ({}, {"action": ["star"]}, {"action": "check"}):  # GET, GET ?action=star, and what is not known
                with self.assertRaises(ValueError):
                    gs.github_star(None, body)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

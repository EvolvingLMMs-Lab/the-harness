"""End-to-end contract tests for GitHub watched-repository replies, remote read-only code
inspection, Behavior Tree filtering/batching on unmuted channels, and L4 safety boundaries."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "github"),
    str(_ROOT / "packages" / "github" / "tests"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401
import test_github as gh_tests

AFFINITY_DIR = _ROOT / "examples" / "affinity-reservoir"
AFFINITY_PROGRAM = AFFINITY_DIR / "program.py"
AFFINITY_TEST = AFFINITY_DIR / "test.py"


class GitHubBtRepoResponderTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name},
        )
        self.env.start()
        self.closables: list = []

    def tearDown(self):
        for obj in reversed(self.closables):
            try:
                obj.close()
            except Exception:
                pass
        self.env.stop()
        self.folder.cleanup()

    def test_05_emitted_pull_request_files_feed_affinity_reservoir_scopes(self):
        """The payload the space emits for watched pull requests is what `affinity_reservoir`
        reads: changed paths become fine scopes, so two PRs touching the same file relate while
        an unrelated PR by the same author does not."""
        import runpy

        skill = runpy.run_path(str(AFFINITY_PROGRAM))
        extract_event_facets, event_affinity = skill["extract_event_facets"], skill["event_affinity"]

        polls = gh_tests.Polls(repos="acme/app")
        titles = "packages/agent/harness_agent/places/titles.py"
        polls.gh.open_item("acme/app", 101, title="Normalize reasoning headings", author="alice",
                           updated="2026-12-01T10:00:00Z", body="Cleans generated headings.",
                           files=[{"filename": titles, "additions": 900, "deletions": 200},
                                  {"filename": "tests/test_titles.py", "additions": 50, "deletions": 0}])
        polls.gh.open_item("acme/app", 102, title="Strip wrapper tags", author="alice",
                           updated="2026-12-01T10:01:00Z", body="Drops stray markup.",
                           files=[{"filename": titles, "additions": 30, "deletions": 4}])
        polls.gh.open_item("acme/app", 103, title="Simulator disconnect recovery", author="alice",
                           updated="2026-12-01T10:02:00Z", body="Hardens socket teardown.",
                           files=[{"filename": "packages/qq/harness_qq/simulator.py", "additions": 80, "deletions": 9}])
        payloads = {p["number"]: p for p in polls.poll()}
        self.assertEqual(set(payloads), {101, 102, 103})
        for payload in payloads.values():
            self.assertNotIn("additions", payload)
            self.assertNotIn("deletions", payload)

        facets = {n: extract_event_facets({"kind": "github.notification", "data": p}) for n, p in payloads.items()}
        self.assertLessEqual({f"path:{titles}", "dir:packages/agent/harness_agent/places", "path:tests/test_titles.py"},
                             facets[101]["scopes"])
        self.assertIn("path:packages/qq/harness_qq/simulator.py", facets[103]["scopes"])
        self.assertGreaterEqual(event_affinity(facets[101], facets[102]), 0.25)
        self.assertLess(event_affinity(facets[101], facets[103]), 0.25)
        self.assertLess(event_affinity(facets[102], facets[103]), 0.25)


if __name__ == "__main__":
    import unittest

    unittest.main()

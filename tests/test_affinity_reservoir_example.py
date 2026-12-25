"""Contract tests for the standalone L4-read-only `examples/affinity-reservoir/` skill."""

from __future__ import annotations

import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)


EXAMPLE_DIR = _ROOT / "examples" / "affinity-reservoir"
PROGRAM_PATH = EXAMPLE_DIR / "program.py"
TEST_PATH = EXAMPLE_DIR / "test.py"


def _gh_entry(
    number: int,
    title: str,
    *,
    author: str = "SihanXU",
    reason: str = "subscribed",
    addressed: bool = True,
    draft: bool = False,
    files: list[str] | None = None,
    body: str = "",
    additions: int | None = None,
    deletions: int | None = None,
    repo: str = "org/the-harness",
    kind: str = "PullRequest",
) -> dict:
    data: dict = {
        "kind": kind,
        "repo": repo,
        "number": number,
        "title": title,
        "author": author,
        "reason": reason,
        "addressed": addressed,
        "draft": draft,
    }
    if files is not None:
        data["files"] = files
    if body:
        data["body"] = body
    if additions is not None:
        data["additions"] = additions
    if deletions is not None:
        data["deletions"] = deletions
    return {"type": "github.notification", "data": data}


def _pr_event(
    seq: int,
    number: int,
    title: str,
    ts: float,
    *,
    author: str = "SihanXU",
    files: list[str] | None = None,
    body: str = "",
    additions: int | None = None,
    deletions: int | None = None,
    facets: dict | None = None,
) -> dict:
    entry = _gh_entry(
        number,
        title,
        author=author,
        files=files,
        body=body,
        additions=additions,
        deletions=deletions,
    )
    if facets is not None:
        entry["data"]["facets"] = facets
    return {
        "seq": seq,
        "time": float(ts),
        "kind": "github.notification",
        "scope": "world",
        "place": "github",
        "addressed": True,
        "data": entry["data"],
    }


class AffinityReservoirExampleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def test_02_multi_cluster_sihan_9pr_stream_and_causal_ordering(self):
        ns = runpy.run_path(str(PROGRAM_PATH))
        evaluate_reservoir = ns["evaluate_reservoir"]

        t0 = 10_000.0
        stream = [
            _pr_event(1, 628, "feat(app): render interactive skill tree canvas", t0,
                      files=["packages/app/ui/skill_tree.mjs", "packages/app/ui/skill_tree.css"]),
            _pr_event(2, 629, "feat(app): add skill tree zoom follow-up to #628", t0 + 15,
                      files=["packages/app/ui/skill_tree.mjs"], body="Follow-up to #628."),
            _pr_event(3, 631, "chore(ci): cache python registry check", t0 + 20,
                      files=[".github/workflows/registry.yml"]),
            _pr_event(4, 632, "feat(qq): add sandbox message simulator", t0 + 25,
                      files=["packages/qq/simulator.py"]),
            _pr_event(5, 625, "fix(agent): normalize chat titles generation", t0 + 30,
                      files=["packages/agent/harness_agent/places/titles.py"]),
            _pr_event(6, 659, "fix(agent): guard empty titles fallback", t0 + 35,
                      files=["packages/agent/harness_agent/places/titles.py"]),
            _pr_event(7, 624, "fix(app): preserve scroll position in chat panel", t0 + 40,
                      files=["packages/app/ui/static/js/app.js", "packages/app/ui/static/js/panel.js"]),
            _pr_event(8, 635, "fix(app): prevent duplicate panel resize observer", t0 + 45,
                      files=["packages/app/ui/static/js/panel.js"]),
            _pr_event(9, 641, "feat(app): keyboard shortcut for chat panel toggle", t0 + 50,
                      files=["packages/app/ui/static/js/app.js"]),
        ]
        snap = evaluate_reservoir(
            stream,
            now=t0 + 50,
            policy={"initial_s": 600.0, "bonus_s": 450.0, "max_s": 1800.0, "max_load": 10.0},
        )
        groups = [[ev["data"]["number"] for ev in c["ordered_events"]] for c in snap["clusters"]]
        self.assertEqual(len(groups), 5, f"expected 5 clusters, got {groups}")
        self.assertIn([628, 629], groups)
        self.assertIn([631], groups)
        self.assertIn([632], groups)
        self.assertIn([625, 659], groups)
        app_group = next((g for g in groups if 624 in g), None)
        self.assertIsNotNone(app_group)
        self.assertEqual(set(app_group), {624, 635, 641})

        app_cluster = next(c for c in snap["clusters"] if 624 in [e["data"]["number"] for e in c["ordered_events"]])
        self.assertEqual(app_cluster["extensions"], 2)
        self.assertGreater(app_cluster["budget_s"], 600.0)

    def test_03_single_entity_coalescing_caps_and_adversarial_bounds(self):
        ns = runpy.run_path(str(PROGRAM_PATH))
        evaluate_reservoir = ns["evaluate_reservoir"]
        extract_event_facets = ns["extract_event_facets"]

        t0 = 20_000.0
        pushes = [
            _pr_event(10, 629, "feat(app): wire skill tree", t0, additions=150, deletions=50),
            _pr_event(11, 629, "feat(app): wire skill tree", t0 + 5, additions=180, deletions=60),
            _pr_event(12, 629, "feat(app): wire skill tree", t0 + 10, additions=180, deletions=60),
        ]
        snap = evaluate_reservoir(pushes, now=t0 + 10, policy={"initial_s": 60.0, "bonus_s": 30.0, "max_load": 4.0})
        self.assertEqual(len(snap["clusters"]), 1)
        c = snap["clusters"][0]
        self.assertEqual(c["entity_count"], 1)
        self.assertEqual(c["ordered_seqs"], [10, 11, 12])
        self.assertAlmostEqual(c["load"], 1.0 + 240 / 500.0, places=3)
        self.assertIsNone(snap["ready_cluster"])

        huge = _pr_event(20, 700, "refactor(core): massive rewrite", t0, additions=1800, deletions=400)
        snap_load = evaluate_reservoir([huge], now=t0, policy={"initial_s": 600.0, "max_load": 4.0})
        self.assertEqual(snap_load["ready_cluster"]["fire_reason"], "max_load")

        endless = [
            _pr_event(30 + i, 800 + i, f"fix(ui): patch {i}", t0 + i * 20, files=["packages/app/ui/app.mjs"])
            for i in range(8)
        ]
        snap_age = evaluate_reservoir(
            endless,
            now=t0 + 150,
            policy={"initial_s": 60.0, "bonus_s": 60.0, "max_s": 120.0, "max_age_s": 100.0, "max_load": 50.0},
        )
        self.assertEqual(snap_age["ready_cluster"]["fire_reason"], "max_age")

        evil = _pr_event(
            99,
            999,
            "feat(x): adversarial",
            t0,
            facets={
                "scopes": [f"s{i}-" + ("z" * 400) for i in range(200)],
                "terms": [f"term{i}-" + ("q" * 400) for i in range(200)],
                "refs": [f"#{i}" for i in range(200)],
                "load": 1e9,
                "urgency": 1e9,
            },
        )
        f = extract_event_facets(evil)
        self.assertLessEqual(len(f["scopes"]), 32)
        self.assertLessEqual(len(f["terms"]), 32)
        self.assertLessEqual(len(f["refs"]), 32)
        self.assertTrue(all(len(tok) <= 120 for tok in f["scopes"]))
        self.assertEqual(f["load"], 100.0)
        self.assertEqual(f["urgency"], 100.0)

    def test_05_real_github_watched_notification_payload_without_files(self):
        """Real `packages/github` watched-repo notifications carry title/author/draft/labels/body,
        never `additions`/`deletions`, and no `files` for issues or when a pull request's files
        call is capped or fails. Verify correlated PRs coalesce via body paths, domain terms, and
        `#ref` links while unrelated same-author PRs sharing PR-template boilerplate stay isolated."""
        ns = runpy.run_path(str(PROGRAM_PATH))
        evaluate_reservoir = ns["evaluate_reservoir"]

        template = (
            "## What problem this solves\n"
            "{problem}\n\n"
            "## Related issue\n"
            "{related}\n\n"
            "## Verification evidence\n"
            "- [x] Ran affected checks locally and pasted observed output above\n"
            "- [x] Confirmed no secrets, personal paths, or private logs are included in the diff\n\n"
            "## AI assistance\n"
            "- [x] AI-assisted; I reviewed, tested, and understand every changed line\n"
        )

        def _watched_pr(seq: int, number: int, title: str, ts: float, *, body: str, labels: list[str] | None = None):
            return {
                "seq": seq,
                "time": float(ts),
                "kind": "github.notification",
                "scope": "world",
                "place": "github",
                "addressed": True,
                "data": {
                    "chat": "repo:org-the-harness",
                    "repo": "org/the-harness",
                    "kind": "PullRequest",
                    "number": number,
                    "reason": "watched",
                    "title": title,
                    "url": f"https://github.com/org/the-harness/pull/{number}",
                    "failed": False,
                    "state": "open",
                    "draft": False,
                    "author": "SihanXU",
                    "labels": labels or [],
                    "body": body,
                    "text": f"PullRequest #{number} in org/the-harness (watched): {title}",
                    "message": f"msg:gh-repo-org-the-harness-{number}-{seq}",
                    "group_name": "org/the-harness",
                    "addressed": True,
                    "named": False,
                    "owner": False,
                },
            }

        t0 = 30_000.0
        pr_a = _watched_pr(
            1,
            625,
            "fix(agent): normalize reasoning auto-title generation",
            t0,
            body=template.format(
                problem="Sanitizes title extraction in `packages/agent/harness_agent/identity/titles.py`.",
                related="Fixes #610",
            ),
        )
        pr_b = _watched_pr(
            2,
            659,
            "fix(agent): strip wrapper tags from session title cleaner",
            t0 + 20.0,
            body=template.format(
                problem="Follow-up to #625 extending cleaner regexes in `packages/agent/harness_agent/identity/titles.py`.",
                related="Builds on #625",
            ),
        )
        pr_unrelated = _watched_pr(
            3,
            632,
            "feat(qq): add offline simulator disconnect recovery",
            t0 + 25.0,
            body=template.format(
                problem="Hardens socket teardown in `packages/qq/harness_qq/simulator.py`.",
                related="Fixes #620",
            ),
        )
        pr_ci = _watched_pr(
            4,
            631,
            "chore(ci): cache dependency registry checks",
            t0 + 30.0,
            body=template.format(
                problem="Updates `.github/workflows/checks.yml` cache key hashing.",
                related="Fixes #615",
            ),
        )

        snap = evaluate_reservoir(
            [pr_a, pr_b, pr_unrelated, pr_ci],
            now=t0 + 30.0,
            policy={"initial_s": 600.0, "bonus_s": 450.0, "max_s": 1800.0, "max_load": 10.0},
        )
        groups = [[ev["data"]["number"] for ev in c["ordered_events"]] for c in snap["clusters"]]
        self.assertEqual(len(groups), 3, f"expected 3 clusters from fileless watched payloads, got {groups}")
        self.assertIn([625, 659], groups)
        self.assertIn([632], groups)
        self.assertIn([631], groups)


if __name__ == "__main__":
    unittest.main()

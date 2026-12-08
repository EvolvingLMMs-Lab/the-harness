"""Unit tests for Overview startup performance optimizations (Layers 1 & 2):
- Single-command git status parsing & edge cases
- _GIT_CACHE hit, stale-while-revalidate, non-blocking SSH git_pending, monkeypatch parity
- overview() skipping full life.context() & deduplicating _identity_row()
- login.warm() deduplication & get_app_found() cache reuse
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.host import login
from harness.host.tasks import TaskHandler
from harness_agent.memory.state import Identity
from harness_agent.runtime.life import Life
from harness_app import host as app_host, overview as overview_mod


class GitHeaderAndStatusTests(unittest.TestCase):
    def test_parse_branch_header_edge_cases(self):
        parse = overview_mod._parse_branch_header
        self.assertEqual(parse("## main"), "main")
        self.assertEqual(parse("## feature/fast-overview"), "feature/fast-overview")
        self.assertEqual(parse("## main...origin/main"), "main")
        self.assertEqual(parse("## main...origin/main [ahead 2, behind 1]"), "main")
        self.assertEqual(parse("## feat/x...origin/feat/x [gone]"), "feat/x")
        self.assertEqual(parse("## HEAD (no branch)"), "")
        self.assertEqual(parse("## No commits yet on main"), "main")
        self.assertEqual(parse("## Initial commit on master"), "master")
        self.assertEqual(parse("## "), "")
        self.assertEqual(parse("not-a-header"), "")

    def test_git_info_single_command_clean_non_git_untracked_and_dirty(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plain = root / "plain"
            plain.mkdir()
            calls = []
            orig_quick = overview_mod._git_quick

            def spy_quick(folder, *args, **kwargs):
                calls.append(args)
                return orig_quick(folder, *args, **kwargs)

            with mock.patch.object(overview_mod, "_git_quick", side_effect=spy_quick):
                # Non-git folder: single git status call fails -> is_git=False
                calls.clear()
                res_plain = overview_mod._git_info(plain)
                self.assertFalse(res_plain["is_git"])
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][:3], ("status", "--porcelain", "-b"))

                # Init clean repo (unborn branch before commit)
                repo = root / "repo"
                repo.mkdir()
                for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"]):
                    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

                calls.clear()
                res_unborn = overview_mod._git_info(repo)
                self.assertTrue(res_unborn["is_git"])
                self.assertEqual(res_unborn["branch"], "main")
                self.assertEqual(res_unborn["dirty_count"], 0)
                self.assertEqual(len(calls), 1)

                # Commit base file -> clean repo stays 1 subprocess
                (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
                subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
                subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, capture_output=True)

                calls.clear()
                res_clean = overview_mod._git_info(repo)
                self.assertTrue(res_clean["is_git"])
                self.assertEqual(res_clean["branch"], "main")
                self.assertEqual(res_clean["dirty_count"], 0)
                self.assertEqual(len(calls), 1)

                # Untracked file only -> still 1 subprocess (no diff --numstat needed), counts lines
                (repo / "new.txt").write_text("l1\nl2\nl3\n", encoding="utf-8")
                calls.clear()
                res_untracked = overview_mod._git_info(repo)
                self.assertEqual(res_untracked["dirty_count"], 1)
                self.assertEqual(res_untracked["diff_added"], 3)
                self.assertEqual(res_untracked["diff_removed"], 0)
                self.assertEqual(len(calls), 1)

                # Tracked modification -> 2 subprocesses (status + diff --numstat)
                (repo / "a.txt").write_text("one\ntwo-mod\nthree\n", encoding="utf-8")
                calls.clear()
                res_dirty = overview_mod._git_info(repo)
                self.assertEqual(res_dirty["dirty_count"], 2)
                self.assertEqual(res_dirty["diff_added"], 5)  # 2 from tracked + 3 from untracked
                self.assertEqual(res_dirty["diff_removed"], 1)
                self.assertEqual(len(calls), 2)

                # Detached HEAD -> empty branch string
                subprocess.run(["git", "checkout", "--detach", "-q", "HEAD"], cwd=repo, check=True, capture_output=True)
                res_detached = overview_mod._git_info(repo)
                self.assertTrue(res_detached["is_git"])
                self.assertEqual(res_detached["branch"], "")


class GitCacheTests(unittest.TestCase):
    def setUp(self):
        with overview_mod._GIT_LOCK:
            overview_mod._GIT_CACHE.clear()
            overview_mod._GIT_INFLIGHT.clear()

    def tearDown(self):
        with overview_mod._GIT_LOCK:
            overview_mod._GIT_CACHE.clear()
            overview_mod._GIT_INFLIGHT.clear()

    def test_local_git_cache_hit_and_stale_while_revalidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            responses = [
                {"is_git": True, "branch": "main", "dirty_count": 1, "diff_added": 2, "diff_removed": 0},
                {"is_git": True, "branch": "main", "dirty_count": 4, "diff_added": 9, "diff_removed": 1},
            ]
            call_count = [0]
            refreshed = threading.Event()

            def fake_git_info(p):
                idx = min(call_count[0], len(responses) - 1)
                call_count[0] += 1
                if call_count[0] >= 2:
                    refreshed.set()
                return dict(responses[idx])

            with mock.patch.object(overview_mod, "_git_info", side_effect=fake_git_info):
                # 1. Cold miss: synchronous fetch & cache
                data1, pending1 = overview_mod._cached_git_info(folder)
                self.assertFalse(pending1)
                self.assertEqual(data1["dirty_count"], 1)
                self.assertEqual(call_count[0], 1)

                # 2. Warm hit within TTL: zero new calls
                data2, pending2 = overview_mod._cached_git_info(folder)
                self.assertFalse(pending2)
                self.assertEqual(data2["dirty_count"], 1)
                self.assertEqual(call_count[0], 1)

                # 3. Expire cache entry -> returns stale immediately with pending=True & refreshes in background
                key = f"local:{folder.resolve()}"
                with overview_mod._GIT_LOCK:
                    overview_mod._GIT_CACHE[key] = (time.monotonic() - overview_mod._GIT_LOCAL_TTL - 1.0, data1)
                data3, pending3 = overview_mod._cached_git_info(folder)
                self.assertTrue(pending3)
                self.assertEqual(data3["dirty_count"], 1)
                self.assertTrue(refreshed.wait(3.0))
                # Wait briefly for lock update after fake_git_info returns
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    data4, pending4 = overview_mod._cached_git_info(folder)
                    if data4["dirty_count"] == 4:
                        break
                    time.sleep(0.02)
                self.assertFalse(pending4)
                self.assertEqual(data4["dirty_count"], 4)

    def test_ssh_git_cache_cold_miss_non_blocking_and_populates(self):
        ssh_row = {"target": "dev@gpu-box", "port": 22, "folder": "~/repo"}
        gate = threading.Event()
        calls = [0]

        def slow_ssh_git(row):
            calls[0] += 1
            gate.wait(3.0)
            return {"is_git": True, "branch": "train", "dirty_count": 3, "diff_added": 10, "diff_removed": 2}, ""

        with mock.patch.object(overview_mod, "_ssh_git_info", side_effect=slow_ssh_git):
            t0 = time.monotonic()
            data1, pending1 = overview_mod._cached_ssh_git_info(ssh_row)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.5)
            self.assertTrue(pending1)
            self.assertFalse(data1["is_git"])

            # Second call while still in flight does not spawn a duplicate refresh
            data2, pending2 = overview_mod._cached_ssh_git_info(ssh_row)
            self.assertTrue(pending2)
            gate.set()

            deadline = time.monotonic() + 3.0
            data3, pending3 = data2, pending2
            while pending3 and time.monotonic() < deadline:
                time.sleep(0.02)
                data3, pending3 = overview_mod._cached_ssh_git_info(ssh_row)
            self.assertFalse(pending3)
            self.assertTrue(data3["is_git"])
            self.assertEqual(data3["branch"], "train")
            self.assertEqual(data3["dirty_count"], 3)
            self.assertEqual(calls[0], 1)

    def test_ssh_git_cache_expired_swr_returns_stale_immediately(self):
        ssh_row = {"target": "dev@gpu-box", "port": 22, "folder": "~/repo-swr"}
        key = "ssh://dev@gpu-box:22:~/repo-swr"
        stale = {"is_git": True, "branch": "old", "dirty_count": 1, "diff_added": 1, "diff_removed": 0}
        fresh = {"is_git": True, "branch": "new", "dirty_count": 2, "diff_added": 5, "diff_removed": 1}
        refreshed = threading.Event()

        def fake_ssh(row):
            refreshed.set()
            return dict(fresh), ""

        with overview_mod._GIT_LOCK:
            overview_mod._GIT_CACHE[key] = (time.monotonic() - overview_mod._GIT_SSH_TTL - 1.0, dict(stale))

        with mock.patch.object(overview_mod, "_ssh_git_info", side_effect=fake_ssh):
            data1, pending1 = overview_mod._cached_ssh_git_info(ssh_row)
            self.assertTrue(pending1)
            self.assertEqual(data1["branch"], "old")
            self.assertTrue(refreshed.wait(3.0))
            deadline = time.monotonic() + 2.0
            data2 = data1
            while time.monotonic() < deadline:
                data2, pending2 = overview_mod._cached_ssh_git_info(ssh_row)
                if data2["branch"] == "new":
                    break
                time.sleep(0.02)
            self.assertFalse(pending2)
            self.assertEqual(data2["branch"], "new")


class OverviewOptimizationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.env_patch = mock.patch.dict(os.environ, {"HARNESS_DATA": self._tmp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        with overview_mod._GIT_LOCK:
            overview_mod._GIT_CACHE.clear()
            overview_mod._GIT_INFLIGHT.clear()

    def test_overview_skips_full_context_and_deduplicates_identity_row(self):
        ident = Identity("default")
        life = Life(ident, model=lambda *a, **k: None, tasks=lambda row=None: None)
        chat = life.chats.new("Perf test")
        # Write session context state directly
        sess_dir = ident.directory / "sessions" / chat
        art_dir = sess_dir / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "task.md").write_text("# Plan\n- [ ] Ship fast overview\n", encoding="utf-8")
        (sess_dir / "state.json").write_text(
            '{"context": {"input_tokens": 4200, "window": 200000, "model": "claude-sonnet"}}',
            encoding="utf-8",
        )
        life.chats.update(chat, mode="auto")

        server = SimpleNamespace(
            background={"agent": SimpleNamespace(life=lambda ident_id=None: life)},
            conversations=SimpleNamespace(sessions=lambda: []),
        )

        id_calls = [0]
        orig_row = {"id": "default", "folder": str(ident.directory)}

        def spy_identity_row(srv, arg):
            id_calls[0] += 1
            return orig_row

        with mock.patch.object(app_host, "_identity_row", side_effect=spy_identity_row),                 mock.patch.object(life, "context", side_effect=AssertionError("overview() must not call full life.context()")),                 mock.patch.object(overview_mod, "_cached_prs", return_value=[]):
            snap = overview_mod.overview(server, {"identity": "default", "chat": chat})

        self.assertEqual(id_calls[0], 1)
        self.assertFalse(snap["git_pending"])
        self.assertEqual(snap["context"]["used"], 4200)
        self.assertEqual(snap["context"]["limit"], 200000)
        self.assertEqual(snap["context"]["model"], "claude-sonnet")
        self.assertEqual(snap["context"]["mode"], "auto")
        self.assertEqual(len(snap["artifacts"]), 1)
        self.assertEqual(snap["artifacts"][0]["name"], "task.md")
        self.assertEqual([g["text"] for g in snap["goals"]], ["Ship fast overview"])

    def test_overview_monkeypatch_bypasses_git_cache(self):
        ident = Identity("default")
        life = Life(ident, model=lambda *a, **k: None, tasks=lambda row=None: None)
        chat = life.chats.new("Patch test")
        server = SimpleNamespace(
            background={"agent": SimpleNamespace(life=lambda ident_id=None: life)},
            conversations=SimpleNamespace(sessions=lambda: []),
        )
        custom = {"is_git": True, "branch": "patched-br", "dirty_count": 7, "diff_added": 11, "diff_removed": 3}
        with mock.patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(ident.directory)}),                 mock.patch.object(app_host, "_place_folder", return_value=ident.directory),                 mock.patch.object(overview_mod, "_git_info", return_value=custom),                 mock.patch.object(overview_mod, "_cached_prs", return_value=[]):
            snap = overview_mod.overview(server, {"identity": "default", "chat": chat})
        self.assertFalse(snap["git_pending"])
        self.assertEqual(snap["workspace"]["branch"], "patched-br")
        self.assertEqual(snap["workspace"]["dirty_count"], 7)

    def test_pr_cache_stale_and_force_refresh_set_pending_and_bypass_ttl(self):
        with overview_mod._PR_LOCK:
            overview_mod._PR_CACHE.clear()
            overview_mod._PR_INFLIGHT.clear()
        self.addCleanup(lambda: (overview_mod._PR_CACHE.clear(), overview_mod._PR_INFLIGHT.clear()))

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            responses = [
                [{"number": 293, "title": "old", "state": "OPEN"}],
                [{"number": 294, "title": "new", "state": "OPEN"}, {"number": 293, "title": "old", "state": "OPEN"}],
                [{"number": 295, "title": "newer", "state": "OPEN"}],
            ]
            calls = [0]

            def fake_fetch(_folder):
                idx = min(calls[0], len(responses) - 1)
                calls[0] += 1
                return list(responses[idx])

            # 1. Cold miss triggers async fetch and sets pending=True
            rows1, pending1 = overview_mod._cached_prs_with_state(folder, is_git=True, fetcher=fake_fetch)
            self.assertEqual(rows1, [])
            self.assertTrue(pending1)

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                rows2, pending2 = overview_mod._cached_prs_with_state(folder, is_git=True, fetcher=fake_fetch)
                if not pending2 and rows2:
                    break
                time.sleep(0.02)
            self.assertFalse(pending2)
            self.assertEqual([r["number"] for r in rows2], [293])

            # 2. Force refresh within TTL bypasses 60s cache, returns stale with pending=True, and updates cache
            rows3, pending3 = overview_mod._cached_prs_with_state(folder, is_git=True, fetcher=fake_fetch, force=True)
            self.assertTrue(pending3)
            self.assertEqual([r["number"] for r in rows3], [293])

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                rows4, pending4 = overview_mod._cached_prs_with_state(folder, is_git=True, fetcher=fake_fetch)
                if not pending4 and [r["number"] for r in rows4] == [294, 293]:
                    break
                time.sleep(0.02)
            self.assertFalse(pending4)
            self.assertEqual([r["number"] for r in rows4], [294, 293])

            # 3. Expired cache (stale-while-revalidate) returns stale with pending=True so UI re-fetches fresh rows
            key = str(folder.resolve())
            with overview_mod._PR_LOCK:
                overview_mod._PR_CACHE[key] = (time.monotonic() - overview_mod._PR_CACHE_TTL - 1.0, rows4)
            rows5, pending5 = overview_mod._cached_prs_with_state(folder, is_git=True, fetcher=fake_fetch)
            self.assertTrue(pending5)
            self.assertEqual([r["number"] for r in rows5], [294, 293])

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                rows6, pending6 = overview_mod._cached_prs_with_state(folder, is_git=True, fetcher=fake_fetch)
                if not pending6 and [r["number"] for r in rows6] == [295]:
                    break
                time.sleep(0.02)
            self.assertFalse(pending6)
            self.assertEqual([r["number"] for r in rows6], [295])

    def test_overview_refresh_query_param_forces_pr_and_git_refresh(self):
        with overview_mod._PR_LOCK:
            overview_mod._PR_CACHE.clear()
            overview_mod._PR_INFLIGHT.clear()
        self.addCleanup(lambda: (overview_mod._PR_CACHE.clear(), overview_mod._PR_INFLIGHT.clear()))

        ident = Identity("default")
        life = Life(ident, model=lambda *a, **k: None, tasks=lambda row=None: None)
        chat = life.chats.new("Refresh param test")
        server = SimpleNamespace(
            background={"agent": SimpleNamespace(life=lambda ident_id=None: life)},
            conversations=SimpleNamespace(sessions=lambda: []),
        )
        folder = ident.directory
        pr_key = str(folder.resolve())
        git_key = f"local:{folder.resolve()}"
        with overview_mod._GIT_LOCK:
            overview_mod._GIT_CACHE[git_key] = (
                time.monotonic(),
                {"is_git": True, "branch": "main", "dirty_count": 1, "diff_added": 1, "diff_removed": 0},
            )
        with overview_mod._PR_LOCK:
            overview_mod._PR_CACHE[pr_key] = (
                time.monotonic(),
                [{"number": 293, "title": "old", "state": "OPEN"}],
            )

        with mock.patch.object(app_host, "_identity_row", return_value={"id": "default", "folder": str(folder)}), \
                mock.patch.object(app_host, "_place_folder", return_value=folder), \
                mock.patch.object(overview_mod, "_fetch_prs_sync", return_value=[{"number": 294, "title": "new", "state": "OPEN"}]) as pr_mock:
            # Normal call hits warm cache
            snap1 = overview_mod.overview(server, {"identity": "default", "chat": chat})
            self.assertFalse(snap1["pull_requests_pending"])
            self.assertEqual([p["number"] for p in snap1["pull_requests"]], [293])
            pr_mock.assert_not_called()

            # Explicit refresh=1 bypasses TTL and marks pull_requests_pending=True
            snap2 = overview_mod.overview(server, {"identity": "default", "chat": chat, "refresh": "1"})
            self.assertTrue(snap2["pull_requests_pending"])

            # Follow-up normal poll receives updated PR list with pending=False
            deadline = time.monotonic() + 2.0
            snap3 = snap2
            while time.monotonic() < deadline:
                snap3 = overview_mod.overview(server, {"identity": "default", "chat": chat})
                if not snap3["pull_requests_pending"] and [p["number"] for p in snap3["pull_requests"]] == [294]:
                    break
                time.sleep(0.02)
            self.assertFalse(snap3["pull_requests_pending"])
            self.assertEqual([p["number"] for p in snap3["pull_requests"]], [294])


class LoginWarmAndAppFoundTests(unittest.TestCase):
    def setUp(self):
        login._cache[:] = [0.0, None]
        login._refreshing.clear()
        login._refresh_done = None

    def tearDown(self):
        login._cache[:] = [0.0, None]
        login._refreshing.clear()
        login._refresh_done = None

    def test_warm_deduplicates_with_autostart_single_subprocess(self):
        started = threading.Event()
        release = threading.Event()
        calls = [0]

        def slow_status():
            calls[0] += 1
            started.set()
            release.wait(3.0)
            login._cache[:] = [time.monotonic(), True]
            return {"system": "windows", "on": True, "kind": "scheduled task", "where": "The Harness host"}

        with mock.patch.object(login, "status", side_effect=slow_status):
            self.assertTrue(login.warm())
            # Second warm() while in flight is a no-op
            self.assertFalse(login.warm())
            self.assertTrue(started.wait(2.0))

            result = []
            t = threading.Thread(target=lambda: result.append(login.autostart()))
            t.start()
            time.sleep(0.05)
            self.assertEqual(calls[0], 1)  # autostart waited instead of spawning a second subprocess
            release.set()
            t.join(timeout=3.0)
            self.assertEqual(result, [True])
            self.assertEqual(calls[0], 1)
            # Subsequent warm() when cache is already populated is a no-op
            self.assertFalse(login.warm())

    def test_get_app_found_reuses_autostart_cache(self):
        login._cache[:] = [time.monotonic(), True]
        sent = []
        fake_handler = SimpleNamespace(
            server=SimpleNamespace(app=SimpleNamespace(directory=Path(tempfile.gettempdir()))),
            _json=lambda payload: sent.append(payload),
        )
        with mock.patch.object(login, "status", side_effect=AssertionError("get_app_found must reuse login.autostart() cache")),                 mock.patch("harness.extensions.first", return_value=None),                 mock.patch("harness.onboarding.found", return_value={"sources": []}),                 mock.patch("harness.onboarding.needed", return_value=False),                 mock.patch("harness.onboarding.next_steps", return_value=[]),                 mock.patch("harness.providers.described", return_value=[]):
            TaskHandler.get_app_found(fake_handler, {})

        self.assertEqual(len(sent), 1)
        self.assertIs(sent[0]["background"], True)

    def test_host_server_start_background_warms_login_only_with_directory(self):
        from harness.host.server import HostServer

        with mock.patch("harness.extensions.hosts", return_value=[]),                 mock.patch("harness.onboarding.found", return_value={}),                 mock.patch.object(login, "warm") as warm_mock:
            srv_no_dir = SimpleNamespace(conversations=SimpleNamespace(), _registered=None, background={})
            HostServer.start_background(srv_no_dir)
            warm_mock.assert_not_called()

            srv_with_dir = SimpleNamespace(
                conversations=SimpleNamespace(),
                _registered=None,
                background={},
                app=SimpleNamespace(directory=Path(tempfile.gettempdir())),
            )
            HostServer.start_background(srv_with_dir)
            warm_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()

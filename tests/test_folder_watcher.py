"""Regression tests for FolderPlace OS-native watching, ignore rules, non-blocking startup,
and adaptive fallback polling."""

import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness_agent.places import places


class FolderWatcherTests(unittest.TestCase):
    def test_ignored_rules_skip_worktrees_caches_build_dirs_and_gitignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("# comment\nvar/\n!keep/\n*.log\nassets_gen\n", encoding="utf-8")
            extra = places._gitignore_dirs(root)
            self.assertIn("var", extra)
            self.assertIn("assets_gen", extra)
            self.assertNotIn("keep", extra)

            for noisy in (
                ".claude/cache/a.json",
                ".worktrees/feat/src/app.py",
                ".wt-main/foo.py",
                "target/debug/app.exe",
                "node_modules/pkg/index.js",
                "var/tmp.bin",
                "assets_gen/img.png",
            ):
                self.assertTrue(places._ignored_rel(noisy, extra), f"expected {noisy} to be ignored")

            for tracked in ("src/app.py", "README.md", "packages/app/ui/app.js"):
                self.assertFalse(places._ignored_rel(tracked, extra), f"expected {tracked} not to be ignored")

    def test_snapshot_uses_scandir_and_respects_ignore_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".gitignore").write_text("var/\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("print(1)\n", encoding="utf-8")
            (root / ".claude" / "nested").mkdir(parents=True)
            (root / ".claude" / "nested" / "x.json").write_text("{}\n", encoding="utf-8")
            (root / ".worktrees" / "w1").mkdir(parents=True)
            (root / ".worktrees" / "w1" / "y.py").write_text("pass\n", encoding="utf-8")
            (root / ".wt-main").mkdir()
            (root / ".wt-main" / "z.py").write_text("pass\n", encoding="utf-8")
            (root / "var").mkdir()
            (root / "var" / "blob.bin").write_text("data\n", encoding="utf-8")

            place = places.FolderPlace({"id": "p1", "kind": "folder", "folder": str(root)}, lambda *_: None)
            snap = place._snapshot()
            self.assertIn("src/main.py", snap)
            self.assertNotIn(".claude/nested/x.json", snap)
            self.assertNotIn(".worktrees/w1/y.py", snap)
            self.assertNotIn(".wt-main/z.py", snap)
            self.assertNotIn("var/blob.bin", snap)

    def test_start_is_non_blocking_and_close_shuts_down_promptly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = []
            got_event = threading.Event()

            def tell(pid, ev):
                events.append((pid, ev))
                got_event.set()

            with mock.patch.object(places, "QUIET_SECONDS", 0.15), mock.patch.object(places, "LOOK_SECONDS", 0.1):
                place = places.FolderPlace({"id": "proj", "kind": "folder", "folder": str(root)}, tell)
                t0 = time.monotonic()
                place.start()
                self.assertLess(time.monotonic() - t0, 0.25, "FolderPlace.start() must not block on directory walks")
                try:
                    # Wait briefly for watcher to arm
                    time.sleep(0.15)
                    # Write inside ignored dirs first: must NOT emit events
                    (root / ".claude").mkdir()
                    (root / ".claude" / "ignored.json").write_text("{}", encoding="utf-8")
                    (root / ".worktrees").mkdir()
                    (root / ".worktrees" / "ignored.py").write_text("x=1", encoding="utf-8")
                    # Write real tracked source file: MUST emit folder.changed
                    (root / "hello.py").write_text("print('hi')\n", encoding="utf-8")
                    self.assertTrue(got_event.wait(timeout=3.0), "FolderPlace must emit folder.changed for tracked files")
                    files = events[-1][1]["data"]["files"]
                    self.assertIn("hello.py", files)
                    self.assertFalse(any(".claude" in f or ".worktrees" in f for f in files))
                finally:
                    t_close = time.monotonic()
                    place.close()
                    if place._thread is not None:
                        place._thread.join(timeout=2.0)
                        self.assertFalse(place._thread.is_alive(), "Watcher thread must stop cleanly on close()")
                    self.assertLess(time.monotonic() - t_close, 1.0)

    def test_poll_fallback_detects_changes_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("v1\n", encoding="utf-8")
            events = []
            got_event = threading.Event()

            def tell(pid, ev):
                events.append((pid, ev))
                got_event.set()

            with (
                mock.patch.object(places, "QUIET_SECONDS", 0.1),
                mock.patch.object(places, "LOOK_SECONDS", 0.08),
                mock.patch.object(places.FolderPlace, "_watch_windows", return_value=False),
            ):
                place = places.FolderPlace({"id": "poll-proj", "kind": "folder", "folder": str(root)}, tell)
                place.start()
                try:
                    time.sleep(0.2)
                    (root / "b.py").write_text("v2\n", encoding="utf-8")
                    self.assertTrue(got_event.wait(timeout=3.0), "Fallback poll watcher must emit folder.changed")
                    self.assertIn("b.py", events[-1][1]["data"]["files"])
                finally:
                    place.close()
                    if place._thread is not None:
                        place._thread.join(timeout=2.0)
                        self.assertFalse(place._thread.is_alive())


if __name__ == "__main__":
    unittest.main()

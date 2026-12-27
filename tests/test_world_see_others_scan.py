"""Single-pass, off-lock directory scanning for `World._see_others()`."""

from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.world import CLOCK_EVENT, WorkDirectory
from test_world_signals import ANY, SignalCase, source


class SeeOthersScanTests(SignalCase):
    def test_single_pass_scan_avoids_double_scandir_and_per_dir_realpath(self):
        for i in range(6):
            folder = self.dir / f"d{i}"
            folder.mkdir()
            for j in range(4):
                (folder / f"f{j}.txt").write_bytes(b"ok")
        self.begun(a=ANY)
        self.do("/a", "wait")

        scandir_calls = 0
        realpath_calls = 0
        orig_scandir = os.scandir
        orig_realpath = os.path.realpath

        def counted_scandir(path):
            nonlocal scandir_calls
            scandir_calls += 1
            return orig_scandir(path)

        def counted_realpath(path):
            nonlocal realpath_calls
            realpath_calls += 1
            return orig_realpath(path)

        # Steady-state `_see_others()` (no changes) should scan each directory at most once and call `realpath` 0 times.
        with mock.patch("os.scandir", side_effect=counted_scandir), mock.patch("os.path.realpath", side_effect=counted_realpath):
            self.w._see_others()

        # Total directories: root + src + src/deep + d0..d5 = 9 directories.
        self.assertEqual(scandir_calls, 9)
        self.assertEqual(realpath_calls, 0)

    def test_scan_runs_outside_world_store_lock(self):
        self.begun(a=ANY)
        self.do("/a", "wait")

        lock_held_during_scan: list[bool] = []
        orig_entries = WorkDirectory._entries

        def probe_entries(wd, place):
            # Try acquiring `_own._lock` from another thread to prove it is NOT held by the scanner thread.
            acquired = threading.Event()

            def check():
                if self.w._own._lock.acquire(blocking=False):
                    try:
                        acquired.set()
                    finally:
                        self.w._own._lock.release()

            t = threading.Thread(target=check)
            t.start()
            t.join(5)
            lock_held_during_scan.append(not acquired.is_set())
            return orig_entries(wd, place)

        with mock.patch.object(WorkDirectory, "_entries", probe_entries):
            self.w._see_others()

        self.assertTrue(lock_held_during_scan)
        self.assertFalse(any(lock_held_during_scan), "_own._lock must not be held during off-lock WorkDirectory scan")

    def test_detects_nested_creations_and_deletions_immediately(self):
        nested = self.dir / "stable" / "nested"
        nested.mkdir(parents=True)
        (nested / "deep.txt").write_bytes(b"2")

        self.begun(a=ANY)
        self.do("/a", "wait")
        self.w._see_others()

        (nested / "arrived.txt").write_bytes(b"fresh")
        self.w.event_occurred(CLOCK_EVENT)
        self.assertIn("/stable/nested/arrived.txt", self.seen("/a"))

        (nested / "arrived.txt").unlink()
        self.w.event_occurred(CLOCK_EVENT)
        self.assertNotIn("/stable/nested/arrived.txt", {self.w.path(obj) for obj, _ in self.w.signals(self.w.resolve("/stable/nested"))})

    def test_parity_with_shadowed_top_level_inside_objects_and_lost_when_not_awaited(self):
        # Top-level object in own storage shadows a disk file with the same name; inside-only objects under a regular
        # file are preserved; when no object waits for signals, `lost_from_snapshot` still cleans up removed files.
        make_inside = source("me.create(a['name'], {'note': 'inside'})")
        (self.dir / "doc.txt").write_bytes(b"body")
        self.begun(a=ANY)
        self.do("/a", "wait")
        (self.dir / "a").write_bytes(b"shadowed")
        self.w._see_others()
        # Shadowed disk file `/a` must not appear as a separate arrival; `/doc.txt` is noticed.
        self.assertIn("/doc.txt", {self.w.path(obj) for obj, _ in self.w.signals(None)})

        # Create an inside-only child inside `/doc.txt` (kept in SQLite `kept` with `inside=1`).
        doc = self.w.resolve("/doc.txt")
        with self.w._changing():
            self.w._change(doc, self.w.content(doc) | {"programs": self.w.content(doc)["programs"] | {"add": make_inside}})
        self.do("/doc.txt", "add", name="meta")
        self.w._see_others()
        self.assertIsNotNone(self.w.resolve("/doc.txt/meta"))

        # Remove wait on `/a`, unlink `/doc.txt`, and verify off-lock `lost_from_snapshot` forgets it cleanly.
        self.do("/a", "cancel", event="signal", program="note")
        (self.dir / "doc.txt").unlink()
        self.w._see_others()
        self.assertNotIn("/doc.txt", {self.w.path(obj) for obj, _ in self.w.signals(None)})

    def test_single_snapshot_query_count_scales_independently_of_directory_count(self):
        for i in range(15):
            d = self.dir / f"sub{i}"
            d.mkdir()
            (d / "f.txt").write_bytes(b"x")
        self.begun(a=ANY)
        self.do("/a", "wait")

        orig_snapshot = self.w._backend("work").kept_snapshot
        snap_calls = 0

        def counted_snapshot():
            nonlocal snap_calls
            snap_calls += 1
            return orig_snapshot()

        with mock.patch.object(self.w._backend("work"), "kept_snapshot", side_effect=counted_snapshot):
            self.w._see_others()
        self.assertEqual(snap_calls, 1)


if __name__ == "__main__":
    unittest.main()

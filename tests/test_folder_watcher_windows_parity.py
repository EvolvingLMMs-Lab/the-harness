"""Regression and POSIX-parity contract tests for Windows FolderPlace watching:
1. Ephemeral ACP hook lifecycles (.agents, .codex, .gemini, .cursor mkdir -> atomic .tmp
   write -> os.replace -> parent directory FILE_ACTION_MODIFIED -> unlink -> rmdir) emit
   zero folder.changed events on Windows ReadDirectoryChangesW.
2. Real files inside .agents/ (e.g. .agents/skills/foo.md) emit folder.changed on create,
   modify (even within identical st_mtime_ns timer ticks), and delete, with only regular
   file paths and never directory paths.
3. Deleting an existing tracked file emits folder.changed even when remaining sibling files
   have older mtimes.
4. Directory deletion (rmtree) and directory rename (os.rename) emit the exact affected
   regular file paths matching POSIX _watch_poll / _snapshot diffs.
5. Empty directory mkdir/rmdir noise, .gitignore directory refresh, and kernel buffer
   overflow sentinel ((0, "")) recovery behave deterministically.
"""

from __future__ import annotations

import ctypes
import os
import queue
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(ROOT / "tests"),
    str(ROOT / "src"),
    str(ROOT / "packages" / "agent"),
    str(ROOT / "packages" / "external-agents"),
    str(ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places import places  # noqa: E402
from harness_agent.places.places import FolderPlace, _WinDirWatcher  # noqa: E402

ACTION_ADDED = 1
ACTION_REMOVED = 2
ACTION_MODIFIED = 3
ACTION_RENAMED_OLD = 4
ACTION_RENAMED_NEW = 5


class _FakeWinWatcher:
    """Cross-platform controllable stand-in for _WinDirWatcher."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.armed = False
        self.closed = False
        self._queue: queue.Queue[list[tuple[int, str]] | None] = queue.Queue()
        self.armed_event = threading.Event()

    def _arm(self) -> None:
        self.armed = True
        self.armed_event.set()

    def push(self, events: list[tuple[int, str]]) -> None:
        self._queue.put(events)

    def wait_events(self, timeout: float | None = None) -> list[tuple[int, str]] | None:
        if self.closed:
            return None
        self._arm()
        try:
            item = self._queue.get(timeout=0.05 if timeout is None else max(0.001, timeout))
        except queue.Empty:
            return [] if timeout is not None else ([] if not self.closed else None)
        return None if self.closed else item

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._queue.put(None)


def _pack_file_notify_records(records: list[tuple[int, str]]) -> bytes:
    chunks: list[bytes] = []
    for idx, (action, rel_name) in enumerate(records):
        encoded = rel_name.encode("utf-16-le")
        raw_entry = struct.pack("<III", 0, action, len(encoded)) + encoded
        pad = (4 - (len(raw_entry) % 4)) % 4
        padded = raw_entry + (b"\x00" * pad)
        is_last = idx == len(records) - 1
        next_off = 0 if is_last else len(padded)
        chunks.append(struct.pack("<III", next_off, action, len(encoded)) + encoded + (b"\x00" * pad))
    return b"".join(chunks)


class WindowsFolderWatcherParityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_place(self, tell=None) -> FolderPlace:
        return FolderPlace(
            {"id": "proj", "kind": "folder", "folder": str(self.root)},
            tell=tell or (lambda *_a, **_kw: None),
        )

    def _assert_no_events(self, q: queue.Queue, timeout: float, label: str) -> None:
        try:
            files = q.get(timeout=timeout)
        except queue.Empty:
            return
        self.fail(f"Expected 0 folder.changed events for {label}, got {files!r}")

    def test_00_win_dir_watcher_constants_and_binary_event_parsing(self):
        self.assertEqual(_WinDirWatcher.FILE_ACTION_ADDED, 1)
        self.assertEqual(_WinDirWatcher.FILE_ACTION_REMOVED, 2)
        self.assertEqual(_WinDirWatcher.FILE_ACTION_MODIFIED, 3)
        self.assertEqual(_WinDirWatcher.FILE_ACTION_RENAMED_OLD_NAME, 4)
        self.assertEqual(_WinDirWatcher.FILE_ACTION_RENAMED_NEW_NAME, 5)

        raw = _pack_file_notify_records([
            (ACTION_ADDED, ".agents"),
            (ACTION_RENAMED_NEW, ".agents\\hooks.json"),
            (ACTION_MODIFIED, "src\\app.py"),
        ])
        dummy = _WinDirWatcher.__new__(_WinDirWatcher)
        dummy._buf = ctypes.create_string_buffer(raw, len(raw) + 16)
        self.assertEqual(
            dummy._parse_events(len(raw)),
            [
                (ACTION_ADDED, ".agents"),
                (ACTION_RENAMED_NEW, ".agents\\hooks.json"),
                (ACTION_MODIFIED, "src\\app.py"),
            ],
        )
        self.assertEqual(
            dummy._parse(len(raw)),
            [".agents", ".agents\\hooks.json", "src\\app.py"],
        )

    def test_01_ephemeral_acp_hook_full_lifecycle_emits_zero_changes_cross_platform(self):
        (self.root / "README.md").write_text("hello\n", encoding="utf-8")
        place = self._make_place()
        seen = place._snapshot()
        extra = places._gitignore_dirs(self.root)

        ephemeral_targets = (
            (".agents", "hooks.json"),
            (".codex", "hooks.json"),
            (".gemini", "settings.json"),
            (".cursor", "hooks.json"),
        )
        for parent, fname in ephemeral_targets:
            parent_dir = self.root / parent
            parent_dir.mkdir(parents=True, exist_ok=True)
            changes, extra = place._reconcile_win_events([(ACTION_ADDED, parent)], seen, extra)
            self.assertEqual(changes, set(), f"mkdir {parent} must not emit changes")

            tmp_rel = f"{parent}\\.{fname}.9876.deadbeef.tmp"
            tmp_path = self.root / parent / f".{fname}.9876.deadbeef.tmp"
            tmp_path.write_text('{"hooks":{}}\n', encoding="utf-8")
            changes, extra = place._reconcile_win_events(
                [
                    (ACTION_ADDED, tmp_rel),
                    (ACTION_MODIFIED, tmp_rel),
                    (ACTION_MODIFIED, parent),
                ],
                seen,
                extra,
            )
            self.assertEqual(changes, set(), f"atomic tmp write in {parent} must not emit changes")

            hook_rel = f"{parent}\\{fname}"
            hook_path = self.root / parent / fname
            os.replace(tmp_path, hook_path)
            changes, extra = place._reconcile_win_events(
                [
                    (ACTION_RENAMED_OLD, tmp_rel),
                    (ACTION_RENAMED_NEW, hook_rel),
                    (ACTION_MODIFIED, parent),
                ],
                seen,
                extra,
            )
            self.assertEqual(changes, set(), f"atomic rename to {hook_rel} must not emit changes")

            hook_path.unlink()
            changes, extra = place._reconcile_win_events(
                [
                    (ACTION_REMOVED, hook_rel),
                    (ACTION_MODIFIED, parent),
                ],
                seen,
                extra,
            )
            self.assertEqual(changes, set(), f"unlink {hook_rel} must not emit changes")

            parent_dir.rmdir()
            changes, extra = place._reconcile_win_events([(ACTION_REMOVED, parent)], seen, extra)
            self.assertEqual(changes, set(), f"rmdir {parent} must not emit changes")

        self.assertEqual(seen, place._snapshot())

    def test_02_real_file_inside_dot_agents_create_modify_delete_emits_only_file_path(self):
        place = self._make_place()
        seen = place._snapshot()
        extra = places._gitignore_dirs(self.root)

        skill_path = self.root / ".agents" / "skills" / "foo.md"
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        skill_path.write_text("v1\n", encoding="utf-8")

        changes, extra = place._reconcile_win_events(
            [
                (ACTION_ADDED, ".agents"),
                (ACTION_ADDED, ".agents\\skills"),
                (ACTION_ADDED, ".agents\\skills\\foo.md"),
                (ACTION_MODIFIED, ".agents\\skills\\foo.md"),
                (ACTION_MODIFIED, ".agents\\skills"),
                (ACTION_MODIFIED, ".agents"),
            ],
            seen,
            extra,
        )
        self.assertEqual(changes, {".agents/skills/foo.md"})
        self.assertIn(".agents/skills/foo.md", seen)
        self.assertNotIn(".agents", seen)

        # Interleaved ephemeral hook write/delete while .agents/skills/foo.md exists -> 0 changes
        hook_path = self.root / ".agents" / "hooks.json"
        hook_path.write_text('{"hooks":{}}\n', encoding="utf-8")
        changes, extra = place._reconcile_win_events(
            [(ACTION_ADDED, ".agents\\hooks.json"), (ACTION_MODIFIED, ".agents")],
            seen,
            extra,
        )
        self.assertEqual(changes, set())
        hook_path.unlink()
        changes, extra = place._reconcile_win_events(
            [(ACTION_REMOVED, ".agents\\hooks.json"), (ACTION_MODIFIED, ".agents")],
            seen,
            extra,
        )
        self.assertEqual(changes, set())

        # Rapid modification sharing identical st_mtime_ns timer quantum MUST still be reported
        fixed_ts = skill_path.stat().st_mtime
        skill_path.write_text("v2-same-mtime-quantum\n", encoding="utf-8")
        os.utime(skill_path, (fixed_ts, fixed_ts))
        changes, extra = place._reconcile_win_events(
            [(ACTION_MODIFIED, ".agents\\skills\\foo.md"), (ACTION_MODIFIED, ".agents\\skills")],
            seen,
            extra,
        )
        self.assertEqual(changes, {".agents/skills/foo.md"})

        # Deleting .agents/skills/foo.md MUST emit the deleted file path (and no directory paths)
        skill_path.unlink()
        changes, extra = place._reconcile_win_events(
            [(ACTION_REMOVED, ".agents\\skills\\foo.md"), (ACTION_MODIFIED, ".agents\\skills")],
            seen,
            extra,
        )
        self.assertEqual(changes, {".agents/skills/foo.md"})
        self.assertNotIn(".agents/skills/foo.md", seen)

    def test_03_delete_tracked_file_with_older_siblings_preserves_posix_parity(self):
        src = self.root / "src"
        src.mkdir()
        older = src / "older.py"
        keep = src / "keep.py"
        app = src / "app.py"
        older.write_text("x = 1\n", encoding="utf-8")
        keep.write_text("y = 2\n", encoding="utf-8")
        app.write_text("z = 3\n", encoding="utf-8")

        past = time.time() - 300.0
        os.utime(older, (past, past))
        os.utime(keep, (past, past))

        place = self._make_place()
        posix_before = place._snapshot()
        seen = dict(posix_before)
        extra = places._gitignore_dirs(self.root)

        app.unlink()
        posix_after = place._snapshot()
        posix_diff = {p for p in set(posix_after) | set(posix_before) if posix_after.get(p) != posix_before.get(p)}
        self.assertEqual(posix_diff, {"src/app.py"})

        win_changes, extra = place._reconcile_win_events(
            [(ACTION_REMOVED, "src\\app.py"), (ACTION_MODIFIED, "src")],
            seen,
            extra,
        )
        self.assertEqual(win_changes, posix_diff)
        self.assertEqual(seen, posix_after)

    def test_04_rmtree_and_directory_rename_emit_exact_regular_file_paths(self):
        pkg = self.root / "pkg"
        (pkg / "sub").mkdir(parents=True)
        (pkg / "__pycache__").mkdir(parents=True)
        (pkg / "a.py").write_text("a = 1\n", encoding="utf-8")
        (pkg / "sub" / "b.py").write_text("b = 2\n", encoding="utf-8")
        (pkg / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\x00\x01")

        place = self._make_place()
        seen = place._snapshot()
        extra = places._gitignore_dirs(self.root)
        self.assertEqual(set(seen), {"pkg/a.py", "pkg/sub/b.py"})

        # Directory rename: pkg -> pkg2
        os.rename(self.root / "pkg", self.root / "pkg2")
        posix_after_rename = place._snapshot()
        changes_rename, extra = place._reconcile_win_events(
            [(ACTION_RENAMED_OLD, "pkg"), (ACTION_RENAMED_NEW, "pkg2")],
            seen,
            extra,
        )
        self.assertEqual(
            changes_rename,
            {"pkg/a.py", "pkg/sub/b.py", "pkg2/a.py", "pkg2/sub/b.py"},
        )
        self.assertEqual(seen, posix_after_rename)

        # Directory tree deletion: shutil.rmtree("pkg2") where Windows may report only top dir
        shutil.rmtree(self.root / "pkg2")
        posix_after_rmtree = place._snapshot()
        changes_rmtree, extra = place._reconcile_win_events(
            [(ACTION_REMOVED, "pkg2")],
            seen,
            extra,
        )
        self.assertEqual(changes_rmtree, {"pkg2/a.py", "pkg2/sub/b.py"})
        self.assertEqual(seen, posix_after_rmtree)

    def test_05_empty_dir_noise_gitignore_refresh_and_overflow_recovery(self):
        (self.root / "generated").mkdir()
        (self.root / "generated" / "out.txt").write_text("artifact\n", encoding="utf-8")
        (self.root / "keep.txt").write_text("v1\n", encoding="utf-8")

        place = self._make_place()
        seen = place._snapshot()
        extra = places._gitignore_dirs(self.root)
        self.assertIn("generated/out.txt", seen)

        # Empty directory mkdir + mtime bump + rmdir -> zero changes
        empty_dir = self.root / "empty_dir"
        empty_dir.mkdir()
        c1, extra = place._reconcile_win_events(
            [(ACTION_ADDED, "empty_dir"), (ACTION_MODIFIED, "empty_dir")],
            seen,
            extra,
        )
        self.assertEqual(c1, set())
        empty_dir.rmdir()
        c2, extra = place._reconcile_win_events([(ACTION_REMOVED, "empty_dir")], seen, extra)
        self.assertEqual(c2, set())

        # .gitignore update adding generated/ drops generated/out.txt from seen silently
        (self.root / ".gitignore").write_text("generated/\n", encoding="utf-8")
        c3, extra = place._reconcile_win_events([(ACTION_ADDED, ".gitignore")], seen, extra)
        self.assertEqual(c3, {".gitignore"})
        self.assertIn("generated", extra)
        self.assertNotIn("generated/out.txt", seen)

        shutil.rmtree(self.root / "generated")
        c4, extra = place._reconcile_win_events([(ACTION_REMOVED, "generated")], seen, extra)
        self.assertEqual(c4, set())

        # Kernel buffer overflow sentinel (0, "") recovers via _snapshot() diff
        (self.root / "keep.txt").unlink()
        (self.root / "added_during_overflow.py").write_text("ok = True\n", encoding="utf-8")
        (self.root / ".agents").mkdir(exist_ok=True)
        (self.root / ".agents" / "hooks.json").write_text("{}\n", encoding="utf-8")

        c5, extra = place._reconcile_win_events([(0, "")], seen, extra)
        self.assertEqual(c5, {"keep.txt", "added_during_overflow.py"})
        self.assertEqual(seen, place._snapshot())

    def test_06_watch_windows_loop_with_injected_factory_cross_platform(self):
        (self.root / "pkg").mkdir()
        (self.root / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")

        emitted: queue.Queue[list[str]] = queue.Queue()

        def tell(_pid: str, ev: dict) -> None:
            if ev.get("type") == "folder.changed":
                emitted.put(ev["data"]["files"])

        holder: dict[str, _FakeWinWatcher] = {}

        def factory(folder: Path) -> _FakeWinWatcher:
            w = _FakeWinWatcher(folder)
            holder["w"] = w
            return w

        place = self._make_place(tell=tell)
        with mock.patch.object(places, "QUIET_SECONDS", 0.08):
            t = threading.Thread(target=place._watch_windows, kwargs={"watcher_factory": factory}, daemon=True)
            t.start()
            try:
                deadline = time.monotonic() + 2.0
                while "w" not in holder and time.monotonic() < deadline:
                    time.sleep(0.01)
                watcher = holder["w"]
                self.assertTrue(watcher.armed_event.wait(timeout=2.0))

                # 1. Ephemeral hook burst -> zero folder.changed after quiet window
                (self.root / ".agents").mkdir()
                (self.root / ".agents" / "hooks.json").write_text("{}\n", encoding="utf-8")
                watcher.push([
                    (ACTION_ADDED, ".agents"),
                    (ACTION_ADDED, ".agents\\hooks.json"),
                    (ACTION_MODIFIED, ".agents"),
                ])
                self._assert_no_events(emitted, 0.22, "ephemeral hook burst")

                # 2. Real creates -> exact sorted file list, no directories
                (self.root / "notes").mkdir()
                (self.root / "notes" / "hello.md").write_text("hi\n", encoding="utf-8")
                (self.root / ".agents" / "skills").mkdir()
                (self.root / ".agents" / "skills" / "review.md").write_text("skill\n", encoding="utf-8")
                watcher.push([
                    (ACTION_ADDED, "notes"),
                    (ACTION_ADDED, "notes\\hello.md"),
                    (ACTION_MODIFIED, "notes"),
                    (ACTION_ADDED, ".agents\\skills"),
                    (ACTION_ADDED, ".agents\\skills\\review.md"),
                    (ACTION_MODIFIED, ".agents\\skills"),
                    (ACTION_MODIFIED, ".agents"),
                ])
                self.assertEqual(
                    emitted.get(timeout=2.0),
                    [".agents/skills/review.md", "notes/hello.md"],
                )

                # 3. Real file deletion -> emits deleted file path
                (self.root / "notes" / "hello.md").unlink()
                watcher.push([
                    (ACTION_REMOVED, "notes\\hello.md"),
                    (ACTION_MODIFIED, "notes"),
                ])
                self.assertEqual(emitted.get(timeout=2.0), ["notes/hello.md"])

                # 4. Directory rename -> emits old and new regular file paths
                os.rename(self.root / "pkg", self.root / "pkg_v2")
                watcher.push([
                    (ACTION_RENAMED_OLD, "pkg"),
                    (ACTION_RENAMED_NEW, "pkg_v2"),
                ])
                self.assertEqual(
                    emitted.get(timeout=2.0),
                    ["pkg/mod.py", "pkg_v2/mod.py"],
                )
            finally:
                place.close()
                t.join(timeout=2.0)
                self.assertFalse(t.is_alive())

    @unittest.skipUnless(os.name == "nt", "Windows ReadDirectoryChangesW integration test")
    def test_07_real_windows_readdirectorychangesw_end_to_end(self):
        # Pre-seed a directory with an older sibling and a tracked file to test deletion parity
        (self.root / "src").mkdir()
        older = self.root / "src" / "older.py"
        app = self.root / "src" / "app.py"
        older.write_text("x = 1\n", encoding="utf-8")
        app.write_text("y = 2\n", encoding="utf-8")
        past = time.time() - 300.0
        os.utime(older, (past, past))

        emitted: queue.Queue[list[str]] = queue.Queue()

        def tell(_pid: str, ev: dict) -> None:
            if ev.get("type") == "folder.changed":
                emitted.put(ev["data"]["files"])

        with mock.patch.object(places, "QUIET_SECONDS", 0.15):
            place = self._make_place(tell=tell)
            place.start()
            try:
                deadline = time.monotonic() + 2.0
                while getattr(place, "_watcher", None) is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIsNotNone(place._watcher, "Expected native _WinDirWatcher on Windows")
                time.sleep(0.05)

                # 1. Full ephemeral .agents hook lifecycle: mkdir -> .tmp -> replace -> unlink -> rmdir
                agents_dir = self.root / ".agents"
                agents_dir.mkdir()
                tmp_hook = agents_dir / ".hooks.json.4242.cafebabe.tmp"
                final_hook = agents_dir / "hooks.json"
                tmp_hook.write_text('{"hooks": {}}\n', encoding="utf-8")
                os.replace(tmp_hook, final_hook)
                final_hook.unlink()
                agents_dir.rmdir()
                self._assert_no_events(emitted, 0.45, "ephemeral .agents hook lifecycle")

                # 2. Deleting pre-existing tracked file when remaining sibling has older mtime
                app.unlink()
                self.assertEqual(emitted.get(timeout=3.0), ["src/app.py"])

                # 3. Real file creations (notes/hello.md and .agents/skills/custom.md)
                (self.root / "notes").mkdir()
                (self.root / "notes" / "hello.md").write_text("hello v1\n", encoding="utf-8")
                (self.root / ".agents" / "skills").mkdir(parents=True)
                (self.root / ".agents" / "skills" / "custom.md").write_text("skill v1\n", encoding="utf-8")
                self.assertEqual(
                    emitted.get(timeout=3.0),
                    [".agents/skills/custom.md", "notes/hello.md"],
                )

                # 4. Real file modification
                (self.root / "notes" / "hello.md").write_text("hello v2\n", encoding="utf-8")
                self.assertEqual(emitted.get(timeout=3.0), ["notes/hello.md"])

                # 5. Ephemeral hook write + unlink while .agents/skills/custom.md exists -> 0 events
                tmp_hook2 = self.root / ".agents" / ".hooks.json.5555.abcd1234.tmp"
                tmp_hook2.write_text('{"hooks": {"turn": 2}}\n', encoding="utf-8")
                os.replace(tmp_hook2, final_hook)
                final_hook.unlink()
                self._assert_no_events(emitted, 0.45, "ephemeral hook churn inside populated .agents")

                # 6. Real file deletions
                (self.root / "notes" / "hello.md").unlink()
                (self.root / ".agents" / "skills" / "custom.md").unlink()
                self.assertEqual(
                    emitted.get(timeout=3.0),
                    [".agents/skills/custom.md", "notes/hello.md"],
                )

                # 7. Directory create + rename + rmtree parity
                (self.root / "subpkg").mkdir()
                (self.root / "subpkg" / "item.py").write_text("v = 1\n", encoding="utf-8")
                self.assertEqual(emitted.get(timeout=3.0), ["subpkg/item.py"])

                os.rename(self.root / "subpkg", self.root / "subpkg_v2")
                self.assertEqual(
                    emitted.get(timeout=3.0),
                    ["subpkg/item.py", "subpkg_v2/item.py"],
                )

                shutil.rmtree(self.root / "subpkg_v2")
                self.assertEqual(emitted.get(timeout=3.0), ["subpkg_v2/item.py"])
            finally:
                place.close()
                if place._thread is not None:
                    place._thread.join(timeout=2.0)
                    self.assertFalse(place._thread.is_alive())


if __name__ == "__main__":
    unittest.main()

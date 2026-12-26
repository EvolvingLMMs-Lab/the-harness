"""Regression tests for identity-switch hot-path performance:
1. settings.SCHEMA caches package settings.toml discovery until packages_changed() or env change.
2. Identity.workspace_usage_bytes() caches for 30s and refreshes stale entries asynchronously."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
import harness  # noqa: F401
from harness import paths, settings


class SchemaCacheTests(unittest.TestCase):
    def test_schema_sections_cached_until_packages_changed(self):
        paths.packages_changed()
        self.addCleanup(paths.packages_changed)
        # Prime package discovery and schema cache once.
        _ = list(settings.SCHEMA)
        self.assertTrue(paths.packages_ready())

        with mock.patch.object(paths, "find", wraps=paths.find) as find_spy:
            for _ in range(10):
                _ = list(settings.SCHEMA)
                _ = settings.SCHEMA["agent"]
            self.assertEqual(find_spy.call_count, 0, "steady-state SCHEMA reads must not re-stat package roots")

            paths.packages_changed()
            _ = list(settings.SCHEMA)
            self.assertGreaterEqual(find_spy.call_count, 1, "packages_changed() must invalidate SCHEMA cache")


class WorkspaceUsageCacheTests(unittest.TestCase):
    def test_workspace_usage_stale_while_revalidate_and_force(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {"HARNESS_HOME": folder, "HARNESS_DATA": folder}):
            from harness_agent.memory.state import Identity

            ident = Identity("perf-ws")
            ws = ident.workspace_dir(create=True)
            (ws / "a.bin").write_bytes(b"x" * 100)

            self.assertEqual(ident.workspace_usage_bytes(), 100)

            # Write more bytes; within TTL cached value is returned without re-scanning.
            (ws / "b.bin").write_bytes(b"y" * 250)
            self.assertEqual(ident.workspace_usage_bytes(), 100)

            # Force scan returns exact updated bytes synchronously.
            self.assertEqual(ident.workspace_usage_bytes(force=True), 350)

            # Expire cache manually and write another file: non-forced call returns stale value
            # immediately and refreshes asynchronously in background.
            (ws / "c.bin").write_bytes(b"z" * 50)
            key, _, cached_val = ident._ws_usage_cache
            ident._ws_usage_cache = (key, time.monotonic() - 60.0, cached_val)

            gate = threading.Event()
            orig_scan = Identity._scan_workspace_bytes

            def slow_scan(path: Path) -> int:
                gate.wait(timeout=2.0)
                return orig_scan(path)

            with mock.patch.object(Identity, "_scan_workspace_bytes", staticmethod(slow_scan)):
                t0 = time.monotonic()
                stale = ident.workspace_usage_bytes()
                elapsed = time.monotonic() - t0
                self.assertEqual(stale, 350)
                self.assertLess(elapsed, 0.5, "stale cache hit must return immediately without blocking on scan")
                gate.set()

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and ident.workspace_usage_bytes() != 400:
                time.sleep(0.02)
            self.assertEqual(ident.workspace_usage_bytes(), 400)

            # Explicit invalidation forces synchronous recompute on next call.
            (ws / "d.bin").write_bytes(b"w" * 25)
            ident.invalidate_workspace_usage()
            self.assertEqual(ident.workspace_usage_bytes(), 425)


class ChatsSqlitePaginationAndSseTests(unittest.TestCase):
    def test_backup_and_restore_preserves_live_sqlite_wal_records(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {"HARNESS_HOME": folder, "HARNESS_DATA": folder}):
            from harness_agent.identity import take
            import sqlite3
            from harness_agent.memory.state import Identity

            ident = Identity("wal-bot")  # with the conversations of an earlier version
            file = ident.directory / "sessions" / "chats.db"
            held = sqlite3.connect(file)
            self.addCleanup(held.close)
            held.execute("PRAGMA journal_mode=WAL")
            held.execute("CREATE TABLE records (text)")
            held.execute("INSERT INTO records VALUES ('hello')")
            held.commit()

            # The connection is still open, and what it wrote is only beside the database.
            bak = Path(folder) / "wal-bot.hbak"
            take.backup(ident, bak, "secret-passphrase")
            restored_root = Path(folder) / "restored-agents"
            take.restore(bak, "secret-passphrase", root=restored_root)
            restored = sqlite3.connect(restored_root / "wal-bot" / "sessions" / "chats.db")
            self.addCleanup(restored.close)
            self.assertEqual(restored.execute("SELECT text FROM records").fetchall(), [("hello",)])
            restored.close()
            held.close()


if __name__ == "__main__":
    unittest.main()

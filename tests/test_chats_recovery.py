"""Crash-consistency for atomic_write (fsync before replace) and graceful recovery
when a chat meta.json or skill origin.json was zero-filled by a sudden reboot."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from harness.core import atomic_write


class AtomicWriteAndRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = mock.patch.dict(os.environ, {
            "HARNESS_HOME": str(self.root / "home"),
            "HARNESS_DATA": str(self.root / "data"),
        })
        env.start()
        self.addCleanup(env.stop)

    def test_atomic_write_fsyncs_before_os_replace(self):
        target = self.root / "meta.json"
        order = []
        real_fsync = os.fsync
        real_replace = os.replace

        def track_fsync(fd):
            order.append("fsync")
            return real_fsync(fd)

        def track_replace(src, dst):
            order.append("replace")
            return real_replace(src, dst)

        with mock.patch("harness.core.os.fsync", side_effect=track_fsync), \
                mock.patch("harness.core.os.replace", side_effect=track_replace):
            atomic_write(target, '{"ok": true}\n')

        self.assertEqual(order, ["fsync", "replace"])
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})

if __name__ == "__main__":
    unittest.main()

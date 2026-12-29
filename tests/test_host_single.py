"""One session host serves a data folder, whatever its address file says."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import helpers
from harness.host import address_file, read_address, _reachable
from harness.paths import DATA_ENV, HOME_ENV


class SingleHostTests(unittest.TestCase):
    """Real host processes over a data folder of their own, each on a free port."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))).resolve()
        self.data = self.folder / "data"
        self.env = {**os.environ, DATA_ENV: str(self.data), HOME_ENV: str(self.folder / "home"),
                    "PYTHONPATH": str(helpers.ROOT / "src"), "HARNESS_HOST_PORT": "0", "HARNESS_HOST_IDLE": "8",
                    "PYTHONUNBUFFERED": "1"}
        self.processes = []
        self.addCleanup(self.end)

    def end(self):
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
        for process in self.processes:
            try:
                process.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()

    def serve(self):
        process = subprocess.Popen([sys.executable, "-m", "harness.host.server"], env=self.env, text=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.processes.append(process)
        return process

    def answering(self, seconds=30.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            host = _reachable(read_address(self.data))
            if host is not None:
                return host
            time.sleep(0.1)
        self.fail("no host answered")

    def test_two_started_at_once_leave_one(self):
        first, second = self.serve(), self.serve()
        host = self.answering()
        ended = None
        deadline = time.monotonic() + 30
        while ended is None and time.monotonic() < deadline:
            ended = next((process for process in (first, second) if process.poll() is not None), None)
            time.sleep(0.1)
        self.assertIsNotNone(ended, "both hosts went on serving")
        other = second if ended is first else first
        self.assertIn("a session host already runs", ended.communicate()[0])
        self.assertIsNone(other.poll())
        self.assertEqual(host.pid, other.pid)
        host.stop(force=True)
        self.assertEqual(other.wait(timeout=30), 0)

    def test_a_host_whose_address_was_damaged_stays_the_only_one_and_writes_it_again(self):
        first = self.serve()
        host = self.answering()
        address_file(self.data).write_text("{", encoding="utf-8")
        second = subprocess.Popen(
            [sys.executable, "-c", "import sys; from harness.host import server; "
             "server.TAKEOVER_SECONDS = 0.5; sys.exit(server.main([]))"], env=self.env, text=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.processes.append(second)
        said = second.communicate(timeout=30)[0]
        self.assertNotEqual(second.returncode, 0)
        self.assertIn(f"a session host already runs for {self.data}", said)
        self.assertIn(f"process {first.pid}", said)
        failed = json.loads((self.data / "host" / "failed.json").read_text(encoding="utf-8"))
        self.assertEqual(failed["code"], "host_hidden")
        # The first host goes on, and its clients find it again without a new start.
        again = self.answering()
        self.assertEqual((again.pid, again.token), (first.pid, host.token))
        again.stop(force=True)
        self.assertEqual(first.wait(timeout=30), 0)
        self.assertIsNone(read_address(self.data))

    def test_stop_returns_once_the_process_has_ended_and_a_second_stop_finds_it_ended(self):
        first = self.serve()
        host, other = self.answering(), self.answering()   # two callers that found it before either stopped it
        self.assertTrue(host.stop(force=True, wait=30))
        self.assertEqual(first.poll(), 0)                   # ended, not ending: what it held is free
        self.assertTrue(other.stop(force=True, wait=30))    # it no longer answers: it was told already
        with self.assertRaises(OSError):
            other.stop(force=True)                          # without a wait the caller hears that nothing answered


if __name__ == "__main__":
    unittest.main()

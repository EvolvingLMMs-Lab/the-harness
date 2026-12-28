"""logs -f goes on with what is written to the log, whatever way it is written: after the
file was emptied and used again, and when one character comes in two writes."""
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from test_command_line import run


class FollowTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.env.stop)
        self.log = Path(self.folder.name) / "logs" / "qa.log"
        self.log.parent.mkdir()
        self.log.write_bytes(b"status: booted\n")

    def follow(self, *writes):
        """What logs -f shows when each of the writes is done while it waits, one for each wait,
        and Ctrl+C comes in the wait after the last."""
        left = list(writes)

        def wait(_seconds):
            if not left:
                raise KeyboardInterrupt
            left.pop(0)()

        with mock.patch("time.sleep", wait):
            status, out, _ = run("logs", "qa", "-n", "1", "-f")
        self.assertEqual(status, 0)
        return out

    def append(self, data):
        def write():
            with self.log.open("ab") as stream:
                stream.write(data)
        return write

    def test_a_log_that_is_emptied_and_used_again_is_followed_from_its_start(self):
        out = self.follow(lambda: self.log.write_bytes(b"new job\n"), self.append(b"done now\n"))
        self.assertEqual(out, "status: booted\nnew job\ndone now\n")
        # Emptied in one wait and written in a later one.
        self.log.write_bytes(b"status: booted\n")
        out = self.follow(lambda: self.log.write_bytes(b""), self.append(b"new job\n"))
        self.assertEqual(out, "status: booted\nnew job\n")
        # A log that only grows is shown once.
        self.log.write_bytes(b"status: booted\n")
        self.assertEqual(self.follow(self.append(b"one\n"), self.append(b"two\n")), "status: booted\none\ntwo\n")

    def test_a_character_that_comes_in_two_writes_is_shown_whole(self):
        first, rest = "进".encode()[:1], "进".encode()[1:]
        self.assertEqual(self.follow(self.append(first), self.append(rest + b"\n")), "status: booted\n进\n")
        # One byte in each write, and bytes that are no UTF-8 still shown as they were before.
        self.log.write_bytes(b"status: booted\n")
        out = self.follow(*(self.append(bytes([byte])) for byte in "进度\n".encode()), self.append(b"\xff!\n"))
        self.assertEqual(out, "status: booted\n进度\n\ufffd!\n")
        # Half a character before the log is emptied is not joined to what comes after.
        self.log.write_bytes(b"status: booted\n")
        out = self.follow(self.append(first), lambda: self.log.write_bytes(b"new\n"))
        self.assertEqual(out, "status: booted\nnew\n")

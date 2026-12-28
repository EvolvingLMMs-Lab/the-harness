"""logs -f goes on with what is written to the log, whatever way it is written: after the
file was emptied and used again, when another file takes its name, and when one character
comes in two writes."""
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

    def test_a_log_that_is_emptied_and_grows_past_the_place_within_one_wait_is_shown_from_its_start(self):
        out = self.follow(lambda: self.log.write_bytes(b"a second and longer line\n"), self.append(b"done now\n"))
        self.assertEqual(out, "status: booted\na second and longer line\ndone now\n")
        # Written again with as many bytes as it had, then more.
        self.log.write_bytes(b"status: booted\n")
        out = self.follow(lambda: self.log.write_bytes(b"status: failed\n"), self.append(b"done now\n"))
        self.assertEqual(out, "status: booted\nstatus: failed\ndone now\n")
        # The new text begins as the old one did and is another before the place logs -f was at.
        long = b"".join(b"line %04d\n" % number for number in range(400))
        self.log.write_bytes(long)
        out = self.follow(lambda: self.log.write_bytes(long[:2000] + b"other\n" + long), self.append(b"end\n"))
        self.assertEqual(out, "line 0399\n" + (long[:2000] + b"other\n" + long).decode() + "end\n")

    def replace(self, data):
        """Another file takes the log's name, as a program does that moves the old log away."""
        def write():
            fresh = self.log.with_name("fresh")
            fresh.write_bytes(data)
            os.replace(fresh, self.log)
        return write

    def test_a_log_replaced_by_another_file_of_its_name_is_followed_in_the_new_file(self):
        # Shorter than the old one, longer, and of the same length; what follows is read from the new file.
        for text in (b"new\n", b"a new and longer log\n", b"status: second\n"):
            self.log.write_bytes(b"status: booted\n")
            out = self.follow(self.replace(text), self.append(b"done now\n"))
            self.assertEqual(out, "status: booted\n" + text.decode() + "done now\n")
        # What the old file got before it lost the name is shown first.
        self.log.write_bytes(b"status: booted\n")

        def last_line_and_replace():
            self.append(b"last line\n")()
            self.replace(b"new\n")()

        self.assertEqual(self.follow(last_line_and_replace), "status: booted\nlast line\nnew\n")
        # Moved away, and begun again only in a later wait.
        self.log.write_bytes(b"status: booted\n")
        out = self.follow(lambda: os.replace(self.log, self.log.with_name("qa.1")), lambda: None,
                          lambda: self.log.write_bytes(b"begun again\n"), self.append(b"done now\n"))
        self.assertEqual(out, "status: booted\nbegun again\ndone now\n")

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

"""The folder an execution of an external agent has for itself is gone afterwards, also when something of it is still open for a while."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from harness_external_agents import folders, host


class FolderCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        patch = mock.patch.object(tempfile, "tempdir", str(self.root))
        patch.start()
        self.addCleanup(patch.stop)

    def made(self, folder):
        (folder / "home").mkdir(parents=True, exist_ok=True)
        (folder / "home" / "auth.json").write_text("{}")
        (folder / "home" / "logs.sqlite").write_text("x")
        (folder / "home" / "other").write_text("x")
        return folder

    def left(self):
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if path.is_file())

    def gone(self, seconds=15):
        end = time.monotonic() + seconds
        while list(self.root.iterdir()) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(list(self.root.iterdir()), [])


@unittest.skipUnless(os.name == "nt", "only Windows keeps a file that is open")
class OpenFileTests(FolderCase):
    def hold(self, path, seconds=60.0):
        """A process that has the file open for so many seconds, or until it is killed."""
        # CreateFile with no sharing: nobody may read, write or remove it meanwhile.
        code = ("import ctypes, sys, time; k = ctypes.windll.kernel32; k.CreateFileW.restype = ctypes.c_void_p;"
                "h = k.CreateFileW(sys.argv[1], 0x80000000, 0, None, 3, 0, None); print(h, flush=True); time.sleep(float(sys.argv[2]))")
        process = subprocess.Popen([sys.executable, "-c", code, str(path), str(seconds)], stdout=subprocess.PIPE)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertNotIn(int(process.stdout.readline()), (-1, 2**64 - 1))
        return process

    def test_open_for_a_moment(self):
        with folders.folder_of_one() as folder:
            self.hold(self.made(folder) / "home" / "logs.sqlite", 0.4)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_open_for_longer(self):
        with mock.patch.object(folders, "WAIT_SECONDS", 0.2), self.assertLogs(folders.LOG, "WARNING") as said:
            with folders.folder_of_one() as folder:
                holding = self.hold(self.made(folder) / "home" / "logs.sqlite")
            self.assertEqual(self.left(), [str(Path(folder.name, "home", "logs.sqlite"))])  # the rest is gone, the sign-in too
            folders.clear_left()  # it is this process that tries again
            holding.kill()
            self.gone()
            time.sleep(0.1)
        self.assertEqual((len(said.output), "is not removed yet" in said.output[0], "sign-in" in said.output[0]), (2, True, False))

    def test_the_sign_in_is_open_and_the_one_of_the_user_is_not_touched(self):
        own = self.root.parent / f"{self.root.name}-own.json"
        own.write_text('{"token": 1}')
        self.addCleanup(own.unlink)
        with mock.patch.object(folders, "WAIT_SECONDS", 0.2), self.assertLogs(folders.LOG, "WARNING") as said:
            with folders.folder_of_one() as folder:
                (folder / "home").mkdir()
                os.link(own, folder / "home" / "auth.json")
                holding = self.hold(folder / "home" / "auth.json")
            holding.kill()
            self.gone()
            time.sleep(0.1)
        self.assertIn("the sign-in is still in it", said.output[0])
        self.assertEqual((own.read_text(), own.stat().st_nlink), ('{"token": 1}', 1))


class LeftTests(FolderCase):
    def test_what_a_process_before_has_left(self):
        over = subprocess.Popen([sys.executable, "-c", ""])
        over.wait()
        self.made(self.root / f"{folders.PREFIX}{over.pid}-abc")
        kept = [self.made(self.root / name) for name in (f"{folders.PREFIX}{os.getppid()}-abc", "harness-one-tool-abc", "something else")]
        service = host.background(None)
        with folders.folder_of_one() as used:
            service.start()
            end = time.monotonic() + 15
            while (self.root / f"{folders.PREFIX}{over.pid}-abc").exists() and time.monotonic() < end:
                time.sleep(0.02)
            self.assertEqual(sorted(self.root.iterdir()), sorted([*kept, used]))
        self.assertFalse(service.keep_alive())
        service.close()


del FolderCase
if __name__ == "__main__":
    unittest.main()

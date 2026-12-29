"""A file that is attached to a message of the chat: the App serves what was kept, whatever it is called, and one that is gone is not sent."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.sdk import Problem
from harness_agent.places.chats import MAIN, Chats
from harness_app import attachments


class AttachmentFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.chats = Chats(SimpleNamespace(id="ada", directory=self.directory))

    def served(self, row):
        """What the App gives for the address of an attachment."""
        files, kept = attachments._locate_attachment(self.directory, MAIN, row["id"])
        return attachments._resolve_contained(files, str(kept["file"])).read_bytes()

    def test_a_name_with_a_backslash_is_served(self):
        for name, called in ((r"my\notes.txt", r"my\notes.txt"), ("sub/path/note.txt", "note.txt"), ("plain.txt", "plain.txt")):
            with self.subTest(name):
                row = self.chats.attach(name, b"Test", "text/plain")
                self.assertEqual((row["name"], row["size"]), (called, 4))
                self.assertEqual(self.served(row), b"Test")
                self.assertEqual(self.chats.read(row["id"]), b"Test")

    def test_one_whose_file_is_gone_is_not_there(self):
        row = self.chats.attach("gone.txt", b"local file", "text/plain")
        self.assertEqual(self.chats.attachments([row["id"]]), [row])
        (self.directory / "sessions" / MAIN / "files" / row["file"]).unlink()
        with self.assertRaises(Problem) as refused:
            self.chats.attachments([row["id"]])
        self.assertEqual((refused.exception.code, refused.exception.fix), ("no_attachment", "attach the file again"))
        self.assertIn("gone.txt", str(refused.exception))

    def test_one_whose_file_was_cut_short_is_not_sent(self):
        row = self.chats.attach("notes.txt", b"abcdef", "text/plain")
        (self.directory / "sessions" / MAIN / "files" / row["file"]).write_bytes(b"abc")
        with self.assertRaises(Problem) as refused:
            self.chats.attachments([row["id"]])
        self.assertEqual((refused.exception.code, refused.exception.fix), ("no_attachment", "attach the file again"))
        self.assertIn("notes.txt", str(refused.exception))


    def test_a_long_name_is_kept_whole_with_its_type(self):
        for name in ("📓" * 119 + ".txt", "字" * 251 + ".txt", "a" * 251 + ".txt"):
            with self.subTest(len(name.encode())):
                row = self.chats.attach(name, b"Hello", "application/octet-stream")
                self.assertEqual((row["name"], row["mime"]), (name, "text/plain"))
                self.assertTrue(row["file"].startswith(row["id"] + "-") and row["file"].endswith(".txt"), row["file"])
                self.assertLessEqual(len(row["file"].encode()), 200)
                self.assertEqual((self.served(row), self.chats.read(row["id"])), (b"Hello", b"Hello"))
        with self.assertRaises(Problem) as refused:
            self.chats.attach("a" * 256, b"Hello", "text/plain")
        self.assertEqual(refused.exception.code, "name_too_long")

if __name__ == "__main__":
    unittest.main()

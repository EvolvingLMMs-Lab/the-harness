from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from harness_agent.places.commons import CommonsSpace


class CommonsUnicodeStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "commons"
        self.space = CommonsSpace(self.root)

    def tearDown(self) -> None:
        self.space.close()
        self._tmp.cleanup()

    def test_messages_with_unicode_line_separators_are_read_back_after_a_restart(self) -> None:
        texts = ["before", "one\u2028two", "x\u2029y", "a\x85b", "c\x1cd", "hello\nworld", "after"]
        self.space.ensure_room("lines", creator_id="owner")
        for text in texts:
            self.space.post_message("lines", text, sender_id="owner", sender_name="Owner")
        self.space.close()
        self.space = CommonsSpace(self.root)
        read = self.space.read_room("lines")["messages"]
        self.assertEqual([m["text"] for m in read], texts)
        self.assertEqual([m["seq"] for m in read], list(range(1, len(texts) + 1)))

    def test_a_file_whose_name_the_folder_takes_is_written(self) -> None:
        # The longest leaf the folder takes within the 240 characters of a path: a temporary file named after it would not fit.
        files = self.root / "files"
        files.mkdir(parents=True, exist_ok=True)
        leaf = "a.txt"
        for size in range(1, 237):
            try:
                (files / ("字" * size + ".txt")).write_text("probe")
            except OSError:
                break
            (files / ("字" * size + ".txt")).unlink()
            leaf = "字" * size + ".txt"
        row = self.space.write_file(leaf, "test", sender_id="owner", sender_name="Owner")
        self.assertEqual(row["path"], leaf)
        self.assertEqual(self.space.read_file(leaf)["content"], "test")
        self.assertEqual(os.listdir(files), [leaf])


if __name__ == "__main__":
    unittest.main()

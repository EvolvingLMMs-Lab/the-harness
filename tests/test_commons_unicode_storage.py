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


if __name__ == "__main__":
    unittest.main()

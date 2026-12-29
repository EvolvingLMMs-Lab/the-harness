from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from harness_agent.places.showcase import work_of

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class ShowcaseFileNameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_file_named_outside_ascii_keeps_its_bytes_and_its_type(self) -> None:
        for leaf, name in (("photo.png", "photo.png"), ("风景.png", "piece.png"), ("🌸.png", "piece.png"),
                           ("my 风景.png", "my.png"), (".png", "piece.png")):
            (self.folder / leaf).write_bytes(PNG)
            work = work_of({"title": leaf, "path": leaf}, self.folder)
            self.assertEqual((work["name"], work["kind"], work["body"]), (name, "image", PNG))

    def test_a_name_is_cut_before_its_extension(self) -> None:
        (self.folder / "x.png").write_bytes(PNG)
        work = work_of({"title": "t", "path": "x.png", "name": "a" * 200 + ".png"}, self.folder)
        self.assertEqual((work["name"], work["kind"]), ("a" * 116 + ".png", "image"))

    def test_a_text_named_by_its_title_stays_markdown(self) -> None:
        for title, name in (("风景", "piece.md"), ("Notes", "Notes.md"), ("v1.2 plan", "v1.2_plan.md")):
            work = work_of({"title": title, "content": "# hi"}, self.folder)
            self.assertEqual((work["name"], work["kind"], work["body"]), (name, "markdown", "# hi"))


if __name__ == "__main__":
    unittest.main()

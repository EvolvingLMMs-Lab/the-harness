"""A file of the work directory is read and written as text, or as bytes as before: in a world of its own and by the tool of
the model."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.places.chats import MAIN
from harness_agent.world import Failed
from test_life_world import LifeWorldCase
from test_world_objects import execute
from test_world_programs import ProgramCase

TEXT = "a line\r\nund noch eine – 水\n"


class FileTests(ProgramCase):
    def setUp(self):
        super().setUp()
        self.begin()
        self.file, self.folder = self.w.resolve("/notes.txt"), self.w.resolve("/src")

    def test_text_and_bytes_are_of_the_same_file(self):
        execute(self.w, self.file, "write", {"text": TEXT})
        self.assertEqual((self.dir / "notes.txt").read_bytes(), TEXT.encode("utf-8"))
        self.assertEqual(execute(self.w, self.file, "read", {"text": True}), TEXT)
        for given in ({}, {"text": False}):
            self.assertEqual(execute(self.w, self.file, "read", given), TEXT.encode("utf-8"))
        execute(self.w, self.file, "write", {"data": b"\xff\x00"})
        self.assertEqual(execute(self.w, self.file, "read"), b"\xff\x00")
        execute(self.w, self.file, "write", {"text": ""})
        self.assertEqual((self.dir / "notes.txt").read_bytes(), b"")

    def test_a_directory_creates_a_file_from_either_and_else_a_directory(self):
        for name, given in (("a", {"text": TEXT}), ("b", {"data": b"\xff"}), ("c", {}), ("d", {"text": ""})):
            execute(self.w, self.folder, "create", {"name": name} | given)
        there = self.dir / "src"
        self.assertEqual((there / "a").read_bytes(), TEXT.encode("utf-8"))
        self.assertEqual((there / "b").read_bytes(), b"\xff")
        self.assertTrue((there / "c").is_dir())
        self.assertEqual((there / "d").read_bytes(), b"")

    def test_what_is_refused_changes_nothing(self):
        execute(self.w, self.file, "write", {"data": b"ok \xff"})
        still = self.disk()
        for obj, program, given, reason in (
                (self.file, "read", {"text": True}, "not text in UTF-8, from byte 3"),
                (self.file, "read", {"text": "yes"}, "true or false"),
                (self.file, "write", {}, "`text` or as `data`"),
                (self.file, "write", {"text": "a", "data": b"a"}, "not as both"),
                (self.file, "write", {"text": 3}, "the text is text"),
                (self.file, "write", {"text": "\ud800"}, "surrogates"),
                (self.folder, "create", {"name": "x", "text": "a", "data": b"a"}, "not as both")):
            with self.subTest(program, given=given), self.assertRaisesRegex(Failed, reason):
                execute(self.w, obj, program, given)
        self.assertEqual(self.disk(), still)


class ToolTests(LifeWorldCase):
    def test_the_model_writes_and_reads_text(self):
        life = self.life()
        folder = life.identity.workspace_dir()
        (folder / "docs").mkdir()
        self.call(life, "/docs", "create", name="a.txt", text="first")
        self.assertEqual((folder / "docs" / "a.txt").read_bytes(), b"first")
        self.call(life, "/docs/a.txt", "write", text=TEXT)
        self.assertEqual((folder / "docs" / "a.txt").read_bytes(), TEXT.encode("utf-8"))
        self.assertEqual(self.call(life, "/docs/a.txt", "read", text=True), TEXT)
        self.call(life, "/docs/a.txt", "write", data={"$bytes": "/wD+"})
        self.assertIn("not text in UTF-8", self.refused(life, "call", path="/docs/a.txt", program="read", arguments={"text": True}))
        self.assertEqual(self.call(life, "/docs/a.txt", "read"), "[3 bytes]")

    def test_text_passes_what_bytes_have_to_pass(self):
        life = self.life()
        (life.identity.workspace_dir() / "a.txt").write_bytes(b"as it was")
        asked, mediate = [], life._mediate_approval
        life._mediate_approval = lambda chat, row, request, **k: (asked.append(request["input"]["content"]), mediate(chat, row, request, **k))[1]
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="plan")
        self.assertIn("Plan mode", self.refused(life, "call", path="/a.txt", program="write", arguments={"text": "new"}))
        self.assertEqual(asked, ["new"])
        self.assertEqual((life.identity.workspace_dir() / "a.txt").read_bytes(), b"as it was")


if __name__ == "__main__":
    unittest.main()

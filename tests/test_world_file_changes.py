"""What an execution that changes a file keeps of it (harness_agent.world.FileChange): what the file held before and after, with the execution and as long as that."""

from __future__ import annotations

import contextlib
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.world import WorldError, objects, programs
from test_world_programs import source
from test_world_same_rules import DOES, OBJECT, SameRulesCase

TRIES = OBJECT | {"programs": DOES | {"try": source("""
for one in a['calls']:
    try:
        me.call(one['path'], one['program'], one.get('with'))
    except ValueError:
        pass
""")}}


class FileChangeTests(SameRulesCase):
    def setUp(self):
        super().setUp()
        self.begin("a file")
        self.after = self.last()

    def last(self):
        return max((one.number for one in self.w.executions()), default=0)

    def kept(self, after=None):
        """Of each execution since, or since the one with a number, which program it was and what it changed in files: before and after, a size where the bytes are not kept."""
        def side(held):
            return None if held is None else held.size if held.data is None else held.data

        found = []
        for one in self.w.executions(self.after if after is None else after):
            changes, _ = self.w.file_changes(one.number)
            self.assertEqual(self.w.changed_files(one.number), bool(changes))
            if changes:
                found.append((one.program, [(change.path, side(change.before), side(change.after)) for change in changes]))
        return found

    def test_each_program_that_changes_a_file(self):
        self.by_hand("/src", "create", name="one.txt", content={"data": b"one"})
        self.by_hand("/src/one.txt", "write", text="two\n")
        (self.dir / "src" / "one.txt").write_bytes(b"by a command")  # which nobody says
        self.by_hand("/src/one.txt", "write", data=b"\x00\xff")
        self.by_hand("/src/one.txt", "remove")
        wanted = [("create", [("/src/one.txt", None, b"one")]), ("write", [("/src/one.txt", b"one", b"two\n")]), ("write", [("/src/one.txt", b"by a command", b"\x00\xff")]),
                  ("remove", [("/src/one.txt", b"\x00\xff", None)])]
        self.assertEqual(self.kept(), wanted)
        self.reopen()
        self.assertEqual(self.kept(), wanted)

    def test_an_empty_file_is_there(self):
        self.by_hand("/src", "create", name="one.txt", content={"data": b""})
        self.by_hand("/src/one.txt", "write", text="x")
        self.by_hand("/src/one.txt", "write", text="")
        self.assertEqual([changes for _, [changes] in self.kept()], [("/src/one.txt", None, b""), ("/src/one.txt", b"", b"x"), ("/src/one.txt", b"x", b"")])

    def test_what_changes_nothing_in_a_file(self):
        self.by_hand("/src", "create", name="one.txt", content={"data": b"one"})
        after = self.last()
        self.by_hand("/src/one.txt", "write", text="one")
        self.by_hand("/src/one.txt", "read")
        self.by_hand("/src/one.txt", "change_permissions", permissions={"write": {"*": True}})
        self.by_hand("/src", "create", name="inside")
        self.by_hand("/App", "create", name="held", content=OBJECT | {"data": b"no file"})
        self.by_hand("/App/held", "remove")
        self.assertEqual(self.kept(after), [])

    def test_what_did_not_take_effect(self):
        """Of what was undone nothing is kept, also if the program that called goes on after it."""
        self.do("/box", "create", name="tries", content=TRIES)
        (self.dir / "src" / "one.txt").write_bytes(b"one")
        self.do("/box", "create", name="fails", content=OBJECT)
        after = self.last()
        write = {"path": "/src/one.txt", "program": "write"}
        self.do("/box/tries", "try", calls=[{"path": "/box/fails", "program": "fail", "with": write | {"with": {"text": "undone"}}}, write | {"with": {"text": "two"}}])
        self.assertEqual(self.kept(after), [("write", [("/src/one.txt", b"one", b"two")])])
        with self.assertRaises(WorldError):
            self.do("/box/fails", "fail", **write, **{"with": {"text": "three"}})
        self.assertEqual(self.kept(after), [("write", [("/src/one.txt", b"one", b"two")])])
        self.assertEqual((self.dir / "src" / "one.txt").read_bytes(), b"two")

    def test_a_directory_is_removed(self):
        (self.dir / "src" / "deep").mkdir()
        for name, data in (("b.txt", b"b"), ("deep/c.txt", b"c"), ("a.txt", b"a")):
            (self.dir / "src" / name).write_bytes(data)
        self.by_hand("/src", "remove")
        self.assertEqual(self.kept(), [("remove", [("/src/a.txt", b"a", None), ("/src/b.txt", b"b", None), ("/src/deep/c.txt", b"c", None)])])

    def test_what_is_too_much(self):
        """How large a file was is known all the same, and that there were more files."""
        most = programs.KEPT_BYTES
        self.by_hand("/src", "create", name="one.txt", content={"data": b"x" * (most + 1)})
        self.by_hand("/src/one.txt", "write", data=b"y" * (most + 1))
        self.by_hand("/src/one.txt", "write", data=b"z" * most)
        self.assertEqual([change for _, [change] in self.kept()], [("/src/one.txt", None, most + 1), ("/src/one.txt", most + 1, most + 1), ("/src/one.txt", most + 1, b"z" * most)])
        (self.dir / "src" / "two.txt").write_bytes(b"two")
        after = self.last()
        with mock.patch.object(objects, "KEPT_FILES", 1):
            self.by_hand("/src", "remove")
            number = next(one.number for one in self.w.executions(after) if one.program == "remove")
            changes, more = self.w.file_changes(number)
        self.assertEqual(([(one.path, one.before.size, one.after) for one in changes], more), ([("/src/one.txt", most, None)], True))

    def test_a_world_of_the_version_before(self):
        self.by_hand("/src", "create", name="one.txt", content={"data": b"one"})
        self.w.close()
        with contextlib.closing(sqlite3.connect(self.at / "world.db", isolation_level=None)) as db:
            db.execute("DROP TABLE file_changes")
            db.execute("CREATE TABLE earlier AS SELECT 0 AS last")
            db.execute("PRAGMA user_version=14")
        self.reopen()
        self.assertEqual(self.kept(), [])
        self.by_hand("/src/one.txt", "write", text="two")
        self.assertEqual(self.kept(), [("write", [("/src/one.txt", b"one", b"two")])])


if __name__ == "__main__":
    unittest.main()

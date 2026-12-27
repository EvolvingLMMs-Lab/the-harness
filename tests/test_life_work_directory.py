"""The files of the work directory change only by programs of the world, whatever a frontend is asked for: taking back what was changed in one, and looking at
what was changed. Real lives, and the handlers that the frontends call."""

from __future__ import annotations

import os
import subprocess
import unittest
from unittest import mock

import helpers  # noqa: F401  (source paths)
import sys

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))

from test_life_exchange import ExchangeCase  # first: it finds the packages

from harness.sdk import Problem, hidden_window_kwargs
from harness_agent.app import AGENT, APP
from harness_agent.world import Call, Event
from harness_app import host as app_host, overview

LINES = b"one\ntwo\n"


class WorkDirectoryCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        rows = [{"id": "ada", "name": "Ada", "current": True}]
        self.enterContext(mock.patch.object(app_host, "_agent", lambda name: (lambda server, body: rows) if name == "identities" else None))
        (self.root / "gitconfig").write_text("", encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}))
        self.folder = self.ada.identity.world_directory

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.folder, check=True, capture_output=True, **hidden_window_kwargs()).stdout.decode()

    def repository(self, **files):
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.autocrlf", "false")
        for path in ("a.txt", "b.txt", "d/e/gone.txt"):
            (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / path).write_bytes(LINES)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "first")
        self.settled(self.ada)

    def changes(self, **more):
        return app_host.place_changes(self.server, {"identity": "ada", "chat": "main", **more})

    def reverted(self, path):
        """Take back a change. Gives the programs that were executed for it, each with its cause and what it changed."""
        self.settled(self.ada)
        before = max((one.number for one in self.records(self.ada)), default=0)
        left = self.changes(action="revert", path=path)["files"]
        records = self.records(self.ada, after=before)
        found = [next(one for one in records if one.path == f"/{APP}" and one.arguments["value"]["kind"] == "revert")]
        self.assertIsInstance(found[0].cause, Event)
        for one in records:  # what the Agent does of itself meanwhile has another cause
            if isinstance(one.cause, Call) and one.cause.number in [caller.number for caller in found]:
                found.append(one)
        return left, [(one.path, one.program, *[(change.how, change.path) for change in one.changed]) for one in found if one.path.split("/")[1] != APP]

    def everything(self):
        """Each object of the world by its path: its content, its current location and its strength."""
        world, found = self.ada.world, {}
        with self.ada._world_lock:
            ahead = [obj for _, obj in world.components()]
            while ahead:
                obj = ahead.pop()
                location = world.location(obj)
                found[world.path(obj)] = world.content(obj), None if location is None else world.path(location), world.strength(obj)
                ahead += [inside for _, inside in world.components(obj)]
        return found


class RevertTests(WorkDirectoryCase):
    def test_changed_removed_and_new_files(self):
        self.repository()
        (self.folder / "a.txt").write_bytes(b"other")
        (self.folder / "d" / "e" / "gone.txt").unlink()
        (self.folder / "d" / "e").rmdir()
        (self.folder / "d").rmdir()
        (self.folder / "new.txt").write_bytes(b"new")
        left, did = self.reverted("a.txt")
        self.assertEqual((did, len(left)), ([("/a.txt", "write", ("changed", "/a.txt"))], 2))
        left, did = self.reverted("d/e/gone.txt")
        self.assertEqual((did, len(left)), ([("/d", "create", ("created", "/d/e")), ("/d/e", "create", ("created", "/d/e/gone.txt"))], 1))
        [app] = [one for one in self.records(self.ada, program="receive") if one.path == "/App/terminal"][-1:]
        self.assertIn(("created", "/d"), [(change.how, change.path) for change in app.changed])
        self.assertEqual((app.result["kind"], app.result["object"], app.result["files"]), ("revert", "/d/e/gone.txt", ["/d/e/gone.txt"]))
        left, did = self.reverted("new.txt")
        self.assertEqual((did, left), ([("/new.txt", "remove", ("removed", "/new.txt"))], []))
        self.assertEqual([(self.folder / path).read_bytes() for path in ("a.txt", "d/e/gone.txt")], [LINES, LINES])
        self.assertFalse((self.folder / "new.txt").exists())
        self.settled(self.ada)
        told = [event["value"] for one in self.records(self.ada, program="tick") for event in one.arguments.get("events", ()) if event["event"] == "external event"]
        self.assertEqual([(one["kind"], one["object"]) for one in told if one["component"] == "terminal"],
                         [("revert", "/a.txt"), ("revert", "/d/e/gone.txt"), ("revert", None)])  # and the Agent was told

    def test_what_was_staged(self):
        self.repository()
        (self.folder / "a.txt").write_bytes(b"other")
        self.git("mv", "b.txt", "c.txt")
        (self.folder / "added.txt").write_bytes(b"added")
        self.git("add", ".")
        index = ("/.git/index", "write", ("changed", "/.git/index"))
        self.assertEqual(self.reverted("a.txt")[1], [("/a.txt", "write", ("changed", "/a.txt")), index])
        self.assertEqual(self.reverted("added.txt")[1], [("/added.txt", "remove", ("removed", "/added.txt")), index])
        self.assertEqual(self.reverted("c.txt")[1], [("/c.txt", "remove", ("removed", "/c.txt")), index])
        self.assertEqual((self.git("status", "--porcelain"), (self.folder / "b.txt").read_bytes()), ("", LINES))

    def test_the_repository_writes_the_file_as_it_does_here(self):
        self.repository()
        self.git("config", "core.autocrlf", "true")
        (self.folder / "a.txt").write_bytes(b"other")
        self.assertEqual(self.reverted("a.txt")[0], [])  # though git knew it with another size
        self.assertEqual((self.folder / "a.txt").read_bytes(), LINES.replace(b"\n", b"\r\n"))

    def test_nothing_is_reverted_while_the_world_is_stopped_or_for_whom_it_does_not_count(self):
        self.repository()
        (self.folder / "a.txt").write_bytes(b"other")
        what = {"object": "/a.txt", "content": {"files": [{"object": "/a.txt", "data": LINES}]}}
        refused = self.service.exchange.event("bo", "ada", "terminal", "revert", **what)
        self.assertRegex(refused.reason, "does not count")
        for path in ("/App/chat", "/Agent"):
            with_it = {"object": "/a.txt", "content": {"files": [*what["content"]["files"], {"object": path, "data": None}]}}
            self.assertRegex(self.service.exchange.event("@user", "ada", "terminal", "revert", **with_it).reason, "is no file")
        self.assertEqual((self.folder / "a.txt").read_bytes(), b"other")  # all of the files or none
        self.settled(self.ada)
        self.ada.pause()
        self.settled(self.ada)
        before = self.records(self.ada)
        with self.assertRaisesRegex(Problem, "the world is stopped: paused"):
            self.changes(action="revert", path="a.txt")
        self.assertEqual((self.folder / "a.txt").read_bytes(), b"other")
        self.ada.resume()
        self.settled(self.ada)
        self.assertEqual(((self.folder / "a.txt").read_bytes(), self.ada.entering()), (b"other", []))
        self.assertGreaterEqual(len(self.records(self.ada)), len(before))

    def test_looking_changes_nothing(self):
        self.repository()
        (self.folder / "a.txt").write_bytes(b"other")
        self.settled(self.ada)
        for number, look in enumerate((self.changes, lambda: overview._git_info(self.folder), lambda: app_host.place_tree(self.server, {"identity": "ada", "chat": "main"}))):
            with self.subTest(number):
                os.utime(self.folder / "b.txt", (1_600_000_000 + number, 1_600_000_000 + number))  # so git would write its index anew
                before = {path: content for path, (content, *_) in self.everything().items() if path.split("/")[1] not in (APP, AGENT)}
                self.assertIn("/.git/index", before)
                self.assertTrue(look())
                self.assertEqual({path: content for path, (content, *_) in self.everything().items() if path.split("/")[1] not in (APP, AGENT)}, before)


if __name__ == "__main__":
    unittest.main()

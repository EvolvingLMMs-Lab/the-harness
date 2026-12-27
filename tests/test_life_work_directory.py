"""The files of the work directory change only by programs of the world, whatever a frontend is asked for: taking back what was changed in one, looking at
what was changed, and having the work directory at another place. Real lives, and the handlers that the frontends call."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (source paths)
import sys

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))

from test_life_exchange import ExchangeCase  # first: it finds the packages

from harness.sdk import Problem, hidden_window_kwargs
from harness_agent import host as agent_host
from harness_agent.app import AGENT, APP
from harness_agent.identity import take
from harness_agent.memory import state
from harness_agent.memory.state import Identity
from harness_agent.world import Call, Event, backends
from harness_app import host as app_host, overview
from test_world_objects import A_DIRECTORY, a_file

LINES = b"one\ntwo\n"


class WorkDirectoryCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        rows = [{"id": "ada", "name": "Ada", "current": True}]
        self.enterContext(mock.patch.object(app_host, "_agent", lambda name: (lambda server, body: rows) if name == "identities" else None))
        (self.root / "gitconfig").write_text("", encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}))
        self.folder = self.ada.identity.workspace_dir()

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


class PlaceTests(WorkDirectoryCase):
    def set(self, folder):
        return agent_host.api["settings"](self.server, {"identity": "ada", "key": "agent.workspace_path", "value": folder and str(folder)})

    def files(self):
        return {path: one for path, one in self.everything().items() if path.split("/")[1] not in (APP, AGENT)}

    def test_all_objects_are_the_same_at_another_place(self):
        paths = ("a.txt", "b1.txt", "c12.txt", "d/b.txt", "d/b1.txt", "d/e/c.txt", "f/g.txt")
        for path in paths:
            (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / path).write_bytes(path.encode())
        self.settled(self.ada)
        first, appeared_at = self.folder.resolve(), backends._appeared_at
        # They appeared long apart from each other, and copies of them appear together.
        self.enterContext(mock.patch.object(backends, "_appeared_at", lambda file, found: 1e9 + 1e5 * len(file) if f"ada{os.sep}workspace" in file and long_ago
                                            else appeared_at(file, found)))
        long_ago = True
        copied = mock.patch("harness_agent.memory.state.os.rename", side_effect=OSError("another disk"))
        with self.ada._world_lock:  # what the strengths would be, looked at without the world keeping them
            world = self.ada.world
            expected = {f"/{path}": world.strength(world.resolve(f"/{path}")) for path in ("d", "d/e", "f", *paths)}
            world._computed.clear()
            world._own._db.execute("DELETE FROM seen")
        for target in (self.root / "other" / "place", None):
            with self.subTest(target), copied:
                self.set(target)
                long_ago = False
                self.assertEqual({path: strength for path, (_, _, strength) in self.files().items()}, expected)
                self.assertEqual({path: content for path, (content, *_) in self.files().items()},
                                 {f"/{path}": a_file(path.encode()) for path in paths} | dict.fromkeys(("/d", "/d/e", "/f"), A_DIRECTORY))
        self.assertEqual(self.ada.identity.workspace_dir(), first)
        before = self.everything()
        self.settled(self.ada)
        self.set(self.root / "last")
        after = self.everything()
        self.assertEqual({path: one[1:] for path, one in after.items() if path in before}, {path: one[1:] for path, one in before.items()})
        self.assertEqual(self.ada.identity._kept_workspace(), self.root / "last")

    def test_a_copy_that_is_not_whole_is_not_taken(self):
        (self.folder / "a.txt").write_bytes(b"a")
        copytree = state.shutil.copytree

        def partly(old, new, **how):
            copytree(old, new, **how)
            (Path(new) / "a.txt").write_bytes(b"")

        with mock.patch("harness_agent.memory.state.os.rename", side_effect=OSError("another disk")), mock.patch("harness_agent.memory.state.shutil.copytree", partly), \
                self.assertRaisesRegex(Problem, "not all"):
            self.set(self.root / "other")
        self.assertEqual((self.files()["/a.txt"][0], (self.root / "other").exists(), self.ada.identity.own()), (a_file(b"a"), False, {}))

    def reopened(self):
        self.service.close_life("ada")
        with contextlib.redirect_stdout(io.StringIO()):
            self.ada = self.service.life("ada")
        return self.ada

    def test_a_work_directory_that_is_gone_is_not_replaced_by_an_empty_one(self):
        (self.folder / "a.txt").write_bytes(b"a")
        before = self.files()
        self.service.close_life("ada")
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:  # an earlier version did not write down where the files are
                    self.service.close_life("ada")
                    (self.ada.identity.directory / Identity.WORK_DIRECTORY).unlink()
                aside = self.folder.with_name("aside")
                self.folder.rename(aside)
                life = self.reopened()
                self.assertEqual((life.world, life.state()), (None, "not open"))
                self.assertIn(f"{self.folder} is not there", life.status()["problem"]["error"])
                self.assertIn("is not there", self.service.exchange.event("@user", "ada", "chat", "message", content={"text": "hi"}).reason)
                self.changes()
                with self.assertRaisesRegex(Problem, "is not there"):
                    self.set(self.root / "empty")
                self.assertFalse(self.folder.exists())
                self.assertEqual([one.name for one in life.identity.directory.glob("world-unreadable*")], [])
                aside.rename(self.folder)
                self.assertEqual((self.reopened().status()["problem"], self.files()), (None, before))

    def test_a_setting_that_somebody_wrote_by_hand_does_not_change_the_world(self):
        (self.folder / "a.txt").write_bytes(b"a")
        before, others = self.files(), self.root / "others"
        others.mkdir()
        (others / "b.txt").write_bytes(b"b")
        self.service.close_life("ada")
        (self.ada.identity.directory / "settings.toml").write_text(f"[agent]\nworkspace_path = '{others}'\n", encoding="utf-8")
        life = self.reopened()
        self.assertIsNone(life.world)
        self.assertIn(str(self.folder), life.status()["problem"]["error"])
        self.set(None)  # where they are: the world is opened again
        self.assertEqual((self.files(), life.status()["problem"], [one.name for one in others.iterdir()]), (before, None, ["b.txt"]))

    def test_a_world_that_has_begun_comes_back_from_a_backup(self):
        self.service.close_life("ada")
        self.assertEqual(list(self.folder.iterdir()), [])  # a backup has no folder without files
        take.backup(self.ada.identity, self.root / "ada.backup", "secret")
        state.delete("ada")
        take.restore(self.root / "ada.backup", "secret")
        self.assertIsNotNone(self.reopened().world)


if __name__ == "__main__":
    unittest.main()

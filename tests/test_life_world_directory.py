"""The one directory of a world: it is the work directory of the Agent, at the default place or where whoever created the agent chose. What is an object there and what is not,
what becomes of it when its storage is damaged, when it is gone, backed up, restored, begun anew and deleted, and how the world of an earlier version gets into it."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import shutil
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (source paths)

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))

from test_life_terminal import TERMINAL, WorkspaceCase, python  # first: it finds the packages

from harness.sdk import Problem, hidden_window_kwargs
from harness_agent import host as agent_host
from harness_agent.app import AGENT, APP
from harness_agent.identity import take
from harness_agent.memory import earlier_world, state
from harness_agent.memory.state import STORAGE, Identity, save
from harness_agent.world import NoSuchObject, WorldError, backends
from harness_agent.world.model import open_model
from harness_app import host as app_host, overview, preview
from test_world_objects import a_file

GARBAGE = b"this is no database" * 100


def on_disk(folder):
    """Each file and folder in a folder, with what the files hold."""
    return {file.relative_to(folder).as_posix(): file.read_bytes() if file.is_file() else None for file in sorted(folder.rglob("*"))}


def as_before(identity, named=None, *, wrote_down=True):
    """Have the world of an identity, which is not open, as versions before had it: the files in `workspace/` or in the folder that the settings named."""
    world, storage = identity.world_directory, identity.world_storage
    files = identity.directory / "workspace" if named is None else named
    files.mkdir(parents=True, exist_ok=True)
    for one in list(world.iterdir()):
        if one != storage:
            os.rename(one, files / one.name)
    for one in list(storage.iterdir()):
        os.rename(one, world / one.name)
    storage.rmdir()
    if wrote_down:
        save(world / "work-directory.json", {"path": named and str(named)})
    if named is not None:
        (identity.directory / "settings.toml").write_text(f"[agent]\nworkspace_path = '{named}'\nwakes_at_once = 2\n", encoding="utf-8")


class DirectoryCase(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(app_host, "_agent", lambda name: (
            lambda server, body: [{"id": id, "name": id, "current": id == "ada"} for id in state.identities()]) if name == "identities" else None))
        (self.root / "gitconfig").write_text("", encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.root / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}))

    def places(self):
        """An agent with its world at the default place, and one with its world in a folder that was chosen."""
        for id, chosen in (("cy", None), ("di", self.root / "chosen by di")):
            state.create(id, work_directory=chosen)
            yield self.opened(id), chosen or Identity(id).directory / "world"

    def opened(self, id="ada"):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            life = self.service.life(id)
        life.said = said.getvalue()
        if life.world is not None:
            self.settled(life)
        return life

    def closed(self, life):
        """Close a life of which nothing goes on when it is opened again."""
        self.settled(life)
        while life.world.unfinished():
            self.service.close_life(life.identity.id)
            life = self.opened(life.identity.id)
        self.service.close_life(life.identity.id)

    def everything(self, life):
        """Each object of the world by its path: its content, its current location and its strength."""
        world, found = life.world, {}
        with life._world_lock:
            ahead = [obj for _, obj in world.components()]
            while ahead:
                obj = ahead.pop()
                location = world.location(obj)
                found[world.path(obj)] = world.content(obj), None if location is None else world.path(location), world.strength(obj)
                ahead += [inside for _, inside in world.components(obj)]
        return found

    def files(self, life):
        return {path: content for path, (content, *_) in self.everything(life).items() if path.split("/")[1] not in (APP, AGENT)}

    def writes(self, life, name, text, **fields):
        """The Agent creates a file by its own program."""
        self.call(life, "/Agent", "create", name=name, content={"data": text.encode()} | fields)

    def lived(self, life):
        """The Agent has files of its own, one with a field, one in a folder that is its current location, and an empty folder."""
        self.writes(life, "a.txt", "first", note="a field of its own")
        self.writes(life, "other.md", "other")
        folder = life.identity.world_directory
        (folder / "d" / "e").mkdir(parents=True)
        (folder / "d" / "b.txt").write_bytes(b"b")
        (folder / "empty").mkdir()
        self.call(life, "/a.txt", "write", text="more")
        self.settled(life)

    def git(self, folder, *arguments):
        return subprocess.run(["git", *arguments], cwd=folder, check=True, capture_output=True, **hidden_window_kwargs()).stdout.decode()


class PlaceTests(DirectoryCase):
    def test_a_new_agent_has_one_directory(self):
        (self.root / "empty").mkdir()
        for id, chosen in (("cy", None), ("di", self.root / "empty"), ("ed", self.root / "new" / "one")):
            with self.subTest(id):
                state.create(id, work_directory=chosen)
                life = self.opened(id)
                directory = life.identity.directory
                self.assertEqual(self.names(life), [APP, AGENT])
                self.assertFalse((directory / "workspace").exists())
                self.assertEqual((directory / "world").exists(), chosen is None)
                world = chosen or directory / "world"
                self.assertEqual((life.identity.world_directory, [one.name for one in world.iterdir()]), (world, [STORAGE]))
                self.assertLessEqual({"world.db", "app.db", "agent.db", "model.json"}, {one.name for one in (world / STORAGE).iterdir()})
                self.assertEqual(life.status()["workspace"], {"path": str(world), "used_bytes": 0, "used_mb": 0.0})

    def test_the_agent_works_in_it_and_its_files_are_objects_of_the_top_level(self):
        for life, world in self.places():
            self.ada = life  # `executed` is of this one
            where = self.executed(TERMINAL, python("import os; print(os.getcwd())"))["output"].strip()
            self.assertEqual(Path(where).resolve(), world.resolve())
            self.executed(TERMINAL, python("open('made.txt','w').write('by a command')"))
            self.writes(life, "own.txt", "by a program")
            self.assertEqual(set(self.names(life)), {APP, AGENT, "made.txt", "own.txt"})
            self.assertEqual((self.content(life, "/made.txt"), (world / "own.txt").read_bytes()), (a_file(b"by a command"), b"by a program"))
            with self.assertRaises(NoSuchObject):
                self.content(life, "/App/made.txt")

    def test_what_the_world_keeps_is_no_object_and_no_file_for_a_frontend(self):
        for life, world in self.places():
            aside = f"{STORAGE}-unreadable-1"
            (world / aside).mkdir()
            (world / aside / "app.db").write_bytes(b"x")
            for path in (f"/{STORAGE}", f"/{STORAGE}/world.db", f"/{STORAGE.upper()}", f"/{aside}", f"/{aside}/app.db"):
                with self.subTest(path), self.assertRaises(NoSuchObject):
                    self.content(life, path)
            for name in (STORAGE, STORAGE.upper(), aside, f"{STORAGE}2"):
                with self.subTest(name), self.assertRaisesRegex(Exception, "kept for the world"):
                    self.writes(life, name, "x")
            self.writes(life, "world.db", "mine")  # which is the Agent's
            (world / "page.html").write_text("<p>hi", encoding="utf-8")
            self.assertEqual(set(self.names(life)), {APP, AGENT, "world.db", "page.html"})
            self.settled(life)

            ask = {"identity": life.identity.id, "chat": "main"}
            tree = app_host.place_tree(self.server, ask)
            self.assertEqual((tree["root"], sorted(one["name"] for one in tree["entries"])), (str(world), ["page.html", "world.db"]))
            self.assertEqual(app_host.place_file(self.server, {**ask, "path": "world.db"})["text"], "mine")
            self.assertEqual(app_host.place_file(self.server, {**ask, "path": "workspace/world.db"})["text"], "mine")  # as earlier versions named it
            for path in (f"{STORAGE}/model.json", f"./{STORAGE}/model.json", f"workspace/{STORAGE}/model.json", str(world / STORAGE / "model.json"), "model.json", f"{aside}/app.db"):
                for chat in ("main", "none"):
                    with self.subTest(path, chat=chat), self.assertRaises(ValueError):
                        app_host.place_file(self.server, {**ask, "chat": chat, "path": path})
            with self.assertRaises(ValueError):
                app_host.place_tree(self.server, {**ask, "path": STORAGE})
            self.assertEqual(app_host.place_search(self.server, {**ask, "q": "model.json"})["matches"], [])

            self.git(world, "init", "-q", "-b", "main")
            self.git(world, "add", ".")
            self.assertEqual([name for name in self.git(world, "ls-files").split() if not name.startswith(aside)], ["page.html", "world.db"])
            self.git(world, "rm", "-q", "--cached", "-r", ".")
            changes = app_host.place_changes(self.server, ask)
            self.assertEqual([one["path"] for one in changes["files"]], ["page.html", "world.db"])
            self.assertEqual(overview._git_info(world)["dirty_count"], 2)

            manager = preview.manager_for(self.server)
            self.addCleanup(manager.close)
            for path in (STORAGE, f"{STORAGE}/model.json", str(world / STORAGE / "model.json")):
                with self.subTest(path), self.assertRaises((Problem, ValueError)):
                    app_host.previews(self.server, {**ask, "action": "mount", "path": path})
            url = app_host.previews(self.server, {**ask, "action": "mount", "path": "page.html", "root": "."})["preview"]["url"]
            with urllib.request.urlopen(url) as page:
                self.assertEqual(page.read(), b"<p>hi")
            for path in (f"{STORAGE}/model.json", f"{aside}/app.db", f"{STORAGE.upper()}/model.json"):
                with self.subTest(path), self.assertRaises(urllib.error.HTTPError) as refused:
                    urllib.request.urlopen(url.replace("page.html", path))
                self.assertEqual(refused.exception.code, 404)
                refused.exception.close()
            self.assertEqual(life.identity.workspace_usage_bytes(force=True) - sum(
                file.stat().st_size for file in (world / ".git").rglob("*") if file.is_file()), len("mine") + len("<p>hi"))

    def test_where_no_world_can_begin(self):
        chosen, connected = self.root / "chosen", self.folder("connected")
        state.create("di", work_directory=chosen)
        (chosen / "in").mkdir()
        (connected / "in").mkdir()
        self.connect(connected)
        owners, hidden = self.folder("owners", owner="mine"), self.folder("hidden")
        (hidden / ".kept").write_bytes(b"")
        for number, target in enumerate((owners, hidden, chosen, chosen / "in", connected, connected / "in", state.agents_root() / "new", Identity("ada").world_directory / "in",
                                         self.root, "relative")):
            before = on_disk(target) if number < 6 else None
            for ask in (lambda: state.create("new", work_directory=target), lambda: agent_host.api["identity"](self.server, {"action": "new", "id": "new", "work_directory": str(target)})):
                with self.subTest(str(target)), self.assertRaises((state.WorkspaceError, Problem)):
                    ask()
            self.assertEqual(state.identities(), ["ada", "bo", "di"])
            if before is not None:
                self.assertEqual(on_disk(target), before)
        self.assertFalse((state.agents_root() / "new").exists())
        with mock.patch.object(Identity, "rename", side_effect=OSError("the disk is full")), self.assertRaises(OSError):
            state.create("new", display="New", work_directory=self.root / "x" / "y")
        self.assertEqual(((self.root / "x").exists(), state.identities()), (False, ["ada", "bo", "di"]))

    def test_the_first_agent_gets_a_directory_in_the_first_setup(self):
        state.create("default")
        life, chosen = self.opened("default"), self.root / "chosen"

        def setup(**more):
            with contextlib.redirect_stdout(io.StringIO()):
                agent_host.api["identity"](self.server, {"action": "setup", "id": "default", **more})
            return self.opened("default")

        life.world_model.change(limit=7)
        (life.identity.world_directory / "left.txt").write_bytes(b"x")
        life = setup(work_directory=str(chosen))
        self.assertEqual((life.identity.world_directory, self.names(life), life.world_model.change()["limit"]), (chosen, [APP, AGENT], 7.0))
        self.assertFalse((life.identity.directory / "world").exists())
        (chosen / "left.txt").write_bytes(b"x")
        life = setup(text="You are Default.", work_directory=str(chosen))  # where it is: nothing else is chosen, but the world begins with the text
        self.assertEqual((self.names(life), life.world_model.change()["limit"], [one.name for one in chosen.iterdir()]), ([APP, AGENT], 7.0, [STORAGE]))
        life = setup(work_directory=str(self.root / "second"), avatar_preset="#112233")  # and the look that is chosen with it is that of the new Agent
        self.assertEqual(self.content(life, "/Agent/color")["color"], "#112233")
        self.assertEqual((life.identity.world_directory, list(chosen.iterdir()), self.names(life)), (self.root / "second", [], [APP, AGENT]))
        agent_host.api["say"](self.server, {"identity": "default", "text": "hi"})
        self.settled(life)
        before = self.everything(life)
        with self.assertRaisesRegex(Problem, "begun already"):
            setup(work_directory=str(self.root / "third"))
        self.assertEqual((self.everything(life).keys(), life.identity.world_directory, (self.root / "third").exists()), (before.keys(), self.root / "second", False))

    def test_a_directory_that_is_gone_is_not_made_anew(self):
        state.create("di", work_directory=self.root / "chosen")
        life = self.opened("di")
        self.lived(life)
        life.world_model.change(limit=7)
        self.closed(life)
        life = self.opened("di")
        before = self.everything(life)
        self.closed(life)
        chosen, aside = self.root / "chosen", self.root / "aside"
        for empty in (False, True):  # the place where a disk was can be there
            with self.subTest(empty=empty):
                chosen.rename(aside)
                if empty:
                    chosen.mkdir()
                life = self.opened("di")
                self.assertEqual((life.world, life.state()), (None, "not open"))
                self.assertIn(f"{chosen} is not there", life.status()["problem"]["error"])
                usage = agent_host.api["usage"](self.server, {"identity": "di"})
                self.assertIsNone(usage["quota"]["limit"])
                with self.assertRaisesRegex(Problem, "is not there"):
                    agent_host.api["usage"](self.server, {"identity": "di", "limit": 3})
                open_model(Identity("di"), clock=lambda: 1.0).remaining()
                life.pause()
                life.resume()
                with self.assertRaisesRegex(state.WorkspaceError, "is not there"):
                    take.backup(Identity("di"), self.root / "di.backup", "secret")
                self.service.close_life("di")
                self.assertEqual(chosen.exists() and list(chosen.iterdir()), [] if empty else False)
                if empty:
                    chosen.rmdir()
                aside.rename(chosen)
                life = self.opened("di")
                self.assertEqual((life.status()["problem"], life.world_model.change()["limit"]), (None, 7.0))
                self.assertEqual(self.everything(life), before)
                self.closed(life)

    def test_a_damaged_storage_is_put_aside_and_the_files_stay(self):
        for life, world in self.places():
            self.lived(life)
            files = {path: content.get("data") for path, content in self.files(life).items()}
            self.call(life, "/App/calendar", "create", text="stays", time=life.clock() + 9000)
            self.closed(life)
            (world / STORAGE / "world.db").write_bytes(GARBAGE)
            life = self.opened(life.identity.id)
            self.assertIn("cannot be read", life.said)
            self.assertEqual({path: content.get("data") for path, content in self.files(life).items()}, files)  # their other fields were in the storage
            self.assertEqual(self.names(life, "/App/calendar"), ["1"])
            [aside] = [one for one in world.iterdir() if one.name.startswith(f"{STORAGE}-unreadable-")]
            self.assertEqual((aside / "world.db").read_bytes(), GARBAGE)
            self.assertNotIn(aside.name, self.names(life))
            with self.assertRaises(NoSuchObject):
                self.content(life, f"/{aside.name}")

    def test_begun_anew_nothing_is_there_but_the_quota(self):
        for life, world in self.places():
            self.lived(life)
            life.world_model.change(limit=7)
            self.closed(life)
            life.identity.begin_anew("You are new.")
            self.assertEqual([*on_disk(world)], [STORAGE, f"{STORAGE}/model.json"])
            life = self.opened(life.identity.id)
            self.assertEqual((self.names(life), life.world_model.change()["limit"], life.identity.world_directory), ([APP, AGENT], 7.0, world))

    def test_a_backup_has_all_of_it_wherever_it_is(self):
        for life, world in self.places():
            id = life.identity.id
            self.lived(life)
            for name in ("x.tmp", "__pycache__"):  # which are left out elsewhere
                self.writes(life, name, "x")
            self.closed(life)
            life = self.opened(id)
            before = self.everything(life)
            self.closed(life)
            kept = on_disk(world)
            take.backup(Identity(id), self.root / f"{id}.backup", "secret")
            # The agent is still here: what is in its directory stays.
            with self.assertLogs("harness_agent.identity.take", "WARNING") if id == "di" else contextlib.nullcontext():
                take.restore(self.root / f"{id}.backup", "secret", replace=True)
            life = self.opened(id)
            self.assertEqual((life.identity.world_directory, life.identity.chosen_world()), (life.identity.directory / "world", None))
            self.assertEqual(self.everything(life), before)
            self.closed(life)
            if id == "di":
                self.assertEqual(on_disk(world), kept)
                # It is not here any more: the world gets its place again.
                state.delete(id)
                shutil.rmtree(world)
                take.restore(self.root / f"{id}.backup", "secret")
                life = self.opened(id)
                self.assertEqual((life.identity.world_directory, (life.identity.directory / "world").exists()), (world, False))
                self.assertEqual(self.everything(life), before)

    def test_a_deleted_agent_leaves_nothing_of_itself(self):
        for life, world in self.places():
            self.lived(life)
            (world / f"{STORAGE}-unreadable-1").mkdir()
            self.closed(life)
            state.delete(life.identity.id)
            self.assertEqual((life.identity.directory.exists(), world.exists()), (False, life.identity.id == "di"))
            if world.exists():
                self.assertEqual({*on_disk(world)}, {"a.txt", "other.md", "d", "d/b.txt", "d/e", "empty"})  # CHOICE, REPLACEABLE: the files stay


class EarlierTests(DirectoryCase):
    """The world of an earlier version gets into the one directory."""

    def before(self, named=None, **more):
        """Such a world of `ada`, closed. Gives all its objects, and how often its Agent ticked."""
        self.lived(self.ada)
        self.closed(self.ada)
        life = self.opened()
        found = self.everything(life), len(self.records(life, program="tick"))
        self.closed(life)
        as_before(life.identity, named, **more)
        return found

    def same(self, life, found):
        self.settled(life)
        self.assertEqual((self.everything(life), len(self.records(life, program="tick")), life.given_ask.asked), (*found, []))
        directory = life.identity.directory
        self.assertEqual((life.identity.world_directory, life.identity.world_storage), (directory / "world", directory / "world" / STORAGE))
        self.assertEqual([one.name for one in directory.iterdir() if one.name.startswith((".world", "work", "world"))], ["world"])
        self.assertFalse((life.identity.world_storage / "work-directory.json").exists())
        self.assertNotIn("workspace_path", str(life.identity._own_settings()))

    def test_the_files_were_at_the_default_place(self):
        for wrote_down in (True, False):
            with self.subTest(wrote_down=wrote_down):
                if not wrote_down:
                    self.ada.identity.begin_anew(None) if self.service.close_life("ada") is None else None
                    self.ada = self.opened()
                self.ada.world_model.change(limit=7)
                found = self.before(wrote_down=wrote_down)
                self.assertEqual(open_model(Identity("ada"), clock=self.ada.clock).change()["limit"], 7.0)  # also as long as it is not opened
                self.ada = self.opened()
                self.same(self.ada, found)
                self.assertEqual(self.ada.world_model.change()["limit"], 7.0)

    def test_the_files_were_in_a_folder_that_was_named(self):
        named = self.root / "named"
        named.mkdir()
        self.settled(self.ada)
        (self.ada.identity.world_directory / "owner.txt").write_bytes(b"mine")
        self.lived(self.ada)
        # The files appeared long apart from each other, and copies of them appear together.
        appeared_at = backends._appeared_at
        self.enterContext(mock.patch.object(backends, "_appeared_at", lambda file, found: 1e9 + 1e5 * len(Path(file).name) if "named" in file else appeared_at(file, found)))
        self.closed(self.ada)
        as_before(self.ada.identity, named)
        with contextlib.closing(backends.sqlite3.connect(self.ada.identity.directory / "world" / "world.db", isolation_level=None)) as database:
            database.execute("DELETE FROM seen")  # the world did not notice any of them
        kept = on_disk(named)
        with mock.patch.object(earlier_world, "_keep_strengths") as left_out:  # what they would be
            identity = Identity("ada")
            from harness_agent.runtime import life_world
            strengths = {}
            with contextlib.ExitStack() as held:
                app, agent = (held.enter_context(contextlib.closing(life_world.ObjectStore(identity.world_storage / name, functions))) for name, functions in (
                    ("app.db", life_world.natives()), ("agent.db", life_world.natives([life_world.INITIAL_AGENT]))))
                world = held.enter_context(life_world.open_world(identity, clock=self.ada.clock, top_level={life_world.AGENT_STORAGE: agent}, attached={life_world.STORAGE: app}))
                strengths = {name: world.strength(obj) for name, obj in world.components() if name not in (APP, AGENT)}
            left_out.assert_not_called()
        self.assertGreater(len(set(strengths.values())), 2)
        life = self.ada = self.opened()
        self.assertEqual(life.identity.world_directory, life.identity.directory / "world")
        with life._world_lock:
            self.assertEqual({name: life.world.strength(obj) for name, obj in life.world.components() if name not in (APP, AGENT)}, strengths)
        self.assertEqual(on_disk(named), kept)
        files = self.files(life)
        self.assertEqual(files["/owner.txt"], a_file(b"mine"))
        (named / "owner.txt").write_bytes(b"other")  # it is the owner's from now on
        self.settled(life)
        self.assertEqual(self.files(life), files)
        self.assertEqual(life.identity.own(), {"agent.wakes_at_once": 2})  # the other settings stay
        self.connect(named)  # and can be connected

    def test_it_is_the_same_world_with_a_folder_that_was_named(self):
        named = self.root / "named"
        found = self.before(named)
        self.assertEqual(self.refused_by_others(named), 2)
        self.ada = self.opened()
        self.same(self.ada, found)

    def refused_by_others(self, named):
        """As long as the world is not upgraded nobody else gets its folder."""
        (named / "in").mkdir()
        count = 0
        for ask in (lambda: state.create("cy", work_directory=named / "in"),
                    lambda: agent_host.api["workspaces"](self.server, {"identity": "bo", "action": "connect", "place": {"folder": str(named)}})):
            with self.assertRaisesRegex(Exception, "work directory of"):
                ask()
            count += 1
        (named / "in").rmdir()
        return count

    def test_an_upgrade_that_is_cut_short_goes_on(self):
        class Cut(BaseException):
            pass

        for named in (None, self.root / "named"):
            for step in range(9):
                with self.subTest(named=bool(named), step=step):
                    found = self.before(named)
                    kept, count, whole = named and on_disk(named), 0, False
                    real_rename, real_copy = os.rename, shutil.copy2

                    def cut(real):
                        def does(*given, **more):
                            nonlocal count
                            count += 1
                            if count == step + 1:
                                raise Cut
                            return real(*given, **more)
                        return does

                    with mock.patch.object(earlier_world.os, "rename", cut(real_rename)), mock.patch.object(earlier_world.shutil, "copy2", cut(real_copy)):
                        try:
                            earlier_world.upgrade(Identity("ada"))
                            whole = True
                        except Cut:
                            pass
                    self.ada = self.opened()
                    self.same(self.ada, found)
                    if named:
                        self.assertEqual(on_disk(named), kept)
                        shutil.rmtree(named)
                    self.service.close_life("ada")
                    self.ada.identity.begin_anew(None)
                    self.ada = self.opened()
                    if whole:
                        break
            self.assertTrue(whole)

    def test_a_copy_that_is_not_whole_is_not_taken(self):
        found, real = self.before(self.root / "named"), shutil.copy2

        def partly(old, new):
            real(old, new)
            if new.endswith("a.txt"):
                Path(new).write_bytes(b"")

        with mock.patch.object(earlier_world.shutil, "copy2", partly):
            life = self.opened()
        self.assertIn("not all that is in", life.said)
        self.assertIsNone(life.world)
        self.service.close_life("ada")
        self.ada = self.opened()
        self.same(self.ada, found)

    def test_a_folder_that_was_named_and_is_gone(self):
        named, aside = self.root / "named", self.root / "aside"
        found = self.before(named)
        named.rename(aside)
        life = self.opened()
        self.assertIsNone(life.world)
        self.assertIn(f"{named} is not there", life.status()["problem"]["error"])
        self.service.close_life("ada")
        self.assertFalse(named.exists())
        aside.rename(named)
        self.ada = self.opened()
        self.same(self.ada, found)

    def not_opened(self, held):
        """The world stays closed and says which folder cannot be moved, and what to do."""
        life = self.opened()
        self.assertEqual((life.world, life.state()), (None, "not open"))
        problem = life.status()["problem"]
        self.assertIn(f"{held} cannot be moved", problem["error"])
        self.assertEqual(problem["fix"], earlier_world.HELD)
        self.assertIn("the world is not open: WorkspaceError", life.said)
        self.service.close_life("ada")

    def test_a_folder_that_another_program_holds_is_named_and_the_upgrade_goes_on(self):
        directory, real = self.ada.identity.directory, os.rename
        for step, name in enumerate(("workspace", "world", earlier_world.NEXT)):
            with self.subTest(name):
                found = self.before()

                def refused(old, new, held=directory / name):
                    if Path(old) == held:
                        raise PermissionError(13, "it is being used by another process", str(old))
                    return real(old, new)

                with mock.patch.object(earlier_world.os, "rename", refused):
                    self.not_opened(directory / name)
                    self.not_opened(directory / name)  # as often as it is tried
                self.assertEqual((directory / "workspace").is_dir(), step == 0)  # what was moved before it stays moved
                self.ada = self.opened()
                self.assertIsNone(self.ada.status()["problem"])
                self.same(self.ada, found)
                self.service.close_life("ada")
                self.ada.identity.begin_anew(None)
                self.ada = self.opened()

    @unittest.skipUnless(os.name == "nt", "elsewhere a folder that a program is in can be moved")
    def test_a_program_that_is_in_the_folder_of_the_files_keeps_it_from_being_moved(self):
        found = self.before()
        files = self.ada.identity.directory / "workspace"
        inside = subprocess.Popen([sys.executable, "-c", "import sys; print('in', flush=True); sys.stdin.read()"], cwd=files / "d",
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, **hidden_window_kwargs())
        try:
            self.assertEqual(inside.stdout.readline().strip(), b"in")
            kept = on_disk(files)
            self.not_opened(files)
            self.assertEqual(on_disk(files), kept)
        finally:
            inside.communicate(b"", timeout=30)
        self.ada = self.opened()
        self.same(self.ada, found)

    def test_a_damaged_world_is_upgraded_and_put_aside(self):
        self.before(self.root / "named")
        (self.ada.identity.directory / "world" / "world.db").write_bytes(GARBAGE)
        life = self.ada = self.opened()
        self.assertIn("cannot be read", life.said)
        self.assertEqual(self.files(life)["/a.txt"], a_file(b"more"))

    def test_what_was_put_aside_before_is_still_brought(self):
        self.call(self.ada, "/App/calendar", "create", text="stays", time=self.ada.clock() + 9000)
        self.before()
        directory = self.ada.identity.directory
        shutil.copytree(directory / "world", directory / "world-unreadable-1")
        self.assertEqual({one.name for one in directory.glob("world*")}, {"world", "world-unreadable-1"})
        for name in ("world.db", "app.db", "agent.db"):
            (directory / "world" / name).unlink()
        save(directory / "world" / "to-bring.json", "world-unreadable-1")
        life = self.ada = self.opened()
        self.assertEqual(self.names(life, "/App/calendar"), ["1"])

    def test_a_world_that_has_not_begun(self):
        empty, owners, gone = self.root / "empty", self.folder("owners", owner="mine"), self.root / "gone"
        empty.mkdir()
        for id, named in (("cy", empty), ("di", owners), ("ed", gone)):
            for cut in (False, True):
                with self.subTest(id, cut=cut):
                    identity = state.create(f"{id}{int(cut)}")
                    open_model(identity, clock=lambda: 1.0).change(limit=7)
                    as_before(identity, named, wrote_down=False)
                    if cut and named != owners:
                        with mock.patch.object(Identity, "choose_world", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                            earlier_world.upgrade(identity)
                        self.assertEqual([one.name for one in named.iterdir()], [STORAGE])
                    life = self.opened(identity.id)
                    directory = life.identity.directory
                    self.assertEqual(life.identity.world_directory, directory / "world" if named == owners else named)
                    self.assertEqual((self.names(life), life.world_model.change()["limit"]), ([APP, AGENT], 7.0))
                    self.assertEqual([one.name for one in directory.iterdir() if one.name.startswith((".world", "work", "world"))], ["world"] if named == owners else [])
                    self.assertEqual(on_disk(owners), {"owner.md": b"mine"})
                    self.closed(life)
                    state.delete(identity.id)

    def test_an_earlier_backup(self):
        for case in ("default", "here", "another", "connected"):
            named = self.root / case
            with self.subTest(case):
                found = self.before(None if case == "default" else named)
                file = self.root / f"{case}.backup"
                take.backup(Identity("ada"), file, "secret")
                state.delete("ada")
                if case == "another":
                    shutil.rmtree(named)
                    state.create("cy", work_directory=named)
                    (named / "cy.txt").write_bytes(b"cy")
                elif case == "connected":
                    agent_host.api["workspaces"](self.server, {"identity": "bo", "action": "connect", "place": {"folder": str(named)}})
                kept = on_disk(named) if named.exists() else None
                take.restore(file, "secret")
                with self.assertLogs("harness_agent.memory.state", "WARNING") if case in ("another", "connected") else contextlib.nullcontext():
                    self.ada = self.opened()
                if case in ("default", "here"):
                    self.same_files(self.ada, found[0], empty=case == "here")
                else:  # its files were not in the backup, and what is there is not its own
                    self.assertEqual(self.names(self.ada), [APP, AGENT])
                self.assertEqual(self.ada.identity.world_directory, self.ada.identity.directory / "world")
                if kept is not None:
                    self.assertEqual(on_disk(named), kept)
                if case == "another":
                    self.assertEqual(self.opened("cy").identity.world_directory, named)
                    self.closed(self.opened("cy"))
                    state.delete("cy")
                self.service.close_life("ada")
                self.ada.identity.begin_anew(None)
                self.ada = self.opened()

    def same_files(self, life, before, *, empty):
        """All of them are there. A backup of an earlier version has no folder in which there is nothing."""
        self.assertEqual({path: content for path, (content, *_) in self.everything(life).items() if empty or path not in ("/empty", "/d/e")},
                         {path: content for path, (content, *_) in before.items() if empty or path not in ("/empty", "/d/e")})


del WorkspaceCase, DirectoryCase


if __name__ == "__main__":
    unittest.main()

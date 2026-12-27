"""The world in the life of an agent: `Life` opens and closes it, has events occur in it, does what it sends out, and shows it. Each test runs a real `Life` on an identity of its own."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _sub in ("tests", "src", "packages/agent", "packages/external-agents", "packages/workspace"):
    if str(_ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(_ROOT / _sub))

from harness import settings as harness_settings
from harness.sdk import Problem
from harness_agent import host
from harness_agent.app import AGENT, APP, COMPONENTS, NOT_SENT, exchanged
from harness_agent.identity import take
from harness_agent.memory import state
from harness_agent.memory.state import Identity
from harness_agent.runtime import world_outside
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_connected import LifeConnected
from harness_agent.world import CLOCK_EVENT, Event, NoSuchObject, Startup
from said import words
from test_world_objects import A_DIRECTORY, a_file
from world_entries import StandIn, as_agent

ADA = {"platform": "test", "account": "ada"}
PAGE = "https://example.org/a"


def until(condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class LifeWorldCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        environment = mock.patch.dict(os.environ, {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")})
        environment.start()
        self.addCleanup(harness_settings.reload if hasattr(harness_settings, "reload") else lambda: None)
        self.addCleanup(environment.stop)
        if hasattr(harness_settings, "reload"):
            harness_settings.reload()
        # What can be installed is not in the showcase, where only its own tests look at it (`test_life_connected`).
        nothing = mock.patch.object(LifeConnected, "offers", lambda self: [])
        nothing.start()
        self.addCleanup(nothing.stop)
        self.lives = []
        self.addCleanup(lambda: [life.close() for life in self.lives if life.alive])

    def life(self, name="ada", *, start=True, performers=None):
        life = self.made(Identity(name))
        for (component, kind), performer in (performers or {}).items():
            life.register_outside(component, kind, performer)
        if start:
            life.start()
            self.assertIsNotNone(life.world)
        return life

    def made(self, identity, **given):
        """A life whose model is a `StandIn`, `life.given_ask`."""
        life = Life(identity, **given)
        life.given_ask = StandIn(life)
        self.lives.append(life)
        return life

    def settled(self, life):
        """The loop has nothing to do and sleeps, and no wake goes on."""
        def came_round():
            """The loop has done all that came before this. While it does the last of it nothing waits for it either."""
            reached = threading.Event()
            life.in_turn(reached.set)
            self.assertTrue(reached.wait(60))

        since, version = time.monotonic(), None

        def still():
            nonlocal since, version
            came_round()
            now = life.chats.version  # it moves with whatever is done in the world
            if now != version or life.executing():
                since, version = time.monotonic(), now
            return time.monotonic() - since > 0.3

        self.assertTrue(until(still, 60))

    def call(self, life, path, program, /, **arguments):
        """The Agent calls a program."""
        return as_agent(life, path, program, **arguments)

    def becomes(self, life, path, *states):
        """Wait until the object at a path has one of these states. Gives its content."""
        self.assertTrue(until(lambda: self.content(life, path)["state"] in states, 60))
        return self.content(life, path)

    def names(self, life, path=None):
        with life._world_lock:
            return [name for name, _ in life.world.components(path and life.world.resolve(path))]

    def content(self, life, path):
        with life._world_lock:
            return life.world.content(life.world.resolve(path))

    def records(self, life, **asked):
        with life._world_lock:
            return list(life.world.executions(**asked))

    def disk(self, life):
        folder = life.identity.directory / "world"
        files = {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in sorted(folder.rglob("*")) if file.is_file()}
        self.assertLessEqual({"world.db", "app.db", "agent.db"}, set(files))
        return files


class OpeningTests(LifeWorldCase):
    def test_a_new_agent_has_a_world_and_finds_it_again(self):
        life = self.life()
        me = life.world.resolve(f"/{AGENT}")
        self.assertEqual(self.names(life), [APP, AGENT])
        self.assertEqual(self.names(life, "/App"), [component.name for component in COMPONENTS])
        self.assertEqual(len(COMPONENTS), 8)
        self.assertIs(life.world.model, life.world_model)  # the world's model: of the world, and no object of it
        self.settled(life)
        started = self.records(life, object=me)[0]
        self.assertEqual((started.program, started.cause), ("start", Startup()))
        self.assertEqual(life.world.unfinished(), [])
        self.assertEqual([wait["program"] for wait in life.world.content(me)["waits"]], ["tick"] * 3)
        self.assertEqual(self.names(life, "/Agent"), ["behavior_tree", "blackboard", "memory", "hair", "clothes", "face", "eyes"])
        records = len(self.records(life))
        life.close()
        self.assertIsNone(life.world)
        directory = life.identity.directory
        os.rename(directory, directory.with_name("moved"))  # nothing holds it
        os.rename(directory.with_name("moved"), directory)

        life = self.life()
        self.assertEqual(self.names(life), [APP, AGENT])
        self.assertEqual(len(self.records(life)), records)

    def test_a_life_that_was_not_started_has_no_world(self):
        life = self.life(start=False)
        self.assertIsNone(life.world)
        # The folder may be there for the quota of the world's model, which is no object; the world itself is not.
        self.assertEqual([file.name for file in (life.identity.directory / "world").glob("*.db")], [])
        self.assertIsNone(life.world_view())

    def test_two_agents_have_two_worlds(self):
        ada, bo = self.life("ada"), self.life("bo")
        path = self.call(ada, "/App/calendar", "create", text="only ada's", time=time.time() + 9000)
        (ada.identity.workspace_dir() / "note.txt").write_bytes(b"x")
        self.assertEqual(self.names(ada), [APP, AGENT, "note.txt"])
        self.assertEqual(self.names(bo), [APP, AGENT])
        for other in (path, "/note.txt", "/../ada", f"/../../ada/world{path}"):
            with self.subTest(other), self.assertRaises(NoSuchObject):
                bo.world.resolve(other)
        with self.assertRaisesRegex(ValueError, "belongs to another world"):
            bo.world.content(ada.world.resolve(path))

    def test_two_agents_do_not_share_a_work_directory(self):
        ada, bo = Identity("ada"), Identity("bo")
        shared = self.root / "shared"
        ada.set_setting("workspace_path", str(shared))
        for path in (shared, shared / "inside", self.root / "x" / ".." / "shared"):
            with self.subTest(path), self.assertRaisesRegex(ValueError, "'ada'"):
                bo.set_setting("workspace_path", str(path))
        self.assertNotIn("agent.workspace_path", bo.own())
        ada.set_setting("workspace_path", str(shared))  # its own
        bo.set_setting("workspace_path", str(self.root / "shared too"))
        with self.assertRaisesRegex(ValueError, "internal"):
            bo.set_setting("workspace_path", str(bo.directory / "world"))

    def files(self, life):
        """The paths of the top level, and of all that the folders there contain, with what the files hold."""
        found = {}
        with life._world_lock:
            ahead = [(f"/{name}", obj) for name, obj in life.world.components() if name not in (APP, AGENT)]
            while ahead:
                path, obj = ahead.pop()
                found[path] = life.world.content(obj)
                ahead += [(f"{path}/{name}", inside) for name, inside in life.world.components(obj)]
        return found

    def test_the_world_stays_the_same_in_another_work_directory(self):
        life = self.life()
        first = life.identity.workspace_dir()
        (first / "d").mkdir()
        (first / "a.txt").write_bytes(b"a")
        (first / "d" / "b.txt").write_bytes(b"b")
        entry = self.call(life, "/App/calendar", "create", text="stays", time=time.time() + 9000)  # with it the world notices them
        self.settled(life)
        while life.world.unfinished():  # a tick can be left that goes on when the world is opened: it is over before anything is moved
            life.close()
            life = self.life()
            self.settled(life)
        before, asked, ticks = self.files(life), len(life.given_ask.asked), len(self.records(life, program="tick"))
        self.assertGreater(ticks, 0)
        self.assertEqual(before, {"/a.txt": a_file(b"a"), "/d": A_DIRECTORY, "/d/b.txt": a_file(b"b")})
        with life._world_lock:
            seen = life.world._own.seen()
        empty = self.root / "empty"
        empty.mkdir()
        other_disk = mock.patch("harness_agent.memory.state.os.rename", side_effect=OSError("another disk"))
        for number, (target, how) in enumerate(((empty, contextlib.nullcontext()), (None, contextlib.nullcontext()), (self.root / "x" / "new", other_disk),
                                                ("", other_disk))):
            with self.subTest(number):
                old = life.identity.workspace_dir()
                with how:
                    Identity("ada").set_setting("workspace_path", target and str(target))
                self.assertEqual(life.identity.workspace_dir(create=False), target or first)
                self.assertFalse(old.exists())
                self.assertEqual(self.files(life), before)
                self.settled(life)
                self.assertEqual((len(life.given_ask.asked), len(self.records(life, program="tick"))), (asked, ticks))
                with life._world_lock:
                    self.assertEqual(life.world._own.seen(), seen)
        self.assertNotIn("agent.workspace_path", life.identity.own())
        self.assertEqual(self.content(life, entry)["text"], "stays")
        self.call(life, "/a.txt", "write", text="more")
        self.assertEqual((first / "a.txt").read_bytes(), b"more")

    def test_a_move_that_fails_leaves_all_as_it_was(self):
        life = self.life()
        (life.identity.workspace_dir() / "a.txt").write_bytes(b"a")
        target = self.root / "target"
        target.mkdir()
        rename, copy = "harness_agent.memory.state.os.rename", "harness_agent.memory.state.shutil.copytree"
        write = mock.patch.object(Identity, "_write_setting", side_effect=OSError("the disk is full"))
        for how in ((write,), (write, mock.patch(rename, side_effect=OSError("another disk"))),
                    (mock.patch(rename, side_effect=OSError("another disk")), mock.patch(copy, side_effect=OSError("the disk is full")))):
            with self.subTest(len(how)), contextlib.ExitStack() as held:
                for one in how:
                    held.enter_context(one)
                with self.assertRaises(OSError):
                    life.identity.set_setting("workspace_path", str(target))
            self.assertEqual((list(target.iterdir()), self.files(life), life.identity.own()), ([], {"/a.txt": a_file(b"a")}, {}))

    def test_a_folder_with_something_in_it_is_no_work_directory(self):
        owners = self.root / "owners"
        (owners / "src").mkdir(parents=True)
        (owners / "owner.txt").write_bytes(b"mine")
        hidden = self.root / "hidden"
        hidden.mkdir()
        (hidden / ".kept").write_bytes(b"")
        life = self.life()
        for own in (False, True):
            if own:
                (life.identity.workspace_dir() / "a.txt").write_bytes(b"a")
            for folder in (owners, hidden):
                for change in (lambda: life.identity.set_setting("workspace_path", str(folder)),
                               lambda: state.create("new", settings={"agent.workspace_path": str(folder)})):
                    with self.subTest(own=own, folder=folder.name), self.assertRaisesRegex(state.WorkspaceError, "is not empty") as refused:
                        change()
                    self.assertIn("Terminal", refused.exception.fix)
            self.assertEqual(self.names(life), [APP, AGENT] + ["a.txt"] * own)
        self.assertEqual(state.identities(), ["ada"])
        self.assertEqual({file.relative_to(owners).as_posix(): file.is_file() and file.read_bytes() for file in owners.rglob("*")},
                         {"owner.txt": b"mine", "src": False})
        life.identity.workspace_dir()
        with self.assertRaisesRegex(state.WorkspaceError, "outside|in the present|internal"):
            life.identity.set_setting("workspace_path", str(life.identity.workspace_dir() / "in"))

    def test_there_is_no_work_directory_for_all_agents(self):
        store = harness_settings.Settings(self.root / "data")
        with self.assertRaisesRegex(ValueError, "--identity"):
            store.update({"agent": {"workspace_path": str(self.root / "all")}})
        harness_settings.change(store.directory, lambda saved: saved.setdefault("agent", {}).update(workspace_path=str(self.root / "all")))
        for name in ("ada", "bo"):
            one = Identity(name)
            self.assertEqual(one.workspace_dir(), one.directory / "workspace")
            self.assertEqual((one.settings()["workspace_path"], one.effective()["agent.workspace_path"]), ("", ""))

    def test_a_backup_restored_where_its_work_directory_is_that_of_another(self):
        for number, taken in enumerate(("another", "gone", "empty", "something")):
            with self.subTest(taken):
                name, folder = f"ada{number}", self.root / f"work{number}"
                ada = Identity(name)
                ada.set_setting("workspace_path", str(folder))
                take.backup(ada, self.root / f"{name}.backup", "secret")
                state.delete(name)
                folder.rmdir()
                if taken == "another":
                    Identity("bo").set_setting("workspace_path", str(folder))
                    (folder / "bo.txt").write_bytes(b"bo")
                elif taken != "gone":
                    folder.mkdir()
                    if taken == "something":
                        (folder / "ada.txt").write_bytes(b"ada")
                with contextlib.nullcontext() if taken != "another" else self.assertLogs("harness_agent.memory.state", "WARNING"):
                    take.restore(self.root / f"{name}.backup", "secret")
                life = self.life(name)
                self.assertEqual(life.identity.workspace_dir(), life.identity.directory / "workspace" if taken == "another" else folder)
                self.assertEqual(self.names(life), [APP, AGENT] + ["ada.txt"] * (taken == "something"))

    def test_a_world_that_cannot_be_read_is_put_aside(self):
        def garbage(folder):
            (folder / "world.db").write_bytes(b"this is no database" * 100)

        def without_components(folder):
            (folder / "app.db").unlink()

        before = set()
        for number, spoil in enumerate((garbage, without_components)):
            with self.subTest(spoil.__name__):
                life = self.life()
                self.call(life, "/App/calendar", "create", text="lost", time=time.time() + 9000)
                life.close()
                spoil(life.identity.directory / "world")
                spoiled = {file.name: file.read_bytes() for file in (life.identity.directory / "world").iterdir()}
                said = io.StringIO()
                with contextlib.redirect_stdout(said):
                    life = self.life()
                warning = json.loads(said.getvalue())
                self.assertEqual(warning["agent"], "ada")
                self.assertIn("cannot be read", warning["warn"])
                self.assertEqual(self.names(life), [APP, AGENT])
                # What can be read of the calendar put aside is in the new one (`test_life_calendar`).
                self.assertEqual(self.names(life, "/App/calendar"), ["1"] if spoil is garbage else [])
                self.call(life, "/App/calendar", "create", text="new", time=time.time() + 9000)
                aside = set(life.identity.directory.glob("world-unreadable-*"))
                self.assertEqual(len(aside), number + 1, sorted(path.name for path in aside))
                (new,) = aside - before
                before = aside
                self.assertEqual((new / "world.db").read_bytes(), spoiled["world.db"], new.name)
                life.close()

    def test_a_world_in_use_is_not_put_aside(self):
        import sqlite3

        life = self.life()
        life.close()
        other = sqlite3.connect(life.identity.directory / "world" / "world.db", isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        life = self.life(start=False)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            life.start()
        self.assertIn("not open", said.getvalue())
        self.assertIsNone(life.world)
        self.assertTrue(life.alive)
        self.assertEqual(list(life.identity.directory.glob("world-unreadable-*")), [])
        self.assertEqual(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=5).entered, False)

    def test_a_file_named_as_an_initial_object_does_not_keep_the_world_from_beginning(self):
        (Identity("ada").workspace_dir() / "App").mkdir()
        self.assertEqual(self.names(self.life(), "/App"), [component.name for component in COMPONENTS])

    def test_a_backup_has_the_world(self):
        life = self.life()
        entry = self.call(life, "/App/calendar", "create", text="kept", time=time.time() + 9000)
        changing = threading.Event()

        def change():  # while the backup is made
            while not changing.is_set():
                self.call(life, "/App/calendar", "change", entry=entry, text="kept", time=time.time() + 9000)

        thread = threading.Thread(target=change)
        thread.start()
        try:
            take.backup(Identity("ada"), self.root / "ada.backup", "secret")
        finally:
            changing.set()
            thread.join()
        life.close()
        os.environ["HARNESS_HOME"] = os.environ["HARNESS_DATA"] = str(self.root / "there")
        take.restore(self.root / "ada.backup", "secret")
        life = self.life()
        self.assertEqual(life.identity.directory.parent.parent, self.root / "there")
        self.assertEqual(self.names(life), [APP, AGENT])
        self.assertEqual(self.content(life, entry)["text"], "kept")
        self.assertEqual(list(life.identity.directory.glob("world-unreadable-*")), [])


class EventTests(LifeWorldCase):
    def test_the_loop_sleeps_until_an_entry_comes_due(self):
        life = self.life()
        self.settled(life)
        occurred, looked = [], []
        event, look = life.world.event_occurred, life._look
        life.world.event_occurred = lambda *a, **k: (occurred.append((a[0], threading.get_ident(), time.time())), event(*a, **k))[1]
        life._look = lambda: (looked.append(time.time()), look())[1]
        due = time.time() + 4
        entry = self.call(life, "/App/calendar", "create", text="tea", time=due)
        self.settled(life)
        self.assertEqual(life._next_due(), due)
        before = len(looked)
        time.sleep(1)
        self.assertEqual((len(looked), time.time() < due), (before, True))  # it sleeps
        self.assertTrue(until(lambda: self.content(life, entry)["state"] == "due"))
        self.assertEqual([(kind, thread) for kind, thread, _ in occurred], [(CLOCK_EVENT, life._loop_thread_ident)])
        self.assertLess(due, occurred[0][2])
        self.assertLess(occurred[0][2] - due, 1)
        came, = self.records(life, program="come_due")
        self.assertEqual((came.cause, self.content(life, entry)["due"]), (Event(CLOCK_EVENT), due))
        self.assertGreater(life._next_world_due(time.time()) - due, 60)  # what the other components wait for

        self.settled(life)
        still, seen = self.disk(life), len(looked)
        time.sleep(2)
        self.assertEqual((self.disk(life), len(looked)), (still, seen))
        self.assertEqual(len(self.records(life, program="come_due")), 1)

    def test_an_entry_comes_due_after_a_restart(self):
        life = self.life()
        entry = self.call(life, "/App/calendar", "create", text="tea", time=time.time() + 0.8)
        life.close()
        time.sleep(1)  # it is past when the life begins again
        life = self.life()
        self.becomes(life, entry, "due")
        self.assertEqual(len(self.records(life, program="come_due")), 1)

    def test_a_message_from_another_thread(self):
        life = self.life()
        self.settled(life)
        before, asked = len(self.records(life, program="tick")), len(life.given_ask.asked)
        got = []
        thread = threading.Thread(target=lambda: got.append(
            life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20)))
        thread.start()
        thread.join()
        self.assertTrue(got[0].entered)
        self.assertEqual(self.names(life, "/App/chat/test:ada"), ["1"])
        me = life.world.resolve(f"/{AGENT}")
        tick, = self.records(life, object=me, program="tick")[before:]
        self.assertEqual(tick.arguments["events"][0], {"event": "external event", "value": {
            "component": "chat", "kind": "message", "object": "/App/chat/test:ada/1", "participant": ADA}})
        self.assertEqual(len(life.given_ask.asked), asked + 1)

        with self.assertLogs("harness_agent.world", "WARNING"):
            refused = life.world_event(exchanged("chat", "poke", participant=ADA), wait=20)
        self.assertFalse(refused.entered)
        self.assertIn("poke", refused.reason)
        self.assertEqual(len(self.records(life, object=me, program="tick")), before + 1)
        life.close()
        self.assertFalse(life.world_event({}, wait=20).entered)


class OutsideTests(LifeWorldCase):
    def fetching(self):
        """A fetch that is held until it is let go."""
        go, seen = threading.Event(), []

        def fetch(request):
            seen.append(request.content["url"])
            self.assertTrue(go.wait(20))
            return "opened", {"title": "A", "text": "what is there"}

        self.addCleanup(go.set)
        return go, seen, {("browser", "open"): fetch}

    def test_a_page_is_opened_while_the_world_goes_on(self):
        go, seen, performers = self.fetching()
        life = self.life(performers=performers)
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.assertEqual(page, "/App/browser/1")
        self.assertTrue(until(lambda: seen == [PAGE]))
        message = life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20)
        self.assertTrue(message.entered)
        self.assertEqual(self.call(life, page, "read")["state"], "opening")
        go.set()
        self.becomes(life, page, "opened")
        self.assertEqual(self.call(life, page, "read")["text"], "what is there")
        self.assertEqual(json.loads((life.identity.directory / "world" / "sent.json").read_text()), {"last": 1, "unanswered": {}})

    def test_a_fetch_that_fails(self):
        def fetch(request):
            raise OSError("the line is dead")

        life = self.life(performers={("browser", "open"): fetch})
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.becomes(life, page, "not opened")
        self.assertIn("the line is dead", self.call(life, page, "read")["reason"])

    def test_a_result_the_object_cannot_take_is_no_result(self):
        life = self.life(performers={("browser", "open"): lambda request: ("opened", {"title": 3, "text": "x"})})
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.becomes(life, page, "not opened")

    def test_the_page_is_fetched_with_the_check_of_its_address(self):
        life = self.life()
        page = self.call(life, "/App/browser", "open", url="http://127.0.0.1/secret")
        self.becomes(life, page, "not opened")
        self.assertIn("ssrf_blocked", self.call(life, page, "read")["reason"])
        got = {"ok": True, "raw_bytes": b"<html><head><title>A &amp; B</title></head><body><p>one</p><p>two</p></body></html>",
               "content_type": "text/html", "charset": "utf-8"}
        with mock.patch("harness_agent.places.feeds.FeedWatch._default_fetch_article", return_value=got):
            page = self.call(life, "/App/browser", "open", url=PAGE)
            self.becomes(life, page, "opened")
        read = self.call(life, page, "read")
        self.assertEqual((read["title"], read["text"]), ("A & B", "one\n\ntwo"))
        life.identity.set_setting("capabilities", {"browser": False, "web_search": False}, "access")
        for program, asked in (("open", {"url": PAGE}), ("search", {"query": "x"})):
            page = self.call(life, "/App/browser", program, **asked)
            self.becomes(life, page, "not opened")
            self.assertIn("turned off", self.call(life, page, "read")["reason"])

    def test_a_search(self):
        life = self.life()
        found = [{"title": "A", "url": PAGE, "text": "a"}, {"url": PAGE, "text": None}]
        with mock.patch("harness.sdk.web_search", create=True, return_value=("exa", found)) as search:
            page = self.call(life, "/App/browser", "search", query="rain")
            self.becomes(life, page, "opened")
        self.assertEqual(search.call_args.args, ({"provider": "auto"}, "rain"))
        self.assertEqual(self.call(life, page, "read")["results"],
                         [{"title": "A", "url": PAGE, "text": "a"}, {"title": "", "url": PAGE, "text": ""}])

    def command(self, code):
        invoke = "& " if os.name == "nt" else ""
        return f"{invoke}'{sys.executable}' -c \"{code}\""

    def command_is(self, life, number, state):
        self.assertTrue(until(lambda: self.content(life, "/App/terminal")["commands"][number - 1]["state"] == state, 60))

    def test_a_command(self):
        life = self.life()
        number = self.call(life, "/App/terminal", "execute", command=self.command("open('made.txt','w').write('m'); print('done')"))
        self.command_is(life, number, "ended")
        told = self.call(life, "/App/terminal", "read", number=number)
        self.assertEqual((told["state"], told["exit_code"], told["output"].strip()), ("ended", 0, "done"))
        self.assertEqual((life.identity.workspace_dir() / "made.txt").read_bytes(), b"m")
        self.assertIn("made.txt", self.names(life))
        self.assertEqual(self.call(life, "/made.txt", "read"), b"m")

        number = self.call(life, "/App/terminal", "execute", command=self.command("import time; time.sleep(60)"), seconds=1)
        self.command_is(life, number, "failed")
        self.assertIn("1 seconds", self.call(life, "/App/terminal", "read", number=number)["reason"])

    def test_a_command_that_was_begun_is_not_executed_again(self):
        life = self.life()
        marks = life.identity.workspace_dir() / "marks.txt"
        self.call(life, "/App/terminal", "execute",
                  command=self.command("import time; open('marks.txt','a').write('x'); time.sleep(60)"))
        self.assertTrue(until(lambda: marks.exists() and marks.read_bytes() == b"x", 60))
        life.close()
        os.rename(life.identity.directory, life.identity.directory.with_name("moved"))  # the command is stopped
        os.rename(life.identity.directory.with_name("moved"), life.identity.directory)
        life = self.life()
        self.command_is(life, 1, "failed")
        self.assertEqual(self.call(life, "/App/terminal", "read", number=1)["reason"], world_outside.INTERRUPTED)
        self.assertEqual(marks.read_bytes(), b"x")

    def test_what_was_taken_and_not_answered_is_done_after_a_restart(self):
        go, seen, performers = self.fetching()
        life = self.life(performers=performers)
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.assertTrue(until(lambda: seen))
        life.close()
        go.set()
        life = self.life(performers=performers)
        self.becomes(life, page, "opened")
        self.assertEqual(seen, [PAGE, PAGE])

    def test_a_number_that_is_handed_over_twice_is_done_once(self):
        seen = []
        life = self.life(performers={("browser", "open"): lambda request: (seen.append(request.number), ("opened", {"title": None, "text": ""}))[1]})
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.becomes(life, page, "opened")
        life._world_outside.send(1, exchanged("browser", "open", content={"url": PAGE}, object=page))
        self.settled(life)
        self.assertEqual(seen, [1])

    def test_what_nobody_sends_is_not_sent(self):
        life = self.life()
        message = self.call(life, "/App/chat", "send", participant=ADA, content={"text": "hi"})
        self.becomes(life, message, NOT_SENT)
        self.assertIn("nothing here sends", self.call(life, message, "read")["reason"])
        post = self.call(life, "/App/moments", "send", content={"text": "hi"})
        self.becomes(life, post, NOT_SENT)


class RouteTests(LifeWorldCase):
    def test_the_world_is_shown_and_stays_as_it_is(self):
        life = self.life()
        life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "long " * 1000}), wait=20)
        (life.identity.workspace_dir() / "picture").write_bytes(b"\xff\x00\xfe")
        (life.identity.workspace_dir() / "photo").write_bytes(b"\xff\x00\xfe" * 2000)
        server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life)})

        def get(**asked):
            return host.api["world"](server, {name: [value] for name, value in {"identity": "ada", **asked}.items()})

        self.settled(life)
        still, records = self.disk(life), len(self.records(life))
        top = get()
        self.assertEqual((top["path"], top["objects"], top["content"], top["next"]), ("/", [APP, AGENT, "photo", "picture"], {}, None))
        app = get(path="/App", limit="3")
        self.assertEqual((app["objects"], app["next"]), ([component.name for component in COMPONENTS][:3], 3))
        self.assertEqual(app["programs"], ["start", "receive", "connections", "install", "disconnect", "remove", "permit", "request", "consent"])
        self.assertIn("receive", app["content"])
        self.assertEqual(get(path="/App", offset="3")["objects"], [component.name for component in COMPONENTS][3:])
        conversation = get(path="/App/chat/test:ada")
        self.assertEqual((conversation["objects"], conversation["content"]["participant"]), (["1"], ADA))
        text = words(get(path="/App/chat/test:ada/1")["content"]["content"])
        self.assertTrue(text.startswith("long long") and text.endswith("... [5000 characters]") and len(text) < 2100, text[-40:])
        self.assertEqual(get(path="/picture")["content"], a_file("[3 bytes]"))
        self.assertEqual(get(path="/photo")["content"], a_file("[6000 bytes]"))
        with mock.patch("harness_agent.runtime.life_world.SHOWN_FILE", 5000):
            self.assertEqual(get(path="/photo")["content"], a_file("... [6000 bytes]"))
        for wrong in ({"path": "/App/none"}, {"limit": "0"}, {"offset": "x"}):
            with self.subTest(wrong), self.assertRaises(Problem):
                get(**wrong)
        json.dumps([top, app, conversation])
        self.assertEqual((self.disk(life), len(self.records(life))), (still, records))


if __name__ == "__main__":
    unittest.main()

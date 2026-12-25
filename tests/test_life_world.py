"""The world in the life of an agent: `Life` opens and closes it, has events occur in it, does what it sends out, gives the
model a tool to act in it, and shows it. Each test runs a real `Life` on an identity of its own."""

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
from harness.runtime.decision.model import USAGE, ChatReply
from harness.sdk import Problem
from harness_agent import host
from harness_agent.app import AGENT, APP, COMPONENTS, NOT_SENT, exchanged
from harness_agent.identity import take
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime import world_outside
from harness_agent.runtime.life import LOOP_WAKE_SLACK, Life
from harness_agent.runtime.world_agent import RECEIVE, START
from harness_agent.world import CLOCK_EVENT, Event, NoSuchObject, Startup

ADA = {"platform": "test", "account": "ada"}
PAGE = "https://example.org/a"


class _Model:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="hello back", usage=dict(USAGE))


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
        self.lives = []
        self.addCleanup(lambda: [life.close() for life in self.lives if life.alive])

    def life(self, name="ada", *, start=True, performers=None):
        life = Life(Identity(name), model=lambda *a, **k: _Model(), orient_on_start=False)
        for (component, kind), performer in (performers or {}).items():
            life.register_outside(component, kind, performer)
        self.lives.append(life)
        if start:
            life.start()
            self.assertIsNotNone(life.world)
        return life

    def settled(self, life):
        """The loop has nothing to do and sleeps."""
        self.assertTrue(until(lambda: life._loop_planned_wake is not None and life.inbox.empty() and not life.busy))
        time.sleep(0.3)
        self.assertTrue(life.inbox.empty())

    def do(self, life, op, **asked):
        answer = life.world_action(MAIN, {"op": op, **asked})
        self.assertNotIn("error", answer)
        return answer

    def call(self, life, path, program, **arguments):
        return self.do(life, "call", path=path, program=program, arguments=arguments)["result"]

    def refused(self, life, op, **asked):
        answer = life.world_action(MAIN, {"op": op, **asked})
        self.assertEqual(set(answer), {"error"})
        self.assertTrue(answer["error"])
        return answer["error"]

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
        started, = self.records(life, object=me)
        self.assertEqual((started.program, started.cause, started.ended), (START, Startup(), None))
        self.assertEqual([one.number for one in life.world.unfinished()], [started.number])
        self.assertEqual([wait["program"] for wait in life.world.content(me)["waits"]], [RECEIVE])
        records = len(self.records(life))
        life.close()
        self.assertIsNone(life.world)
        directory = life.identity.directory
        os.rename(directory, directory.with_name("moved"))  # nothing holds it
        os.rename(directory.with_name("moved"), directory)

        life = self.life()
        self.assertEqual(self.names(life), [APP, AGENT])
        self.assertEqual(len(self.records(life)), records)
        self.assertEqual([one.number for one in life.world.unfinished()], [started.number])
        self.assertEqual(life._world_agent.number, started.number)

    def test_a_life_that_was_not_started_has_no_world(self):
        life = self.life(start=False)
        self.assertIsNone(life.world)
        # The folder may be there for the quota of the world's model, which is no object; the world itself is not.
        self.assertEqual([file.name for file in (life.identity.directory / "world").glob("*.db")], [])
        self.assertIn("no open world", self.refused(life, "list"))
        self.assertIsNone(life.world_view())
        life.chats.close()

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

    def test_the_world_follows_the_work_directory(self):
        life = self.life()
        entry = self.call(life, "/App/calendar", "create", text="stays", time=time.time() + 9000)
        (life.identity.workspace_dir() / "old.txt").write_bytes(b"old")
        number = life._world_agent.number
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "new.txt").write_bytes(b"new")
        Identity("ada").set_setting("workspace_path", str(elsewhere))
        self.assertEqual(self.names(life), [APP, AGENT, "new.txt"])
        self.assertEqual(self.call(life, "/new.txt", "read"), "new")
        self.assertEqual(self.content(life, entry)["text"], "stays")
        self.assertEqual(life._world_agent.number, number)
        Identity("ada").move_workspace(str(self.root / "moved"))
        self.assertFalse(elsewhere.exists())
        self.assertEqual(self.call(life, "/new.txt", "read"), "new")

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
        life = Life(Identity("ada"), model=lambda *a, **k: _Model(), orient_on_start=False)
        self.lives.append(life)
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
        number = life._world_agent.number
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
        self.assertEqual(life._world_agent.number, number)
        self.assertEqual(list(life.identity.directory.glob("world-unreadable-*")), [])


class ToolTests(LifeWorldCase):
    def test_the_model_has_the_tool(self):
        life = self.life()
        session = life._session(MAIN)
        tool = session._life_tools()["world"]
        self.assertEqual(set(tool._mcp_schema["properties"]["op"]["enum"]), {"list", "move", "call", "wait"})
        self.assertIn(APP, [one["name"] for one in tool()["objects"]])
        self.assertIn("world", life._registered_life_tools_for(MAIN))
        with self.assertRaisesRegex(ValueError, "no program 'fly'"):
            tool(op="call", path="/App", program="fly")
        self.assertEqual(tool(op="move", step=APP), {"location": "/App"})
        for name in ("feeds", "showcase", "act", "send"):
            self.assertIn(name, session._life_tools())

    def test_listing_and_moving(self):
        life = self.life()
        listed = self.do(life, "list")
        self.assertEqual((listed["location"], listed["path"], listed["next"]), ("/", "/", None))
        self.assertEqual([one["name"] for one in listed["objects"]], [APP, AGENT])
        self.assertEqual(self.do(life, "move", step="App"), {"location": "/App"})
        listed = self.do(life, "list")
        self.assertEqual([one["name"] for one in listed["objects"]], [component.name for component in COMPONENTS])
        self.assertLessEqual({"create", "change", "remove", "read"},
                             set(next(one for one in listed["objects"] if one["name"] == "calendar")["programs"]))
        self.assertEqual(self.do(life, "list", path="..")["path"], "/")  # from where the Agent is
        first = self.do(life, "list", limit=3)
        rest = self.do(life, "list", offset=first["next"])
        self.assertEqual(first["objects"] + rest["objects"], listed["objects"])
        self.assertIsNone(rest["next"])
        self.assertIn("contains no 'nothing'", self.refused(life, "move", step="nothing"))
        self.assertEqual(self.do(life, "move", step="..")["location"], "/")

    def test_a_call_is_by_the_agent_and_a_refused_one_says_why(self):
        life = self.life()
        entry = self.call(life, "/App/calendar", "create", text="tea", time=time.time() + 9000)
        called, = self.records(life, program="create")
        self.assertEqual(called.caller, life.world.resolve(f"/{AGENT}"))
        self.assertEqual((called.cause.number, called.cause.program), (life._world_agent.number, START))
        self.assertEqual(self.content(life, entry)["creator"], {"object": f"/{AGENT}"})
        still = self.disk(life)
        for asked, reason in (
                ({"path": "/App/calendar", "program": "fly"}, "no program 'fly'"),
                ({"path": "/App/nowhere", "program": "read"}, "no object"),
                ({"path": "/App/calendar", "program": "receive"}, "does not let"),
                ({"path": "/App/calendar", "program": "create", "arguments": {"text": "no time"}}, "a text and a time"),
                ({"path": "/App/calendar", "program": "read", "arguments": [1]}, "named values"),
                ({"path": "/App/calendar"}, "program")):
            with self.subTest(asked):
                self.assertIn(reason, self.refused(life, "call", **asked))
        self.assertIn("unknown world op", self.refused(life, "fly"))
        self.assertEqual(self.disk(life), still)
        self.assertEqual(self.call(life, entry, "read")["text"], "tea")

    def test_files_pass_what_a_conversation_has_to_pass(self):
        life = self.life()
        folder = life.identity.workspace_dir()
        (folder / "docs").mkdir()
        self.do(life, "call", path="/docs", program="create", arguments={"name": "a.txt", "data": {"$bytes": "aGk="}})
        self.assertEqual((folder / "docs" / "a.txt").read_bytes(), b"hi")
        self.assertEqual(self.call(life, "/docs/a.txt", "read"), "hi")
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="plan")
        self.assertIn("Plan mode", self.refused(life, "call", path="/docs/a.txt", program="write", arguments={"data": {"$bytes": ""}}))
        self.assertIn("Plan mode", self.refused(life, "call", path="/docs/a.txt", program="remove"))
        number = self.call(life, "/App/terminal", "execute", command="echo no > no.txt")
        self.assertEqual(self.do(life, "wait", path="/App/terminal", seconds=20)["kind"], "failed")
        self.assertIn("Plan mode", self.call(life, "/App/terminal", "read", number=number)["reason"])
        self.assertEqual([file.name for file in folder.iterdir()], ["docs"])
        self.assertEqual((folder / "docs" / "a.txt").read_bytes(), b"hi")

    def test_others_have_no_way_into_the_world(self):
        life = self.life()
        life.levels[MAIN] = "other"
        self.assertIn("other participants", self.refused(life, "list"))
        self.assertNotIn("world", life._registered_life_tools_for(MAIN))
        life.levels[MAIN] = "owner"
        self.assertTrue(life.world_action("__maintenance__", {"op": "list"})["refused"])


class EventTests(LifeWorldCase):
    def test_the_loop_sleeps_until_an_entry_comes_due(self):
        Identity("ada").set_setting("proactive", "off")  # no turn is woken for the entry, which would do more in the world
        life = self.life()
        self.settled(life)
        occurred, woke = [], []
        event, item = life.world.event_occurred, life._loop_item
        life.world.event_occurred = lambda *a, **k: (occurred.append((a[0], threading.get_ident(), time.time())), event(*a, **k))[1]
        life._loop_item = lambda one: (woke.append((one[0], time.time())), item(one))[1]
        idle = life.loop_idle_wakeups
        due = time.time() + 2.5
        entry = self.call(life, "/App/calendar", "create", text="tea", time=due)
        self.assertTrue(until(lambda: woke and life._loop_planned_wake == due))
        self.assertTrue(until(lambda: self.content(life, entry)["state"] == "due"))
        self.assertEqual([(kind, thread) for kind, thread, _ in occurred], [(CLOCK_EVENT, life._loop_thread_ident)])
        self.assertLess(due, occurred[0][2])
        self.assertLess(occurred[0][2] - due, 1)
        self.assertEqual([kind for kind, at in woke if at < due - LOOP_WAKE_SLACK], ["rearm"])  # the call, and nothing after
        self.assertEqual(life.loop_idle_wakeups, idle)
        came, = self.records(life, program="come_due")
        self.assertEqual((came.cause, self.content(life, entry)["due"]), (Event(CLOCK_EVENT), due))
        self.assertGreater(life._next_world_due(time.time()) - due, 60)  # what the other components wait for

        self.settled(life)
        still, seen = self.disk(life), len(woke)
        time.sleep(2)
        self.assertEqual((self.disk(life), len(woke)), (still, seen))
        self.assertEqual(len(self.records(life, program="come_due")), 1)

    def test_an_entry_comes_due_after_a_restart_and_in_a_pause(self):
        life = self.life()
        later = time.time() + 4
        entries = [self.call(life, "/App/calendar", "create", text="tea", time=at) for at in (time.time() + 0.8, later)]
        life.close()
        time.sleep(1)  # the first is past when the life begins again
        life = self.life()
        life.pause()
        self.assertTrue(until(lambda: self.content(life, entries[0])["state"] == "due"))
        self.assertEqual(self.content(life, entries[1])["state"], "planned" if time.time() < later else "due")
        self.assertTrue(until(lambda: self.content(life, entries[1])["state"] == "due"))
        self.assertEqual(len(self.records(life, program="come_due")), 2)

    def test_a_message_from_another_thread(self):
        life = self.life()
        got = []
        thread = threading.Thread(target=lambda: got.append(
            life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20)))
        thread.start()
        thread.join()
        self.assertTrue(got[0].entered)
        self.assertEqual(self.names(life, "/App/chat/test:ada"), ["1"])
        me = life.world.resolve(f"/{AGENT}")
        received, = self.records(life, object=me, program=RECEIVE)
        self.assertEqual(received.arguments["value"], {"component": "chat", "kind": "message", "object": "/App/chat/test:ada/1"})
        self.assertIsNotNone(received.ended)
        self.assertEqual([one.number for one in life.world.unfinished()], [life._world_agent.number])

        with self.assertLogs("harness_agent.world", "WARNING"):
            refused = life.world_event(exchanged("chat", "poke", participant=ADA), wait=20)
        self.assertFalse(refused.entered)
        self.assertIn("poke", refused.reason)
        self.assertEqual(len(self.records(life, object=me, program=RECEIVE)), 1)
        life.close()
        self.assertFalse(life.world_event({}, wait=20).entered)

    def test_a_message_to_the_life_is_answered_as_before(self):
        life = self.life()
        answer = life.say(MAIN, "hello", wait=True, timeout=60)
        self.assertEqual(answer["answer"], "hello back")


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
        self.assertEqual(self.do(life, "wait", path=page, seconds=0.2)["kind"], None)
        message = life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20)
        self.assertTrue(message.entered)
        self.assertEqual(self.call(life, page, "read")["state"], "opening")
        waited = []
        thread = threading.Thread(target=lambda: waited.append(self.do(life, "wait", path=page, seconds=20)))
        thread.start()
        go.set()
        thread.join()
        self.assertEqual(waited, [{"component": "browser", "kind": "opened", "object": page}])
        self.assertEqual(self.call(life, page, "read")["text"], "what is there")
        self.assertEqual(json.loads((life.identity.directory / "world" / "sent.json").read_text()), {"last": 1, "unanswered": {}})

    def test_what_came_before_the_wait_counts_once(self):
        go, _, performers = self.fetching()
        go.set()
        life = self.life(performers=performers)
        first = self.call(life, "/App/browser", "open", url=PAGE)
        second = self.call(life, "/App/browser", "open", url=PAGE)
        self.assertTrue(until(lambda: self.content(life, second)["state"] == self.content(life, first)["state"] == "opened"))
        self.call(life, first, "read")
        for page in (first, second):
            self.assertEqual(self.do(life, "wait", path=page, seconds=5)["kind"], "opened")
            self.assertIsNone(self.do(life, "wait", path=page, seconds=0)["kind"])
        # Another chat did nothing with it: for that one what the Agent did last counts.
        self.assertEqual(life.world_action("other", {"op": "wait", "path": first, "seconds": 0})["kind"], "opened")
        self.assertIn("no object", self.refused(life, "wait", path="/App/browser/9"))
        self.assertIn("up to 120", self.refused(life, "wait", path=first, seconds=1000))

    def test_a_fetch_that_fails(self):
        def fetch(request):
            raise OSError("the line is dead")

        life = self.life(performers={("browser", "open"): fetch})
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "not opened")
        self.assertIn("the line is dead", self.call(life, page, "read")["reason"])

    def test_a_result_the_object_cannot_take_is_no_result(self):
        life = self.life(performers={("browser", "open"): lambda request: ("opened", {"title": 3, "text": "x"})})
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "not opened")

    def test_the_page_is_fetched_with_the_check_of_its_address(self):
        life = self.life()
        page = self.call(life, "/App/browser", "open", url="http://127.0.0.1/secret")
        self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "not opened")
        self.assertIn("ssrf_blocked", self.call(life, page, "read")["reason"])
        got = {"ok": True, "raw_bytes": b"<html><head><title>A &amp; B</title></head><body><p>one</p><p>two</p></body></html>",
               "content_type": "text/html", "charset": "utf-8"}
        with mock.patch("harness_agent.places.feeds.FeedWatch._default_fetch_article", return_value=got):
            page = self.call(life, "/App/browser", "open", url=PAGE)
            self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "opened")
        read = self.call(life, page, "read")
        self.assertEqual((read["title"], read["text"]), ("A & B", "one\n\ntwo"))
        life.identity.set_setting("capabilities", {"browser": False, "web_search": False}, "access")
        for program, asked in (("open", {"url": PAGE}), ("search", {"query": "x"})):
            page = self.call(life, "/App/browser", program, **asked)
            self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "not opened")
            self.assertIn("turned off", self.call(life, page, "read")["reason"])

    def test_a_search(self):
        life = self.life()
        found = [{"title": "A", "url": PAGE, "text": "a"}, {"url": PAGE, "text": None}]
        with mock.patch("harness.sdk.web_search", create=True, return_value=("exa", found)) as search:
            page = self.call(life, "/App/browser", "search", query="rain")
            self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "opened")
        self.assertEqual(search.call_args.args, ({"provider": "auto"}, "rain"))
        self.assertEqual(self.call(life, page, "read")["results"],
                         [{"title": "A", "url": PAGE, "text": "a"}, {"title": "", "url": PAGE, "text": ""}])

    def command(self, code):
        invoke = "& " if os.name == "nt" else ""
        return f"{invoke}'{sys.executable}' -c \"{code}\""

    def test_a_command(self):
        life = self.life()
        number = self.call(life, "/App/terminal", "execute", command=self.command("open('made.txt','w').write('m'); print('done')"))
        self.assertEqual(self.do(life, "wait", path="/App/terminal", seconds=60),
                         {"component": "terminal", "kind": "ended", "object": "/App/terminal", "command": number})
        told = self.call(life, "/App/terminal", "read", number=number)
        self.assertEqual((told["state"], told["exit_code"], told["output"].strip()), ("ended", 0, "done"))
        self.assertEqual((life.identity.workspace_dir() / "made.txt").read_bytes(), b"m")
        self.assertIn("made.txt", self.names(life))
        self.assertEqual(self.call(life, "/made.txt", "read"), "m")

        number = self.call(life, "/App/terminal", "execute", command=self.command("import time; time.sleep(60)"), seconds=1)
        self.assertEqual(self.do(life, "wait", path="/App/terminal", seconds=60)["kind"], "failed")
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
        self.assertEqual(self.do(life, "wait", path="/App/terminal", seconds=20)["kind"], "failed")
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
        self.assertEqual(self.do(life, "wait", path=page, seconds=20)["kind"], "opened")
        self.assertEqual(seen, [PAGE, PAGE])

    def test_a_number_that_is_handed_over_twice_is_done_once(self):
        seen = []
        life = self.life(performers={("browser", "open"): lambda request: (seen.append(request.number), ("opened", {"title": None, "text": ""}))[1]})
        page = self.call(life, "/App/browser", "open", url=PAGE)
        self.do(life, "wait", path=page, seconds=20)
        life._world_outside.send(1, exchanged("browser", "open", content={"url": PAGE}, object=page))
        self.settled(life)
        self.assertEqual(seen, [1])

    def test_what_nobody_sends_is_not_sent(self):
        life = self.life()
        message = self.call(life, "/App/chat", "send", participant=ADA, content={"text": "hi"})
        self.assertEqual(self.do(life, "wait", path=message, seconds=20)["kind"], NOT_SENT)
        self.assertIn("nothing here sends", self.call(life, message, "read")["reason"])
        post = self.call(life, "/App/moments", "send", content={"text": "hi"})
        self.assertEqual(self.do(life, "wait", path=post, seconds=20)["kind"], NOT_SENT)


class RouteTests(LifeWorldCase):
    def test_the_world_is_shown_and_stays_as_it_is(self):
        life = self.life()
        life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "long " * 1000}), wait=20)
        (life.identity.workspace_dir() / "picture").write_bytes(b"\xff\x00\xfe")
        server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life)})

        def get(**asked):
            return host.api["world"](server, {name: [value] for name, value in {"identity": "ada", **asked}.items()})

        self.settled(life)
        still, records = self.disk(life), len(self.records(life))
        top = get()
        self.assertEqual((top["path"], top["objects"], top["content"], top["next"]), ("/", [APP, AGENT, "picture"], {}, None))
        app = get(path="/App", limit="3")
        self.assertEqual((app["objects"], app["next"]), ([component.name for component in COMPONENTS][:3], 3))
        self.assertEqual(app["programs"], ["start", "receive"])
        self.assertIn("receive", app["content"])
        self.assertEqual(get(path="/App", offset="3")["objects"], [component.name for component in COMPONENTS][3:])
        conversation = get(path="/App/chat/test:ada")
        self.assertEqual((conversation["objects"], conversation["content"]["participant"]), (["1"], ADA))
        text = get(path="/App/chat/test:ada/1")["content"]["content"]["text"]
        self.assertTrue(text.startswith("long long") and text.endswith("... [5000 characters]") and len(text) < 2100, text[-40:])
        self.assertEqual(get(path="/picture")["content"], {"data": "[3 bytes]"})
        for wrong in ({"path": "/App/none"}, {"limit": "0"}, {"offset": "x"}):
            with self.subTest(wrong), self.assertRaises(Problem):
                get(**wrong)
        json.dumps([top, app, conversation])
        self.assertEqual((self.disk(life), len(self.records(life))), (still, records))


if __name__ == "__main__":
    unittest.main()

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
from harness_agent.agent import Reply
from harness_agent.agent.executions import AgentExecutions
from harness_agent.agent.initial import CLOCK_INTERVAL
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
from world_entries import StandIn, as_agent, asked as asked_call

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
        folder = life.identity.world_storage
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
        self.assertEqual([file.name for file in (life.identity.world_storage).glob("*.db")], [])
        self.assertIsNone(life.world_view())

    def test_two_agents_have_two_worlds(self):
        ada, bo = self.life("ada"), self.life("bo")
        path = self.call(ada, "/App/calendar", "create", text="only ada's", time=time.time() + 9000)
        (ada.identity.world_directory / "note.txt").write_bytes(b"x")
        self.assertEqual(self.names(ada), [APP, AGENT, "note.txt"])
        self.assertEqual(self.names(bo), [APP, AGENT])
        for other in (path, "/note.txt", "/../ada", f"/../../ada/world{path}"):
            with self.subTest(other), self.assertRaises(NoSuchObject):
                bo.world.resolve(other)
        with self.assertRaisesRegex(ValueError, "belongs to another world"):
            bo.world.content(ada.world.resolve(path))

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
                spoil(life.identity.world_storage)
                spoiled = {file.name: file.read_bytes() for file in (life.identity.world_storage).iterdir()}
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
                aside = set(life.identity.world_directory.glob(f"{state.STORAGE}-unreadable-*"))
                self.assertEqual(len(aside), number + 1, sorted(path.name for path in aside))
                (new,) = aside - before
                before = aside
                self.assertEqual((new / "world.db").read_bytes(), spoiled["world.db"], new.name)
                life.close()

    def test_a_world_in_use_is_not_put_aside(self):
        import sqlite3

        life = self.life()
        life.close()
        other = sqlite3.connect(life.identity.world_storage / "world.db", isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN IMMEDIATE")
        life = self.life(start=False)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            life.start()
        self.assertIn("not open", said.getvalue())
        self.assertIsNone(life.world)
        self.assertTrue(life.alive)
        self.assertEqual(list(life.identity.world_directory.glob(f"{state.STORAGE}-unreadable-*")), [])
        self.assertEqual(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=5).entered, False)

    def test_a_file_named_as_an_initial_object_does_not_keep_the_world_from_beginning(self):
        (Identity("ada").world_directory / "App").mkdir()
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
        self.assertEqual(list(life.identity.world_directory.glob(f"{state.STORAGE}-unreadable-*")), [])


class EventTests(LifeWorldCase):
    def test_the_loop_sleeps_from_one_look_at_the_clock_to_the_next_until_an_entry_comes_due(self):
        life = self.life()
        self.settled(life)
        occurred, looked = [], []
        event, look = life.world.event_occurred, life._look
        life.world.event_occurred = lambda *a, **k: (occurred.append((a[0], threading.get_ident(), time.time())), event(*a, **k))[1]
        life._look = lambda: (looked.append(time.time()), look())[1]
        due = time.time() + 4
        entry = self.call(life, "/App/calendar", "create", text="tea", time=due)
        self.settled(life)
        self.assertLessEqual(life._next_due(), time.time() + CLOCK_INTERVAL)
        before = len(looked)
        time.sleep(1)
        self.assertLessEqual(len(looked) - before, 3)  # it sleeps
        self.assertLess(time.time(), due)
        self.assertTrue(until(lambda: self.content(life, entry)["state"] == "due"))
        self.assertEqual({(kind, thread) for kind, thread, _ in occurred}, {(CLOCK_EVENT, life._loop_thread_ident)})
        came, = self.records(life, program="come_due")
        self.assertTrue(due <= came.time < due + 1)
        self.assertEqual((came.cause, self.content(life, entry)["due"]), (Event(CLOCK_EVENT), due))

        self.settled(life)
        still, seen = self.disk(life), len(looked)
        with mock.patch.object(life, "_world_changed", wraps=life._world_changed) as changed:
            time.sleep(2.5)
        self.assertTrue(2 <= len(looked) - seen <= 4, len(looked) - seen)  # it looks each second, and nothing comes of it
        self.assertEqual((self.disk(life), changed.call_count), (still, 0))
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

    def test_a_call_of_a_wake_leaves_the_ticks_it_brings_about_to_the_loop(self):
        """The thread that makes a call for a wake is handed the ticks for what the call brought about, and for what came meanwhile. Were it to walk
        them it would return only when none is left, however many come, and until then the model has no result and the wake cannot end."""
        life = self.life()
        self.settled(life)
        walk, walked, calling, returned = AgentExecutions._walk, [], threading.Event(), threading.Event()

        def answer(context, _call, _stopped):
            if any(entry["from"] == "call" for entry in context):
                returned.set()
                return Reply()
            calling.set()
            return Reply([asked_call("/App/calendar", "create", text="tea", time=life.clock() + 86400)])  # its signal arrives, which is a tick

        def held(executions, execution):
            """A tick that comes once the model has asked for the call is walked when the model has what the call returned, by whoever walks it."""
            walked.append((threading.current_thread(), returned.wait(20) if calling.is_set() else None))
            return walk(executions, execution)

        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.assertTrue(returned.wait(60))
            self.settled(life)
        after_the_call = [in_time for _, in_time in walked if in_time is not None]
        self.assertTrue(after_the_call)  # the call did bring a tick about
        self.assertEqual(set(after_the_call), {True})
        self.assertEqual({thread for thread, _ in walked}, {life._loop_thread})

    def test_a_tick_walked_by_the_loop_holds_the_world_lock_and_notifies_what_changed(self):
        """Ticks handed over from a wake thread run on the loop under `_world_lock` and run `_world_changed` afterwards, even when no
        `world_touched` item follows them in the inbox."""
        life = self.life()
        self.settled(life)
        due = life.clock() + 86400
        self.call(life, "/Agent/behavior_tree", "add", position=0, kind="leaf",
                  condition=[{"item": {"what": "done in a wake that goes on", "object": "/note.txt"}, "direction": "not below", "threshold": 1}],
                  action={"kind": "call", "path": "/App/calendar", "program": "create", "arguments": {"text": "from tick", "time": due}})
        walk, lock_free = AgentExecutions._walk, []

        def probe_lock() -> bool:
            got = life._world_lock.acquire(blocking=False)
            if got:
                life._world_lock.release()
            return got

        def held(executions, execution):
            if any(one.get("object") == "/note.txt" for one in execution.value):
                t = threading.Thread(target=lambda: lock_free.append(probe_lock()))
                t.start()
                t.join(5)
                self.assertEqual(life.calendar.rows(), [])  # warm the frontend cache right before the tick creates the entry
            return walk(executions, execution)

        def answer(context, _call, _stopped):
            if any(entry["from"] == "call" for entry in context):
                return Reply()
            life._world_touch_told.set()  # simulate `_loop` having dequeued `world_touched` before clearing the flag
            return Reply([asked_call("/Agent", "create", name="note.txt", content={"data": b"hi"})])

        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.settled(life)
        self.assertEqual(lock_free, [False])
        self.assertEqual([row["title"] for row in life.calendar.rows()], ["from tick"])

    def test_resuming_walks_each_held_event_before_the_next_enters(self):
        """`resume` enters what waited while holding `_world_lock` on the caller's thread: each event's tick is walked before the next enters."""
        life = self.life()
        self.settled(life)
        seen_counts = []
        walk = AgentExecutions._walk

        def observe(executions, execution):
            if any("chat/message" in str(one) for one in execution.value):
                seen_counts.append(len(self.names(life, "/App/chat/test:ada")))
            return walk(executions, execution)

        life.pause()
        for text in ("first", "second"):
            life.world_event(exchanged("chat", "message", participant=ADA, content={"text": text}), wait=20)
        with mock.patch.object(AgentExecutions, "_walk", observe):
            life.resume()
        self.assertEqual(seen_counts, [1, 2])

    def test_the_loop_lets_go_of_the_world_between_the_ticks_it_walks_for_a_wake(self):
        """The loop holds `_world_lock` for each tick that it walks for a wake, not for all of them: who waits for the world, to show it, to
        pause it or to close it, has it before the next tick is walked, however many wait."""
        life = self.life()
        self.settled(life)
        walk, asked_for_all, made, begun, seen = AgentExecutions._walk, threading.Event(), [], [], []

        def answer(_context, _call, _stopped):
            if len(made) == 3:
                asked_for_all.set()
                return Reply()
            made.append(None)  # each of these brings a tick about, and returns while the first of them is being walked
            return Reply([asked_call("/App/calendar", "create", text=f"tea {len(made)}", time=life.clock() + 86400 + len(made))])

        def shows():
            life.world_view("/")
            seen.append(len(begun))

        showing = threading.Thread(target=shows)

        def held(executions, execution):
            if made and "/App/calendar" in str(execution.value):
                begun.append(execution.number)
                if len(begun) == 1:  # the other two wait behind this one by then, and a frontend waits for the world
                    self.assertTrue(asked_for_all.wait(20))
                    showing.start()
                    self.assertTrue(until(lambda: life._world_lock._waiting, 20))
            return walk(executions, execution)

        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.assertTrue(asked_for_all.wait(60))
            self.settled(life)
        showing.join(20)
        self.assertEqual(len(begun), 3)
        self.assertEqual(seen, [1])

    def test_what_comes_from_outside_enters_between_the_ticks_the_loop_walks_for_a_wake(self):
        """The loop does what waits for it after each tick that it walks for a wake: a message that comes while many ticks wait enters the
        world after the one that is being walked, as it did when the thread of the wake walked them, and not after all of them."""
        life = self.life()
        self.settled(life)
        walk, asked_for_all, made, begun, reached = AgentExecutions._walk, threading.Event(), [], [], threading.Event()
        enter, seen, got = life._world_event, [], []

        def answer(_context, _call, _stopped):
            if len(made) == 3:
                asked_for_all.set()
                return Reply()
            made.append(None)
            return Reply([asked_call("/App/calendar", "create", text=f"tea {len(made)}", time=life.clock() + 86400 + len(made))])

        def enters(value, **given):
            if "are you there" in str(value):
                seen.append(len(begun))
            return enter(value, **given)

        coming = threading.Thread(target=lambda: got.append(
            life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "are you there"}), wait=60)))

        def held(executions, execution):
            if made and "/App/calendar" in str(execution.value):
                begun.append(execution.number)
                if len(begun) == 1:
                    self.assertTrue(asked_for_all.wait(20))
                    coming.start()
                    self.assertTrue(until(lambda: any(item is not None and item[0] == "world_event" for item in list(life.inbox.queue)), 20))
                    reached.set()
            return walk(executions, execution)

        life._world_event = enters
        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.assertTrue(reached.wait(60))
            coming.join(60)
            self.settled(life)
        self.assertTrue(got[0].entered)
        self.assertEqual(seen, [1])
        self.assertEqual(len(begun), 3)

    def test_the_loop_walks_a_tick_for_a_wake_after_each_that_waits_for_it_and_not_after_all(self):
        """With much that waits for the loop, it walks a tick of a wake after each of those. Were the ticks left until nothing else waits,
        nothing would wake the model while things keep coming."""
        life = self.life()
        self.settled(life)
        walk, asked_for_all, made, begun, reached = AgentExecutions._walk, threading.Event(), [], [], threading.Event()
        enter, seen = life._world_event, []

        def answer(_context, _call, _stopped):
            if len(made) == 3:
                asked_for_all.set()
                return Reply()
            made.append(None)
            return Reply([asked_call("/App/calendar", "create", text=f"tea {len(made)}", time=life.clock() + 86400 + len(made))])

        def enters(value, **given):
            if "are you there" in str(value):
                seen.append(len(begun))
            return enter(value, **given)

        def come():  # three wait for the loop, in this order
            for _ in range(3):
                life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "are you there"}))

        coming = threading.Thread(target=come)

        def held(executions, execution):
            if made and "/App/calendar" in str(execution.value):
                begun.append(execution.number)
                if len(begun) == 1:
                    self.assertTrue(asked_for_all.wait(20))
                    coming.start()
                    coming.join(20)
                    self.assertTrue(until(lambda: sum(item is not None and item[0] == "world_event" for item in list(life.inbox.queue)) == 3, 20))
                    reached.set()
            return walk(executions, execution)

        life._world_event = enters
        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.assertTrue(reached.wait(60))
            self.settled(life)
        self.assertEqual(seen, [1, 2, 3])  # each entered after one more tick of the wake, none of them after all three

    def test_pausing_between_ticks_holds_the_rest_until_resumed_before_entering_events(self):
        """If the world is paused while ticks from a wake still wait, none of the remaining ticks executes while paused, and `resume` walks
        them before external events that came during the pause."""
        life = self.life()
        self.settled(life)
        walk, asked_for_all, made, order = AgentExecutions._walk, threading.Event(), [], []

        def answer(_context, _call, _stopped):
            if len(made) == 3:
                asked_for_all.set()
                return Reply()
            made.append(None)
            return Reply([asked_call("/App/calendar", "create", text=f"tea {len(made)}", time=life.clock() + 86400 + len(made))])

        pausing, pause_started = threading.Thread(target=life.pause), threading.Event()

        def held(executions, execution):
            text = str(execution.value)
            if made and "/App/calendar" in text:
                order.append("calendar")
                if len(order) == 1:
                    self.assertTrue(asked_for_all.wait(20))
                    pausing.start()
                    pause_started.set()
                    self.assertTrue(until(lambda: life._world_lock._waiting, 20))
            elif made and "chat/message" in text and "after pause" in str(life.world.content(life.world.resolve("/App/chat/test:ada/2"))):
                order.append("entering")
            return walk(executions, execution)

        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.assertTrue(pause_started.wait(60))
            pausing.join(20)
            self.assertFalse(pausing.is_alive())
            reached = threading.Event()
            life.in_turn(reached.set)
            self.assertTrue(reached.wait(20))
            self.assertEqual(order, ["calendar"])  # ticks 2 and 3 do not run while paused
            life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "after pause"}), wait=20)
            self.assertEqual(len(life.entering()), 1)
            life.resume()
            self.settled(life)
        self.assertEqual(order, ["calendar", "calendar", "calendar", "entering"])

    def test_closing_between_ticks_stops_the_loop_at_once_and_reopening_walks_the_rest(self):
        """If `close` is called while ticks from a wake still wait, the loop exits right after the current tick without hitting the `CLOSING`
        join timeout, and reopening the world walks the remaining ticks."""
        life = self.life()
        self.settled(life)
        walk, asked_for_all, made, begun = AgentExecutions._walk, threading.Event(), [], []

        def answer(_context, _call, _stopped):
            if len(made) == 3:
                asked_for_all.set()
                return Reply()
            made.append(None)
            return Reply([asked_call("/App/calendar", "create", text=f"tea {len(made)}", time=life.clock() + 86400 + len(made))])

        closing_started, close_begun = [None], threading.Event()
        closing = threading.Thread(target=lambda: (closing_started.__setitem__(0, time.monotonic()), life.close()))

        def held(executions, execution):
            if made and "/App/calendar" in str(execution.value):
                begun.append(execution.number)
                if len(begun) == 1:
                    self.assertTrue(asked_for_all.wait(20))
                    closing.start()
                    close_begun.set()
                    self.assertTrue(until(life.closing.is_set, 20))
            return walk(executions, execution)

        life.given_ask.answer = answer
        with mock.patch.object(AgentExecutions, "_walk", held):
            self.assertTrue(life.world_event(exchanged("chat", "message", participant=ADA, content={"text": "hi"}), wait=20).entered)
            self.assertTrue(close_begun.wait(60))
            closing.join(20)
            elapsed = time.monotonic() - closing_started[0]
            self.assertFalse(closing.is_alive())
            self.assertFalse(life._loop_thread.is_alive())
            self.assertLess(elapsed, 4.0)  # well below `life.CLOSING` (5.0 s)
            self.assertEqual(len(begun), 1)
            reopened = self.life()
            self.settled(reopened)
        self.assertEqual(len(begun), 3)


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
        self.assertEqual(json.loads((life.identity.world_storage / "sent.json").read_text()), {"last": 1, "unanswered": {}})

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
        self.assertEqual((life.identity.world_directory / "made.txt").read_bytes(), b"m")
        self.assertIn("made.txt", self.names(life))
        self.assertEqual(self.call(life, "/made.txt", "read"), b"m")

        number = self.call(life, "/App/terminal", "execute", command=self.command("import time; time.sleep(60)"), seconds=1)
        self.command_is(life, number, "failed")
        self.assertIn("1 seconds", self.call(life, "/App/terminal", "read", number=number)["reason"])

    def test_a_command_that_was_begun_is_not_executed_again(self):
        life = self.life()
        marks = life.identity.world_directory / "marks.txt"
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
        (life.identity.world_directory / "picture").write_bytes(b"\xff\x00\xfe")
        (life.identity.world_directory / "photo").write_bytes(b"\xff\x00\xfe" * 2000)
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

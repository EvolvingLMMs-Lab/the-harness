"""The world of the agent whose life this is (`harness_agent.world`, `harness_agent.app`, `harness_agent.agent`).

`Life` opens it and closes it, has every event occur in it from the thread of its loop, and shows it. An agent has one world, and no world
has a way to another. What the Agent does there it does by itself: its ticks and its wakes are carried out by `AgentExecutions`, and the
model is asked by `_ask`.

A world begins with what the agent had in files of an earlier version, or an existing one gets it when its Agent becomes the present one: the
memory with the Agent (`_beginning`), and what was said right after (`LifeChat.bring_over`). When it begins, its chat has a conversation with each other
participant on this host.

The world goes on or it is stopped (`why_stopped`): while whoever runs it has paused it, and while there is no model that can execute in it.
Then no program is executed: no clock event occurs, and an external event does not enter. It is kept outside the world, in the file `ENTERING`
of the identity, and enters when the world goes on, in the order it came. What has not begun or was opened while it is stopped waits for that
too (`_go_on`).

`_world_lock` is held for each event and while the world is opened, closed, or goes on. What takes long is done without it: what goes out of
the world is done by threads of `world_outside`, and a wake has a thread of its own, which never takes this lock: an event that led to it
can be waiting for it. It tells the loop that something was done by `_world_touched`.
"""

from __future__ import annotations

import json
import math
import os
import queue
import sqlite3
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import Any

from harness.sdk import Preempted, SpendingLimit
from harness_agent.agent.accessories import OWN_PARTS, shown
from harness_agent.agent.initial import PERMIT
from harness_agent.agent import INITIAL_AGENT, AgentExecutions, Reply, beginning, initial_agent, renewed
from harness_agent.agent.executions import Calling
from harness_agent.agent.nodes import TICK, WAKE
from harness_agent.app import AGENT, AGENT_STORAGE, APP, COMPONENTS, STORAGE, ObjectStore, create_conversations, create_initial_objects, natives
from harness_agent.app.browser import NAME as BROWSER, OPEN, SEARCH
from harness_agent.app.chat import MESSAGE, NAME as CHAT
from harness_agent.app.terminal import EXECUTE, NAME as TERMINAL
from harness_agent.memory import earlier_world, state
from harness_agent.memory.state import read, save
from harness_agent.runtime import contents, earlier_files, group_platforms
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.world_ask import AtOnce, ask_of
from harness_agent.runtime.world_exchange import others_here
from harness_agent.runtime.world_outside import Held, Outside, Performer, execute_command, open_page, search_web
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, Occurred, OtherFormat, UnfinishedExecution, World, WorldError, open_model, open_world
from harness_agent.world.backends import READ_AS_TEXT
from harness_agent.world.programs import outgoing_text, outgoing_value, shortened, sizes_for_bytes

ENTERING = "world-entering.json"  # beside it: external events that came while the world was stopped
ASIDE = "to-bring.json"  # in the storage of the world: the name of that of the one that was put aside, until what can be read there is brought
RETRY = 60.0  # seconds until the clock is looked at again after that failed
LOOK_FOR_MODEL = 5.0  # seconds from one look to the next whether there is a model, while the world is stopped for want of one
CLOSING = 10.0  # seconds that closing and pausing wait for the wakes that were stopped
LISTED = 50  # objects at once, if the asker does not say
LISTED_AT_MOST = 200
SHOWN_FILE = 1_000_000  # bytes; of a larger file only the size is shown

# Why the world is stopped. The names are what a frontend is given as the state.
PAUSED = "paused"
NO_MODEL = "no model"  # none is configured, or what it needs to be asked is missing
NOT_OPEN = "not open"

# What SQLite says when it is the computer and not the file that is the reason.
_NOT_THE_FILE = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL,
                 sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_NOMEM}


def unreadable(err: BaseException | None) -> bool:
    """Whether a world was not opened because its files are damaged. One in another format is not: the world brings an earlier
    one to the present format itself, and one it cannot is left for a version that can. Nor is one whose directory is not there."""
    if isinstance(err, (OtherFormat, state.WorkspaceError)) or not isinstance(err, (sqlite3.Error, ValueError, LookupError, TypeError)):
        return False
    while err is not None:
        if isinstance(err, sqlite3.OperationalError) and getattr(err, "sqlite_errorcode", 0) & 0xFF in _NOT_THE_FILE:
            return False
        err = err.__cause__ or err.__context__
    return True


def keep_strengths(identity: state.Identity) -> None:
    """Determine the strengths of all files of the world of an identity, which is not open, before they are copied to another place."""
    folder = identity.world_storage
    with ExitStack() as held:
        app, agent = (held.enter_context(closing(ObjectStore(folder / name, functions)))
                      for name, functions in (("app.db", natives()), ("agent.db", natives([INITIAL_AGENT]))))
        held.enter_context(open_world(identity, clock=time.time, top_level={AGENT_STORAGE: agent}, attached={STORAGE: app})).keep_strengths()


def _shown(value: Any) -> Any:
    """A value of the world as JSON, whole or as `shortened` kept it: bytes that are text as text, and of others how many they were."""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError as err:
            if err.end == len(value) and err.start > len(value) - 4:  # the last character was cut
                return value[:err.start].decode("utf-8")
            return sizes_for_bytes(value)
    if isinstance(value, list):
        return [_shown(item) for item in value]
    if isinstance(value, dict):
        return {name: _shown(item) for name, item in value.items()}
    return value


class _WorldLock:
    """An `RLock` that knows whether the current thread holds it, and can give way to threads already waiting for it."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._owner: int | None = None
        self._depth = 0
        self._cond = threading.Condition(threading.Lock())
        self._waiting = 0
        self._served = 0

    def held_here(self) -> bool:
        return self._owner == threading.get_ident()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if not self._lock.acquire(False):
            if not blocking:
                return False
            with self._cond:
                self._waiting += 1
            acquired = False
            try:
                acquired = self._lock.acquire(True, timeout)
                if not acquired:
                    return False
            finally:
                with self._cond:
                    self._waiting -= 1
                    if acquired:
                        self._served += 1
                    self._cond.notify_all()
        self._owner = threading.get_ident()
        self._depth += 1
        return True

    def release(self) -> None:
        if self._owner != threading.get_ident():
            self._lock.release()
            return
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
        self._lock.release()

    def give_way(self, at_most: float = 1.0) -> None:
        """Let threads that are already waiting for the lock acquire it before taking it again."""
        if self.held_here():
            return
        with self._cond:
            if not self._waiting:
                return
            target = self._served + self._waiting
            self._cond.wait_for(lambda: not self._waiting or self._served >= target, timeout=at_most)

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_: Any) -> None:
        self.release()


class _LifeWorldMixin:
    # Opening and closing.

    @property
    def world_folder(self) -> Path:
        """Where the storage of the world is."""
        return self.identity.world_storage

    def _init_world(self) -> None:
        self.world: World | None = None  # only from `start` to `close`
        self._world_lock = _WorldLock()
        self._world_storages: list[ObjectStore] = []
        self._world_workspace: Path | None = None  # the directory of the world, once it was opened
        self._executions: AgentExecutions | None = None
        self._world_stopped = NOT_OPEN  # why it does not go on; "" while it does
        self._world_taken_up = False  # since it was opened it has gone on
        self._world_due: float | None = None  # the earliest time an object waits for
        self._world_touch_told = threading.Event()  # the loop is told and has not looked yet
        self._world_performers: dict[tuple[str, str], tuple[Performer, bool]] = {}
        self._world_outside: Outside | None = None
        self._when_world_goes_on: list[Callable[[], Any]] = []
        self._entering_file = self.identity.directory / ENTERING
        self._entering: list[dict[str, Any]] = read(self._entering_file, [], recover=True)
        self._at_once = AtOnce(self.identity.wakes_at_once)
        # An external agent said that a limit of the account is reached: the entry of the model list, None for the default one, and until when.
        self._limited: tuple[str | None, float] | None = None
        # Why the model did not execute the last time it was to, or broke off; or why the world is not open, if its directory is the reason.
        self.problem: dict[str, Any] | None = None
        group_platforms.register(self)
        self.register_outside(BROWSER, OPEN, open_page(self.identity))
        self.register_outside(BROWSER, SEARCH, search_web(self.identity))
        self.register_outside(TERMINAL, EXECUTE, execute_command(self.identity, self._content_there), repeatable=False)

    def _open_world(self) -> None:
        """Open the world of this identity, or a new one. A life without a world is alive all the same."""
        state.life_started(self.identity.directory, self)
        with self._world_lock:
            if self.problem is not None and self.problem["state"] == NOT_OPEN:
                self.problem = None
            try:
                if earlier_world.upgrade(self.identity):
                    self.world_model = open_model(self.identity, clock=self.clock)  # its quota is at another place now
                self._build_world()
                self._change_to(self.why_stopped())
            except Exception as error:
                self._drop_world()
                if isinstance(error, state.WorkspaceError):
                    self.problem = {"state": NOT_OPEN, "time": self.clock(), "error": str(error), "fix": error.fix}
                if not unreadable(error):
                    self._world_warning(f"the world is not open: {type(error).__name__}: {error}")
                    return
                # Its storage is damaged: it is put aside, and the agent has a new world with the same files. The new world gets of what is put
                # aside what a component can still read there (its `bring_from`).
                folder = self.world_folder
                aside = folder.with_name(f"{state.STORAGE}-unreadable-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000_000:09d}")
                self._world_warning(f"the world cannot be read and is now {aside.name}: {type(error).__name__}: {error}")
                try:
                    os.replace(folder, aside)
                    self._keep_model(aside, folder)
                    save(folder / ASIDE, aside.name)
                    self._build_world()
                    self._change_to(self.why_stopped())
                except Exception as again:
                    self._drop_world()
                    self._world_warning(f"the world is not open: {type(again).__name__}: {again}")
                    return
            self._world_changed()
        state.add_settings_listener(self._world_settings_changed)

    @staticmethod
    def _keep_model(aside: Path, folder: Path) -> None:
        """The quota of the world's model is no object and is not lost with a world that cannot be read: its file stays."""
        folder.mkdir(parents=True, exist_ok=True)
        if (kept := aside / "model.json").is_file():
            os.replace(kept, folder / "model.json")

    def _world_warning(self, text: str) -> None:
        print(json.dumps({"agent": self.identity.id, "warn": text}, ensure_ascii=False), flush=True)

    def _build_world(self) -> None:
        self._world_workspace, folder = self.identity.world_to_open(), self.world_folder
        for name, functions in (("app.db", natives(files=self.chats)), ("agent.db", natives([INITIAL_AGENT]))):
            self._world_storages.append(ObjectStore(folder / name, functions))
        app, agent = self._world_storages
        storages = {"top_level": {AGENT_STORAGE: agent}, "attached": {STORAGE: app}}
        # Without the files: one there can have the name of one of the initial objects, and does not keep it.
        with World(folder, clock=self.clock, **storages) as world:
            if not world.begun():
                create_initial_objects(world, agent=initial_agent(self._beginning()), consenting=[PERSON], offered=self.connected.offers())
        self.calendar.world_changed()
        self.feeds.open(folder)
        self.showcase.open(folder)
        self.world_tasks.open(folder)
        self.world_terminal.open(folder)
        self.consent.world_changed()
        outside = self._world_outside = Outside(folder / "sent.json", self._answer_from_outside)
        for (component, kind), (performer, repeatable) in self._world_performers.items():
            outside.register(component, kind, performer, repeatable=repeatable)
        self._executions = AgentExecutions(self._ask, on_end=lambda _wake: self._world_touched(), worn=self.identity.worn_so_far, walk_by=self._walk_in_loop)
        world = self.world = open_world(self.identity, clock=self.clock, **storages, send=outside.send, go_on=self._world_goes_on, model=self.world_model)
        for component in COMPONENTS:
            world.resolve(f"/{APP}/{component.name}")
        world.resolve(f"/{AGENT}")
        self.world_chat.open(folder)
        self._world_taken_up = False

    def _beginning(self) -> dict[str, Any]:
        """What the Agent of this world begins with: the text that the identity has for that, what it had in its memory before it had this one, and what it wears."""
        return beginning(self.identity.beginning(), earlier_files.records(self.identity.directory, self._world_warning), self.identity.worn_at_first())

    def _drop_world(self) -> None:
        self._world_stopped = NOT_OPEN
        if (executions := self._executions) is not None:
            executions.close()
            self._wait_for_wakes(executions)
        if self._world_outside is not None:
            self._world_outside.close()
        world, storages = self.world, self._world_storages
        self.world, self._executions, self._world_outside, self._world_storages, self._world_due = None, None, None, [], None
        self.calendar.world_changed()
        self.feeds.world_changed()
        self.world_terminal.world_changed()
        self.consent.world_changed()
        for storage in ([] if world is None else [world]) + storages:
            storage.close()

    @staticmethod
    def _wait_for_wakes(executions: AgentExecutions) -> None:
        until = time.monotonic() + CLOSING
        while (left := until - time.monotonic()) > 0 and (wakes := executions.wakes):
            executions.wait(wakes[0], left)

    def _close_world(self) -> None:
        """After this nothing holds a file of the world, or the work directory for it."""
        state.remove_settings_listener(self._world_settings_changed)
        state.life_closed(self.identity.directory)
        with self._world_lock:
            self._drop_world()
        with self.inbox.mutex:
            left = [item for item in self.inbox.queue if item is not None and item[0] == "world_event"]
        for _, _, answer in left:
            answer(Occurred(False, "the agent is closed"))

    def _world_settings_changed(self, directory: Any) -> None:
        """A setting of an identity was written."""
        if Path(directory).resolve() != self.identity.directory.resolve() or self.closing.is_set():
            return
        self._rearm_loop()  # it can be another model, or another name

    # Going on and stopping.

    def why_stopped(self) -> str:
        """Why the world is not to go on now, "" if it is."""
        return PAUSED if self.paused else self.model_state()

    def _go_on_or_stop(self) -> None:
        """Have the world go on, or stop it, if that is not how it is. After this has stopped it, or another thread has, what the wakes had
        begun is over."""
        with self._world_lock:
            if self.world is None:
                return
            why, executions = self.why_stopped(), self._executions
            if changes := why != self._world_stopped:
                try:
                    self._change_to(why)
                except Exception as error:
                    self._world_warning(f"the world does not go on: {type(error).__name__}: {error}")
                    self._drop_world()
                    self._open_world()
                    return
        if why:
            for wake in executions.wakes:
                executions.stop(wake)
            self._wait_for_wakes(executions)
        if changes:
            self.chats.notify()

    def _change_to(self, why: str) -> None:
        self._world_stopped = why
        if why:
            return
        if not self._world_taken_up:
            if self.world.begun():
                renewed(self.world, self._beginning)
                self.consent.renew()  # before the Agent goes on with anything
                self._executions.resume(self.world)
                for one in self.world.unfinished():
                    if one.handed_over and one.record.program == READ_AS_TEXT:  # whoever waited for it does not any more
                        one.end(None)
            else:  # who is here now, which can be others than when its storage was created
                create_conversations(self.world, others_here(self.identity))
            self.world.begin()
            self._world_outside.resume({one["answers"] for one in self._entering})
            self._world_taken_up = True
        try:
            self._go_on()
        except Exception:
            traceback.print_exc()

    def _go_on(self) -> None:
        """What waited for the world to go on is done."""
        folder = self.world_folder
        if (aside := read(folder / ASIDE, None, recover=True)) is not None:
            before = self.identity.directory / aside  # an earlier version put it aside there
            self._bring_from(before if before.is_dir() else folder.with_name(aside))
            (folder / ASIDE).unlink()
        self.connected.adopt()  # before whatever comes for what is connected
        self.world_chat.bring_into_blocks()
        self.world_chat.bring_over()  # before what comes now, which can be about it
        self.world_chat.name_account()
        self.connected.offer()
        before = self.world.changes()
        self._executions.walk_waiting()
        if self.world.changes() != before:
            self._world_changed()
        while self._entering:
            one = self._entering[0]
            value = outgoing_value(one["value"])
            occurred = self._world_event(value)
            if one["answers"] is not None:
                self._world_outside.answered(one["answers"], value, occurred.reason)
            elif value["component"] == CHAT and value["kind"] == MESSAGE and value.get("id"):
                self.world_chat.entered(value["id"], occurred)
            if not occurred.entered:
                self.consent.did_not_enter(value, occurred.reason)
                self._world_warning(f"what came while the world was stopped did not enter: {occurred.reason}")
            del self._entering[0]  # only now: one that entered already is known by its `id` if it comes again
            save(self._entering_file, self._entering)
        for function in self._when_world_goes_on:
            function()

    def _bring_from(self, aside: Path) -> None:
        """What can still be read of a world that was put aside comes into this one."""
        moved: dict[str, str] = {}  # what has another path now
        for what, bring in (
                ("entries of the calendar", lambda: moved.update(self.calendar.bring_from(aside))),
                ("subscriptions of the browser", lambda: self.feeds.bring_from(aside)),
                ("works of the agent", lambda: moved.update(self.showcase.bring_from(aside))),
                ("workspaces of the Terminal", lambda: self.world_terminal.bring_from(aside)),  # before the messages that are about them
                ("decisions of participants", lambda: self.consent.bring_from(aside)),  # after the workspaces that some are about
                ("messages", lambda: self.world_chat.bring_from(aside, lambda group: group_platforms.platform_of(group).has_messages)),
                ("connections", lambda: self.connected.bring_from(aside)),
                ("messages of groups", self.group_chat.catch_up),  # of the groups whose platform has their messages still
                # The last: what they are about is here, and what was done for that completes none of them.
                ("tasks", lambda: self.world_tasks.bring_from(aside, moved))):
            try:
                bring()
            except Exception as unread:
                self._world_warning(f"{what} are only in {aside.name}: {type(unread).__name__}: {unread}")

    def when_world_goes_on(self, function: Callable[[], Any]) -> None:
        """From now on a function is called each time the world goes on, after it was opened or was stopped. It is not to wait for anything."""
        self._when_world_goes_on.append(function)

    # The Agent.

    def _world_goes_on(self, execution: UnfinishedExecution) -> None:
        """An execution goes on after what it did took effect (`World`)."""
        if execution.record.path == f"/{AGENT}" and execution.record.program in (TICK, WAKE):
            if self.consent.renewing:  # it is taken, and gone on with by `resume`, after what is older
                return
            self._executions(execution)
        elif execution.record.program == READ_AS_TEXT:
            threading.Thread(target=contents.read_as_text, args=(execution, self.closing.is_set), name="read-as-text", daemon=True).start()
        else:  # nothing outside goes on with another
            execution.end()

    def _walk_in_loop(self, walk: Callable[..., Any]) -> bool:
        """Have the loop walk the ticks that wait, if a thread without `_world_lock` was given one (`AgentExecutions`): a step of a call that a
        wake makes hands over what it brought about, and what others did meanwhile. Whether it was taken from this thread; it is not while no
        loop runs yet or while this thread holds `_world_lock` (opening, resuming, or an event occurring here). While closing, the next opening
        walks them (`AgentExecutions.resume`).

        The loop walks the first before all that waits for it, each under `_world_lock`: they are for what took effect already, and what waits
        has not entered the world. So it is walked when it would have been by the thread that was given it, but for what the loop is doing just
        then. After each tick the loop does what waits for it by then, and looks at the clock, before the next: what comes from outside while
        many ticks wait enters the world after one of them and not after all, as it did while the thread of the wake walked them. And when the
        world is stopped or the loop is to end, it stops after the tick that is being walked."""
        if self._world_lock.held_here():
            return False
        if self.closing.is_set():
            return True
        loop = getattr(self, "_loop_thread", None)
        if loop is None or loop is threading.current_thread() or not loop.is_alive():
            return False

        @contextmanager
        def for_a_tick() -> Iterator[bool]:
            """As for an event: the lock is held, and what changed is looked at before it is let go. Between two ticks whoever waits for it
            gets it, so who shows the world, pauses it or closes it does not wait for all of them; if it was stopped or is closing, the rest wait."""
            if self.closing.is_set():
                yield False
                return
            walked_here = False
            try:
                with self._world_lock:
                    if self.world is None or self._world_stopped or self.closing.is_set():
                        yield False
                        return
                    walked_here = True
                    before = self.world.changes()
                    try:
                        yield True
                    finally:
                        try:
                            if self.world is not None and self.world.changes() != before:
                                self._world_changed()
                        except Exception:  # the ticks that wait are walked all the same
                            traceback.print_exc()
            finally:
                if walked_here:
                    self._world_lock.give_way()

        def walked() -> None:
            if not walk(for_a_tick, 1) or self.closing.is_set():
                return
            # After the next that waits for the loop, not after all of it: with much waiting there the ticks would be walked last, and
            # until then nothing wakes the model. What only has the loop look again does not count as that one.
            with self.inbox.mutex:
                waiting = self.inbox.queue
                at = next((index + 1 for index, item in enumerate(waiting) if item is None or item[0] not in ("rearm", "world_touched")), len(waiting))
                waiting.insert(at, ("in_turn", walked))
                self.inbox.unfinished_tasks += 1
                self.inbox.not_empty.notify()

        with self.inbox.mutex:
            if self.closing.is_set():
                return True
            self.inbox.queue.appendleft(("in_turn", walked))
            self.inbox.unfinished_tasks += 1
            self.inbox.not_empty.notify()
        return True

    def limited_until(self) -> float | None:
        """Until when the model that is chosen now does not execute, since it said that a limit of the account is reached; None if it can. It has nothing to do with the
        quota of the world."""
        if self._limited is None or self._limited[1] <= self.clock() or self._limited[0] != self._chosen_model()[0]:
            return None
        return self._limited[1]

    def _check_limited(self) -> None:
        if (until := self.limited_until()) is not None:
            raise SpendingLimit(f"the account of the model has reached its limit, until {time.strftime('%Y-%m-%d %H:%M', time.localtime(until))}")

    def _ask(self, context: Any, *, on_begin: Callable[[Any], Any], call: Calling) -> Reply:
        """Have the model that is configured now execute in a wake (`harness_agent.agent.wake.Ask`)."""
        begun: list[Any] = []

        def begins(execution: Any) -> None:
            begun.append(execution)
            on_begin(execution)

        self._world_touched()  # it can have made calls just now
        try:
            if self._world_stopped:
                raise SpendingLimit(f"the world is stopped: {self._world_stopped}")
            self._check_limited()
            chosen = self._chosen_model()[0]
            ask = self.given_ask or ask_of(self._model(), self.world_model, self.identity.account().charge, folder=self._world_workspace, at_once=self._at_once,
                                           check=self._check_limited)
            call.touched = self._world_touched
            reply = ask(context, on_begin=begins, call=call)
        except (Preempted, SpendingLimit):  # it was stopped, or may not execute: that is no problem of the model
            raise
        except BaseException as error:
            if begun and begun[-1].stopped:
                raise
            self.problem = {"state": "failed" if begun else "not begun", "time": self.clock(), **self._explained(error)}
            if (until := getattr(error, "limited_until", None)) is not None and until > self.clock():
                self._limited, self.problem["until"] = (chosen, until), until
                self._rearm_loop()
            raise
        if self.limited_until() is None:  # else another one that executed meanwhile said so
            self.problem = None
        return reply

    def _world_touched(self) -> None:
        """Something can have been done in the world by another thread than that of the loop: have the loop look, and the frontends."""
        if not self._world_touch_told.is_set():
            self._world_touch_told.set()
            self.inbox.put(("world_touched",))
        self.chats.notify()

    # Events. All of them occur in the thread of the loop.

    def world_event(self, value: dict[str, Any], *, wait: float | None = None, hold: bool = True) -> Occurred | None:
        """Have an external event occur, from any thread: `value` is what `harness_agent.app.exchanged` gives. With `wait` this returns
        what became of it, or None if that is not known after so many seconds. If the world is stopped, the event is `Held` until it goes on;
        without `hold` it does not enter, for a platform that has it still and gives it again then."""
        if wait is not None and threading.get_ident() == self._loop_thread_ident:
            return self._world_event(value, hold=hold)
        if self.closing.is_set():
            return Occurred(False, "the agent is closed")
        answer: queue.SimpleQueue[Occurred] = queue.SimpleQueue()
        self.inbox.put(("world_event", lambda: self._world_event(value, hold=hold), answer.put))
        if wait is None:
            return None
        try:
            return answer.get(timeout=wait)
        except queue.Empty:
            return None

    def in_turn(self, function: Callable[[], Any]) -> None:
        """Have a function called by the thread of the loop, after the external events that came before and before those that come after."""
        self.inbox.put(("in_turn", function))

    def _world_event(self, value: Any, *, hold: bool = True, answers: int | None = None) -> Occurred:
        """`answers`: it answers what was sent out with this number."""
        with self._world_lock:
            if self.world is None:
                why = self.problem["error"] if self.problem is not None and self.problem["state"] == NOT_OPEN else ""
                return Occurred(False, "this agent has no open world" + (f": {why}" if why else ""))
            if self._world_stopped:
                return self._held(value, answers) if hold else Occurred(False, f"the world is stopped: {self._world_stopped}")
            try:
                return self.world.event_occurred(EXTERNAL_EVENT, self.connected.located(value))
            except (WorldError, sqlite3.Error) as error:
                return Occurred(False, str(error))
            finally:
                self._world_changed()

    def _held(self, value: Any, answers: int | None) -> Held:
        try:
            self._entering.append({"value": outgoing_text(value), "answers": answers, "time": self.clock()})
        except WorldError as error:
            return Occurred(False, str(error))
        save(self._entering_file, self._entering)
        self.chats.notify()
        return Held(False, f"the world is stopped ({self._world_stopped}); this enters when it goes on")

    def entering(self) -> list[dict[str, Any]]:
        """The external events that enter when the world goes on, in their order, each with the `time` it came."""
        with self._world_lock:
            return [{"value": outgoing_value(one["value"]), "time": one["time"]} for one in self._entering if one["answers"] is None]

    def _world_item(self, occur: Callable[[], Occurred], answer: Callable[[Occurred], Any]) -> None:
        """An external event has come to the loop."""
        occurred = Occurred(False, "it could not be told to the world")
        try:
            occurred = occur()
        finally:
            answer(occurred)

    def _world_changed(self) -> None:
        """Something was done in the world."""
        self.calendar.world_changed()
        self.feeds.world_changed()
        self.world_terminal.world_changed()
        self.consent.world_changed()
        self._copy_accessories()
        try:
            self.world_tasks.world_changed()
        except (WorldError, sqlite3.Error, OSError):  # it is looked at again with the next change
            traceback.print_exc()
        self.chats.notify()
        self._find_world_due()

    def _find_world_due(self) -> None:
        """The loop sleeps until the earliest time an object waits for."""
        try:
            due = None if self.world is None else self.world.earliest_awaited_time()
        except (WorldError, sqlite3.Error):
            traceback.print_exc()
            due = self.clock() + RETRY
        if due != self._world_due:
            self._world_due = due
            self._rearm_loop()

    def _copy_accessories(self) -> None:
        """What the Agent wears is known also when its world is not open, for the pictures of it: this is written only here, from the world."""
        try:
            with self._world_lock:
                if self.world is None:
                    return
                with self.world.reading():
                    agent = self.world.resolve(f"/{AGENT}")
                    there = dict(self.world.components(agent))
                    if not there or PERMIT not in self.world.content(agent)["programs"]:  # it has not begun, or is of an earlier version yet
                        return
                    worn = [{"name": name} | shown(self.world.content(obj)) for name, obj in there.items() if name not in OWN_PARTS]
            self.identity.copy_accessories(worn)
        except (WorldError, sqlite3.Error, OSError):  # it is looked at again with the next change
            traceback.print_exc()

    def _next_world_due(self, now: float) -> float | None:
        """The time at which the world is to be looked at. One that is past already is still to be."""
        if self._world_stopped:
            return now + LOOK_FOR_MODEL if self._world_stopped == NO_MODEL else None
        due = self._world_due
        return due if due is None or due > now else math.nextafter(now, math.inf)

    def world_happened(self, occurred: Occurred) -> dict[str, Any]:
        """What the App made of an external event that entered: `{"component", "kind", "object", ...}`."""
        with self._world_lock:
            first = occurred.executions[0]
            return next(self.world.executions(first - 1, before=first + 1)).result

    def _world_look(self) -> None:
        """Have the world go on if it is to, and a clock event occur if an object waits for a time that is reached. That can be each second, and mostly nothing changes by it. Then
        nobody has to look at the world again."""
        self._go_on_or_stop()
        self.world_chat.name_account()
        due = self._world_due
        if self._world_stopped or due is None or due > self.clock():
            return
        with self._world_lock:
            if self.world is None or self._world_stopped:
                return
            try:
                before = self.world.changes()
                self.world.event_occurred(CLOCK_EVENT)
                changed = self.world.changes() != before
            except Exception:
                traceback.print_exc()
                self._world_due = self.clock() + RETRY
                return
            if changed:
                self._world_changed()
            else:
                self._find_world_due()

    # Out of the world.

    def register_outside(self, component: str, kind: str, performer: Performer, *, repeatable: bool = True) -> None:
        """From now on `performer` does what a component of the App sends out of a kind (`world_outside`)."""
        self._world_performers[component, kind] = performer, repeatable
        if self._world_outside is not None:
            self._world_outside.register(component, kind, performer, repeatable=repeatable)

    def _answer_from_outside(self, event: dict[str, Any], number: int) -> None:
        def answered(occurred: Occurred) -> None:
            if self._world_outside is not None and not isinstance(occurred, Held):  # which may be another by now, with the same notes
                self._world_outside.answered(number, event, occurred.reason)

        self.inbox.put(("world_event", lambda: self._world_event(event, answers=number), answered))

    def _content_there(self, path: str) -> dict[str, Any] | None:
        """The content of an object as it is now, for a thread that does what the world sent out; None if it is not there. It does not take
        `_world_lock`: who closes the world holds that while it waits for these threads."""
        world = self.world
        try:
            return None if world is None else world.content(world.resolve(path))
        except WorldError:
            return None

    def _last_execution(self) -> int:
        return next((last.number for last in self.world.executions(limit=1, latest_first=True)), 0)

    # Showing it.

    def world_gives(self, path: str, program: str, **arguments: Any) -> Any:
        """What a program that only reads gives, for a frontend. Nothing is executed for the world (`World.given_by`). None if no world is open."""
        with self._world_lock:
            return None if self.world is None else self.world.given_by(path, program, arguments)

    def world_view(self, path: str = "/", *, offset: int = 0, limit: int = LISTED) -> dict[str, Any] | None:
        """An object as it is, for a frontend; the top level has neither programs nor content. `parameters` is what
        the programs take, by name, of those that say it. None if no world is open. Executes nothing."""
        with self._world_lock:
            world = self.world
            if world is None:
                return None
            obj = world.resolve(path)
            names, after = _part([name for name, _ in world.components(obj)], offset, limit)
            view = {"path": world.path(obj), "objects": names, "next": after, "programs": [], "parameters": {}, "content": {}}
            if obj is None:
                return view
            programs = world.programs(obj, parameters=True)
            view["programs"] = list(programs)
            view["parameters"] = shortened({name: takes for name, takes in programs.items() if takes is not None})
            if (file := world.beside_file(obj)) is not None and file[0] > SHOWN_FILE:
                return view | {"content": _shown(shortened({"data": f"... [{file[0]} bytes]"} | file[1]))}
            return view | {"content": _shown(shortened(world.content(obj)))}


def _part(names: list[str], offset: Any, limit: Any) -> tuple[list[str], int | None]:
    """So many names from the one with this number on, and the number of what follows, None if nothing does."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= LISTED_AT_MOST:
        raise WorldError(f"the offset is 0 or more, and the limit a number from 1 to {LISTED_AT_MOST}")
    end = offset + limit
    return names[offset:end], end if end < len(names) else None

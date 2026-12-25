"""The world of the agent whose life this is (`harness_agent.world`, `harness_agent.app`).

`Life` opens it and closes it, has every event occur in it from the thread of its loop, does what the agent wants to do in it,
and shows it. An agent has one world, and no world has a way to another. What happens in it is handed on to the behaviour tree by
`world_onward`.

`_world_lock` is held for each step in the world and each event. So a world is not closed or opened anew in the middle of one,
and what a step sends out is sent in the thread of that step, which is how it is known which chat asked for it. What takes long is
done without it: what goes out of the world is done by threads of `world_outside`.
"""

from __future__ import annotations

import base64
import json
import math
import os
import queue
import sqlite3
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from harness_agent.app import AGENT, AGENT_STORAGE, APP, COMPONENTS, STORAGE, ObjectStore, create_initial_objects, natives
from harness_agent.app.browser import NAME as BROWSER, OPEN, SEARCH
from harness_agent.app.chat import MESSAGE, NAME as CHAT
from harness_agent.app.terminal import EXECUTE, NAME as TERMINAL
from harness_agent.memory import state
from harness_agent.places.chats import MAIN
from harness_agent.runtime import group_platforms
from harness_agent.runtime.world_agent import INITIAL_AGENT, RECEIVE, START
from harness_agent.runtime.world_onward import AFTER, BEFORE, Onward, component_of
from harness_agent.runtime.world_outside import Outside, Performer, Request, execute_command, open_page, search_web
from harness_agent.world import (CLOCK_EVENT, EXTERNAL_EVENT, Call, NoSuchObject, Occurred, OtherFormat, UnfinishedExecution, World,
                                 WorldError, WorldObject, open_world)
from harness_agent.world.programs import shortened

FOLDER = "world"  # in the folder of the identity
RETRY = 60.0  # seconds until the clock is looked at again after that failed
LISTED = 50  # objects at once, if the asker does not say
LISTED_AT_MOST = 200
DESCRIBED = 20_000  # characters at most on what programs take, in one list
WAIT = 30.0  # seconds, if the agent does not say
WAIT_AT_MOST = 120.0
LOOKED_BACK = 1000  # records of executions in which a change by the agent is looked for
REMEMBERED = 512  # paths, for each chat
SHOWN_FILE = 1_000_000  # bytes; of a larger file only the size is shown

# What SQLite says when it is the computer and not the file that is the reason.
_NOT_THE_FILE = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL,
                 sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_NOMEM}


def _unreadable(err: BaseException | None) -> bool:
    """Whether a world was not opened because its files are damaged. One in another format is not: the world brings an earlier
    one to the present format itself, and one it cannot is left for a version that can."""
    if isinstance(err, OtherFormat) or not isinstance(err, (sqlite3.Error, ValueError, LookupError, TypeError)):
        return False
    while err is not None:
        if isinstance(err, sqlite3.OperationalError) and getattr(err, "sqlite_errorcode", 0) & 0xFF in _NOT_THE_FILE:
            return False
        err = err.__cause__ or err.__context__
    return True


def _given(value: Any) -> Any:
    """A value from the model, which writes JSON: bytes are `{"$bytes": base64}`."""
    if isinstance(value, list):
        return [_given(item) for item in value]
    if isinstance(value, dict):
        if set(value) == {"$bytes"}:
            try:
                return base64.b64decode(value["$bytes"], validate=True)
            except (TypeError, ValueError):
                raise WorldError("the bytes are not base64") from None
        return {name: _given(item) for name, item in value.items()}
    return value


class _Described:
    """What the programs of the objects of one list take, in words for the model: `send(participant, content)` and a line on each
    argument, `?` after one that can be left out. A text that was in the list before is there with its first line only, and what goes
    beyond `DESCRIBED` is left out, first the lines on the arguments and then all but the name of the program."""

    def __init__(self) -> None:
        self._given: set[str] = set()
        self._left = DESCRIBED

    def __call__(self, program: str, parameters: dict[str, dict[str, Any]] | None) -> str | None:
        if parameters is None:
            return None
        call = f"{program}({', '.join(name if one['required'] else f'{name}?' for name, one in parameters.items())})"
        whole = "\n".join([call, *(f"{name}: {one['about']}" for name, one in parameters.items())])
        for text in (call,) if whole in self._given else (whole, call):
            if len(text) <= self._left:
                self._left -= len(text)
                self._given.add(text)
                return text
        return None


def _inside(path: str, container: str) -> bool:
    return path == container or path.startswith(container.rstrip("/") + "/")


def _shown(value: Any) -> Any:
    """A value of the world as JSON: bytes that are text as text, and of others how many there are."""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError as err:
            if err.end == len(value) and err.start > len(value) - 4:  # the last character was cut
                return value[:err.start].decode("utf-8")
            return f"[{len(value)} bytes]"
    if isinstance(value, list):
        return [_shown(item) for item in value]
    if isinstance(value, dict):
        return {name: _shown(item) for name, item in value.items()}
    return value


class _LifeWorldMixin:
    # Opening and closing.

    def _init_world(self) -> None:
        self.world: World | None = None  # only from `start` to `close`
        self._world_lock = threading.RLock()
        self._world_storages: list[ObjectStore] = []
        self._world_workspace = None
        self._world_agent: UnfinishedExecution | None = None  # the execution by which the agent does all it does there
        self._world_due: float | None = None  # the earliest time an object waits for
        self._world_asker = threading.local()  # the chat and the authority of the turn whose step this thread is doing
        self._world_received = threading.Condition()
        self._world_receipts = 0  # external events the Agent has taken since this life began
        self._world_known: dict[str, dict[str, int]] = {}  # chat -> path -> up to which execution the chat knows of it
        self._world_performers: dict[tuple[str, str], tuple[Performer, bool]] = {}
        self._world_outside: Outside | None = None
        self._world_onward: Onward | None = None
        self._when_world_opened: list[Callable[[], Any]] = []
        self.register_outside(CHAT, MESSAGE, self.world_chat.send_out, repeatable=False)  # until an `Exchange` is connected
        group_platforms.register(self)
        self.register_outside(BROWSER, OPEN, open_page(self.identity))
        self.register_outside(BROWSER, SEARCH, search_web(self.identity))
        self.register_outside(TERMINAL, EXECUTE, execute_command(self.identity, self._approve_command), repeatable=False)

    def _open_world(self) -> None:
        """Open the world of this identity, or a new one. A life without a world is alive all the same."""
        with self._world_lock:
            try:
                workspace = self.identity.workspace_dir()
            except (OSError, ValueError) as error:
                self._world_warning(f"the world is not open, there is no work directory: {error}")
                return
            try:
                self._build_world()
            except Exception as error:
                self._drop_world()
                if not _unreadable(error):
                    self._world_warning(f"the world is not open: {type(error).__name__}: {error}")
                    return
                # Its files are damaged: they are put aside, and the agent has a new world. The new world gets of the one put
                # aside what a component can still read there (its `bring_from`).
                folder = self.identity.directory / FOLDER
                aside = folder.with_name(f"{FOLDER}-unreadable-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000_000:09d}")
                self._world_warning(f"the world cannot be read and is now {aside.name}: {type(error).__name__}: {error}")
                try:
                    os.replace(folder, aside)
                    self._keep_model(aside, folder)
                    self._build_world()
                except Exception as again:
                    self._drop_world()
                    self._world_warning(f"the world is not open: {type(again).__name__}: {again}")
                    return
                moved: dict[str, str] = {}  # what has another path now
                try:
                    moved |= self.calendar.bring_from(aside)
                except Exception as unread:
                    self._world_warning(f"entries of the calendar are only in {aside.name}: {type(unread).__name__}: {unread}")
                try:
                    self.feeds.bring_from(aside)
                except Exception as unread:
                    self._world_warning(f"subscriptions of the browser are only in {aside.name}: {type(unread).__name__}: {unread}")
                try:
                    moved |= self.showcase.bring_from(aside)
                except Exception as unread:
                    self._world_warning(f"works of the agent are only in {aside.name}: {type(unread).__name__}: {unread}")
                try:
                    self.world_chat.bring_from(aside, lambda group: group_platforms.platform_of(group).has_messages)
                except Exception as unread:
                    self._world_warning(f"messages are only in {aside.name}: {type(unread).__name__}: {unread}")
                self.group_chat.catch_up()  # of the groups whose platform has their messages still
                try:  # the last: what they are about is here, and what the Agent did for that completes none of them
                    self.world_tasks.bring_from(aside, moved)
                except Exception as unread:
                    self._world_warning(f"tasks are only in {aside.name}: {type(unread).__name__}: {unread}")
            self._world_workspace = workspace
            self._world_changed()
            for function in self._when_world_opened:
                function()
        state.add_settings_listener(self._world_settings_changed)

    @staticmethod
    def _keep_model(aside: Path, folder: Path) -> None:
        """The quota of the world's model is no object and is not lost with a world that cannot be read: its file stays."""
        kept = aside / "model.json"
        if kept.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            os.replace(kept, folder / "model.json")

    def _world_warning(self, text: str) -> None:
        print(json.dumps({"agent": self.identity.id, "warn": text}, ensure_ascii=False), flush=True)

    def _build_world(self) -> None:
        folder = self.identity.directory / FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        for name, functions in (("app.db", natives()), ("agent.db", natives([INITIAL_AGENT]))):
            self._world_storages.append(ObjectStore(folder / name, functions))
        app, agent = self._world_storages
        storages = {"top_level": {AGENT_STORAGE: agent}, "attached": {STORAGE: app}}
        # Without the work directory: a file there can have the name of one of the initial objects, and does not keep it.
        with World(folder, clock=self.clock, **storages) as world:
            create_initial_objects(world, agent=INITIAL_AGENT)
        self.calendar.open(folder)
        self.feeds.open(folder)
        self.showcase.open(folder)
        self.world_tasks.open(folder)
        self._world_onward = Onward(self, folder / "onward.json")
        outside = self._world_outside = Outside(folder / "sent.json", self._answer_from_outside, self._world_asked_by)
        for (component, kind), (performer, repeatable) in self._world_performers.items():
            outside.register(component, kind, performer, repeatable=repeatable)
        world = self.world = open_world(self.identity, clock=self.clock, **storages, send=outside.send, go_on=self._world_goes_on,
                                        model=getattr(self, "world_model", None))
        for component in COMPONENTS:
            world.resolve(f"/{APP}/{component.name}")
        world.begin()
        me = world.resolve(f"/{AGENT}")
        self._world_agent = next((one for one in world.unfinished() if one.object == me and one.record.program == START), None)
        if self._world_agent is None:
            raise WorldError("the Agent has no execution that goes on")
        outside.resume()

    def _drop_world(self) -> None:
        if self._world_outside is not None:
            self._world_outside.close()
        world, storages = self.world, self._world_storages
        self.world, self._world_agent, self._world_outside, self._world_storages, self._world_due = None, None, None, [], None
        self._world_onward = None
        self.calendar.world_changed()
        self.feeds.world_changed()
        for storage in ([] if world is None else [world]) + storages:
            storage.close()

    def _close_world(self) -> None:
        """After this nothing holds a file of the world, or the work directory for it."""
        state.remove_settings_listener(self._world_settings_changed)
        with self._world_lock:
            self._drop_world()
        with self.inbox.mutex:
            left = [item for item in self.inbox.queue if item is not None and item[0] == "world_event"]
        for _, _, answer in left:
            answer(Occurred(False, "the agent is closed"))

    def _world_settings_changed(self, directory: Any) -> None:
        """A setting of an identity was written. With another work directory the world is opened anew, over that one."""
        if Path(directory).resolve() != self.identity.directory.resolve() or self.closing.is_set():
            return
        with self._world_lock:
            if self.world is None or self.identity.workspace_dir(create=False) == self._world_workspace:
                return
            self._drop_world()
            self._open_world()
        self.showcase.catch_up()
        self._rearm_loop()

    # Events. All of them occur in the thread of the loop.

    def world_event(self, value: dict[str, Any], *, wait: float | None = None) -> Occurred | None:
        """Have an external event occur, from any thread: `value` is what `harness_agent.app.exchanged` gives. With `wait` this returns
        what became of it, or None if that is not known after so many seconds."""
        if wait is not None and threading.get_ident() == self._loop_thread_ident:
            return self._world_event(value)
        if self.closing.is_set():
            return Occurred(False, "the agent is closed")
        answer: queue.SimpleQueue[Occurred] = queue.SimpleQueue()
        self.inbox.put(("world_event", value, answer.put))
        if wait is None:
            return None
        try:
            return answer.get(timeout=wait)
        except queue.Empty:
            return None

    def in_turn(self, function: Callable[[], Any]) -> None:
        """Have a function called by the thread of the loop, after the external events that came before and before those that come after."""
        self.inbox.put(("world_event", function, lambda _occurred: None))

    def when_world_opened(self, function: Callable[[], Any]) -> None:
        """From now on a function is called each time a world was opened. It is not to wait for anything."""
        self._when_world_opened.append(function)

    def _world_event(self, value: Any) -> Occurred:
        with self._world_lock:
            if self.world is None:
                return Occurred(False, "this agent has no open world")
            try:
                return self.world.event_occurred(EXTERNAL_EVENT, value)
            except (WorldError, sqlite3.Error) as error:
                return Occurred(False, str(error))
            finally:
                self._world_changed()

    def _world_item(self, value: Any, answer: Callable[[Occurred], Any]) -> None:
        """An external event has come to the loop, or a function (`in_turn`)."""
        if callable(value):
            value()
            return
        occurred = Occurred(False, "it could not be told to the world")
        try:
            occurred = self._world_event(value)
        finally:
            answer(occurred)

    def _world_changed(self) -> None:
        """Something was done in the world. The loop sleeps until the earliest time an object waits for."""
        self.calendar.world_changed()
        self.feeds.world_changed()
        try:
            self.world_tasks.world_changed()
        except (WorldError, sqlite3.Error, OSError):  # it is looked at again with the next change
            traceback.print_exc()
        try:
            due = None if self.world is None else self.world.earliest_awaited_time()
        except (WorldError, sqlite3.Error):
            traceback.print_exc()
            due = self.clock() + RETRY
        if due != self._world_due:
            self._world_due = due
            self._rearm_loop()

    def _next_world_due(self, now: float) -> float | None:
        """The time at which the clock of the world is to be looked at. One that is past already is still to be."""
        due = self._world_due
        return due if due is None or due > now else math.nextafter(now, math.inf)

    def world_happened(self, occurred: Occurred) -> dict[str, Any]:
        """What the App made of an external event that entered: `{"component", "kind", "object", ...}`."""
        with self._world_lock:
            first = occurred.executions[0]
            return next(self.world.executions(first - 1, before=first + 1)).result

    def _world_look(self) -> None:
        """Have a clock event occur if an object waits for a time that is reached, and tell the tree what happened in the world."""
        self._world_clock()
        onward = self._world_onward
        # While it is paused, and between a turn and what the tree makes of its end, the tree takes nothing (`_tick`).
        if onward is not None:
            onward.tell(at_rest=bool(self.paused or self._settling or self._pending_turn_settled))

    def world_event_for_tree(self, event: dict[str, Any], chat: Callable[[], str]) -> bool:
        """Give the behaviour tree an event of its own for something that happened in the world. Whether a node takes it; what
        the node does is done in `chat()`."""
        taken = self.tree.judge(self._view(event))
        if taken is None:
            return False
        self._mark_active(event["time"])
        target = chat()
        self.waiting.setdefault(target, []).append(event)
        self._answer(target, taken, event)
        return True

    def _world_clock(self) -> None:
        due = self._world_due
        if due is None or due > self.clock():
            return
        with self._world_lock:
            if self.world is None:
                return
            try:
                occurred = self.world.event_occurred(CLOCK_EVENT)
                if occurred.executions:
                    first, last = occurred.executions[0], occurred.executions[-1]
                    self._world_onward.clock_event(list(self.world.executions(first - 1, before=last + 1)))
            except Exception:
                traceback.print_exc()
                self._world_due = self.clock() + RETRY
                return
            self._world_changed()

    def _world_goes_on(self, execution: UnfinishedExecution) -> None:
        """An execution of the Agent goes on after what it did took effect. That of `start` goes on for good. That of `receive` is
        here only to tell that the Agent has taken an external event, which is what `record.arguments` hold."""
        if execution.record.program != RECEIVE:
            return
        self._world_onward.happened(execution.record.arguments["value"])
        execution.end()
        with self._world_received:
            self._world_receipts += 1
            self._world_received.notify_all()

    # Out of the world.

    def register_outside(self, component: str, kind: str, performer: Performer, *, repeatable: bool = True) -> None:
        """From now on `performer` does what a component of the App sends out of a kind (`world_outside`)."""
        self._world_performers[component, kind] = performer, repeatable
        if self._world_outside is not None:
            self._world_outside.register(component, kind, performer, repeatable=repeatable)

    def _answer_from_outside(self, event: dict[str, Any], number: int) -> None:
        def answered(occurred: Occurred) -> None:
            if self._world_outside is not None:  # which may be another by now, with the same notes
                self._world_outside.answered(number, event, occurred.reason)

        self.inbox.put(("world_event", event, answered))

    def _world_asked_by(self) -> tuple[str | None, str]:
        return getattr(self._world_asker, "turn", (None, "own"))

    def _approve_command(self, request: Request, asked: dict[str, Any]) -> tuple[bool, str]:
        """What a command of a conversation has to pass before it is executed in the work directory."""
        return self._mediate_approval(request.chat or MAIN, self._home_place_row(), asked, level=request.level)

    # The tool of the model. Everything is done by the one execution of the Agent that goes on.

    def world_action(self, chat: str, request: Any) -> dict[str, Any]:
        """What the model does in the world: op="list" | "move" | "call" | "wait"."""
        asked = dict(request) if isinstance(request, dict) else {}
        op = str(asked.pop("op", None) or "list").strip().lower()
        denied = self._deny_if_worker(chat, "world") or self._deny_if_maintenance(chat, "world", op=op)
        if denied is not None:
            return denied
        if self.levels.get(chat) == "other" or self._is_shared_chat(chat):
            return {"error": "other participants do nothing in your world"}
        does = {"list": self._world_list, "move": self._world_move, "call": self._world_call, "wait": self._world_wait}
        if op not in does:
            return {"error": f"unknown world op {op!r} (expected {', '.join(does)})"}
        try:
            return does[op](chat, **{name: value for name, value in asked.items() if value is not None})
        except (WorldError, sqlite3.Error) as error:
            return {"error": str(error)}
        except TypeError as error:
            if "argument" not in str(error):
                raise
            return {"error": f"world(op={op!r}): {str(error).partition('() ')[2] or error}"}

    def _agent_in_world(self) -> UnfinishedExecution:
        if self._world_agent is None:
            raise WorldError("this agent has no open world")
        return self._world_agent

    def _world_path(self, me: UnfinishedExecution, path: Any) -> str:
        """The path from the top level. One that does not begin with `/` goes from the current location of the Agent."""
        if not isinstance(path, str) or not path:
            raise WorldError("a path is text and is not empty")
        whole = path if path.startswith("/") else f"{me.location().rstrip('/')}/{path}"
        if (found := me.path(whole)) is None:
            raise NoSuchObject(f"there is no object {path!r}")
        return found

    def _world_list(self, chat: str, *, path: str | None = None, offset: int = 0, limit: int = LISTED) -> dict[str, Any]:
        with self._world_lock:
            me = self._agent_in_world()
            location = me.location()
            listed = location if path is None else self._world_path(me, path)
            names, after = _part(me.components(listed), offset, limit)
            objects, described = [], _Described()
            for name in names:
                try:
                    programs = me.programs(f"{listed.rstrip('/')}/{name}", parameters=True)
                except NoSuchObject:
                    continue  # a file that another program removed just now
                objects.append({"name": name, "programs": {program: described(program, takes) for program, takes in programs.items()}})
            return {"location": location, "path": listed, "objects": objects, "next": after}

    def _world_move(self, chat: str, *, step: str) -> dict[str, Any]:
        with self._world_lock:
            location = self._agent_in_world().move(step)
        self._world_changed()  # signals arrive where the Agent now is, and some may be left for the loop to have executed
        return {"location": location}

    def _world_call(self, chat: str, *, path: str, program: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        arguments = _given({} if arguments is None else arguments)
        if not isinstance(arguments, dict):
            raise WorldError("the arguments are named values")
        with self._world_lock:
            whole = self._world_path(self._agent_in_world(), path)
            file = self.world.resolve(whole)
        if (check := BEFORE.get((component_of(whole), program))) is not None:
            check(self, chat, whole, arguments)
        if file is not None and file.backend == "workspace" and program != "read":
            self._approve_file_change(chat, file, program, arguments)
        with self._world_lock:
            me = self._agent_in_world()
            before = self._last_execution()
            self._world_asker.turn = chat, self.levels.get(chat, "own")
            try:
                result = me.call(whole, program, arguments)
            finally:
                del self._world_asker.turn
                self._world_changed()
            executions = list(self.world.executions(before))
            for execution in executions:
                for change in execution.changed:
                    self._world_knows(chat, change.path, execution.number)
        for execution in executions:
            if execution.caller == me.object and (note := AFTER.get((component_of(execution.path), execution.program))) is not None:
                note(self, chat, execution)
        return {"result": _shown(result)}

    def _approve_file_change(self, chat: str, file: WorldObject, program: str, arguments: dict[str, Any]) -> None:
        """A file of the work directory is an object, and what a conversation has to pass before it changes one holds here too."""
        place = self.identity.workspace_dir() / file.key
        if isinstance(name := arguments.get("name"), str):
            place = place / name
        removes = program == "remove"
        content = {"content": arguments[name] for name in ("data", "text") if name in arguments}
        asked = {"kind": "delete" if removes else "edit", "title": f"{'Delete' if removes else 'Write'} {place.name}",
                 "input": {"path": str(place)} | content}
        accepted, reason = self._mediate_approval(chat, self._home_place_row(), asked)
        if not accepted:
            raise WorldError(reason or "the change was refused")

    def _world_wait(self, chat: str, *, path: str, seconds: float = WAIT) -> dict[str, Any]:
        """Until the Agent has taken an external event about the object at a path, or about one inside it: one that came after
        this chat last changed something there, or was last given one here. If this chat did neither, after the Agent last
        changed something there, and else from now on."""
        if type(seconds) not in (int, float) or not 0 <= seconds <= WAIT_AT_MOST:
            raise WorldError(f"the seconds are a number up to {WAIT_AT_MOST:g}")
        until = time.monotonic() + seconds
        with self._world_lock:
            whole = self._world_path(self._agent_in_world(), path)
            known = [number for there, number in self._world_known.get(chat, {}).items() if _inside(there, whole)]
            since = max(known) if known else self._last_change_by_agent(whole)
        while True:
            with self._world_received:
                receipts = self._world_receipts
            with self._world_lock:
                me = self._agent_in_world()
                for execution in self.world.executions(since, object=me.object, program=RECEIVE):
                    since, happened = execution.number, execution.arguments["value"]
                    if happened["object"] is not None and _inside(happened["object"], whole):
                        self._world_knows(chat, whole, since)
                        return happened
            if stopped := self.stopping(chat) or (self.closing.is_set() and "the host quit"):
                raise WorldError(stopped)
            left = until - time.monotonic()
            if left <= 0:
                return {"object": whole, "kind": None, "reason": f"no external event about it in {seconds:g} seconds"}
            with self._world_received:
                self._world_received.wait_for(lambda: self._world_receipts != receipts, min(left, 1.0))

    def _world_knows(self, chat: str, path: str, number: int) -> None:
        known = self._world_known.setdefault(chat, {})
        known.pop(path, None)  # the one known of last is the last
        known[path] = number
        while len(known) > REMEMBERED:
            del known[next(iter(known))]

    def _last_execution(self) -> int:
        return next((last.number for last in self.world.executions(limit=1, latest_first=True)), 0)

    def _last_change_by_agent(self, path: str) -> int:
        """The last execution that changed something at a path or inside it because the Agent called; else the last of all."""
        def by_agent(cause: Any) -> bool:
            while isinstance(cause, Call) and cause.number != self._world_agent.number:
                cause = next(self.world.executions(cause.number - 1, before=cause.number + 1)).cause
            return isinstance(cause, Call)

        for execution in self.world.executions(limit=LOOKED_BACK, latest_first=True):
            if any(_inside(change.path, path) for change in execution.changed) and by_agent(execution.cause):
                return execution.number
        return self._last_execution()

    # Showing it.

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
            if obj.backend == "workspace":
                size = os.path.getsize(self._world_workspace / obj.key)
                if size > SHOWN_FILE:
                    return view | {"content": {"data": f"... [{size} bytes]"}}
            return view | {"content": _shown(shortened(world.content(obj)))}


def _part(names: list[str], offset: Any, limit: Any) -> tuple[list[str], int | None]:
    """So many names from the one with this number on, and the number of what follows, None if nothing does."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= LISTED_AT_MOST:
        raise WorldError(f"the offset is 0 or more, and the limit a number from 1 to {LISTED_AT_MOST}")
    end = offset + limit
    return names[offset:end], end if end < len(names) else None

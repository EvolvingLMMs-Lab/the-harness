"""Objects, containment, paths, current locations, links, startup, events, and the execution of programs.

An object is a stretch of storage. An object can contain objects; each object is contained in exactly
one object or stands at the top level, so a world is a tree. A path names an object by going from the
top level (`/chats/ada`) or from a given object (`../notes`) through one containment after another,
spelled as in a file system.

Every object has a current location: an object or the top level, at first the one that contains it. It is
to the object what a working directory is to a process: the object records it in its own content and is not
contained there. Its adjacent objects are those its current location contains. A link is an object whose
content points to another object. One step of a move leads to an adjacent object, or from a link among them
to what it points to, or to the container of the current location. The distance between two locations is the
least number of steps from the one to the other.

A world belongs to one agent and one folder on disk. Two worlds share nothing: there is no list of
worlds, and an object of one is refused by the other.

Objects can be stored elsewhere than in the world's own storage, by a backend. It gives objects of the top level,
next to those of the world's own storage, or all components of one object, which may itself be one that a
backend gives. The rules are the same for all of them.

A world is given its initial objects, `World.initial_state`, and then begins, `World.begin`: each of them
whose content names a program under `startup` has it executed. From then on a program is executed for two
reasons only. A program that is being executed calls it, or an event its object waits for occurs. Every event
comes in through `World.event_occurred`; the world looks for none by itself.

The world has a model, which is no object of it: no path leads to it (`World.model`).

The world has a clock, which is no object of it. It shows a time at every moment, whether or not an event occurs:
the code that opens the world gives the function that reads it. That an object waited for a time and it is reached is
found when that code has a clock event occur, which is to have the world look at its clock.

What is outside the world has to do with one object of it, which the initial state names. An external event enters
there: only the programs of that object are given what came from outside, and what they return is what the other
objects that wait for an external event are given. And only programs that come with the storage of that object, or of
one contained there, send something out: it is handed to the code outside after what the execution changed has taken
effect.

A world changes only while a program of one of its objects is executed. An execution for a startup or an event
takes effect together with everything it causes by calls, or not at all, whatever becomes of the others. An execution
can also go on after that, in further changes that each take effect by themselves, until it is ended (`programs`).

In every signature below, `None` in place of an object means the top level.
"""

from __future__ import annotations

import logging
import math
import os
import threading
from collections import defaultdict, deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from itertools import chain
from pathlib import Path
from typing import Any

from harness_agent.world.backends import (NOT_GIVEN, Backend, NoSuchObject, NoSuchProgram, Refused, WorkDirectory,
                                          WorldError, WorldStore, is_text, said_to_take)
from harness_agent.world.events import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Call, Cause, Event, Occurred, Startup, check_event, check_time
from harness_agent.world.model import Model
from harness_agent.world.programs import (PARAMETERS, Changed, Execution, ExecutionTree, Own, Stopped, UnfinishedExecution, copied,
                                          native_own, outgoing_value, shortened)
from harness_agent.world.sandbox import source_error

_LOG = logging.getLogger(__name__)


class _NotAwaited(Exception):
    """What a program was to be executed for is no longer waited for."""


# A program to execute for a startup or an event: its object, its name, and what is called first as part of the same
# change: it raises `_NotAwaited`, changing nothing, when there is nothing to execute any more.
_Awaited = tuple["WorldObject", str, Callable[[], None]]


@dataclass(frozen=True)
class WorldObject:
    """Names one object of one world. Holds no content; ask the world."""

    world: str
    backend: str  # the name of the backend that stores it; "" for the world's own storage
    key: str

    @property
    def id(self) -> str:
        """Names the object within its world, in contents and records. Never given to another object by the
        world's own storage; a file has its place for an id."""
        return f"{self.backend}/{self.key}" if self.backend else self.key


class World:
    """The world stored in the folder `root`, created there on first opening.

    `top_level` and `attached` are backends by name, given by the code that opens the world; an open world has
    no operation that brings in more. A name is a part of the ids of the objects, so it stays the same. What a
    backend of `top_level` contains outermost are objects of the top level. When two storages have an object of
    the same name there, it is the world's own that counts, then that of the backend given first; the other is
    not in the world as long as that lasts. What a backend of `attached` contains outermost are the components of
    one object, which the initial state names (`InitialState.attach`), and which is remembered.

    `clock()` reads the clock of the world: the seconds since the epoch, as `time.time()` gives them.

    `model` is its model, with the quota that limits it, for the code outside; the world itself does not use it.

    `send(number, value)` is given what programs send out of the world, one value after another in the order they
    were registered. Its return says that the value was taken. One it raises for is kept and handed over
    again, before any later one, with the next execution or `begin`; so is one that a crash kept from being
    noted as taken, and the number, given to no other value, tells that it is the same. While it is called
    the world is not held: it can have an event occur. Without `send` the values are kept until a world opened
    with it begins. Only one opening of a world at a time may have it.

    `go_on(execution)` is given each `UnfinishedExecution` whose program declared that it goes on, once all that the same
    event, `begin` or step causes has been executed. Its return says that it was taken; what goes on for long does
    so in a thread of the code outside. While it is called the world is not held. One it raises for is logged and
    stays unfinished. That one, and one that a crash kept from being noted as taken, is handed over again when a
    world opened with `go_on` begins, so an execution can be handed over twice: its number tells that it is
    the same. One that was taken and has not ended when the world is closed is not handed over again: `unfinished`
    gives it, the same as before, and the code outside goes on with it or ends it. Only one opening of a world at a
    time may have `go_on`.

    What begins with an underscore changes the world or serves an execution. It is for this package alone.
    """

    TOP_LEVEL = "/"  # the top level as a current location written in a content; an object is written as its id

    def __init__(self, root: Path | str, *, clock: Callable[[], float], top_level: Mapping[str, Backend] | None = None,
                 attached: Mapping[str, Backend] | None = None, send: Callable[[int, Any], Any] | None = None,
                 go_on: Callable[[UnfinishedExecution], Any] | None = None, model: Model | None = None) -> None:
        folder = Path(os.path.realpath(root))
        self._id = os.path.normcase(folder)
        self._top_level, inside = dict(top_level or {}), dict(attached or {})
        self._outside = self._top_level | inside
        for name in self._outside:
            _check_name(name)
        if len({id(backend) for backend in self._outside.values()}) != len(self._top_level) + len(inside):
            raise Refused("one backend, and one name of a backend, stands for one place")
        self._places: dict[WorldObject, str] | None = None  # which backend gives the components, once that is settled
        self._clock = clock
        self.model = model
        self._send, self._sending, self._sending_lock = send, False, threading.RLock()
        self._go_on, self._handing_over, self._handing_over_lock = go_on, set(), threading.RLock()
        folder.mkdir(parents=True, exist_ok=True)
        self._undo = folder / "undo"
        self._own = WorldStore(folder / "world.db")
        try:
            for obj, name in self._given().items():
                if name not in inside:
                    raise Refused(f"the components of an object are stored in {name!r}, which is not attached")
            with self._own.transaction():  # undoes what a crash cut short
                self._begin_change()
                self._rollback()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self._own.close()

    def __enter__(self) -> World:
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    # Changes.

    def begin(self) -> None:
        """The world begins: the program that an initial object names under `startup` is executed, one object after
        another. A world begins once, so in one that has begun this does nothing, except for the startups that a
        crash kept from being executed. A startup that fails is logged and changes nothing. What was still to be
        sent out of the world is sent first, and the executions that go on and were not taken are handed over last."""
        self._send_out()
        if not self._own.begun():
            with self._changing():
                if not self._own.begun():  # nor has another opening of it begun it meanwhile
                    self._own.begin_world([(WorldObject(self._id, name, key).id, program)
                                           for name, backend in self._backends() for key, program in backend.startups()])
        for id, program in self._own.startups_left():
            def take(id: str = id) -> None:
                if not self._own.take_startup(id):
                    raise _NotAwaited

            self._awaken(Startup(), [(self._named(id), program, take)], {}, once=True)
        self._hand_over([number for number, _, handed_over, _ in self._own.unfinished() if not handed_over])

    def begun(self) -> bool:
        """Whether the world has begun."""
        return self._own.begun()

    def time(self) -> float:
        """The time the clock of the world shows now, in seconds since the epoch."""
        time = self._clock()
        check_time(time)
        return time

    def event_occurred(self, event: str, value: Any = None, *, location: WorldObject | None = NOT_GIVEN) -> Occurred:
        """An event occurred: every program that waits for it is executed with `{"event": event, "value": value}`.
        This is the only way from outside to have a program executed. Returns what became of the event; raises
        `WorldError` for one that cannot occur in this world at all.

        `event` is one of `EVENTS`, `value` what comes with it. A clock event is given none: the world looks at its
        clock, the time it shows is the value, and every wait for that time or an earlier one is reached. A signal,
        and nothing else, has the `location` it arrived at, and reaches the objects whose current location that is.

        An external event enters the world at one object, and without one it is refused. The programs of that object
        that wait for it are executed first, together as one change. Only they are given `value`. If one of them
        fails, or none waits, the event has not entered, nothing is changed and no other object is reached. Else what
        such a program returned is the value that the programs of the other objects are executed with; they
        are not if it returned None, which says that nothing happened that concerns others.

        Which programs those are is settled at once, for all of them. They are then executed one after another, in
        the order their objects were created, each as a change of its own: a later one finds what the earlier ones
        did, and one that fails is logged, changes nothing and keeps no other from being executed. One whose object
        was removed or has cancelled the wait before its turn is left out. What begins to wait meanwhile waits for
        the next event. A wait for a clock event is over with the execution, whether or not that failed.
        """
        check_event(event)
        if event == CLOCK_EVENT and value is not None:
            raise Refused("the time of a clock event is what the clock of the world shows; none is given")
        if (location is NOT_GIVEN) == (event == SIGNAL):
            raise Refused("a signal, and no other event, has a location it arrived at")
        if not self._own.begun():
            raise Refused("this world has not begun")
        if event == CLOCK_EVENT:
            value = self.time()
        arguments = {"event": event, "value": copied(value)}
        entrance = None
        if event == EXTERNAL_EVENT:
            entrance = self._entrance()
            if entrance is None:
                raise Refused(f"no object of this world is the one that an {EXTERNAL_EVENT} enters at")
            self._entry(entrance)  # it exists
        with self._own.reading():
            if event == SIGNAL and location is not None:
                self._entry(location)  # it exists
            awaited = [(obj, wait["program"], partial(self._take, obj, wait)) for obj, wait in self._waiting()
                       if wait["event"] == event and (event != CLOCK_EVENT or wait["time"] <= value)
                       and (event != SIGNAL or self.location(obj) == location)]
        executed: list[Execution] = []
        given = [arguments]
        if entrance is not None:
            entering = [one for one in awaited if one[0] == entrance]
            awaited = [one for one in awaited if one[0] != entrance]
            executed, reason = self._awaken(Event(event), entering, arguments) if entering else ([], "no program waits for it")
            if reason is not None:
                return Occurred(False, reason)
            given = [arguments | {"value": first.result} for first in executed
                     if not isinstance(first.cause, Call) and first.result is not None]
        for arguments in given:
            for one in awaited:
                executed += self._awaken(Event(event), [one], arguments, once=event == CLOCK_EVENT)[0]
        self._hand_over([execution.number for execution in executed if execution.ended is None])
        return Occurred(True, None, tuple(execution.number for execution in executed))

    def _take(self, obj: WorldObject, wait: dict[str, Any]) -> None:
        """What an object waited for occurred."""
        try:
            waits = self._waits(obj)
        except NoSuchObject:
            raise _NotAwaited from None
        if wait not in waits:
            raise _NotAwaited
        if wait["event"] == CLOCK_EVENT:
            self._set_waits(obj, [other for other in waits if other != wait])

    def _awaken(self, cause: Cause, programs: list[_Awaited], arguments: Mapping[str, Any], *,
                once: bool = False) -> tuple[list[Execution], str | None]:
        """Execute programs for a startup or an event, as one change. If what they are executed for happens only
        `once`, it has also happened when they fail. Returns the executions, or why there are none."""
        try:
            return self._execute_programs(cause, programs, arguments), None
        except _NotAwaited:
            return [], "no program waits for it"
        except WorldError as err:
            reason = " ".join(str(err).split())
            _LOG.warning("%s: %s was not executed: %s", cause, ", ".join(repr(program) for _, program, _ in programs), reason)
            if once:
                try:
                    with self._changing():
                        for _, _, take in programs:
                            take()
                except _NotAwaited:
                    pass
            return [], reason

    def _execute_programs(self, cause: Cause, programs: list[_Awaited], arguments: Mapping[str, Any]) -> list[Execution]:
        """Execute programs of objects one after another as one change, and return every execution of it. Only
        `begin` and `event_occurred` lead here. Raises `_NotAwaited` if none of the programs is awaited any more.

        `permissions` is about objects that call, so it does not apply here; it does to every call this causes.
        Raises `WorldError` when a program on the way fails or something is refused. Whatever is raised, the
        world is as it was and nothing is recorded.
        """
        with self._executing() as tree:
            for obj, program, take in programs:
                try:
                    take()
                except _NotAwaited:
                    continue
                tree.execute(cause, obj, program, arguments)
            if not tree.executions:
                raise _NotAwaited
        self._send_out()
        return tree.executions

    @contextmanager
    def _executing(self, inside: int = 0) -> Iterator[ExecutionTree]:
        """One change of the world by executions, which are recorded with it."""
        tree = ExecutionTree(self, 0)
        try:
            with self._changing():
                if not self._own.begun():
                    raise Refused("this world has not begun")
                tree = ExecutionTree(self, self._own.last_execution() + 1, inside)
                yield tree
                for execution in tree.executions:
                    caller = execution.caller
                    self._own.record(execution.number, execution.object.id, execution.program,
                                     None if caller is None else caller.id, execution.time, execution.recorded())
                for number, value in tree.unfinished.items():
                    self._own.keep_unfinished(number, value)
                self._own.keep_outgoing(tree.outgoing)
        except Stopped as stopped:
            _LOG.info("no effect: %s", tree.failure)
            raise tree.failure from stopped.__cause__
        except WorldError as err:
            _LOG.info("no effect: %s", err)
            raise
        finally:
            tree.stop(Refused("the execution is over"))

    # Executions that go on.

    def unfinished(self) -> list[UnfinishedExecution]:
        """The executions that go on and have not ended, in the order they began. An execution is not bound to an opening of
        the world: each of these can do all that the one handed over at first could. Asked before `begin`, those with
        `handed_over` are the ones that were taken in an earlier opening of the world: nobody is given them again."""
        return [self._unfinished(*row) for row in self._own.unfinished()]

    def _unfinished(self, number: int, value: str, handed_over: bool, record: str) -> UnfinishedExecution:
        return UnfinishedExecution(self, Execution.from_text(number, record, self._named), outgoing_value(value), handed_over)

    def _going_on(self, number: int) -> Execution:
        for *_, record in self._own.unfinished(number):
            return Execution.from_text(number, record, self._named)
        raise Refused("the execution has ended")

    def _step(self, number: int, do: Callable[[Own], Any], *, changes: bool) -> Any:
        """One step of an execution that goes on: a change of its own if it `changes` something, and else a reading."""
        if not changes:
            with self._own.reading():
                return self._stepped(ExecutionTree(self, 0), number, do)
        with self._executing(inside=1) as tree:
            result = self._stepped(tree, number, do)
        self._send_out()
        self._hand_over(list(tree.unfinished))
        return result

    def _stepped(self, tree: ExecutionTree, number: int, do: Callable[[Own], Any]) -> Any:
        execution = self._going_on(number)
        self._entry(execution.object)  # it exists
        before = len(execution.changed)
        try:
            result = do(native_own(self, execution.object)(tree, execution))
        except Stopped as stopped:
            raise tree.failure from stopped.__cause__
        for changed in execution.changed[before:]:
            self._own.record_changed(number, changed.how, changed.object.id, changed.path)
        return result

    def _end(self, number: int, result: Any) -> None:
        with self._executing():
            execution = self._going_on(number)
            if result is not NOT_GIVEN:
                execution.result = shortened(copied(result))
            execution.ended = self.time()
            self._own.record_again(number, execution.text())
            self._own.forget_unfinished(number)

    def _hand_over(self, numbers: list[int]) -> None:
        """Give the code outside executions that go on, each once unless it is not taken."""
        if self._go_on is None:
            return
        for number in numbers:
            with self._handing_over_lock:
                found = [row for row in self._own.unfinished(number) if not row[2]]
                if not found or number in self._handing_over:
                    continue
                self._handing_over.add(number)
            try:
                self._go_on(self._unfinished(*found[0]))
                self._own.note_handed_over(number)
            except Exception:
                _LOG.exception("execution %d is unfinished, and nobody took it", number)
            finally:
                self._handing_over.discard(number)

    def _send_out(self) -> None:
        """Hand over what is to be sent out of the world. Whoever does it already, a thread or a call further
        out, also hands over what is registered meanwhile."""
        if self._send is None:
            return
        with self._sending_lock:
            if self._sending:
                return
            self._sending = True
        try:
            while True:
                with self._sending_lock:  # or a value registered now would be left by both
                    following = self._own.next_outgoing()
                    if following is None:
                        self._sending = False
                        return
                number, text = following
                self._send(number, outgoing_value(text))
                self._own.forget_outgoing(number)
        except BaseException as err:
            self._sending = False
            if not isinstance(err, Exception):
                raise
            _LOG.exception("what is to be sent out of the world waits for the next time")

    @contextmanager
    def initial_state(self) -> Iterator[InitialState]:
        """Only for the state a world begins with: what is done with the `InitialState` is done without an
        execution. Refused once this world has begun. The state is there when the block ends, or none of it if
        the block raises."""
        with self._changing():
            if self._own.begun():
                raise Refused("this world has begun: it changes only by the execution of programs")
            state = InitialState(self)
            try:
                yield state
            finally:
                state._over = True

    @contextmanager
    def _changing(self) -> Iterator[None]:
        """One change of the world as a whole, over all its storage: committed at the end, or undone."""
        with self._own.transaction():
            try:
                self._begin_change()
                yield
                self._own.commit()  # decides: before it everything is undone, after it nothing is
            except BaseException:
                self._rollback()
                raise
            for backend in self._outside.values():
                backend.commit()

    def _begin_change(self) -> None:
        number = self._own.changes() + 1
        for name, backend in self._outside.items():
            backend.begin(self._undo / name.encode("utf-8", "surrogatepass").hex(), number)

    def _rollback(self) -> None:
        for name, backend in self._outside.items():
            try:
                backend.rollback()
            except Exception:  # the next change begins with undoing it
                _LOG.exception("%r is not yet as it was", name)

    def _create(self, container: WorldObject | None, name: str, content: Mapping[str, Any],
                stored_in: str | None = None) -> WorldObject:
        _check_name(name)
        if not isinstance(content, Mapping):
            raise Refused("the content of an object is named fields")
        if content.get("location") is not None:
            raise Refused("the current location of a new object is its container")
        if content.get("waits") is not None:
            raise Refused("a new object waits for nothing: only its own programs make it wait for an event")
        if not isinstance(content.get("startup"), (str, type(None))):
            raise Refused("the field 'startup' is the name of a program")
        if container is not None:
            backend, key = self._container_key(container)
            return WorldObject(self._id, backend, self._backend(backend).create(key, name, content))
        if self._at_top_level(name) is not None:
            raise Refused(f"the name {name!r} is taken")
        if not is_text(name):
            raise Refused(f"the name {name!r} is not valid text")
        reasons = []
        for backend, storage in self._top_level_storages():  # it is stored by the first that can hold it
            if stored_in not in (None, backend):
                continue
            try:
                return WorldObject(self._id, backend, storage.create(storage.top, name, content))
            except Refused as err:
                reasons.append(str(err))
        raise Refused("; ".join(reasons))

    def _change(self, obj: WorldObject, content: Mapping[str, Any]) -> None:
        if not isinstance(content, Mapping):
            raise Refused("the content of an object is named fields")
        self._entry(obj)
        backend = self._backend(obj.backend)
        if content.get("location") != backend.location(obj.key):
            raise Refused("the current location changes only by a move; keep the field 'location' as it is")
        waits = backend.waits(obj.key)
        if content.get("waits") != waits:
            raise Refused("what an object waits for changes only by its `wait` and `cancel_wait`; "
                          "keep the field 'waits' as it is")
        backend.change(obj.key, content if waits is None else {**content, "waits": waits})

    def _wait(self, obj: WorldObject, wait: dict[str, Any]) -> bool:
        """Have an object wait for an event. False if it already does."""
        self._program(obj, wait["program"])  # it has one
        waits = self._waits(obj)
        if wait in waits:
            return False
        self._set_waits(obj, [*waits, wait])
        return True

    def _cancel_wait(self, obj: WorldObject, wait: dict[str, Any]) -> None:
        waits = self._waits(obj)
        if wait not in waits:
            raise Refused(f"{self.path(obj)!r} does not wait for {wait!r}")
        self._set_waits(obj, [other for other in waits if other != wait])

    def _set_waits(self, obj: WorldObject, waits: list[dict[str, Any]]) -> None:
        content = self.content(obj)
        content.pop("waits", None)
        self._backend(obj.backend).change(obj.key, content | {"waits": waits} if waits else content)

    def _move(self, obj: WorldObject, step: str) -> bool:
        """Move an object by one step: `..` or the name of an adjacent object. False if it is at the top level
        and stays there."""
        here = self.location(obj)
        if step == "..":
            if here is None:
                return False
            there = self.container(here)
        else:
            found = self._component(here, step)
            if found is None:
                raise NoSuchObject(f"{self.path(here)!r} contains no {step!r}")
            there = self._followed(found)
        content = self.content(obj)
        content.pop("location", None)
        if there != self.container(obj):
            content["location"] = self.TOP_LEVEL if there is None else there.id
        self._backend(obj.backend).change(obj.key, content)
        return True

    def _remove(self, obj: WorldObject) -> None:
        self._entry(obj)
        for place, name in self._given().items():
            here: WorldObject | None = place
            while here is not None:
                if here == obj:
                    raise Refused(f"{self.path(obj)!r} stays: the components of {self.path(place)!r} are stored in {name!r}")
                here = self.container(here)
        self._backend(obj.backend).remove(obj.key)

    # Reading.

    def container(self, obj: WorldObject) -> WorldObject | None:
        """The object that contains this one."""
        return self._entry(obj)[0]

    def components(self, container: WorldObject | None = None) -> Iterator[tuple[str, WorldObject]]:
        """The name of each object a container contains, and the object, read as they are asked for."""
        if container is not None:
            backend, key = self._container_key(container)
            return ((name, WorldObject(self._id, backend, found)) for name, found in self._backend(backend).components(key))
        return ((name, WorldObject(self._id, backend, found)) for backend, storage in self._top_level_storages()
                for name, found in storage.components(storage.top) if self._at_top_level(name, before=backend) is None)

    def location(self, obj: WorldObject) -> WorldObject | None:
        """The current location of an object. One that is gone counts as not written: it is the container."""
        container = self.container(obj)
        written = self._backend(obj.backend).location(obj.key)
        if written is None:
            return container
        if written == self.TOP_LEVEL:
            return None
        try:
            return self._pointed(written)
        except NoSuchObject:
            return container

    def adjacent_objects(self, obj: WorldObject) -> Iterator[tuple[str, WorldObject]]:
        """The objects that the current location of an object contains, as `components` gives them."""
        return self.components(self.location(obj))

    def distance(self, start: WorldObject | None, goal: WorldObject | None) -> int | None:
        """The least number of steps from one location to another; None if no steps lead there.

        A shortest way goes along the tree between the start, the goal and the two ends of links, so it is
        searched among these and what contains them. No other object is read.
        """
        with self._own.reading():
            return self._distance(start, goal)

    def _distance(self, start: WorldObject | None, goal: WorldObject | None) -> int | None:
        links = {WorldObject(self._id, name, key)
                 for name, backend in self._backends() for key in backend.links()}
        ways: defaultdict[WorldObject | None, list[WorldObject | None]] = defaultdict(list)
        known: set[WorldObject | None] = {None}

        def include(obj: WorldObject | None) -> None:
            while obj not in known:
                container = self.container(obj)
                known.add(obj)
                ways[obj].append(container)
                if obj not in links:  # a step to a link leads to what it points to
                    ways[container].append(obj)
                obj = container

        include(start)
        include(goal)
        for link in links:
            try:
                container, target = self.container(link), self._followed(link)
            except WorldError:
                continue  # no step leads through it
            include(container)
            include(target)
            ways[container].append(target)

        steps, ahead = {start: 0}, deque([start])
        while ahead:
            here = ahead.popleft()
            if here == goal:
                return steps[here]
            for there in ways[here]:
                if there not in steps:
                    steps[there] = steps[here] + 1
                    ahead.append(there)
        return None

    def earliest_awaited_time(self) -> float | None:
        """The earliest time that an object waits for the clock to reach; None if none waits for the clock."""
        with self._own.reading():
            return min((wait["time"] for _, wait in self._waiting() if wait["event"] == CLOCK_EVENT), default=None)

    def _waiting(self) -> Iterator[tuple[WorldObject, dict[str, Any]]]:
        """Every wait of every object."""
        for name, backend in self._backends():
            for key in backend.waiting():
                obj = WorldObject(self._id, name, key)
                try:
                    waits = self._waits(obj)
                except NoSuchObject:  # another object of the top level has its name
                    continue
                for wait in waits:
                    yield obj, wait

    def _waits(self, obj: WorldObject) -> list[dict[str, Any]]:
        self._entry(obj)
        return self._backend(obj.backend).waits(obj.key) or []

    def content(self, obj: WorldObject) -> dict[str, Any]:
        """The content of an object: named fields, those that its storage keeps."""
        self._entry(obj)
        return self._backend(obj.backend).content(obj.key)

    def programs(self, obj: WorldObject, *, parameters: bool = False) -> list[str] | dict[str, dict[str, Any] | None]:
        """The names of the programs of an object, and nothing else of its content. With `parameters`, for each name what
        the program takes: `{"required": bool, "about": text}` by the name of the argument, or None if nothing says it."""
        found = {name: program for name, program in self._stretches(obj).items() if not _why_not_a_program(program)}
        if not parameters:
            return list(found)
        said = self._backend(obj.backend).parameters(obj.key)
        return {name: said_to_take(getattr(program, "parameters", None) if callable(program) else said.get(name))
                for name, program in found.items()}

    def executions(self, after: int = 0, *, before: int | None = None, object: WorldObject | None = None,
                   program: str | None = None, since: float | None = None, caller: WorldObject | None = NOT_GIVEN,
                   limit: int | None = None, latest_first: bool = False) -> Iterator[Execution]:
        """The record of every execution with a higher number than `after`, and a lower one than `before`, in the order
        they began or, with `latest_first`, the other way round; at most `limit`. What else is given leaves out the
        others: `object` whose program it was, `program` the name of it, `since` the time of the world then or an
        earlier one, `caller` the object that called it, None for those that none called. An object can be asked
        about after it is gone. Records are read as they are asked for, and of an object, a program or a
        caller without reading those of others."""
        found = self._records(after, before=before, object=object, program=program, since=since, caller=caller, limit=limit,
                              latest_first=latest_first)

        def whole(record: Execution) -> Execution:
            later = [Changed(how, self._named(id), path) for how, id, path in self._own.changed_later(record.number)]
            if later:
                record.changed = list(dict.fromkeys(record.changed + later))
            return record

        return map(whole, found)

    def _records(self, after: int, *, before: int | None, object: WorldObject | None, program: str | None, since: float | None,
                 caller: WorldObject | None, limit: int | None, latest_first: bool) -> Iterator[Execution]:
        """The same without what an execution changed after its program returned."""
        if limit is not None and (type(limit) is not int or limit < 0):
            raise Refused(f"a limit is a number of records, not {limit!r}")
        asked: dict[str, Any] = {}
        if object is not None:
            asked["object"] = self._of_this_world(object).id
        if program is not None:
            asked["program"] = program
        if since is not None:
            check_time(since)
            asked["since"] = since
        if caller is not NOT_GIVEN:
            asked["caller"] = None if caller is None else self._of_this_world(caller).id

        def listing(after: int, before: int | None, left: float) -> Iterator[Execution]:
            while left and (page := self._own.executions(after, before, min(left, WorldStore.PAGE), latest_first, **asked)):
                left -= len(page)
                for number, text in page:
                    yield Execution.from_text(number, text, self._named)
                after, before = (after, number) if latest_first else (number, before)

        return listing(after, before, math.inf if limit is None else limit)

    def resolve(self, path: str, start: WorldObject | None = None) -> WorldObject | None:
        """The object a path names. A path that begins with `/` goes from the top level, any other from
        `start`. `..` at the top level stays there. None: the path names the top level itself."""
        if not isinstance(path, str) or not path:
            raise Refused("a path is text and is not empty")
        here = None if path.startswith("/") else start
        if here is not None:
            self._entry(here)
        for step in path.split("/"):
            if step in ("", "."):
                continue
            if step == "..":
                here = None if here is None else self.container(here)
                continue
            found = self._component(here, step)
            if found is None:
                raise NoSuchObject(f"no object {path!r}: {self.path(here)!r} contains no {step!r}")
            here = found
        return here

    def path(self, obj: WorldObject | None, start: WorldObject | None = None) -> str:
        """The path of an object from the top level, or from the object `start`."""
        steps = self._steps(obj)
        if start is None:
            return "/" + "/".join(steps)
        origin = self._steps(start)
        shared = 0
        while shared < min(len(steps), len(origin)) and steps[shared] == origin[shared]:
            shared += 1
        return "/".join([".."] * (len(origin) - shared) + steps[shared:]) or "."

    def _stretches(self, obj: WorldObject) -> Mapping[str, Any]:
        self._entry(obj)
        return self._backend(obj.backend).programs(obj.key)

    def _program(self, obj: WorldObject, name: str) -> Any:
        """A program of an object: its source, or a function that comes with its storage."""
        found = self._stretches(obj)
        if not isinstance(name, str) or name not in found:
            raise NoSuchProgram(f"{self.path(obj)!r} has no program {name!r}")
        if reason := _why_not_a_program(found[name]):
            raise NoSuchProgram(f"{name!r} of {self.path(obj)!r} is not a program: {reason}")
        return found[name]

    def _permissions(self, obj: WorldObject) -> Any:
        self._entry(obj)
        return self._backend(obj.backend).permissions(obj.key)

    def _named(self, id: str) -> WorldObject:
        backend, attached, key = id.partition("/")
        return WorldObject(self._id, backend, key) if attached else WorldObject(self._id, "", id)

    def _pointed(self, id: Any) -> WorldObject:
        """The object with an id that a content holds, where anything can be written."""
        try:
            if isinstance(id, str):
                obj = self._named(id)
                # A storage may read a key in more than one spelling; an object has one.
                if obj.id == id and self.resolve(self.path(obj)) == obj:
                    return obj
        except (ValueError, OverflowError):  # not a key of the storage, or `WorldError`: not there
            pass
        raise NoSuchObject(f"there is no object with the id {id!r}")

    def _followed(self, obj: WorldObject) -> WorldObject:
        """What a link points to in the end; an object that is not a link is itself."""
        passed = set()
        while (pointed := self._backend(obj.backend).link(obj.key)) is not None:
            if obj in passed:
                raise Refused(f"the link {self.path(obj)!r} leads back to itself")
            passed.add(obj)
            obj = self._pointed(pointed)
        return obj

    # One tree over the world's own storage and the backends.

    def _given(self) -> dict[WorldObject, str]:
        """The objects whose components a backend gives, and the name of the backend."""
        if self._places is not None:
            return self._places
        settled = self._own.begun()  # asked first: another opening of the world may begin it now
        found = {self._named(id): name for id, name in self._own.attached()}
        if settled:
            self._places = found
        return found

    def _place(self, name: str) -> WorldObject | None:
        """What contains the outermost objects of a storage of this world."""
        if name == "" or name in self._top_level:
            return None
        for obj, backend in self._given().items():
            if backend == name:
                return obj
        raise NoSuchObject(f"no object has its components in {name!r}")

    def _backend(self, name: str) -> Backend:
        self._place(name)  # it has one
        return self._outside[name] if name else self._own

    def _top_level_storages(self) -> Iterator[tuple[str, Backend]]:
        return chain([("", self._own)], self._top_level.items())

    def _backends(self) -> Iterator[tuple[str, Backend]]:
        return chain(self._top_level_storages(), [(name, self._outside[name]) for name in self._given().values()])

    def _container_key(self, container: WorldObject) -> tuple[str, str]:
        """The name of the backend that stores the components of an object, and the key of their container there."""
        self._entry(container)
        given = self._given().get(container)
        return (container.backend, container.key) if given is None else (given, self._outside[given].top)

    def _component(self, container: WorldObject | None, name: str) -> WorldObject | None:
        _check_name(name)
        if container is None:
            return self._at_top_level(name)
        backend, key = self._container_key(container)
        found = self._backend(backend).component(key, name)
        return None if found is None else WorldObject(self._id, backend, found)

    def _at_top_level(self, name: str, before: str | None = None) -> WorldObject | None:
        """The object of the top level with a name, from the first storage that has one; with `before`, only
        from the storages that come before that one."""
        refused = None
        for backend, storage in self._top_level_storages():
            if backend == before:
                return None
            try:
                found = storage.component(storage.top, name)
            except Refused as err:  # there is something, but it is no object, and hides none
                refused = err
                continue
            if found is not None:
                return WorldObject(self._id, backend, found)
        if refused is not None:
            raise refused
        return None

    def _entrance(self) -> WorldObject | None:
        found = self._own.entrance()
        return None if found is None else self._named(found)

    def _sends(self, obj: WorldObject) -> bool:
        """Whether the programs that come with the storage of an object can send out of the world."""
        entrance, here = self._entrance(), obj
        while here is not None and here != entrance:
            here = self.container(here)
        return here is not None

    def _of_this_world(self, obj: WorldObject) -> WorldObject:
        if not isinstance(obj, WorldObject):
            raise TypeError(f"not an object of a world: {obj!r}")
        if obj.world != self._id:
            raise Refused("the object belongs to another world")
        return obj

    def _entry(self, obj: WorldObject) -> tuple[WorldObject | None, str]:
        """The container and the name of an object that exists in this world."""
        backend = self._backend(self._of_this_world(obj).backend)
        found = None if obj.key == backend.top else backend.entry(obj.key)
        if found is None:
            raise NoSuchObject("the object is gone")
        key, name = found
        place = self._place(obj.backend)
        if place is not None:
            self._entry(place)
        container = place if key == backend.top else WorldObject(self._id, obj.backend, key)
        if container is None and self._at_top_level(name, before=obj.backend) is not None:
            raise NoSuchObject(f"another object is named {name!r} at the top level")
        return container, name

    def _steps(self, obj: WorldObject | None) -> list[str]:
        steps: list[str] = []
        while obj is not None:
            obj, name = self._entry(obj)
            steps.append(name)
        steps.reverse()
        return steps


def _why_not_a_program(found: Any) -> str:
    return "" if callable(found) else source_error(found, PARAMETERS)


def _check_name(name: str) -> None:
    if not isinstance(name, str) or name in ("", ".", "..") or "/" in name:
        raise Refused(f"{name!r} cannot name an object: a name is text without '/', and not '.' or '..'")


class InitialState:
    """What a world is given before it begins (`World.initial_state`)."""

    def __init__(self, world: World) -> None:
        self._world = world
        self._over = False

    def _changing(self) -> World:
        if self._over:
            raise Refused("the initial state is complete")
        return self._world

    def create(self, container: WorldObject | None, name: str, content: Mapping[str, Any] | None = None, *,
               stored_in: str | None = None) -> WorldObject:
        """Create an object. One of the top level can be `stored_in` a backend of `top_level`, by its name, and with
        it all that is ever created in the object."""
        world = self._changing()
        if stored_in is not None and (container is not None or stored_in not in world._top_level):
            raise Refused(f"no storage of the top level is named {stored_in!r}")
        return world._create(container, name, {} if content is None else content, stored_in)

    def attach(self, obj: WorldObject, backend: str) -> None:
        """From now on the components of an object are those that a backend gives, one of `attached` by its name:
        what the backend contains outermost. What is created in the object is stored there. The object itself stays
        where it is stored, and stays in the world."""
        world = self._changing()
        given = world._given()
        if backend not in world._outside or backend in world._top_level:
            raise Refused(f"nothing is attached as {backend!r}")
        if backend in given.values():
            raise Refused(f"{backend!r} already gives the components of an object")
        if obj in given or next(iter(world.components(world._of_this_world(obj))), None) is not None:
            raise Refused(f"{world.path(obj)!r} already has components")
        world._own.attach(obj.id, backend)

    def external_events_enter_at(self, obj: WorldObject) -> None:
        """Name the object at which external events enter the world, and from which something is sent out."""
        world = self._changing()
        world._entry(obj)
        if world._entrance() not in (None, obj):
            raise Refused("external events already enter at another object")
        world._own.set_entrance(obj.id)


def open_world(identity, *, clock: Callable[[], float], top_level: Mapping[str, Backend] | None = None,
               attached: Mapping[str, Backend] | None = None, send: Callable[[int, Any], Any] | None = None,
               go_on: Callable[[UnfinishedExecution], Any] | None = None, model: Model | None = None) -> World:
    """The world of one agent, kept in its identity's folder. What is in the agent's own work directory are objects
    of its top level, after those of `top_level`; the rest is as for `World`."""
    files = {"workspace": WorkDirectory(identity.workspace_dir())}
    return World(identity.directory / "world", clock=clock, top_level=dict(top_level or {}) | files, attached=attached,
                 send=send, go_on=go_on, model=model)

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
least number of steps from the one to the other (`distances`).

Every object emits a signal, from its current location. What it carries is which object it is of. Its strength is determined by the
world when the object is created, and nothing changes it; it is received the weaker the farther away. How the two are computed is
in `signals` alone and can be replaced. That a signal arrives at the current location of an object is an event the object can wait for;
when it does the world finds itself, with each change (`arrivals`). Nobody outside can say that one arrived.

A world belongs to one agent and one folder on disk. Two worlds share nothing: there is no list of
worlds, and an object of one is refused by the other.

Objects can be stored elsewhere than in the world's own storage, by a backend. It gives objects of the top level,
next to those of the world's own storage, or all components of one object, which may itself be one that a
backend gives. The rules are the same for all of them: what an object may be created with, what it can wait for, that it moves, points to another
object, contains some and is removed does not depend on where it is stored.

A world is given its initial objects, `World.initial_state`, and then begins, `World.begin`: each of them
whose content names a program under `startup` has it executed. From then on a program is executed for two
reasons only. A program that is being executed calls it, or an event its object waits for occurs. But for signals every event
comes in through `World.event_occurred`; the world looks for none by itself.

In a storage that is `shared` others create and remove objects too, as commands do in the work directory. The world sees such an object when it
looks there, which it does before every event and every step while an object waits for signals; for the world it is created then.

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
takes effect together with what it causes by calls, or not at all, whatever becomes of the others. One that fails has a record too, with the
reason; only that an object waited for a time is over also then, and this is what the execution that failed has changed. One for a time that comes again at an interval
has none if it had nothing to change (`World._has_nothing_to_change`). Of a call that fails nothing takes effect,
and the program that made it can go on; on the disk there is all of such a change or nothing. An execution can also go on after that, in
further changes that each take effect by themselves, until it is ended (`programs`).

In every signature below, `None` in place of an object means the top level.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
import os
import queue
import sqlite3
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from functools import partial
from itertools import chain, islice
from pathlib import Path
from typing import Any

from harness_agent.world import signals, upgrade
from harness_agent.world.arrivals import Arrival, Changes, Creation, arrivals, written
from harness_agent.world.backends import (NO_OBJECT, NO_PROGRAM, NOT_GIVEN, Backend, Failed, Held, NoSuchObject, NoSuchProgram, OtherFormat, Refused, WorkDirectory,
                                          WorldError, WorldStore, is_text)
from harness_agent.world.distances import Distances, LinkWays, Surroundings
from harness_agent.world.events import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Call, Cause, Event, Occurred, Startup, check_event, check_time, next_time
from harness_agent.world.parameters import said_to_take
from harness_agent.world.kept import KeptFields, steps
from harness_agent.world.model import Model
from harness_agent.world.programs import (KEPT_BYTES, KEPT_FILES, PARAMETERS, Changed, Execution, ExecutionTree, FileChange, Own, Stopped, UnfinishedExecution, copied,
                                          native_own, outgoing_text, outgoing_value, shortened)
from harness_agent.world.sandbox import source_error

_LOG = logging.getLogger(__name__)
ARRIVALS = 256  # programs executed for signals before the code outside goes on; the others are left for the next event
READERS = 1  # connections that stay open for `World.committed` while nobody reads. CHOICE, REPLACEABLE: more save only the time to open them for who reads at the same time
CLOSING = 10.0  # seconds that closing waits for whoever reads
TOGETHER = 20_000  # signals given to one execution: what one value can hold (`programs.VALUE_SIZE`). For more there is another execution


class _NotAwaited(Exception):
    """What a program was to be executed for is no longer waited for."""


@dataclass
class _Held:
    """What arrives by the change of an external event for objects that also wait for that event, and does so `together`. It is held back
    until their programs are executed for the event."""

    awaited: set[tuple[str, str]]  # the ids of these objects, each with the program
    arrived: list[tuple[int, str, dict[str, Any], list[Any]]] = field(default_factory=list)  # as they are kept


@dataclass(frozen=True)
class _Savepoint:
    """How the world was in the middle of a change: what was noted of the change, the strengths that were not kept yet, and the savepoint of
    each storage."""

    changes: Changes
    computed: dict[str, tuple[float, float | None]]
    storages: list[tuple[Backend, Any]]


# A program to execute for a startup or an event: its object, its name, and what is called first as part of the same
# change: it raises `_NotAwaited`, changing nothing, when there is nothing to execute any more, and else says whether it
# changed the content of the object, which the execution has done then.
_Awaited = tuple["WorldObject", str, Callable[[], bool | None]]


@dataclass
class _Begun:
    """A program that began to be executed for a startup or an event, and whether it was the one that failed."""

    program: _Awaited
    failed: bool = False


@dataclass(frozen=True)
class WorldObject:
    """Names one object of one world. Holds no content; ask the world."""

    world: str
    backend: str  # the name of the backend that stores it; "" for the world's own storage
    key: str

    @property
    def id(self) -> str:
        """Names the object within its world, in contents and records. Never given to another object. The id of a file tells its place, and
        if there was another object there before, which of them it is."""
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
        self._clock, self.model = clock, model
        self._send, self._sending, self._sending_lock = send, False, threading.RLock()
        self._go_on, self._handing_over, self._handing_over_lock = go_on, set(), threading.RLock()
        # By the number of an execution that goes on and waits for the end of what it calls: what is said of that, `(number, ended, result)`, with a `Failed` as the result if it
        # ended in failure.
        self._awaited: dict[int, queue.SimpleQueue[tuple[int, bool, Any]]] = {}
        self._know_nothing()
        self._committing = threading.RLock()  # held while a change is committed in one storage after another
        self._readers: list[_Reader] = []  # that nobody reads with now
        self._read_with, self._readers_changed, self._closed = 0, threading.Condition(), False  # how many others there are
        folder.mkdir(parents=True, exist_ok=True)
        self._undo = folder / "undo"
        self._own = WorldStore(folder / "world.db")
        self._keep_in_own()
        try:
            for obj, name in self._given().items():
                if name not in inside:
                    raise Refused(f"the components of an object are stored in {name!r}, which is not attached")
            with self._own.transaction():  # undoes what a crash cut short
                self._begin_change()
                self._rollback()
            self._determine_earlier()
        except BaseException:
            self.close()
            raise

    def _keep_in_own(self) -> None:
        for name, backend in self._outside.items():
            if backend.shared:
                backend.keep_in(KeptFields(self._own, name))

    def _know_nothing(self) -> None:
        """What was read of the world, and what is under way in it, before there is any."""
        self._places: dict[WorldObject, str] | None = None  # which backend gives the components, once that is settled
        self._changes: Changes | None = None  # of the change under way
        self._starting: WorldObject | None = None  # the object whose startup that is
        self._arriving, self._arriving_lock = False, threading.RLock()
        # By the id of an object that others created: its strength and when it appeared, computed and not yet kept in the world's own storage.
        self._computed: dict[str, tuple[float, float | None]] = {}
        # Of each wait for the clock with an interval, by the id of the object: up to which time the world has looked. It is kept with the next execution for it that is recorded.
        self._reached: dict[tuple[str, str], float] = {}
        self._read_once: tuple[int, dict[str, Any]] = (-1, {})  # with how many changes the world had had
        self._held: set[int] = set()  # the numbers of arrivals that are given to a program with an external event (`_Held`)
        self._ways: tuple[int, LinkWays] | None = None  # with how many changes the world had had

    def close(self) -> None:
        """Whoever is in `committed` is waited for, but not for ever."""
        with self._readers_changed:
            self._closed = True
            if not self._readers_changed.wait_for(lambda: not self._read_with, CLOSING):
                _LOG.warning("the world is closed while somebody reads it")
            while self._readers:
                self._readers.pop().close()
        if self._computed:
            try:
                with self._own.transaction():
                    self._keep_computed()
                    self._own.commit_only()
            except (WorldError, sqlite3.Error, OSError) as err:
                _LOG.info("the strengths of some files are computed again: %s", err)
        self._own.close()

    def __enter__(self) -> World:
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    # Changes.

    def begin(self) -> None:
        """The world begins: the program that an initial object names under `startup` is executed, one object after
        another. A world begins once, so in one that has begun this does nothing, except for the startups that a
        crash kept from being executed. A startup that fails is logged, has a record with the failure, and changes nothing. What was still to be
        sent out of the world is sent first. Then the programs are executed that wait for a signal that has arrived, and the
        executions that go on and were not taken are handed over last."""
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
                self._starting = self._named(id)

            self._awaken(Startup(), [(self._named(id), program, take)], {})
        self._see_others()
        self._arrive()
        self._hand_over([number for number, _, handed_over, _ in self._own.unfinished() if not handed_over])

    def begun(self) -> bool:
        """Whether the world has begun."""
        return self._own.begun()

    def time(self) -> float:
        """The time the clock of the world shows now, in seconds since the epoch."""
        time = self._clock()
        check_time(time)
        return time

    def changes(self) -> int:
        """How many changes there were in the world until now."""
        return self._own.changes()

    def read_once(self, name: str, read: Callable[[], Any]) -> Any:
        """What `read` gives, which only reads the world: neither its clock, nor anything outside. It is read again only when the world has changed since, and whoever is given it changes nothing in
        it. For what is looked at again and again while nothing happens: each question to a storage lets another thread go first, so many of them take long when one is busy."""
        if self._changes is not None:  # it is not known yet whether what is there now stays
            return read()
        with self._own.reading():
            if self._read_once[0] != (changes := self.changes()):
                self._read_once = changes, {}
            kept = self._read_once[1]
            if name not in kept:
                with self.reading():
                    kept[name] = read()
            return kept[name]

    def event_occurred(self, event: str, value: Any = None) -> Occurred:
        """An event occurred: every program that waits for it is executed with `{"event": event, "value": value}`.
        This is the only way from outside to have a program executed. Returns what became of the event; raises
        `WorldError` for one that cannot occur in this world at all.

        `event` is an external event or a clock event, `value` what comes with it. A clock event is given none: the world looks at its
        clock, the time it shows is the value, and every wait for that time or an earlier one is reached. A signal does not
        come from outside the world. Those that arrive by what the programs of this event do have programs executed
        after them, and those by what these do after these, up to `ARRIVALS`; what is left is done with the next event, for which
        `earliest_awaited_time` then is now.

        An external event enters the world at one object, and without one it is refused. The programs of that object
        that wait for it are executed first, together as one change. Only they are given `value`. If one of them
        fails, or none waits, the event has not entered, nothing is changed and no other object is reached; those that were executed
        until then have a record all the same. Else what
        such a program returned is the value that the programs of the other objects are executed with; they
        are not if it returned None, which says that nothing happened that concerns others.

        Which programs those are is settled at once, for all of them. They are then executed one after another, in
        the order their objects were created, each as a change of its own: a later one finds what the earlier ones
        did, and one that fails is logged, has a record with the failure, changes nothing and keeps no other from being executed. One whose object
        was removed or has cancelled the wait before its turn is left out. What begins to wait meanwhile waits for
        the next event. A wait for a clock event is over with the execution, whether or not that failed: the record of the
        execution says that it changed the object. With `every` it stays as it is, and is for the next time. For such a wait a program is executed as one that only reads first; if it
        comes to its end, nothing is written and there is no record (`_has_nothing_to_change`).

        A program that waits `together` for the external event and for signals is executed once for the event and for the signals that
        arrive by the change with which it entered. A clock event is no change of the world, so nothing arrives with it: what the
        programs do that waited for the same time arrives by their changes.
        """
        check_event(event)
        if event == CLOCK_EVENT and value is not None:
            raise Refused("the time of a clock event is what the clock of the world shows; none is given")
        if event == SIGNAL:
            raise Refused("a signal is of an object of the world and arrives by what happens there; it does not come from outside")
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
        self._see_others()
        with self._own.reading():
            awaited = [(obj, wait) for obj, wait in self._waits_there()
                       if wait["event"] == event and (event != CLOCK_EVENT or self._next_time(obj, wait) <= value)]
        executed: list[Execution] = []
        given = [arguments]
        held = _Held({(obj.id, wait["program"]) for obj, wait in awaited if wait.get("together")} if entrance is not None else set())
        try:
            if entrance is not None:
                entering = [(obj, wait["program"], partial(self._take, obj, wait)) for obj, wait in awaited if obj == entrance]
                awaited = [one for one in awaited if one[0] != entrance]
                executed, reason = self._awaken(Event(event), entering, arguments, held=held) if entering else ([], "no program waits for it")
                if reason is not None:
                    return Occurred(False, reason, tuple(execution.number for execution in executed))
                given = [arguments | {"value": first.result} for first in executed
                         if not isinstance(first.cause, Call) and first.result is not None]
            for arguments in given:
                for obj, wait in awaited:
                    if "every" in wait:
                        self._reached[obj.id, written(wait)] = value
                        if self._has_nothing_to_change(obj, wait, arguments):
                            continue
                    executed += self._awaken_for(event, obj, wait, arguments, held)
        finally:
            self._held.difference_update([number for number, *_ in held.arrived])  # what is left arrives by itself
        executed += self._arrive()
        self._hand_over([execution.number for execution in executed if execution.ended is None])
        return Occurred(True, None, tuple(execution.number for execution in executed))

    def _next_time(self, obj: WorldObject, wait: dict[str, Any]) -> float:
        if "every" not in wait:
            return wait["time"]
        key = obj.id, written(wait)
        if (reached := self._reached.get(key)) is None and (reached := self._own.reached(*key)) is not None:
            self._reached[key] = reached
        return next_time(wait, reached)

    def _has_nothing_to_change(self, obj: WorldObject, wait: dict[str, Any], arguments: dict[str, Any]) -> bool:
        """Whether the program that waits for the clock at an interval comes to its end when it is only to read, and nothing in it fails. Then all that it does is done, and nothing is written.
        Else it is executed as for any event.

        CHOICE, REPLACEABLE: that an execution which changes nothing leaves no record here. There can be one each second, for ever. The price is that nothing says later that there was one."""
        tree = ExecutionTree(self, 0, reading=True)
        try:
            with self._own.reading():
                tree.execute(Event(CLOCK_EVENT), obj, wait["program"], {"events": [arguments]} if wait.get("together") else arguments)
        except (Stopped, WorldError):
            return False
        return not tree.refused and not any(one.failure is not None or one.failed_calls for one in tree.executions)

    def _awaken_for(self, event: str, obj: WorldObject, wait: dict[str, Any], arguments: dict[str, Any], held: _Held) -> list[Execution]:
        """Execute the program that waits for an event, and if it does so `together`, also for what is held for it."""
        with_it, now = None, arguments["value"]
        if wait.get("together"):
            with_it = next((row for row in held.arrived if (row[1], row[2]["program"]) == (obj.id, wait["program"]) and self._awaits(obj, row[2])), None)
            arguments = {"events": [arguments, *({"event": SIGNAL, "value": value} for value in (with_it[3] if with_it else ()))]}
        executed, reason = self._awaken(Event(event), [(obj, wait["program"], partial(self._take, obj, wait, now))], arguments,
                                        also=None if with_it is None else partial(self._own.take_arrival, with_it[0]))
        if reason is None and with_it is not None:  # else it arrives by itself
            held.arrived.remove(with_it)
            self._held.discard(with_it[0])
        return executed

    def _awaits(self, obj: WorldObject, wait: dict[str, Any]) -> bool:
        try:
            return wait in self._waits(obj)
        except NoSuchObject:
            return False

    def _arrive(self) -> list[Execution]:
        """Execute the programs that wait for the signals that have arrived, one after another, each as a change of its own, as for
        any event: one that fails is logged, has a record with the failure, changes nothing and keeps no other from being executed; the signal has
        arrived all the same, which is noted with that record. If a thread or a call further
        out does it already, that one also does it for what has arrived meanwhile."""
        with self._arriving_lock:
            if self._arriving:
                return []
            self._arriving = True
        executed: list[Execution] = []
        try:
            for _ in range(ARRIVALS):
                with self._arriving_lock:  # or what arrives now would be left by both
                    arrived = self._own.next_arrival(self._held)
                    if arrived is None:
                        self._arriving = False
                        break
                number, id, wait, value = arrived
                obj = self._named(id)

                def take(number: int = number, obj: WorldObject = obj, wait: dict[str, Any] = wait) -> None:
                    self._take(obj, wait)
                    if not self._own.take_arrival(number):
                        raise _NotAwaited

                arguments = {"events": [{"event": SIGNAL, "value": one} for one in value]} if wait.get("together") \
                    else {"event": SIGNAL, "value": value}
                found, _ = self._awaken(Event(SIGNAL), [(obj, wait["program"], take)], arguments)
                if not found:  # nothing waits for it any more
                    self._own.forget_arrival(number)
                executed += found
        except WorldError as err:
            _LOG.warning("signals that have arrived wait for the next event: %s", err)
        finally:
            self._arriving = False
        return executed

    def _take(self, obj: WorldObject, wait: dict[str, Any], now: Any = None) -> bool:
        """What an object waited for occurred. Says whether that changed the content of the object, as it does if one time was waited for: it no longer is.
        Of a wait for one time after another it is kept that all up to `now`, which the clock showed, are past."""
        try:
            waits = self._waits(obj)
        except NoSuchObject:
            raise _NotAwaited from None
        if wait not in waits:
            raise _NotAwaited
        if "every" in wait:
            self._own.keep_reached(obj.id, written(wait), now)
        elif wait["event"] == CLOCK_EVENT:
            self._set_waits(obj, [other for other in waits if other != wait])
            return True
        return False

    def _awaken(self, cause: Cause, programs: list[_Awaited], arguments: Mapping[str, Any], *,
                held: _Held | None = None, also: Callable[[], Any] | None = None) -> tuple[list[Execution], str | None]:
        """Execute programs for a startup or an event, as one change. If one fails nothing that they did takes effect, but what they were
        executed for has happened, and each that began is recorded with the reason. `also` is done with the change if they do not fail. Returns
        the executions that are recorded, and why the programs were not executed to their end if so."""
        began, begun = self.time(), []
        try:
            return self._execute_programs(cause, programs, arguments, begun, held, also), None
        except _NotAwaited:
            return [], "no program waits for it"
        except WorldError as err:
            reason = " ".join(str(err).split())
            _LOG.warning("%s: %s was not executed: %s", cause, ", ".join(repr(program) for _, program, _ in programs), reason)
            if not begun:
                return [], reason
            by_one = any(one.failed for one in begun)  # and not by what the change as a whole came to
            try:
                with self._executing() as tree:
                    taken = False
                    for one in begun:
                        obj, program, take = one.program
                        try:
                            changed = take()
                        except _NotAwaited:
                            continue
                        taken = True
                        if self._exists(obj):  # one that another startup removed has no record
                            failure = str(err) if one.failed or not by_one else f"undone, as another program executed for the same event failed: {err}"
                            tree.failed(cause, obj, program, arguments, failure, began, changed=changed)
                    if not taken:
                        raise _NotAwaited
                return tree.executions, reason
            except _NotAwaited:
                return [], reason

    def _execute_programs(self, cause: Cause, programs: list[_Awaited], arguments: Mapping[str, Any], begun: list[_Begun] | None = None,
                          held: _Held | None = None, also: Callable[[], Any] | None = None) -> list[Execution]:
        """Execute programs of objects one after another as one change, and return every execution of it. Only
        `begin`, `event_occurred` and the arrival of a signal lead here. Raises `_NotAwaited` if none of the programs is awaited any more.

        `permissions` is about objects that call, so it does not apply here; it does to every call this causes.
        Raises `WorldError` when one of the programs fails, as it does if it calls one that fails or is refused and does not go on. Whatever is raised, the
        world is as it was and nothing is recorded. `begun` is given those that began, of which `_awaken` then has a record in a change of its own.
        """
        begun = [] if begun is None else begun
        with self._executing(held=held) as tree:
            for obj, program, take in programs:
                try:
                    changed = take()
                except _NotAwaited:
                    continue
                begun.append(_Begun((obj, program, take), failed=True))
                tree.execute(cause, obj, program, arguments, changed=changed)
                begun[-1].failed = False
            if not begun:
                raise _NotAwaited
            if also is not None:
                also()
        self._send_out()
        return tree.executions

    @contextmanager
    def _executing(self, inside: int = 0, held: _Held | None = None) -> Iterator[ExecutionTree]:
        """One change of the world by executions, which are recorded with it."""
        tree = ExecutionTree(self, 0)
        try:
            with self._changing(held):
                if not self._own.begun():
                    raise Refused("this world has not begun")
                tree = ExecutionTree(self, self._own.last_execution() + 1, inside)
                yield tree
                for execution in tree.executions:
                    caller = execution.caller
                    self._own.record(execution.number, execution.object.id, execution.program,
                                     None if caller is None else caller.id, execution.time, execution.recorded(),
                                     execution.failure is not None)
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
        self._see_others()
        with self._executing(inside=1) as tree:
            result = self._stepped(tree, number, do)
        if tree.unfinished and (awaited := self._awaited.get(number)) is not None:
            for called in tree.executions:
                if called.number in tree.unfinished and isinstance(called.cause, Call) and called.cause.number == number:
                    awaited.put((called.number, False, None))
        self._send_out()
        executed = self._arrive()
        self._hand_over([*tree.unfinished, *(execution.number for execution in executed if execution.ended is None)])
        return result

    def _stepped(self, tree: ExecutionTree, number: int, do: Callable[[Own], Any]) -> Any:
        execution = self._going_on(number)
        self._entry(execution.object)  # it exists
        before = len(execution.changed)
        me = native_own(self, execution.object)(tree, execution)
        try:
            result = do(me)
        except Stopped as stopped:
            raise (tree.failure or me._failure) from stopped.__cause__
        for changed in execution.changed[before:]:
            self._own.record_changed(number, changed.how, changed.object.id, changed.path)
        return result

    def _call_to_its_end(self, number: int, path: str, program: str, arguments: Mapping[str, Any], stopped: Callable[[], Any]) -> Any:
        said = self._awaited[number] = queue.SimpleQueue()
        try:
            result = self._step(number, lambda me: me.call(path, program, arguments), changes=True)
            goes_on: set[int] = set()
            while True:
                try:
                    one, ended, given = said.get(timeout=0.05) if goes_on else said.get_nowait()
                except queue.Empty:
                    if not goes_on:
                        return result
                    if stopped():
                        raise Refused(f"it was not waited for the end of {program!r}") from None
                    continue
                if not ended:
                    goes_on.add(one)
                elif one in goes_on:
                    if isinstance(given, Failed):
                        raise given
                    return given
        finally:
            del self._awaited[number]

    def _end(self, number: int, result: Any, failed: str | None) -> None:
        with self._executing():
            execution, whole = self._ended(number, result, failed)
        if isinstance(execution.cause, Call) and (awaited := self._awaited.get(execution.cause.number)) is not None:
            awaited.put((number, True, Failed(str(failed)) if failed is not None else whole if result is not NOT_GIVEN else execution.result))

    def _ended(self, number: int, result: Any = NOT_GIVEN, failed: str | None = None) -> tuple[Execution, Any]:
        """Write down that an execution has ended. Gives it, and the result if there is one."""
        execution, whole = self._going_on(number), None
        if result is not NOT_GIVEN:
            whole = copied(result)
            execution.result = shortened(whole)
        execution.ended = self.time()
        execution.failed_later = None if failed is None else shortened(str(failed))
        self._own.record_again(number, execution.text())
        self._own.forget_unfinished(number)
        return execution, whole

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
            with closing(InitialState(self)) as state:
                yield state

    @contextmanager
    def upgrading(self) -> Iterator[Upgrading]:
        """Only for a world that an earlier version stored: its objects become as the present version creates them. What is done with the `Upgrading` is
        done without an execution, and is one change: all of it is there when the block ends, or none if the block raises. What is created stands for what was there
        already, so nothing arrives by it."""
        with self._changing(arrives=False):
            with closing(Upgrading(self)) as state:
                yield state

    def _savepoint(self) -> _Savepoint:
        """What the change under way does from now on may be taken back by itself (`ExecutionTree.call`)."""
        return _Savepoint(self._changes.copy(), dict(self._computed),
                          [(storage, storage.savepoint()) for storage in (self._own, *self._outside.values())])

    def _rollback_to(self, savepoint: _Savepoint) -> None:
        for storage, at in savepoint.storages:
            storage.rollback_to(at)
        self._changes, self._computed, self._ways, self._places = savepoint.changes, savepoint.computed, None, None

    @staticmethod
    def _release(savepoint: _Savepoint) -> None:
        for storage, at in savepoint.storages:
            storage.release(at)

    @contextmanager
    def _changing(self, held: _Held | None = None, *, arrives: bool = True) -> Iterator[None]:
        """One change of the world as a whole, over all its storage: committed at the end, or undone. `arrives` says whether what it creates arrives at whoever waits for signals."""
        with self._own.transaction(), ExitStack() as committing:
            self._changes, self._starting, computed = Changes(), None, dict(self._computed)
            try:
                self._begin_change()
                yield
                self._determine_strengths()
                if arrives:
                    self._keep_arrivals(held)
                self._keep_computed()
                (ways, new), number = self._kept_link_ways(), self._own.changes()
                if ways is not None:
                    ways.include(new)
                for backend in self._outside.values():
                    backend.prepare()
                committing.enter_context(self._committing)
                self._own.commit()  # decides: before it everything is undone, after it nothing is
                if ways is not None:
                    self._ways = number + 1, ways
            except BaseException:
                self._ways, self._computed, self._places = None, computed, None  # they can have what is undone
                self._rollback()
                raise
            finally:
                self._changes = None
            self._computed.clear()
            for backend in self._outside.values():
                backend.commit()

    def _keep_arrivals(self, held: _Held | None) -> None:
        """Keep what has arrived by the change under way until programs are executed for it."""
        if self._starting is not None:
            # CHOICE, REPLACEABLE: for an object that begins to wait by its startup all that is received there arrives once, as for one that does so in the change in which it is
            # created (`arrivals`). It was created before all that this change does, so nothing arrives from it by that.
            self._changes.created.setdefault(self._starting, 0)
        together: defaultdict[tuple[str, str, WorldObject | None], list[Arrival]] = defaultdict(list)  # what arrived at one location is given together, and at another by itself
        for one in arrivals(self, self._changes):
            if one.wait.get("together"):
                together[one.object.id, written(one.wait), one.location].append(one)
            else:
                self._own.keep_arrival(one.object.id, one.wait, self._told(one))
        for (id, *_), arrived in together.items():
            numbers, wait = self._own.creation_numbers([one.emitted_by.id for one in arrived]), arrived[0].wait
            arrived.sort(key=lambda one: (numbers.get(one.emitted_by.id, math.inf), one.emitted_by.id))
            for start in range(0, len(arrived), TOGETHER):
                values = [self._told(one) for one in arrived[start:start + TOGETHER]]
                number = self._own.keep_arrival(id, wait, values)
                if held is not None and (id, wait["program"]) in held.awaited:
                    held.arrived.append((number, id, wait, values))
                    self._held.add(number)

    def _told(self, one: Arrival) -> dict[str, Any]:
        return {"object": {"id": one.emitted_by.id, "path": self.path(one.emitted_by)}, "strength": one.strength, "at": self.path(one.location)} | ({"created": True} if one.created else {})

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
                stored_in: str | None = None, creator: WorldObject | None = None) -> WorldObject:
        """`creator` is the object that creates it, None if there is none, as in the initial state."""
        obj = self._stored(container, name, content, stored_in, None if creator is None else creator.id)
        if self._changes.time is None:
            self._changes.time = self.time()
        self._changes.create(obj, content.get("link"))
        self._note_pointed(content.get("link"))
        self._changes.undetermined.append(obj)
        return obj

    def _stored(self, container: WorldObject | None, name: str, content: Mapping[str, Any], stored_in: str | None,
                creator: str | None) -> WorldObject:
        _check_name(name)
        if not isinstance(content, Mapping):
            raise Refused("the content of an object is named fields")
        if "strength" in content:
            raise Refused("the strength of the signal of a new object is determined by the world, and is no field of its content")
        if content.get("location") is not None:
            raise Refused("the current location of a new object is its container")
        if content.get("waits") is not None:
            raise Refused("a new object waits for nothing: only its own programs make it wait for an event")
        if not isinstance(content.get("startup"), (str, type(None))):
            raise Refused("the field 'startup' is the name of a program")
        if container is not None:
            backend, key = self._container_key(container)
            return WorldObject(self._id, backend, self._backend(backend).create(key, name, content, creator))
        if self._at_top_level(name) is not None:
            raise Refused(f"the name {name!r} is taken")
        if not is_text(name):
            raise Refused(f"the name {name!r} is not valid text")
        storages = [(backend, storage) for backend, storage in self._top_level_storages() if stored_in in (None, backend)]
        if stored_in is None and isinstance(content.get("data"), bytes):  # it is to be a file, if there is a place for files
            storages = [one for one in storages if one[1].shared] or storages
        reasons = []
        for backend, storage in storages:  # it is stored by the first that can hold it
            try:
                return WorldObject(self._id, backend, storage.create(storage.top, name, content, creator))
            except Refused as err:
                reasons.append(str(err))
        raise Refused("; ".join(reasons))

    def _change(self, obj: WorldObject, content: Mapping[str, Any]) -> None:
        if not isinstance(content, Mapping):
            raise Refused("the content of an object is named fields")
        self._entry(obj)
        backend = self._backend(obj.backend)
        if "strength" in content and content["strength"] != backend.content(obj.key).get("strength"):
            raise Refused("the strength of the signal of an object does not change, and is no field of its content")
        if content.get("location") != backend.location(obj.key):
            raise Refused("the current location changes only by a move; keep the field 'location' as it is")
        waits = backend.waits(obj.key)
        if content.get("waits") != waits:
            raise Refused("what an object waits for changes only by its `wait` and `cancel_wait`; "
                          "keep the field 'waits' as it is")
        pointed = backend.link(obj.key)
        backend.change(obj.key, content if waits is None else {**content, "waits": waits})
        if content.get("link") != pointed:
            self._changes.point(obj, pointed)
            self._note_pointed(content.get("link"))

    def _note_pointed(self, id: Any) -> None:
        """A content says from now on that an object is what it points to, or where it is. If others can remove that one, the world has to know
        that it was there, to tell it from what comes to its place."""
        obj = self._named(id) if isinstance(id, str) else None
        if obj is not None and obj.backend in self._outside and self._outside[obj.backend].shared and self._exists(obj):
            self._outside[obj.backend].note(obj.key)

    def _wait(self, obj: WorldObject, wait: dict[str, Any]) -> bool:
        """Have an object wait for an event. False if it already does."""
        self._program(obj, wait["program"])  # it has one
        waits = self._waits(obj)
        if wait in waits:
            return False
        if wait["event"] == EXTERNAL_EVENT and wait.get("together") and obj == self._entrance():
            raise Refused("nothing arrives with an external event for the object at which it enters")
        if wait["event"] == SIGNAL:
            if not self._signals_awaited():
                for name, storage in self._backends():
                    if storage.shared:
                        self._see(name, arrives=False)
            self._changes.begin_to_wait(obj, wait, self.location(obj))
        self._set_waits(obj, [*waits, wait])
        return True

    def _cancel_wait(self, obj: WorldObject, wait: dict[str, Any]) -> None:
        waits = self._waits(obj)
        if wait not in waits:
            raise Refused(f"{self.path(obj)!r} does not wait for {wait!r}")
        if "every" in wait:
            self._reached.pop((obj.id, written(wait)), None)
            self._own.forget_reached([obj.id], written(wait))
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
        self._own.note_moved(obj.id, "location" in content)
        if there != here:
            self._changes.move(obj, here, there)
            self._note_pointed(content.get("location"))
        return True

    def _in_files(self, obj: WorldObject) -> dict[str, Held]:
        """What the files hold that an object is or contains, by their paths: of as many as are kept of one change, and one more if there are more."""
        found, left, ahead = {}, KEPT_BYTES, [(self.path(obj), obj)]
        while ahead and len(found) <= KEPT_FILES:
            path, one = ahead.pop()
            backend = self._backend(one.backend)
            if not backend.shared:
                continue
            if (held := backend.held(one.key, left)) is None:
                ahead += reversed([(f"{path}/{name}", inside) for name, inside in self.components(one)])
                continue
            found[path] = held
            left -= len(held.data or b"")
        return found

    def _keep_file_changes(self, number: int, part: int, changes: list[FileChange]) -> None:
        self._own.keep_file_changes(number, part, [
            (one.path, one.before, one.after) for one in changes if one.before != one.after or one.before is not None and one.before.data is None])

    def _remove(self, obj: WorldObject) -> None:
        self._entry(obj)
        gone = {obj, *self._inside(obj)}
        for place, name in [one for one in self._given().items() if one[0] in gone]:  # what is stored elsewhere goes with it
            storage = self._outside[name]
            for _, key in list(storage.components(storage.top)):
                storage.remove(key)
            self._own.detach(place.id)
        self._backend(obj.backend).remove(obj.key)
        self._places = None  # asked again, as some can be given no longer
        self._forget(gone)

    def _inside(self, obj: WorldObject) -> Iterator[WorldObject]:
        """Every object that one contains, however deep, whichever storage it is in."""
        ahead = [obj]
        while ahead:
            name, key = self._components_key(ahead.pop())
            backend = self._backend(name)
            inside = [found for _, found in backend.components(key)]
            yield from (self._object(name, found) for found in inside)
            ahead += [self._object(name, found) for found in (backend.containers(key) if backend.shared else inside)]

    def _forget(self, gone: set[WorldObject]) -> None:
        """These objects are not there any more, and neither are their signals or what is kept of those in a shared storage. What had its current location in one
        of them is somewhere else now."""
        for name, storage in self._outside.items():
            if storage.shared and (outside := {obj for obj in gone if obj.backend == name}):
                # The world can know some in there that others have removed.
                known = (self._named(id) for id in self._known())
                gone = gone | {obj for obj in known if obj.backend == name and any(self._object(name, step.container) in outside for step in steps(obj.key))}
                storage.forget({obj.key for obj in outside})
        ids = {obj.id for obj in gone}
        self._own.forget_signals(sorted(ids))
        self._own.forget_reached(sorted(ids))
        for id in ids & self._computed.keys():
            del self._computed[id]
        self._changes.remove(gone)
        for obj in [*self._moved(), *self._changes.undetermined]:
            left = self._backend(obj.backend).location(obj.key)
            if left in ids and self._exists(obj):
                self._changes.move(obj, self._named(left), self.location(obj))

    def _moved(self) -> Iterator[WorldObject]:
        """Each object with a current location other than its container."""
        yield from (self._named(id) for id in self._own.moved())
        yield from (self._object(name, key) for name, storage in self._backends() if storage.shared for key in storage.moved())

    # Signals.

    def _determine_strengths(self) -> None:
        """Give the new objects of the change under way their strength. That is once at its end, or before something in it reads
        one: those created up to then have been created together."""
        changes = self._changes
        if changes is None or not (changes.undetermined or changes.attached):
            return
        new = [obj for obj in changes.undetermined if self._exists(obj)]  # another program can have removed a new file already
        changes.undetermined = []
        together: defaultdict[WorldObject | None, list[tuple[WorldObject, int]]] = defaultdict(list)
        for obj, number in zip(new, self._own.number_creations(len(new))):
            together[self.container(obj)].append((obj, number))
        for container, created in together.items():
            self._determine(container, created, changes.time)
        attached, changes.attached = changes.attached, []
        self._adopt(attached)

    def _determine(self, container: WorldObject | None, created: list[tuple[WorldObject, int]], time: float | None) -> None:
        """The strengths of objects that are created together in a container, each with the number of its creation."""
        place, around = self.TOP_LEVEL if container is None else container.id, self._ids_around(container)
        found = signals.strengths([Creation(str(number), around, time) for _, number in created], self._own.seed(),
                                  self._others_in(container, {obj.id for obj, _ in created}))
        for (obj, number), strength in zip(created, found):
            backend = self._backend(obj.backend)
            if backend.shared:
                self._own.see(obj.id, strength, time)
                self._computed.pop(obj.id, None)
                continue
            self._own.add_signal(number, obj.id, place, backend.location(obj.key) is not None, strength, time)
            self._note_within(container, strength)

    def _note_within(self, container: WorldObject | None, strength: float) -> None:
        while container is not None and self._own.note_within(container.id, strength):
            container = self.container(container)

    def _strengths_of_others(self, objects: list[WorldObject], container: WorldObject | None) -> list[float]:
        """The strengths of objects of a shared storage, all in one container. The world kept them for those that it created. That of another is
        computed when it is asked for the first time, from when the storage says that it and those around it appeared, and stays from then on. So
        it is the same whether the world has seen the object at once or sees it later."""
        kept = self._computed | self._own.seen_as([obj.id for obj in objects])
        if new := {obj.id for obj in objects if obj.id not in kept}:
            times, around = self._appeared_in(container), self._ids_around(container)
            creations = [Creation(id, around, times.get(id)) for id in sorted(new)]
            for one, strength in zip(creations, signals.strengths(creations, self._own.seed(), self._others_in(container, new, times))):
                kept[one.name] = strength, one.time
                if one.name in times:  # else it could not be looked at just now, or is gone again
                    self._computed[one.name] = kept[one.name]
        return [kept[obj.id][0] for obj in objects]

    def _keep_computed(self) -> None:
        """Keep the strengths that were computed, as part of the transaction under way."""
        for id, (strength, time) in self._computed.items():
            if self._exists(self._named(id)):
                self._own.keep_strength(id, strength, time)

    def keep_strengths(self) -> None:
        """Determine the strength of every object in the shared storages that has none yet, and keep it: when the files are moved to another place their
        file system can say of them that they appeared at another time."""
        for name, storage in self._backends():
            if not storage.shared:
                continue
            by_container: defaultdict[WorldObject | None, list[WorldObject]] = defaultdict(list)
            for obj, container in self._difference(name, {})[0].items():
                by_container[container].append(obj)
            for container, objects in by_container.items():
                self._strengths_of_others(objects, container)
        with self._own.transaction():
            self._keep_computed()
            self._own.commit_only()

    def _known(self) -> dict[str, bool]:
        """The id of each object of a shared storage whose strength is known, and whether the world has noticed that it is there."""
        return dict.fromkeys(self._computed, False) | self._own.seen()

    def _appeared_in(self, container: WorldObject | None) -> dict[str, float | None]:
        """When each object of a shared storage in a container appeared, by its id: as it is kept, and else as the storage says."""
        found: dict[str, float | None] = {}
        for name, key in self._storages_in(container)[1]:
            try:
                found |= {self._object(name, inside).id: time for step, inside, time in self._backend(name).appeared(key)
                          if container is not None or self._at_top_level(step, before=name) is None}
            except (OSError, WorldError) as err:
                _LOG.info("%r cannot be looked at: %s", key, err)
        kept = {id: self._computed[id] for id in found.keys() & self._computed.keys()} | self._own.seen_as(list(found))
        return found | {id: time for id, (_, time) in kept.items() if time is not None}

    def _others_in(self, container: WorldObject | None, but: set[str], shared: dict[str, float | None] | None = None,
                   ) -> Callable[[float, float], Mapping[float, int]]:
        """What `signals.strengths` asks: how many objects appeared in a container when, `but` for these. The same for every object, whichever
        storage it is in. `shared` is what `_appeared_in` gives, if that is known."""
        def others(after: float, until: float) -> Mapping[float, int]:
            place, _ = self._storages_in(container)
            found = Counter() if place is None else Counter(self._own.times_in(place, after, until))
            found.update(time for id, time in (self._appeared_in(container) if shared is None else shared).items()
                         if id not in but and time is not None and after < time <= until)
            return found

        return others

    def _strength(self, obj: WorldObject) -> float:
        self._determine_strengths()
        container, _ = self._entry(obj)
        found = self._own.strength(obj.id)
        return self._strengths_of_others([obj], container)[0] if found is None else found

    def _ids_around(self, container: WorldObject | None) -> tuple[str, ...]:
        """The ids of a container, of what contains that, and so on outwards."""
        found = []
        while container is not None:
            found.append(container.id)
            container = self.container(container)
        return tuple(found)

    def _determine_earlier(self) -> None:
        """Bring the files of an earlier version to the present format, and determine the strengths of what was created before the world knew signals, or was in a
        storage before that was given to the world. All of it is done or, if it cannot be, the files stay as they are."""
        attached = [storage for storage in self._outside.values() if isinstance(storage, WorldStore)]
        if not any(map(upgrade.is_earlier, (self._own, *attached))) and not self._without_strengths():
            return
        try:
            with ExitStack() as open_:
                for storage in (self._own, *attached):
                    open_.enter_context(storage.transaction())
                    if upgrade.is_earlier(storage):  # another opening of it can have done it meanwhile
                        upgrade.upgrade(storage)
                self._adopt(self._without_strengths())
                for storage in (*attached, self._own):
                    storage.commit_only()
        except Exception as err:
            if isinstance(err, sqlite3.DatabaseError) and getattr(err, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
            raise OtherFormat(f"the world could not be brought to the present format, and is as it was: {type(err).__name__}: {err}") from err

    def _without_strengths(self) -> list[str]:
        """The storages whose objects have none yet. One that is `shared` needs none (`_adopt`), but where the world itself knew no signals."""
        there = self._own.storages()
        return [name for name, storage in self._backends() if name not in there and not (there and storage.shared)]

    def _adopt(self, names: list[str]) -> None:
        """Determine afterwards, once, the strengths of all objects in some storages that have none. Of an object that an execution
        created the record has the time, and it was created together with what the same execution created in the same place. Of
        another it is not known, and nothing is assumed in its place. They are numbered in the order they were created, as far as that
        is known: within one storage by their keys, between storages by the times."""
        found: list[tuple[float, int, int, WorldObject, WorldObject | None]] = []
        recorded: dict[str, tuple[float, int]] | None = None
        for place, name in enumerate(names):
            storage, outermost = self._backend(name), self._place(name)
            if storage.shared:  # it is looked at when that is needed, and nobody says when something stronger is put there
                self._note_within(outermost, math.inf)
                continue
            self._own.note_storage(name)
            objects, ahead = [], [(storage.top, outermost)]
            while ahead:
                key, container = ahead.pop()
                for _, inside in storage.components(key):
                    obj = self._object(name, inside)
                    objects.append((int(inside) if inside.isdecimal() else len(objects), obj, container))
                    ahead.append((inside, obj))
            objects = [one for one in objects if self._own.strength(one[1].id) is None]
            if objects and recorded is None:
                recorded = self._own.recorded_creations()
            last = -math.inf
            for order, obj, container in sorted(objects, key=lambda one: one[0]):
                last = max(last, recorded.get(obj.id, (last, 0))[0])
                found.append((last, place, order, obj, container))
        together: dict[Any, list[tuple[WorldObject, int]]] = {}
        numbers = self._own.number_creations(len(found))
        for number, (_, _, _, obj, container) in zip(numbers, sorted(found, key=lambda one: one[:3])):
            time, execution = recorded.get(obj.id, (None, None))
            together.setdefault((container, time, obj if execution is None else execution), []).append((obj, number))
        for (container, time, _), created in together.items():
            self._determine(container, created, time)

    def _signals_awaited(self) -> bool:
        return any(wait["event"] == SIGNAL for _, wait in self._waits_there())

    def _see_others(self) -> None:
        """Note what others removed in the shared storages since the last time and, while an object waits for signals, what they created there. Without
        that only those are looked at of which a strength or a field is kept, or that a content pointed to."""
        shared = [name for name, storage in self._backends() if storage.shared]
        if not shared:
            return
        with self._own.reading():
            awaited, known, storages = self._signals_awaited(), self._known(), self._own.storages()
            lost = set() if awaited else self._lost(shared, known)
            differs = awaited and any(name not in storages or any(self._difference(name, known)) for name in shared)
        if lost:
            with self._changing():
                self._forget(self._lost(shared, self._known()))
        if differs:
            with self._changing():
                for name in shared:
                    self._see(name, arrives=name in self._own.storages())
            self._hand_over([execution.number for execution in self._arrive() if execution.ended is None])

    def _lost(self, shared: list[str], known: Collection[str]) -> set[WorldObject]:
        """What is gone from the shared storages, of what is `known` to have been there."""
        asked: defaultdict[str, set[str]] = defaultdict(set)
        for obj in map(self._named, known):
            asked[obj.backend].add(obj.key)
        return {self._object(name, key) for name in shared for key in self._backend(name).lost(asked[name])}

    def _see(self, name: str, *, arrives: bool) -> None:
        """Note what is in a shared storage now. An object is created, for the world, when it is seen for the first time; without
        `arrives` what is there counts as having been there."""
        new, gone = self._difference(name, self._known())
        if name not in self._own.storages():
            self._own.note_storage(name)
        self._forget({self._named(id) for id in gone})
        by_container: defaultdict[WorldObject | None, list[WorldObject]] = defaultdict(list)
        for obj, container in sorted(new.items(), key=lambda one: one[0].id):
            if obj not in self._changes.created:  # else its strength is determined with what was created with it
                by_container[container].append(obj)
        for container, objects in by_container.items():
            self._strengths_of_others(objects, container)
            for obj in objects:
                if obj.id in self._computed:
                    self._own.keep_strength(obj.id, *self._computed[obj.id])
                if not self._own.notice(obj.id):
                    continue  # it is looked at the next time
                if arrives:
                    self._changes.create(obj)

    def _difference(self, name: str, known: dict[str, bool]) -> tuple[dict[WorldObject, WorldObject | None], set[str]]:
        """Each object in a shared storage that is not noticed according to what is `known`, with its container, and the ids that are known of
        what is not there any more."""
        storage, gone = self._backend(name), {id for id in known if id.startswith(name + "/")}
        gone |= {self._object(name, key).id for key in storage.lost(())}
        new: dict[WorldObject, WorldObject | None] = {}
        ahead = [storage.top]
        while ahead:
            key = ahead.pop()
            try:
                inside = {found for step, found in storage.components(key)
                          if key != storage.top or self._place(name) is not None or self._at_top_level(step, before=name) is None}
                containers = inside.intersection(storage.containers(key))
            except (OSError, WorldError) as err:  # nothing is known of what is in there, so all is as it was
                _LOG.info("%r cannot be looked at: %s", key, err)
                gone -= {id for id in gone if key == storage.top or id.startswith(f"{name}/{key}/")}
                continue
            container = self._place(name) if key == storage.top else self._object(name, key)
            for obj in (self._object(name, found) for found in inside):
                gone.discard(obj.id)
                if not known.get(obj.id):
                    new[obj] = container
            ahead += containers
        return new, gone

    # Reading.

    @contextmanager
    def reading(self) -> Iterator[None]:
        """For the code outside that reads much at once: every read inside sees one state of the world, and costs less than by itself."""
        with ExitStack() as held:
            for storage in (self._own, *self._outside.values()):
                held.enter_context(storage.reading())
            yield

    @contextmanager
    def committed(self) -> Iterator[World | None]:
        """For the code outside that only reads and does not wait: the world as it was when the last change took effect, all of it from that moment as long as
        this lasts. A change that is under way is not seen, and goes on meanwhile. Only the files and directories are as they are now. The objects are
        the same here and there. None if the world is closed; `close` waits for whoever is in this, so nothing is to be waited for in it that can wait for that."""
        with self._readers_changed:
            if not self._closed:
                self._read_with += 1
            closed, reader = self._closed, self._readers.pop() if self._readers else None
        if closed:
            yield None
            return
        try:
            if reader is None:
                reader = _Reader(self)
            with reader.at_once(self._committing):
                yield reader
        finally:
            with self._readers_changed:
                self._read_with -= 1
                if reader is not None and (self._closed or len(self._readers) >= READERS):
                    reader.close()
                elif reader is not None:
                    self._readers.append(reader)
                self._readers_changed.notify_all()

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

    def links(self, container: WorldObject) -> Iterator[tuple[str, WorldObject]]:
        """The name of each link that an object contains, and what it leads to; not of those that lead nowhere."""
        backend, key = self._container_key(container)
        for name, found in self._backend(backend).links_in(key):
            try:
                yield name, self._followed(self._object(backend, found))
            except WorldError:
                continue

    def linked(self, container: WorldObject) -> Iterator[tuple[str, WorldObject]]:
        """The name of each object in a container that contains a link, and what the link leads to: once for each link that leads somewhere. The
        objects that contain none are not read."""
        backend, key = self._container_key(container)
        leads_to: dict[Any, WorldObject | None] = {}
        for name, pointed in self._backend(backend).linked(key):
            if not isinstance(pointed, str):
                continue
            if pointed not in leads_to:
                try:
                    leads_to[pointed] = self._followed(self._pointed(pointed))
                except WorldError:
                    leads_to[pointed] = None
            if leads_to[pointed] is not None:
                yield name, leads_to[pointed]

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
        """The least number of steps from one location to another; None if no steps lead there."""
        with self._own.reading():
            return Distances(self).distance(start, goal)

    def drawn(self, name: str) -> float:
        """The number that the seed of this world gives for a name, at least 0 and below 1. The same name has the same number again, and
        another one in a world with another seed. Reading it changes nothing."""
        digest = hmac.new(self._own.seed(), f"drawn {name}".encode("utf-8", "surrogatepass"), hashlib.sha256).digest()
        return int.from_bytes(digest[:6], "big") / 2 ** 48

    def strength(self, obj: WorldObject) -> float:
        """The strength of the signal of an object, a number that was determined when the object was created. Reading it, or one of the
        following, executes nothing and changes nothing. What is computed with these numbers may only rely on what `signals` promises."""
        with self._own.reading():
            return self._strength(obj)

    def received(self, obj: WorldObject, location: WorldObject | None) -> float:
        """The strength that the signal of an object is received with at a location; 0 if it is not received there. It depends on
        how far that is from the current location of the object, and not on who asks."""
        with self._own.reading():
            return Distances(self).received(obj, location)

    def signals(self, location: WorldObject | None, *, limit: int | None = None, offset: int = 0) -> list[tuple[WorldObject, float]]:
        """The signals that are received at a location, the strongest first: the object each is of, and the strength it is received
        with. At most `limit`, after the first `offset`."""
        for number in (offset,) if limit is None else (offset, limit):
            if type(number) is not int or number < 0:
                raise Refused(f"a limit or an offset is a number of signals, not {number!r}")
        with self._own.reading():
            self._determine_strengths()
            return list(islice(Surroundings(self).signals(location), offset, None if limit is None else offset + limit))

    def earliest_awaited_time(self) -> float | None:
        """The earliest time that an object waits for the clock to reach; None if none waits for the clock. It is now if
        signals have arrived that still have to have programs executed."""
        with self._own.reading():
            left = [] if self._own.next_arrival() is None else [self.time()]
            return min((*left, *(self._next_time(obj, wait) for obj, wait in self._waits_there() if wait["event"] == CLOCK_EVENT)), default=None)

    def given_by(self, path: str, program: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """What a program of the object at a path gives, for the code outside that shows the world. Nothing is changed by it and nothing is
        recorded, so for the world it was not executed: a program that would change anything is refused, and its permissions, which are
        about objects that call, do not apply."""
        obj = self.resolve(path)
        if obj is None:
            raise Refused("the top level has no programs")
        tree = ExecutionTree(self, 0, reading=True)
        with self._own.reading():
            try:
                return tree.execute(Startup(), obj, program, {} if arguments is None else arguments)
            except Stopped as stopped:
                raise tree.failure from stopped.__cause__

    def _waits_there(self) -> tuple[tuple[WorldObject, dict[str, Any]], ...]:
        """The same as `_waiting`, read again only when the world has changed."""
        return self.read_once("waits", lambda: tuple(self._waiting()))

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
        """The content of an object: named fields."""
        self._entry(obj)
        return self._backend(obj.backend).content(obj.key)

    def beside_file(self, obj: WorldObject) -> tuple[int, dict[str, Any]] | None:
        """For an object that is a file how many bytes it has, and its content without these, which are not read. None if it is no file."""
        self._entry(obj)
        backend = self._backend(obj.backend)
        size = backend.file_size(obj.key) if backend.shared else None
        return None if size is None else (size, backend.content(obj.key, data=False))

    def programs(self, obj: WorldObject, *, parameters: bool = False) -> list[str] | dict[str, dict[str, Any] | None]:
        """The names of the programs of an object, and nothing else of its content. With `parameters`, for each name what
        the program takes (`harness_agent.world.parameters`), or None if nothing says it."""
        found = {name: program for name, program in self._stretches(obj).items() if not _why_not_a_program(program)}
        if not parameters:
            return list(found)
        said = self._backend(obj.backend).parameters(obj.key)
        return {name: said_to_take(getattr(program, "parameters", said.get(name)))
                for name, program in found.items()}

    def executions(self, after: int = 0, *, before: int | None = None, object: WorldObject | None = None,
                   program: str | None = None, since: float | None = None, caller: WorldObject | None = NOT_GIVEN,
                   limit: int | None = None, latest_first: bool = False, failed: bool | None = None) -> Iterator[Execution]:
        """The record of every execution with a higher number than `after`, and a lower one than `before`, in the order
        they began or, with `latest_first`, the other way round; at most `limit`. What else is given leaves out the
        others: `object` whose program it was, `program` the name of it, `since` the time of the world then or an
        earlier one, `caller` the object that called it, None for those that none called, `failed` whether it has a `failure`. An object can be asked
        about after it is gone. Records are read as they are asked for, and of an object, a program or a
        caller without reading those of others."""
        found = self._records(after, before=before, object=object, program=program, since=since, caller=caller, limit=limit,
                              latest_first=latest_first, failed=failed)

        def whole(record: Execution) -> Execution:
            later = [Changed(how, self._named(id), path) for how, id, path in self._own.changed_later(record.number)]
            if later:
                record.changed = list(dict.fromkeys(record.changed + later))
            return record

        return map(whole, found)

    def file_changes(self, number: int, part: int = 0) -> tuple[list[FileChange], bool]:
        """What the execution with a number changed in files, in that order (`FileChange`), and whether there was more than is kept."""
        found = [FileChange(*one) for one in self._own.file_changes(number, part)]
        return found[:KEPT_FILES], len(found) > KEPT_FILES

    def changed_files(self, number: int) -> bool:
        """Whether `file_changes` has anything of an execution. What the files held is not read for it."""
        return self._own.last_part_of(number) >= 0

    def times_executed(self, object: WorldObject, program: str) -> int:
        """How often a program of an object was executed. No record is read for it."""
        return self._own.executions_of(self._of_this_world(object).id, program)

    def _records(self, after: int, *, before: int | None, object: WorldObject | None, program: str | None, since: float | None,
                 caller: WorldObject | None, limit: int | None, latest_first: bool, failed: bool | None) -> Iterator[Execution]:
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

        if failed is not None:
            asked["failed"] = bool(failed)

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
                raise NoSuchObject(NO_OBJECT.format(path=path, there=self.path(here), name=step))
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
        """What the content of an object holds to be executed. If a storage gives its components, the functions that come with that one are also there for
        the object itself."""
        self._entry(obj)
        found, inside = self._backend(obj.backend).programs(obj.key), self._given().get(obj)
        function = None if inside is None else getattr(self._outside[inside], "function", None)
        return found if function is None else {name: function(program) for name, program in found.items()}

    def _program(self, obj: WorldObject, name: str) -> Any:
        """A program of an object: its source, or a function that comes with its storage."""
        found = self._stretches(obj)
        if not isinstance(name, str) or name not in found:
            raise NoSuchProgram(NO_PROGRAM.format(path=self.path(obj), name=name))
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

    def _links(self) -> Iterator[WorldObject]:
        return (self._object(name, key) for name, backend in self._backends() for key in backend.links())

    def _link_ways(self) -> tuple[LinkWays, list[WorldObject]]:
        """What the links add to the distances, looked up anew only if they can have changed since the last time, and the links that the change
        under way has created and that are not in it."""
        ways, new = self._kept_link_ways()
        if ways is None:
            ways = LinkWays(self)
            if self._changes is None or not (self._changes.links_differ or self._changes.linked):
                self._ways = self._own.changes(), ways
        return ways, new

    def _kept_link_ways(self) -> tuple[LinkWays | None, list[WorldObject]]:
        """The same without looking it up: None if what is kept is not right."""
        if self._ways is None or self._ways[0] != self._own.changes() or self._changes is not None and self._changes.links_differ:
            return None, []
        new = [] if self._changes is None else [obj for obj in self._changes.linked if self._backend(obj.backend).link(obj.key) is not None]
        return self._ways[1], new

    def _leads_to_others(self, link: WorldObject) -> bool:
        """Whether a link is in a shared storage or points, directly or through others, into one."""
        passed: set[WorldObject] = set()
        while link not in passed:
            if link.backend in self._outside and self._outside[link.backend].shared:
                return True
            passed.add(link)
            pointed = self._backend(link.backend).link(link.key)
            if not isinstance(pointed, str):
                return False
            link = self._named(pointed)
            try:
                if link.backend not in self._outside or not self._outside[link.backend].shared:
                    self._entry(link)
            except (WorldError, ValueError, OverflowError):
                return False
        return False

    def _followed(self, obj: WorldObject, instead: Mapping[WorldObject, Any] | None = None) -> WorldObject:
        """What a link points to in the end; an object that is not a link is itself. `instead` has for some objects what is to
        be taken as what they point to."""
        passed, instead = set(), instead or {}
        while (pointed := instead[obj] if obj in instead else self._backend(obj.backend).link(obj.key)) is not None:
            if obj in passed:
                raise Refused(f"the link {self.path(obj)!r} leads back to itself")
            passed.add(obj)
            obj = self._pointed(pointed)
        return obj

    # One tree over the world's own storage and the backends.

    def _given(self) -> dict[WorldObject, str]:
        """The objects whose components a backend gives, and the name of the backend. Once the world has begun this changes only when one is removed."""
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

    def _files(self) -> str:
        """The name of the storage of the top level that has files and directories."""
        if (found := next((name for name, storage in self._top_level.items() if storage.shared), None)) is None:
            raise Refused("this world has no directories")
        return found

    def _backends(self) -> Iterator[tuple[str, Backend]]:
        return chain(self._top_level_storages(), [(name, self._outside[name]) for name in self._given().values()])

    def _container_key(self, container: WorldObject) -> tuple[str, str]:
        """The name of the backend that stores the components of an object, and the key of their container there."""
        self._entry(container)
        return self._components_key(container)

    def _components_key(self, container: WorldObject) -> tuple[str, str]:
        given = self._given().get(container)
        return (container.backend, container.key) if given is None else (given, self._outside[given].top)

    def _object(self, backend: str, key: str) -> WorldObject:
        return WorldObject(self._id, backend, key)

    def _exists(self, obj: WorldObject) -> bool:
        try:
            self._entry(obj)
        except WorldError:
            return False
        return True

    def _is_location(self, location: WorldObject | None) -> bool:
        return location is None or self._exists(location)

    def _storages_in(self, location: WorldObject | None) -> tuple[str | None, list[tuple[str, str]]]:
        """Where the components of a location are: the id by which the world has noted them, None if it does not, and the storages
        in which others can have created some, each with the key of the container there."""
        if location is None:
            return self.TOP_LEVEL, [(name, storage.top) for name, storage in self._top_level.items() if storage.shared]
        backend, key = self._container_key(location)
        return (None, [(backend, key)]) if self._backend(backend).shared else (location.id, [])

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


class _Reader(World):
    """What `World.committed` gives: the same world, read by connections of its own."""

    def __init__(self, world: World) -> None:
        self._id, self._clock, self.model = world._id, world._clock, world.model
        self._own, self._outside = world._own.reader(), {}
        try:
            for name, backend in world._outside.items():
                self._outside[name] = backend.reader()
        except BaseException:
            self.close()
            raise
        self._top_level = {name: self._outside[name] for name in world._top_level}
        self._know_nothing()
        self._keep_in_own()

    def close(self) -> None:
        for storage in (self._own, *self._outside.values()):
            if isinstance(storage, WorldStore):
                storage.close()

    @contextmanager
    def at_once(self, committing: threading.RLock) -> Iterator[None]:
        """Every read inside sees one state of the world, which is that between two changes in all storages, as none is being committed (`committing`) when it is taken."""
        with ExitStack() as held:
            with committing:
                held.enter_context(self.reading())
                for storage in (self._own, *self._outside.values()):
                    if isinstance(storage, WorldStore):
                        storage.changes()  # SQLite takes the state with the first read
            try:
                yield
            finally:  # `read_once` knows itself when it is of another state
                kept = self._read_once
                self._know_nothing()
                self._read_once = kept
                for storage in (self._own, *self._outside.values()):
                    if isinstance(storage, WorldStore):
                        storage.forget_texts()


def _why_not_a_program(found: Any) -> str:
    return "" if callable(found) else source_error(found, PARAMETERS)


def _check_name(name: str) -> None:
    if not isinstance(name, str) or name in ("", ".", "..") or "/" in name:
        raise Refused(f"{name!r} cannot name an object: a name is text without '/', and not '.' or '..'")


class _State:
    """What a world is given without an execution, until it is closed."""

    def __init__(self, world: World) -> None:
        self._world = world
        self._over = False

    def close(self) -> None:
        self._over = True

    def _changing(self) -> World:
        if self._over:
            raise Refused("what the world is given without an execution is complete")
        return self._world


class InitialState(_State):
    """What a world is given before it begins (`World.initial_state`)."""

    def create(self, container: WorldObject | None, name: str, content: Mapping[str, Any] | None = None, *,
               stored_in: str | None = None) -> WorldObject:
        """Create an object. One of the top level can be `stored_in` a backend of `top_level`, by its name, and with
        it all that is ever created in the object. Without that one with bytes as `data` is a file."""
        world = self._changing()
        if stored_in is not None and (container is not None or stored_in not in world._top_level):
            raise Refused(f"no storage of the top level is named {stored_in!r}")
        return world._create(container, name, {} if content is None else content, stored_in)

    def change(self, obj: WorldObject, content: Mapping[str, Any]) -> None:
        """Give an object that was created here another content, as when it is to name one that was created after it."""
        self._changing()._change(obj, content)

    def attach(self, obj: WorldObject, backend: str) -> None:
        """From now on the components of an object are those that a backend gives, one of `attached` by its name:
        what the backend contains outermost. What is created in the object is stored there. The object itself stays
        where it is stored. If it is removed, what the backend contains is removed with it."""
        world = self._changing()
        given = world._given()
        if backend not in world._outside or backend in world._top_level:
            raise Refused(f"nothing is attached as {backend!r}")
        if backend in given.values():
            raise Refused(f"{backend!r} already gives the components of an object")
        if obj in given or next(iter(world.components(world._of_this_world(obj))), None) is not None:
            raise Refused(f"{world.path(obj)!r} already has components")
        world._own.attach(obj.id, backend)
        world._changes.attached.append(backend)
        world._changes.links_differ = True

    def external_events_enter_at(self, obj: WorldObject) -> None:
        """Name the object at which external events enter the world, and from which something is sent out."""
        world = self._changing()
        world._entry(obj)
        if world._entrance() not in (None, obj):
            raise Refused("external events already enter at another object")
        world._own.set_entrance(obj.id)


class Upgrading(_State):
    """What the objects of a world become that an earlier version stored (`World.upgrading`)."""

    def create(self, container: WorldObject, name: str, content: Mapping[str, Any]) -> WorldObject:
        return self._changing()._create(container, name, content)

    def change(self, obj: WorldObject, content: Mapping[str, Any]) -> None:
        """Give an object this content. Where it is and what it waits for stay."""
        world = self._changing()
        stay = {name: value for name, value in world.content(obj).items() if name in ("location", "waits")}
        world._change(obj, {name: value for name, value in content.items() if name not in ("location", "waits")} | stay)

    def remove(self, obj: WorldObject) -> None:
        """Remove an object with all it contains."""
        self._changing()._remove(obj)

    def waits(self, obj: WorldObject, waits: list[dict[str, Any]]) -> None:
        """Have an object wait for these events, and for no others."""
        world = self._changing()
        for wait in [wait for wait in world._waits(obj) if wait not in waits]:
            world._cancel_wait(obj, wait)
        for wait in waits:
            world._wait(obj, wait)

    def begins(self, obj: WorldObject, program: str) -> None:
        """Have a program of an object executed as a startup, before anything else happens in a world that has begun."""
        self._changing()._own.add_startup(obj.id, program)

    def end(self, execution: UnfinishedExecution) -> None:
        """An execution that goes on ends."""
        self._changing()._ended(execution.number)

    def goes_on_with(self, execution: UnfinishedExecution, value: Any) -> None:
        """An execution goes on with this value."""
        self._changing()._own.change_unfinished(execution.number, outgoing_text(value))


def open_world(identity, *, clock: Callable[[], float], top_level: Mapping[str, Backend] | None = None,
               attached: Mapping[str, Backend] | None = None, send: Callable[[int, Any], Any] | None = None,
               go_on: Callable[[UnfinishedExecution], Any] | None = None, model: Model | None = None) -> World:
    """The world of one agent, in the one directory it has (`Identity.world_directory`), which is there. The files there are objects
    of its top level, after those of `top_level`. The rest is as for `World`."""
    files = {"workspace": WorkDirectory(identity.world_directory)}
    return World(identity.world_storage, clock=clock, top_level=dict(top_level or {}) | files, attached=attached,
                 send=send, go_on=go_on, model=model)

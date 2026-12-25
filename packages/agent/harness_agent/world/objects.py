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

A world is given its initial objects, `World.initial_state`, and then begins, `World.begin`: each of them
whose content names a program under `startup` has it executed. From then on a program is executed for two
reasons only. A program that is being executed calls it, or an event its object waits for occurs. Every event
comes in through `World.event_occurred`; the world looks for none by itself and has no clock of its own.

A world changes only while a program of one of its objects is executed. An execution for a startup or an event
takes effect together with everything it causes by calls, or not at all, whatever becomes of the others.

In every signature below, `None` in place of an object means the top level.
"""

from __future__ import annotations

import logging
import os
from collections import defaultdict, deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness_agent.world.backends import (Backend, NoSuchObject, NoSuchProgram, Refused, WorkDirectory, WorldError,
                                          WorldStore)
from harness_agent.world.events import CLOCK_EVENT, SIGNAL, Cause, Event, Startup, check_event, check_time
from harness_agent.world.programs import PARAMETERS, Execution, ExecutionTree, Stopped, copied
from harness_agent.world.sandbox import source_error

_LOG = logging.getLogger(__name__)
_NOT_GIVEN: Any = object()  # `None` is the top level


class _NotAwaited(Exception):
    """What a program was to be executed for is no longer waited for."""


@dataclass(frozen=True)
class WorldObject:
    """Names one object of one world. Holds no content; ask the world."""

    world: str
    backend: str  # the name of the object an attached backend stands behind; "" for the world's own storage
    key: str

    @property
    def id(self) -> str:
        """Names the object within its world, in contents and records. Never given to another object by the
        world's own storage; a file has its place for an id."""
        return f"{self.backend}/{self.key}" if self.backend else self.key


class World:
    """The world stored in the folder `root`, created there on first opening.

    `attached` gives objects of the top level that are stored elsewhere, by name. It belongs to the code
    that opens the world, and only for storage that nothing but this world changes; an open world
    has no operation that attaches more.

    What begins with an underscore changes the world or serves an execution. It is for this package alone.
    """

    TOP_LEVEL = "/"  # the top level as a current location written in a content; an object is written as its id

    def __init__(self, root: Path | str, *, attached: Mapping[str, Backend] | None = None) -> None:
        folder = Path(os.path.realpath(root))
        self._id = os.path.normcase(folder)
        self._attached = dict(attached or {})
        for name in self._attached:
            _check_name(name)
        if len({id(backend) for backend in self._attached.values()}) != len(self._attached):
            raise Refused("one backend cannot stand behind two objects")
        folder.mkdir(parents=True, exist_ok=True)
        self._undo = folder / "undo"
        self._own = WorldStore(folder / "world.db")
        try:
            for name in self._attached:
                if self._own.component(self._own.top, name) is not None:
                    raise Refused(f"the world already has an object named {name!r} at the top level")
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
        crash kept from being executed. A startup that fails is logged and changes nothing."""
        if not self._own.begun():
            with self._changing():
                if not self._own.begun():  # nor has another opening of it begun it meanwhile
                    self._own.begin_world([(WorldObject(self._id, name, key).id, program)
                                           for name, backend in self._backends() for key, program in backend.startups()])
        for id, program in self._own.startups_left():
            def take(id: str = id) -> None:
                if not self._own.take_startup(id):
                    raise _NotAwaited

            self._awaken(Startup(), self._named(id), program, {}, take, once=True)

    def event_occurred(self, event: str, value: Any = None, *, location: WorldObject | None = _NOT_GIVEN) -> None:
        """An event occurred: every program that waits for it is executed with `{"event": event, "value": value}`.
        This is the only way from outside to have a program executed.

        `event` is one of `EVENTS`, `value` what comes with it. The value of a clock event is the time the clock
        shows, and it reaches every wait for that time or an earlier one. A signal, and nothing else, has the
        `location` it arrived at, and reaches the objects whose current location that is.

        Which programs those are is settled at once, for all of them. They are then executed one after another, in
        the order their objects were created, each as a change of its own: a later one finds what the earlier ones
        did, and one that fails is logged, changes nothing and keeps no other from being executed. One whose object
        was removed or has cancelled the wait before its turn is left out. What begins to wait meanwhile waits for
        the next event. A wait for a clock event is over with the execution, whether or not that failed.
        """
        check_event(event)
        if event == CLOCK_EVENT:
            check_time(value)
        if (location is _NOT_GIVEN) == (event == SIGNAL):
            raise Refused("a signal, and no other event, has a location it arrived at")
        if not self._own.begun():
            raise Refused("this world has not begun")
        arguments = {"event": event, "value": copied(value)}
        with self._own.reading():
            if event == SIGNAL:
                self._container_key(location)  # it exists
            awaited = [(obj, wait) for obj, wait in self._waiting() if wait["event"] == event
                       and (event != CLOCK_EVENT or wait["time"] <= value)
                       and (event != SIGNAL or self.location(obj) == location)]
        for obj, wait in awaited:
            def take(obj: WorldObject = obj, wait: dict[str, Any] = wait) -> None:
                try:
                    waits = self._waits(obj)
                except NoSuchObject:
                    raise _NotAwaited from None
                if wait not in waits:
                    raise _NotAwaited
                if event == CLOCK_EVENT:
                    self._set_waits(obj, [other for other in waits if other != wait])

            self._awaken(Event(event), obj, wait["program"], arguments, take, once=event == CLOCK_EVENT)

    def _awaken(self, cause: Cause, obj: WorldObject, program: str, arguments: Mapping[str, Any],
                take: Callable[[], None], *, once: bool) -> None:
        """Execute a program for a startup or an event. `take` is called as part of the same change: it raises
        `_NotAwaited` when there is nothing to execute any more, and if this happens only `once`, notes that it did."""
        try:
            self._execute_program(cause, obj, program, arguments, take)
        except _NotAwaited:
            pass
        except WorldError as err:
            _LOG.warning("%s: %r was not executed: %s", cause, program, err)
            if once:
                try:
                    with self._changing():
                        take()
                except _NotAwaited:
                    pass

    def _execute_program(self, cause: Cause, obj: WorldObject, program: str, arguments: Mapping[str, Any],
                         first: Callable[[], None] = lambda: None) -> Any:
        """Execute a program of an object as one change, which begins with `first`, and return its result. Only
        `begin` and `event_occurred` lead here.

        `permissions` is about objects that call, so it does not apply here; it does to every call this causes.
        Raises `WorldError` when a program on the way fails or something is refused. Whatever is raised, the
        world is as it was and nothing is recorded.
        """
        tree = ExecutionTree(self, 0)
        try:
            with self._changing():
                if not self._own.begun():
                    raise Refused("this world has not begun")
                first()
                tree = ExecutionTree(self, self._own.last_execution() + 1)
                result = tree.execute(cause, obj, program, arguments)
                self._own.record([(execution.number, execution.text()) for execution in tree.executions])
        except Stopped as stopped:
            _LOG.info("no effect: %s", tree.failure)
            raise tree.failure from stopped.__cause__
        except WorldError as err:
            _LOG.info("no effect: %s", err)
            raise
        finally:
            tree.stop(Refused("the execution is over"))
        return result

    @contextmanager
    def initial_state(self) -> Iterator[Callable[..., WorldObject]]:
        """Only for the state a world begins with: gives `create(container, name, content)`, which creates an
        object without an execution. Refused once this world has begun. The state is there when the block ends,
        or none of it if the block raises."""
        with self._changing():
            if self._own.begun():
                raise Refused("this world has begun: it changes only by the execution of programs")
            over = False

            def create(container: WorldObject | None, name: str, content: Mapping[str, Any] | None = None) -> WorldObject:
                if over:
                    raise Refused("the initial state is complete")
                return self._create(container, name, {} if content is None else content)

            try:
                yield create
            finally:
                over = True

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
            for backend in self._attached.values():
                backend.commit()

    def _begin_change(self) -> None:
        number = self._own.changes() + 1
        for name, backend in self._attached.items():
            backend.begin(self._undo / name.encode("utf-8", "surrogatepass").hex(), number)

    def _rollback(self) -> None:
        for name, backend in self._attached.items():
            try:
                backend.rollback()
            except Exception:  # the next change begins with undoing it
                _LOG.exception("%r is not yet as it was", name)

    def _create(self, container: WorldObject | None, name: str, content: Mapping[str, Any]) -> WorldObject:
        _check_name(name)
        if not isinstance(content, Mapping):
            raise Refused("the content of an object is named fields")
        if content.get("location") is not None:
            raise Refused("the current location of a new object is its container")
        if content.get("waits") is not None:
            raise Refused("a new object waits for nothing: only its own programs make it wait for an event")
        if not isinstance(content.get("startup"), (str, type(None))):
            raise Refused("the field 'startup' is the name of a program")
        backend, key = self._container_key(container)
        if container is None and name in self._attached:
            raise Refused(f"the name {name!r} is taken")
        return WorldObject(self._id, backend, self._backend(backend).create(key, name, content))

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
        backend = self._backend(obj.backend)
        if obj.key == backend.top:
            raise Refused(f"{obj.backend!r} is stored outside this world's folder and stays as long as it is attached")
        backend.remove(obj.key)

    # Reading.

    def container(self, obj: WorldObject) -> WorldObject | None:
        """The object that contains this one."""
        return self._entry(obj)[0]

    def components(self, container: WorldObject | None = None) -> Iterator[tuple[str, WorldObject]]:
        """The name of each object a container contains, and the object, read as they are asked for."""
        backend, key = self._container_key(container)

        def listing() -> Iterator[tuple[str, WorldObject]]:
            for name, found in self._backend(backend).components(key):
                yield name, WorldObject(self._id, backend, found)
            if container is None:
                for name, attached in self._attached.items():
                    yield name, WorldObject(self._id, name, attached.top)

        return listing()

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
                for wait in self._waits(obj):
                    yield obj, wait

    def _waits(self, obj: WorldObject) -> list[dict[str, Any]]:
        self._entry(obj)
        return self._backend(obj.backend).waits(obj.key) or []

    def content(self, obj: WorldObject) -> dict[str, Any]:
        """The content of an object: named fields, those that its storage keeps."""
        self._entry(obj)
        return self._backend(obj.backend).content(obj.key)

    def programs(self, obj: WorldObject) -> list[str]:
        """The names of the programs of an object, and nothing else of its content."""
        return [name for name, found in self._stretches(obj).items() if not _why_not_a_program(found)]

    def executions(self, after: int = 0) -> Iterator[Execution]:
        """The record of every execution with a higher number than `after`, in the order they began."""
        while page := self._own.executions(after, 256):
            for after, text in page:
                yield Execution.from_text(after, text, self._named)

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

    # One tree over the world's own storage and the attached backends.

    def _backend(self, name: str) -> Backend:
        if name == "":
            return self._own
        if name not in self._attached:
            raise NoSuchObject(f"nothing is attached as {name!r}")
        return self._attached[name]

    def _backends(self) -> Iterator[tuple[str, Backend]]:
        yield "", self._own
        yield from self._attached.items()

    def _container_key(self, container: WorldObject | None) -> tuple[str, str]:
        """The backend and key of a container that exists."""
        if container is None:
            return "", self._own.top
        self._entry(container)
        return container.backend, container.key

    def _component(self, container: WorldObject | None, name: str) -> WorldObject | None:
        _check_name(name)
        if container is None and name in self._attached:
            return WorldObject(self._id, name, self._attached[name].top)
        backend, key = self._container_key(container)
        found = self._backend(backend).component(key, name)
        return None if found is None else WorldObject(self._id, backend, found)

    def _entry(self, obj: WorldObject) -> tuple[WorldObject | None, str]:
        """The container and the name of an object that exists in this world."""
        if not isinstance(obj, WorldObject):
            raise TypeError(f"not an object of a world: {obj!r}")
        if obj.world != self._id:
            raise Refused("the object belongs to another world")
        backend = self._backend(obj.backend)
        if obj.backend and obj.key == backend.top:
            return None, obj.backend
        found = None if obj.key == backend.top else backend.entry(obj.key)
        if found is None:
            raise NoSuchObject("the object is gone")
        key, name = found
        if not obj.backend and key == backend.top:
            return None, name
        return WorldObject(self._id, obj.backend, key), name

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


def open_world(identity) -> World:
    """The world of one agent, kept in its identity's folder. The files of the agent's own work
    directory are objects of it, below `/workspace`."""
    return World(identity.directory / "world", attached={"workspace": WorkDirectory(identity.workspace_dir())})

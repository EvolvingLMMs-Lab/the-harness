"""Objects, containment, paths, and the execution of programs.

An object is a stretch of storage. An object can contain objects; each object is contained in exactly
one object or stands at the top level, so a world is a tree. A path names an object by going from the
top level (`/chats/ada`) or from a given object (`../notes`) through one containment after another,
spelled as in a file system.

A world belongs to one agent and one folder on disk. Two worlds share nothing: there is no list of
worlds, and an object of one is refused by the other.

A world changes only while a program of one of its objects is executed. An execution begun from outside
takes effect together with everything it causes, or not at all. The one exception is the state a world
begins with, `World.initial_state`, which is over with the first execution.

In every signature below, `None` in place of an object means the top level.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness_agent.world.backends import (Backend, NoSuchObject, NoSuchProgram, Refused, WorkDirectory, WorldError,
                                          WorldStore)
from harness_agent.world.programs import PARAMETERS, Execution, Run, Stopped
from harness_agent.world.sandbox import source_error

_LOG = logging.getLogger(__name__)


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

    What begins with an underscore changes the world or serves an execution. It is for `programs.Own`.
    """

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
                if self._own.part(self._own.top, name) is not None:
                    raise Refused(f"the world already has an object named {name!r} at the top level")
            with self._own.transaction():  # undoes what a crash cut short
                self._begin()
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

    def execute(self, obj: WorldObject, program: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """Execute a program of an object, from outside the world, and return its result.

        `access` is about objects that call, so it does not apply here; it does to every call this causes.
        Raises `WorldError` when a program on the way fails or something is refused. Whatever is raised, the
        world is as it was and nothing is recorded.
        """
        run = Run(self, 0)
        try:
            with self._changing():
                run = Run(self, self._own.last_execution() + 1)
                result = run.execute(None, obj, program, {} if arguments is None else arguments)
                self._own.record([(execution.number, execution.text()) for execution in run.executions])
        except Stopped as stopped:
            _LOG.info("no effect: %s", run.failure)
            raise run.failure from stopped.__cause__
        except WorldError as err:
            _LOG.info("no effect: %s", err)
            raise
        finally:
            run.stop(Refused("the execution is over"))
        return result

    @contextmanager
    def initial_state(self) -> Iterator[Callable[..., WorldObject]]:
        """Only for the state a world begins with: gives `create(container, name, content)`, which creates an
        object without an execution. Refused once a program was executed in this world. The state is there when
        the block ends, or none of it if the block raises."""
        with self._changing():
            if self._own.last_execution():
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
                self._begin()
                yield
                self._own.commit()  # decides: before it everything is undone, after it nothing is
            except BaseException:
                self._rollback()
                raise
            for backend in self._attached.values():
                backend.commit()

    def _begin(self) -> None:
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
        backend, key = self._place(container)
        if container is None and name in self._attached:
            raise Refused(f"the name {name!r} is taken")
        return WorldObject(self._id, backend, self._backend(backend).create(key, name, content))

    def _change(self, obj: WorldObject, content: Mapping[str, Any]) -> None:
        if not isinstance(content, Mapping):
            raise Refused("the content of an object is named fields")
        self._entry(obj)
        self._backend(obj.backend).change(obj.key, content)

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

    def parts(self, container: WorldObject | None = None) -> Iterator[tuple[str, WorldObject]]:
        """The name of each object a container contains, and the object, read as they are asked for."""
        backend, key = self._place(container)

        def listing() -> Iterator[tuple[str, WorldObject]]:
            for name, found in self._backend(backend).parts(key):
                yield name, WorldObject(self._id, backend, found)
            if container is None:
                for name, attached in self._attached.items():
                    yield name, WorldObject(self._id, name, attached.top)

        return listing()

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
            found = self._part(here, step)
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

    def _access(self, obj: WorldObject) -> Any:
        self._entry(obj)
        return self._backend(obj.backend).access(obj.key)

    def _named(self, id: str) -> WorldObject:
        backend, attached, key = id.partition("/")
        return WorldObject(self._id, backend, key) if attached else WorldObject(self._id, "", id)

    # One tree over the world's own storage and the attached backends.

    def _backend(self, name: str) -> Backend:
        if name == "":
            return self._own
        if name not in self._attached:
            raise NoSuchObject(f"nothing is attached as {name!r}")
        return self._attached[name]

    def _place(self, container: WorldObject | None) -> tuple[str, str]:
        """The backend and key of a container that exists."""
        if container is None:
            return "", self._own.top
        self._entry(container)
        return container.backend, container.key

    def _part(self, container: WorldObject | None, name: str) -> WorldObject | None:
        if container is None and name in self._attached:
            return WorldObject(self._id, name, self._attached[name].top)
        backend, key = self._place(container)
        found = self._backend(backend).part(key, name)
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

"""Objects, containment and paths.

An object is a stretch of storage. An object can contain objects; each object is contained in exactly
one object or stands at the top level, so a world is a tree. A path names an object by going from the
top level (`/chats/ada`) or from a given object (`../notes`) through one containment after another,
spelled as in a file system.

A world belongs to one agent and one folder on disk. Two worlds share nothing: there is no list of
worlds, and an object of one is refused by the other. What an open world contains changes only
through `World.apply`.

In every signature below, `None` in place of an object means the top level.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harness_agent.world.backends import Backend, NoSuchObject, Refused, WorkDirectory, WorldStore


@dataclass(frozen=True)
class WorldObject:
    """Names one object of one world. Holds no content; ask the world."""

    world: str
    backend: str  # the name of the object an attached backend stands behind; "" for the world's own storage
    key: str


@dataclass(frozen=True)
class Create:
    """An object begins to exist in a container."""

    container: WorldObject | None
    name: str
    content: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Remove:
    """An object, and everything it contains, stops existing."""

    object: WorldObject


Change = Create | Remove


class World:
    """The world stored in the folder `root`, created there on first opening.

    `attached` gives objects of the top level that are stored elsewhere, by name. It belongs to the code
    that opens the world, and only for storage that nothing but this world changes; an open world
    has no operation that attaches more.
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
        self._own = WorldStore(folder / "world.db")
        for name in self._attached:
            if self._own.part(self._own.top, name) is not None:
                self.close()
                raise Refused(f"the world already has an object named {name!r} at the top level")

    def close(self) -> None:
        self._own.close()

    def __enter__(self) -> World:
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    # Changes.

    def apply(self, change: Change) -> WorldObject | None:
        """Carry out one change. Every change of the world passes here, and nowhere else."""
        if isinstance(change, Create):
            _check_name(change.name)
            backend, key = self._place(change.container)
            if change.container is None and change.name in self._attached:
                raise Refused(f"the name {change.name!r} is taken")
            made = self._backend(backend).create(key, change.name, change.content)
            return WorldObject(self._id, backend, made)
        if isinstance(change, Remove):
            self._entry(change.object)
            backend, key = change.object.backend, change.object.key
            if key == self._backend(backend).top:
                raise Refused(f"{backend!r} is stored outside this world's folder and stays as long as it is attached")
            self._backend(backend).remove(key)
            return None
        raise TypeError(f"not a change of the world: {change!r}")

    def create(self, container: WorldObject | None, name: str, content: Mapping[str, Any] | None = None) -> WorldObject:
        """Create an object in a container."""
        return self.apply(Create(container, name, {} if content is None else content))

    def remove(self, obj: WorldObject) -> None:
        """Remove an object together with everything it contains."""
        self.apply(Remove(obj))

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


def _check_name(name: str) -> None:
    if not isinstance(name, str) or name in ("", ".", "..") or "/" in name:
        raise Refused(f"{name!r} cannot name an object: a name is text without '/', and not '.' or '..'")


def open_world(identity) -> World:
    """The world of one agent, kept in its identity's folder. The files of the agent's own work
    directory are objects of it, below `/workspace`."""
    return World(identity.directory / "world", attached={"workspace": WorkDirectory(identity.workspace_dir())})

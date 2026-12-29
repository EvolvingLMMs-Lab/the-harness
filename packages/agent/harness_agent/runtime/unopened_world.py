"""What the App of a world has, read from the files of that world while it is not open: of one that cannot be opened any more and was put aside, or of that of an agent which does not
run. Nothing is executed for it, and what there is stays. If an earlier version wrote it, it is given in the words of now. The file is opened once, whoever reads in it."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness_agent.app import ObjectStore, natives
from harness_agent.app.upgrade import written_as_now
from harness_agent.memory.state import read


@dataclass(frozen=True)
class Kept:
    """An object in it."""

    store: ObjectStore
    key: str

    def content(self) -> dict[str, Any]:
        return written_as_now(self.store.content(self.key))

    def components(self) -> list[tuple[str, Kept]]:
        """What it contains, by the names, in the order it was created."""
        return [(name, Kept(self.store, key)) for name, key in self.store.components(self.key)]

    def numbered(self) -> list[tuple[str, Kept]]:
        """Those whose name is a number, in the order of these."""
        return sorted((one for one in self.components() if one[0].isdecimal()), key=lambda one: int(one[0]))

    def component(self, name: str) -> Kept | None:
        return None if (key := self.store.component(self.key, name)) is None else Kept(self.store, key)


class UnopenedWorld:
    """`folder` is where the storage of the world is. `moved` is for who brings something from it into another world: the path it has there, by the one it has here."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.name = folder, folder.name
        self.moved: dict[str, str] = {}
        self._store: ObjectStore | None = None

    def __enter__(self) -> UnopenedWorld:
        return self

    def __exit__(self, *_error: Any) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    def app(self) -> Kept | None:
        """The App; None if this world has none."""
        if self._store is None:
            if not (file := self.folder / "app.db").is_file():
                return None
            self._store = ObjectStore(file, natives())
        return Kept(self._store, self._store.top)

    def component(self, name: str) -> Kept | None:
        """What is in the App under this name."""
        return None if (app := self.app()) is None else app.component(name)

    def contents(self, name: str) -> Iterator[tuple[str, dict[str, Any]]]:
        """What each object in a component of the App whose name is a number has, in the order of these."""
        if (component := self.component(name)) is not None:
            yield from ((number, held.content()) for number, held in component.numbered())

    def beside(self, name: str, default: Any) -> Any:
        """What is in a file beside the world."""
        return read(self.folder / name, default, recover=True)


__all__ = ["Kept", "UnopenedWorld"]

"""What lies outside an agent's world for one component of its App: the same few things for each of them (`LifeComponent`).

In the App a component is one `Component` in a list (`harness_agent.app.initial_state`). Out here it is one of these, in the list `Life.components`, and
whoever opens the world, closes it or has it go on goes through that list and names none of them. What a component has nothing to do for it does not write.

The order of the list is that in which a world gets what was in one that was put aside: what is about something comes after that.

`Missed` has a world get what happened elsewhere while it was stopped, or before it was opened: the same way whatever it comes from."""

from __future__ import annotations

import os
import threading
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.app import exchanged
from harness_agent.memory.state import read, save
from harness_agent.world import Occurred, WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life
    from harness_agent.runtime.unopened_world import UnopenedWorld

AT_MOST = 100  # how many of the last things that a world has missed of one source it gets. CHOICE, REPLACEABLE

# What a world lacks of a source, the earliest first: each has one thing occur in the world. It is called with the lock of the world, while that goes on.
Lacking = Callable[[Any], Iterable[Callable[[], Any]]]


class LifeComponent:
    """`KEEPS` is what a world has for it, as a warning says that it was not brought into a new one."""

    KEEPS = ""

    def __init__(self, life: Life) -> None:
        self._life = life
        self.missed: Missed | None = None  # what gives the world what it lacks, if there is something outside that it can lack

    # What happens to the world. All of it in the thread that does it, with the lock of the world.

    def world_opened(self, folder: Path) -> None:
        """A world was opened, whose storage is in this folder. It has not gone on yet. What was known of another is not so in this one."""
        self.world_changed()

    def world_changed(self) -> None:
        """Something was done in the world, or it was closed."""

    def world_will_go_on(self) -> None:
        """The world goes on, and what came while it was stopped has not entered yet."""

    def held_entered(self, value: dict[str, Any], occurred: Occurred) -> None:
        """An external event that came while the world was stopped has entered now, or has not, as `occurred` says."""

    def world_goes_on(self) -> None:
        """All of that has entered. This is not to wait for anything."""
        self.bring_over()
        if self.missed is not None:
            self.missed.look()

    # What was kept elsewhere.

    def bring_over(self) -> None:
        """What earlier versions kept in files of the identity comes into the world, once."""

    def bring_from(self, before: UnopenedWorld) -> None:
        """What can still be read of a world that was put aside comes into this one. It can have been cut short before."""

    def _must_occur(self, component: str, kind: str, **value: Any) -> dict[str, Any]:
        """Have an external event occur that has to: gives what the App made of it, and a `WorldError` says why it did not enter."""
        occurred = self._life._world_event(exchanged(component, kind, **value))
        if not occurred.entered:
            raise WorldError(occurred.reason)
        return self._life.world_happened(occurred)

    def _bring_files(self, file: Path, *, marker: str, called: str, rows: Callable[[Any], Iterable[dict[str, Any]]], bring: Callable[[dict[str, Any]], str | None],
                     with_it: Iterable[Path] = ()) -> None:
        """Create in the world what an earlier version kept in a file, once. `rows` gives it from what is in the file, each with its `id`, and `bring` creates one and gives its path.
        The file stays, and what is `with_it`, under another name; and `marker` says that it was done, and under `called` which object each of them is now."""
        life = self._life
        note = life.identity.directory / marker
        state = read(note, {"done": False, called: {}}, recover=True)
        if state["done"] or not file.is_file() or life.world is None:
            return
        try:
            found = list(rows(read(file, None)))
        except (ValueError, LookupError, TypeError, AttributeError) as error:
            life._world_warning(f"{file.name} cannot be read, and the {self.KEEPS} in it are not in the world: {error}")
            return
        for row in found:
            if (id := row.get("id")) in state[called]:
                continue
            try:
                path = bring(row)
            except (WorldError, OSError, LookupError, TypeError, ValueError, AttributeError) as error:
                life._world_warning(f"one of the {self.KEEPS} in {file.name} is not in the world: {row.get('title') or id!r}: {error}")
                path = None
            state[called][id] = path
            save(note, state)
        save(note, state | {"done": True})
        for one in (file, *with_it):
            if one.exists():
                os.replace(one, one.with_name(f"{one.name}.moved"))


class Missed:
    """Has the world of a life get what it lacks of one source.

    Whoever knows that there can be something calls `look`, from any thread, and waits for nothing. The thread of the loop does it: one thing in each turn, so what else comes to
    this life meanwhile does not wait for all of them, and nothing can come in between while one enters. `lacking(of)` says what there is. It is asked there too, so it looks into no
    other world: for that it has the other life say it, in the thread of that one, which calls `look` with what it says. `of` is what is to be looked at, None for all there is; what is the
    same as the last that is still to be looked at is not noted again.

    While the world is stopped nothing is done: when it goes on `look` is called for all there is."""

    def __init__(self, life: Life, what: str, lacking: Lacking) -> None:
        self._life, self._what, self._lacking = life, what, lacking
        self._lock = threading.Lock()  # for these two; nothing else is done while it is held
        self._ahead: deque[Any] = deque()
        self._over = threading.Event()  # set unless something is still to be looked at
        self._over.set()
        self._left: Iterator[Callable[[], Any]] | None = None  # of what is looked at now, in the thread of the loop
        self._world: Any = None  # the one that this is of

    def look(self, of: Any = None) -> None:
        with self._lock:
            if not self._ahead or self._ahead[-1] != of:
                self._ahead.append(of)
            if not self._over.is_set():
                return
            self._over.clear()
        self._life.in_turn(self._turn)

    def over(self, wait: float) -> bool:
        """Whether all that `look` was called for was looked at, at the latest after `wait` seconds. Not for the thread of the loop."""
        return self._over.wait(wait)

    def _turn(self) -> None:
        if self._next():
            self._life.in_turn(self._turn)

    def _next(self) -> bool:
        """Have one thing enter. Whether there can be more."""
        life = self._life
        with self._lock:
            if self._left is None or self._world is not life.world:
                self._left = None
                if life.world is None or life._world_stopped or life.closing.is_set():
                    self._ahead.clear()
                if not self._ahead:
                    self._world = None
                    self._over.set()
                    return False
                of, self._world = self._ahead.popleft(), life.world
        try:
            if self._left is None:
                self._left = iter(self._lacking(of))
            if (enter := next(self._left, None)) is None:
                self._left = None
            else:
                self._enters(enter)
        except Exception as error:
            self._left = None
            life._world_warning(f"{self._what} are not all in the world: {type(error).__name__}: {error}")
        return True

    def _enters(self, enter: Callable[[], Any]) -> None:
        with self._life._world_lock:
            if self._life.world is self._world and not self._life._world_stopped:
                enter()
            else:
                self._left = None

    def now(self) -> None:
        """All there is, at once, for who calls this in the thread of the loop and cannot go on before."""
        life = self._life
        try:
            if life.world is None or life._world_stopped:
                return
            for enter in self._lacking(None):
                with life._world_lock:
                    if life.world is None or life._world_stopped:
                        return
                    enter()
        except Exception as error:
            life._world_warning(f"{self._what} are not all in the world: {type(error).__name__}: {error}")


__all__ = ["AT_MOST", "LifeComponent", "Missed"]

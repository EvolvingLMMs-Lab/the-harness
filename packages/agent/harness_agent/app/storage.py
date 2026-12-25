"""Where the components of the App, and the Agent, are stored: objects in a file of their own, with programs written in Python."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness_agent.world.backends import Native, WorldError, WorldStore

_LOG = logging.getLogger(__name__)


class ObjectStore(WorldStore):
    """The same storage as the world's own, in another file, as a backend to attach.

    A program in a content is source, as in every object, or `{"native": name}`: the function registered with this
    storage under that name. A name nothing is registered under is no program.

    What a change of the world does here is one SQLite transaction, open until the world has decided. The
    world commits its own file first, so a crash in between would lose this part. Each step is therefore noted on
    disk before it returns, in the folder the world gives, and the next change begins with carrying out again what
    was committed there and is not in this file. A change that is not committed leaves the file as it was.

    The signals of the objects here are kept in the world's own file, so this one has the format from before there were any.
    """

    FORMAT = 7
    UPGRADED = ()

    def __init__(self, file: Path | str, natives: Mapping[str, Native] | None = None) -> None:
        Path(file).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(file)
        self._file = str(file)
        self._natives = dict(natives or {})
        self._number: int | None = None  # of the change under way
        self._notes: Path | None = None  # what it did so far, a line for each step
        self._noted = False

    def _begin_format(self) -> None:
        self._db.execute(f"PRAGMA user_version={self.FORMAT}")

    def programs(self, key: str) -> Mapping[str, Any]:
        return {name: self._function(found) for name, found in super().programs(key).items()}

    def _function(self, found: Any) -> Any:
        if isinstance(found, dict) and set(found) == {"native"} and isinstance(found["native"], str):
            return self._natives.get(found["native"], found)
        return found

    # A change of the world. The lock keeps other threads from reading what is not decided yet.

    def begin(self, folder: Path, number: int) -> None:
        self._lock.acquire()
        self._number, self._notes, self._noted = number, folder / str(number), False
        try:
            if self._db.in_transaction:  # the last commit did not succeed; its notes are there
                self._db.execute("ROLLBACK")
            for left in sorted(folder.iterdir()) if folder.is_dir() else ():
                if int(left.name) < number:
                    self._carry_out_again(left)
                    self._clear_away(left)
                else:  # it was not committed, and must be gone before a change with its number can be
                    left.unlink()
            self._db.execute("BEGIN IMMEDIATE")
        except BaseException as err:
            self._over()
            if isinstance(err, (sqlite3.OperationalError, OSError)):
                raise WorldError(f"{os.path.basename(self._file)} cannot be changed now: {err}") from None
            raise

    def commit(self) -> None:
        try:
            if self._noted:
                self._committed(self._number)
                self._clear_away(self._notes)
            else:
                self._db.execute("ROLLBACK")
        except sqlite3.Error as err:  # the world has decided: the next change begins with doing it again
            _LOG.warning("the change is written later: %s", err)
        finally:
            self._over()

    def rollback(self) -> None:
        if self._number is None:
            return
        try:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            if self._noted:
                self._clear_away(self._notes)
        finally:
            self._over()

    def _over(self) -> None:
        self._number = self._notes = None
        self._lock.release()

    def _committed(self, number: int) -> None:
        self._db.execute("UPDATE world SET changes = ?", (number,))
        self._db.execute("COMMIT")

    def _carry_out_again(self, notes: Path) -> None:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            if self.changes() >= int(notes.name):  # only the notes were left
                return
            steps = {"create": super().create, "change": super().change, "remove": super().remove}
            for line in notes.read_text(encoding="utf-8").splitlines():
                step, *given = json.loads(line)
                steps[step](*given)  # a new object gets the key it had: the keys are given in order
            self._committed(int(notes.name))
        finally:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")

    def _note(self, *step: Any) -> None:
        if self._number is None:
            raise RuntimeError("the objects change only as part of a change of the world")
        self._notes.parent.mkdir(parents=True, exist_ok=True)
        mode, self._noted = "ab" if self._noted else "wb", True
        with open(self._notes, mode) as out:
            out.write(json.dumps(step).encode() + b"\n")
            out.flush()
            os.fsync(out.fileno())

    @staticmethod
    def _clear_away(notes: Path) -> None:
        try:
            notes.unlink(missing_ok=True)
            for folder in (notes.parent, notes.parent.parent):
                folder.rmdir()
        except OSError:
            pass  # not empty, or still in use: looked at again when the next change begins

    def create(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        made = super().create(key, name, content)
        self._note("create", key, name, dict(content))
        return made

    def change(self, key: str, content: Mapping[str, Any]) -> None:
        super().change(key, content)
        self._note("change", key, dict(content))

    def remove(self, key: str) -> None:
        super().remove(key)
        self._note("remove", key)

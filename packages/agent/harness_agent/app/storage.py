"""Where the components of the App, and the Agent, are stored: objects in a file of their own, with programs written in Python."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any, BinaryIO

from harness_agent.world.backends import Native, WorldError, WorldStore, with_permissions

_LOG = logging.getLogger(__name__)


class ObjectStore(WorldStore):
    """The same storage as the world's own, in another file, as a backend to attach.

    A program in a content is source, as in every object, or `{"native": name}`: the function registered with this
    storage under that name. A name nothing is registered under is no program. A function can also be registered under a source, that of a program which it
    takes the place of. The object whose components this storage gives can have such programs too, wherever it is stored itself (`function`).

    What a change of the world does here is one SQLite transaction, open until the world has decided. The
    world commits its own file first, so a crash in between would lose this part. Each step is therefore noted in
    the folder the world gives, all of it is on the disk before the world decides, and the next change begins with carrying out again what
    was committed there and is not in this file. A change that is not committed leaves the file as it was.

    The signals of the objects here are kept in the world's own file, so this one has the format from before there were any. Until the first
    object is created with permissions, nothing is noted here of which ones were created without: all were. An earlier version cannot come back to
    this file, as it does not open the world's own.
    """

    FORMAT = 7
    UPGRADED = ()

    def __init__(self, file: Path | str, natives: Mapping[str, Native] | None = None) -> None:
        Path(file).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(file)
        self._add_place_apart()  # an earlier version made the file without
        self._file = str(file)
        self._natives = dict(natives or {})
        self._number: int | None = None  # of the change under way
        self._notes: Path | None = None  # what it did so far, a line for each step
        self._out: BinaryIO | None = None  # where that is written, from the first step on

    def _begin_format(self) -> None:
        self._db.execute(f"PRAGMA user_version={self.FORMAT}")

    def programs(self, key: str) -> Mapping[str, Any]:
        return {name: self.function(found) for name, found in super().programs(key).items()}

    def function(self, found: Any) -> Any:
        """The function that a program is, or the program as it is written."""
        if isinstance(found, dict) and set(found) == {"native"} and isinstance(found["native"], str):
            return self._natives.get(found["native"], found)
        return self._natives.get(found, found) if isinstance(found, str) else found

    # A change of the world. The lock keeps other threads from reading what is not decided yet.

    def begin(self, folder: Path, number: int) -> None:
        self._lock.acquire()
        self._number, self._notes = number, folder / str(number)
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

    def prepare(self) -> None:
        if self._out is not None:
            self._out.flush()
            os.fsync(self._out.fileno())
            self._out.close()

    def commit(self) -> None:
        try:
            if self._out is not None:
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
            if self._out is not None:
                self._out.close()
                self._clear_away(self._notes)
        finally:
            self._over()

    def savepoint(self) -> int:
        super().savepoint()
        return 0 if self._out is None else self._out.tell()

    def rollback_to(self, savepoint: int) -> None:
        if self._out is not None:
            self._out.seek(savepoint)
            self._out.truncate()
        super().rollback_to(savepoint)

    def _give_no_key_up_to(self, last: int) -> None:
        super()._give_no_key_up_to(last)
        self._note("give no key up to", last)

    def _over(self) -> None:
        self._number = self._notes = self._out = None
        self._lock.release()

    def _committed(self, number: int) -> None:
        self._db.execute("UPDATE world SET changes = ?", (number,))
        self._db.execute("COMMIT")

    def _carry_out_again(self, notes: Path) -> None:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            if self.changes() >= int(notes.name):  # only the notes were left
                return
            # "create" and "change" with a whole content are of an earlier version.
            steps = {"create": self._insert, "change": super().change, "create stored": self._insert_stored, "change stored": self._change_stored, "remove": super().remove, "note earlier": self._note_earlier,
                     "give no key up to": super()._give_no_key_up_to}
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
        if self._out is None:
            self._notes.parent.mkdir(parents=True, exist_ok=True)
            self._out = open(self._notes, "wb")
        self._out.write(json.dumps(step).encode() + b"\n")

    @staticmethod
    def _clear_away(notes: Path) -> None:
        try:
            notes.unlink(missing_ok=True)
            for folder in (notes.parent, notes.parent.parent):
                folder.rmdir()
        except OSError:
            pass  # not empty, or still in use: looked at again when the next change begins

    def create(self, key: str, name: str, content: Mapping[str, Any]) -> str:
        if self._last_earlier() is None:
            self._note_earlier()
            self._note("note earlier")
        content, texts = self._as_stored(with_permissions(content))
        made = self._insert_stored(key, name, content, texts)
        self._note("create stored", key, name, content, texts)
        return made

    def change(self, key: str, content: Mapping[str, Any]) -> None:
        content, texts = self._as_stored(content)
        self._note("change stored", key, content, self._change_stored(key, content, texts))

    def remove(self, key: str) -> None:
        super().remove(key)
        self._note("remove", key)

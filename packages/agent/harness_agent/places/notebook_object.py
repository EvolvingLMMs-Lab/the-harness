"""The agent itself as an equal world object: its own notebook.

`NotebookWorldObject` holds the notes each agent leaves for itself. It implements the `WorldObject`
protocol of `world_substrate.py` and is mounted in a `SharedSubstrate` like the App, the browser and
the Terminal; the world kernel never imports it.

* Four actions, each on the acting agent's own notebook only: `leave_note`, `read_note`, `list_notes`
  and `remove_note`.
* A notebook is its agent's alone: `view(actor_id)` shows that agent's notes and nobody else's, and the
  record of every action is visible to the agent that did it only. A note of someone else is refused with
  the same words as a note that does not exist.
* What a receipt declares: leaving a note leaves the note, by its id (`data["wrote"]`); there is no place
  others could add to, so no `data["wrote_in"]`. The references given with a note are cited by it and
  reading a note reads it in, so both are declared as used (`data["used"]`). Listing and removing declare
  nothing, and neither does an action that failed.
* A note's id is unique among the notes of all agents and is not given again after the note is removed.
* The notes are kept one file per agent under a directory of the system's own. A directory inside the
  personal root, any actor's own space or a mounted root, where agents write, is refused.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from harness.sdk import atomic_write
from harness_agent.places.world_substrate import (
    USED,
    WROTE,
    BoundaryViolationError,
    SharedSubstrate,
    WorldObjectSpec,
    WorldReceipt,
)

SCHEMA = "notebook-world-object-v1"
FIRST_LINE_CHARS = 200

_NOTE_ID = {"note_id": {"type": "string", "description": "Id of the note."}}


def _parameters(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


# Every action `invoke` takes: what it leaves or reads, and its arguments.
_ACTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "leave_note": (
        "Leaves a note in the actor's own notebook, visible to the actor alone, and returns its id.",
        _parameters({
            "text": {"type": "string", "description": "The text of the note."},
            "target_ids": {"type": "array", "items": {"type": "string"},
                           "description": "Ids or addresses of existing things it refers to."},
        }, "text")),
    "read_note": (
        "Reads the whole text of a note in the actor's own notebook, what it refers to and when it was left.",
        _parameters(_NOTE_ID, "note_id")),
    "list_notes": (
        f"Reads the id, the first line, cut at {FIRST_LINE_CHARS} characters, and the time of each note in the "
        "actor's own notebook.",
        _parameters({})),
    "remove_note": (
        "Removes a note from the actor's own notebook; its text is not kept there.", _parameters(_NOTE_ID, "note_id")),
}
ACTIONS = tuple(_ACTIONS)


def _sha(value: Any, n: int = 8) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()[:n]


class NotebookWorldObject:
    """Every agent's own notebook, mounted in a `SharedSubstrate` (kappa_ext=0, kappa_write=1)."""

    def __init__(
        self,
        substrate: SharedSubstrate,
        directory: str | Path,
        *,
        object_id: str = "notebook",
        vis: Sequence[str] = ("*",),
        clock: Callable[[], float] | None = None,
        space_of: str = "",
    ) -> None:
        """``space_of``: the actor whose personal space the addresses in its notes are resolved in
        (``SharedSubstrate.give_space``)."""
        self._space_of = space_of
        self._dir = Path(os.path.realpath(directory))
        for root in dict.fromkeys((substrate.personal_root, *substrate.roots_of(""))):
            if self._dir.is_relative_to(root):
                raise ValueError(f"the notebook directory {self._dir} is inside {root}, where agents write")
        self._substrate = substrate
        self._spec = WorldObjectSpec(id=object_id, kind="notebook", declared_action_count=len(ACTIONS),
                                     kappa_ext=0, kappa_write=1, vis=tuple(vis),
                                     cap=frozenset({"read", "reversible", "irreversible"}))
        self._clock = clock or substrate.now
        self._lock = threading.RLock()
        self._notes: dict[str, list[dict[str, Any]]] = {}  # by agent, in the order they were left

    # -- WorldObject protocol ------------------------------------------------

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        actor = actor_id.strip()
        return {"notes": [{**entry, "vis": [actor]} for entry in self._listing(actor)] if actor else []}

    def declared_actions(self, actor_id: str) -> list[dict[str, Any]]:
        del actor_id  # the same for everyone
        return [{"action": name, "description": text, "parameters": copy.deepcopy(parameters)}
                for name, (text, parameters) in _ACTIONS.items()]

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        actor = actor_id.strip()
        if not actor:
            raise BoundaryViolationError("a notebook belongs to an actor: an action on it requires an actor_id")
        if action not in ACTIONS:
            return self._receipt(actor, action, ok=False, outcome="err:action",
                                 error=f"unknown notebook action {action!r}; expected one of {list(ACTIONS)}")
        with self._lock:
            try:
                return getattr(self, f"_do_{action}")(actor, dict(args or {}))
            except (ValueError, TypeError) as exc:  # a refused request is recorded as a failed action, nothing changed
                return self._receipt(actor, action, ok=False, outcome="err:invalid", error=str(exc),
                                     data={"action_key": f"{action}:invalid"})

    # -- actions ---------------------------------------------------------------

    def _do_leave_note(self, actor: str, args: dict[str, Any]) -> WorldReceipt:
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("leave_note requires a text that is not empty")
        refs = self._references(args.get("target_ids"))
        note = {"id": f"note-{uuid.uuid4().hex}", "text": text, "target_ids": refs, "ts": self._clock()}
        self._keep(actor, [*self._own(actor), note])
        # An address a note refers to is not one this action opened or shared: it is declared as used and
        # stays out of the artifacts, which the substrate records as the event's own addresses.
        named = [ref for ref in refs if not any(mark in ref for mark in ("/", "\\", "file:"))]
        return self._receipt(actor, "leave_note", ok=True, outcome="left", ts=note["ts"], changed=True,
                             artifacts=(note["id"], *named),
                             data={"note_id": note["id"], "action_key": f"leave_note:{_sha([text, refs])}",
                                   WROTE: [note["id"]], **({USED: refs} if refs else {})})

    def _do_read_note(self, actor: str, args: dict[str, Any]) -> WorldReceipt:
        note = self._note(actor, args)
        return self._receipt(actor, "read_note", ok=True, outcome=f"content:{_sha(note['text'])}",
                             artifacts=(note["id"],),
                             data={"note": copy.deepcopy(note), "action_key": f"read_note:{note['id']}",
                                   USED: [note["id"]]})

    def _do_list_notes(self, actor: str, args: dict[str, Any]) -> WorldReceipt:
        del args
        notes = self._listing(actor)
        return self._receipt(actor, "list_notes", ok=True, outcome=f"notes:{_sha(notes)}",
                             data={"notes": notes, "action_key": "list_notes"})

    def _do_remove_note(self, actor: str, args: dict[str, Any]) -> WorldReceipt:
        note = self._note(actor, args)
        self._keep(actor, [kept for kept in self._own(actor) if kept["id"] != note["id"]])
        return self._receipt(actor, "remove_note", ok=True, outcome="removed", changed=True, artifacts=(note["id"],),
                             data={"note_id": note["id"], "action_key": f"remove_note:{note['id']}"})

    # -- internals ---------------------------------------------------------------

    def _note(self, actor: str, args: Mapping[str, Any]) -> dict[str, Any]:
        note_id = args.get("note_id")
        for note in self._own(actor):
            if note["id"] == note_id:
                return note
        raise ValueError(f"no note {note_id!r} in the actor's notebook")

    def _listing(self, actor: str) -> list[dict[str, Any]]:
        with self._lock:
            return [{"id": note["id"], "first_line": note["text"].strip().splitlines()[0][:FIRST_LINE_CHARS],
                     "ts": note["ts"]} for note in self._own(actor)]

    def _references(self, raw: Any) -> list[str]:
        """The distinct things a note refers to, a local file by the one address every object gives it."""
        if raw is None:
            return []
        if not isinstance(raw, list) or not all(isinstance(ref, str) and ref.strip() and "\x00" not in ref for ref in raw):
            raise ValueError("target_ids must be a list of ids or addresses")
        return list(dict.fromkeys(self._canonical(ref.strip()) for ref in raw))

    def _canonical(self, ref: str) -> str:
        if ref.lower().startswith("file:") or Path(ref).is_absolute():
            try:
                return self._substrate.resolve_uri(ref, self._space_of).as_uri()
            except BoundaryViolationError:  # only named here, never opened
                return ref
        return ref

    def _receipt(self, actor: str, action: str, *, ok: bool, outcome: str, error: str = "",
                 data: Mapping[str, Any] | None = None, artifacts: Sequence[str] = (), changed: bool = False,
                 ts: float | None = None) -> WorldReceipt:
        return WorldReceipt(ok=ok, object_id=self._spec.id, action=action, outcome_key=outcome,
                            delta_hash=_sha(self._own(actor), 64) if changed else "",
                            ts=self._clock() if ts is None else ts, artifacts=tuple(dict.fromkeys(artifacts)),
                            error=error, data=dict(data or {}), vis=(actor,))

    # -- one file per agent ------------------------------------------------------

    def _file(self, actor: str) -> Path:
        # Hashed: an actor's id need not be a file name, and two ids may differ only by case.
        return self._dir / f"{hashlib.sha256(actor.encode('utf-8')).hexdigest()}.json"

    def _own(self, actor: str) -> list[dict[str, Any]]:
        """The notes of `actor`, read from its file the first time they are asked for."""
        if actor not in self._notes:
            path = self._file(actor)
            if not path.is_file():
                return []
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("schema") != SCHEMA or raw.get("actor_id") != actor:
                raise RuntimeError(f"{path} is not the notebook of {actor!r} with schema {SCHEMA!r}")
            self._notes[actor] = raw["notes"]
        return self._notes[actor]

    def _keep(self, actor: str, notes: list[dict[str, Any]]) -> None:
        """Write the notes of `actor` first, so that nothing is held here that would be gone after a restart."""
        state = {"schema": SCHEMA, "actor_id": actor, "notes": notes}
        atomic_write(self._file(actor), json.dumps(state, ensure_ascii=False, sort_keys=True, indent=1))
        self._notes[actor] = notes

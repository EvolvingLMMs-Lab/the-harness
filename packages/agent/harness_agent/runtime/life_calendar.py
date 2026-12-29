"""The calendar of an agent as the frontends have it.

The entries are objects of the world, `/App/calendar/<number>` (`harness_agent.app.calendar`), and are kept nowhere else. They are
read here without a program being executed. One is shown as a row: `id` is its path, `title` the first line of its text and
`note` the rest, `by` who created it (`_BY`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.app import AGENT, APP, ObjectStore, exchanged, natives, participant_name
from harness_agent.app.calendar import CHANGE, CREATE, KEPT, NAME, REMOVE, REPEATS, _around, _nth
from harness_agent.app.exchange import created_for, event_key
from harness_agent.memory.state import read, save
from harness_agent.places.chats import MAIN
from harness_agent.runtime.world_exchange import PLATFORM, USER
from harness_agent.runtime.world_outside import Held
from harness_agent.world import Occurred, WorldError
from harness_agent.world.programs import RECORDED_TEXT

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

CALENDAR = f"/{APP}/{NAME}"
KINDS = ("goal", "task", "reminder", "plan")  # that the frontends give; an entry can have any
REMOVED = 50  # removals that are looked back on for one to be put back
FIELDS = ("text", "time", "repeat", "lasts", "kind")  # of an entry, that it is created with
PERSON = {"platform": PLATFORM, "account": USER}
AGENT_ITSELF = {"object": f"/{AGENT}"}
_NUMBER = re.compile(r"\d+(\.\d+)?")  # seconds written as text

A_TIME = "a time is an ISO time (2026-11-26T15:00), HH:MM, or seconds"

# How the frontends call who created an entry; everybody else by the name of the participant.
_BY = {participant_name(PERSON): "owner", f"/{AGENT}": "agent"}


def seconds(value: Any, now: float) -> float:
    """Seconds from a number, an ISO time, or HH:MM (today, or tomorrow when it has passed). A number can be written as text, as a
    command line or a query gives it; what is also an ISO date, such as 20261126, is the date."""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if len(text) <= 5 and ":" in text:
        hour, minute = map(int, text.split(":"))
        moment = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
        # Tomorrow is the next local date at that time, which is not always 24 hours later.
        return moment.timestamp() if moment.timestamp() > now else (moment + timedelta(days=1)).timestamp()
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        if not _NUMBER.fullmatch(text):
            raise
        return float(text)


def _time(value: Any, now: float) -> float:
    """`seconds`, or the problem that names what was given and is no time."""
    try:
        return seconds(value, now)
    except (ValueError, TypeError, OverflowError, OSError):
        raise Problem(A_TIME, f"not {value!r}", code="calendar_time") from None


def iso(at: float) -> str:
    return datetime.fromtimestamp(at).isoformat(timespec="minutes")


def text_of(title: Any, note: Any) -> str:
    title, note = " ".join(str(title or "").split()), str(note or "").strip()
    return f"{title}\n{note}" if note else title


def _creator_name(creator: dict[str, str]) -> str:
    name = creator["object"] if "object" in creator else participant_name(creator)
    return _BY.get(name, name)


def _times(row: dict[str, Any], low: float, high: float) -> list[float]:
    """The times of an entry in [low, high)."""
    first, repeat = row["at"], row["repeat"]
    if repeat is None:
        return [first] if low <= first < high else []
    n = max(0, int((low - first) // (REPEATS[repeat] * 86400)) - 1)  # a day can have an hour more or less
    found = []
    try:
        while (at := _nth(first, repeat, n)) < high:
            if at >= low:
                found.append(at)
            n += 1
    except (OverflowError, ValueError, OSError):  # the days after the last date there is are no days of a repeat
        pass
    return found


class LifeCalendar:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._rows: list[dict[str, Any]] | None = None  # as they were read last, until something is done in the world

    def world_changed(self) -> None:
        self._rows = None

    # Reading. Nothing is executed for it.

    def rows(self) -> list[dict[str, Any]]:
        """All entries, in the order they were created; no entries if no world is open."""
        rows = self._rows
        if rows is None:
            with self._life._world_lock:
                world = self._life.world
                if world is None:
                    return []
                found = [(name, world.content(entry)) for name, entry in world.components(world.resolve(CALENDAR))]
                rows = self._rows = [self._row(f"{CALENDAR}/{name}", own) for name, own in sorted(found, key=lambda one: int(one[0]))]
        return rows

    def find(self, entry: Any) -> dict[str, Any]:
        path = str(entry) if "/" in str(entry) else f"{CALENDAR}/{entry}"
        row = next((row for row in self.rows() if row["id"] == path), None)
        if row is None:
            raise ValueError(f"no calendar entry {entry!r}")
        return row

    def _row(self, path: str, own: dict[str, Any]) -> dict[str, Any]:
        title, _, note = own["text"].partition("\n")
        by = _creator_name(own["creator"])
        return {"id": path, "title": title, "at": own["time"],
                "until": own["time"] + own["lasts"] if own.get("lasts") else None,
                "kind": own.get("kind") or ("plan" if by == "agent" else "task"), "repeat": own["repeat"], "by": by, "chat": MAIN,
                "note": note, "created": own["created"], "done": own["due"],
                **({"missed": own["created"]} if own["time"] <= own["created"] else {})}

    def week(self, start=None, end=None, q=None) -> dict[str, Any]:
        """The entries between two times (default: this week, Monday first), with what happened then and what goes on. `q`: only
        those whose title or note holds that text (then the default stretch is a year back to a year ahead, and an entry
        that repeats is there once: its next time, or its last in the stretch)."""
        now = self._life.clock()
        wanted = str(q or "").strip().casefold()
        if start is None and wanted:
            start, end = now - 366 * 86400, (end if end is not None else now + 366 * 86400)
        if start is None:
            day = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
            monday = day - timedelta(days=day.weekday())
            start = monday.timestamp()
            if end is None:
                # A local week can be shorter or longer than 168 hours.
                end = (monday + timedelta(days=7)).timestamp()
        start = seconds(start, now)
        if end is None:
            try:
                end = (datetime.fromtimestamp(start) + timedelta(days=7)).timestamp()  # the same local time a week later
            except (OverflowError, ValueError, OSError):  # no date a week after one of the last there are
                end = start + 7 * 86400
        elif (end := seconds(end, now)) < start:
            raise Problem("a stretch of the calendar ends after it starts", "give an end later than its start", code="calendar_time")

        def holds(*texts):
            return not wanted or any(wanted in str(text or "").casefold() for text in texts)

        planned = []
        for row in self.rows():
            if not holds(row["title"], row["note"]):
                continue
            lasts = row["until"] - row["at"] if row["until"] else 1800  # one without an end is shown as half an hour
            times = [at for at in _times(row, start - lasts, end) if at + lasts > start]  # any part of it is in the stretch
            if wanted and row["repeat"] and times:
                times = [next((at for at in times if at >= now), times[-1])]
            for at in times:
                missed = at <= row.get("missed", float("-inf"))
                planned.append({name: row[name] for name in ("id", "title", "repeat", "note", "kind", "by", "chat")}
                               | {"start": at, "end": at + lasts, "has_end": bool(row["until"]), "who": row["by"], "planned": True,
                                  "missed": missed, "outcome": "missed" if missed else "done" if row["done"] == at else None})
        entries = planned + self._life.activity.shown(start, end, now, holds)
        return {"start": start, "end": end, "entries": sorted(entries, key=lambda row: row["start"]),
                "paused": self._life.paused}

    # What the person at a frontend does.

    def do(self, action: str, body: dict[str, Any], event: Callable[..., Occurred]) -> dict[str, Any]:
        """Do what a frontend asks for, `add`, `update`, `move`, `remove` or `restore`, by an external event: `event(kind, content=,
        object=, id=)` has it occur as what the person did. Gives the entry as it is then, or was when it was removed."""
        if action == "add":
            return self.find(self._entered(event(CREATE, content=self._given(body, None))))
        if action == "restore":
            return self._restore(body.get("id"), event)
        if action == "move" and not str(body.get("at") or "").strip():
            raise Problem(A_TIME, f"not {body.get('at')!r}", code="calendar_time")  # a move is to a time
        before = self.find(body["id"])
        if action == "remove":
            self._entered(event(REMOVE, object=before["id"]))
            return before
        given = self._given(body, before)
        return self.find(self._entered(event(CHANGE, content=given, object=before["id"]))) if given else before

    def _entered(self, occurred: Occurred) -> str:
        """The path of the entry that an event was about, once it entered."""
        if isinstance(occurred, Held):
            raise Problem(occurred.reason, "the calendar shows it then", code="held")
        if not occurred.entered:
            raise Problem(occurred.reason or "it did not enter", "the calendar is as it was", code="calendar_refused")
        return self._life.world_happened(occurred)["object"]

    def _given(self, body: dict[str, Any], before: dict[str, Any] | None) -> dict[str, Any]:
        """The content of an event from the fields of the route; without those that stay as they are in `before`."""
        now = self._life.clock()
        changes = {name: body[name] for name in ("title", "note", "at", "until", "kind", "repeat") if name in body}
        given: dict[str, Any] = {}
        if before is None or {"title", "note"} & set(changes):
            title, note = (changes.get(name, (before or {}).get(name)) for name in ("title", "note"))
            if not str(title or "").strip():
                raise Problem("an entry needs a title", "give the title", code="calendar_title")
            given["text"] = text_of(title, note)
        if "kind" in changes or before is None:
            given["kind"] = changes.get("kind") or "task"
            if given["kind"] not in (*KINDS, (before or {}).get("kind")):
                raise Problem(f"an entry's kind is one of {', '.join(KINDS)}", f"not {given['kind']!r}", code="calendar_kind")
        if "repeat" in changes:
            given["repeat"] = changes["repeat"]
            if given["repeat"] is not None and given["repeat"] not in REPEATS:
                raise Problem("repeat is daily, weekly or nothing", f"not {given['repeat']!r}", code="calendar_repeat")
        at = before["at"] if before is not None and changes.get("at") in (None, "") else _time(changes.get("at"), now)
        if before is None or at != before["at"]:
            given["time"] = at
        if "until" in changes:
            given["lasts"] = None if changes["until"] in (None, "") else _time(changes["until"], at) - at
        if (given.get("lasts") or 1) <= 0:
            raise Problem("an entry ends after it starts", "give an end later than its start, or none", code="calendar_time")
        return given

    def _restore(self, entry: Any, event: Callable[..., Occurred]) -> dict[str, Any]:
        """Create an entry with what was in one that was removed: `entry`, or the one removed last. The record of the removal has it,
        and gives the new event its id, so that nothing is put back twice."""
        path = None if entry is None else str(entry) if "/" in str(entry) else f"{CALENDAR}/{entry}"
        with self._life._world_lock:
            world = self._life.world
            if world is None:
                raise Problem("the world of this agent is not open", "the-harness host restart opens it", code="no_world")
            calendar = world.resolve(CALENDAR)
            events = world.content(calendar)
            for removal in world.executions(object=calendar, program=REMOVE, latest_first=True, limit=REMOVED, failed=False):
                removed, id = next(change.path for change in removal.changed if change.how == "removed"), f"restores {removal.number}"
                known = event_key({"kind": CREATE, "participant": PERSON, "id": id})
                if path in (None, removed) and created_for(events, known) is None:
                    break
            else:
                raise Problem("nothing was removed that can be put back" if entry is None else f"no removed entry {entry!r}",
                              "only the entries removed lately are kept", code="calendar_gone")
        was = removal.result
        if len(was["text"]) > RECORDED_TEXT:
            raise Problem("the text of that entry is too long to be put back", "create it again", code="calendar_gone")
        fields = {name: was[name] for name in FIELDS if name in was}
        return self.find(self._entered(event(CREATE, content=fields, id=id)))

    # What was kept elsewhere. An entry that repeats goes on with its next time, and one whose only time has passed stays there.

    def bring_over(self) -> None:
        """Create the entries that earlier versions kept in `calendar.json`, once. The file stays, under another name, and
        `calendar-moved.json` says that it was done and which entry each of them is now."""
        folder = self._life.identity.directory
        file, marker = folder / "calendar.json", folder / "calendar-moved.json"
        state = read(marker, {"done": False, "entries": {}}, recover=True)
        if state["done"] or not file.is_file() or self._life.world is None:
            return
        try:
            entries = read(file, [])
        except ValueError as error:
            self._life._world_warning(f"calendar.json cannot be read, and its entries are not in the calendar: {error}")
            return
        for old in entries:
            if old["id"] in state["entries"]:
                continue
            try:
                lasts = old["until"] - old["at"] if old.get("until") else None
                path = self._bring(
                    {"text": text_of(old["title"], old.get("note")), "time": old["at"], "repeat": old.get("repeat"),
                     "lasts": lasts if lasts and lasts > 0 else None, "kind": old.get("kind")},
                    creator=AGENT_ITSELF if old.get("by") == "agent" else PERSON, id=f"calendar.json {old['id']}")
            except (WorldError, KeyError, TypeError, ValueError) as error:
                self._life._world_warning(f"an entry of calendar.json is not in the calendar: {old.get('title')!r}: {error}")
                path = None
            state["entries"][old["id"]] = path
            save(marker, state)
        save(marker, state | {"done": True})
        for name in ("calendar.json", "calendar-removed.json"):
            if (folder / name).is_file():
                os.replace(folder / name, folder / f"{name}.moved")

    def bring_from(self, aside: Path) -> dict[str, str]:
        """Create the entries of a world that was put aside in this one, as far as they can be read. Gives the new path of each by the
        one it had."""
        if not (aside / "app.db").is_file():
            return {}
        store = ObjectStore(aside / "app.db", natives())
        try:
            calendar = store.component(store.top, NAME)
            entries = [] if calendar is None else [(name, store.content(key)) for name, key in store.components(calendar)]
        finally:
            store.close()
        moved = {}
        for name, own in sorted(entries, key=lambda one: int(one[0])):
            path = self._bring({field: own.get(field) for field in FIELDS}, creator=own["creator"], id=f"{aside.name} {name}")
            if path is not None:
                moved[f"{CALENDAR}/{name}"] = path
        return moved

    def _bring(self, given: dict[str, Any], *, creator: dict[str, str], id: str) -> str | None:
        life, now = self._life, self._life.clock()
        if given["time"] <= now:
            if given["repeat"] is None:
                return None
            given = given | {"time": _around(given["time"], given["repeat"], now)[1]}
        if "object" in creator:
            occurred = life._world_event(exchanged(NAME, KEPT, content=given | {"creator": creator}))
        else:
            occurred = life._world_event(exchanged(NAME, CREATE, participant=creator, content=given, id=id))
        if not occurred.entered:
            raise WorldError(occurred.reason)
        return life.world_happened(occurred)["object"]

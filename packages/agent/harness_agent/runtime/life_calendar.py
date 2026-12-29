"""The calendar of an agent as the frontends have it.

The entries are objects of the world, `/App/calendar/<number>` (`harness_agent.app.calendar`), and are kept nowhere else. They are
read here without a program being executed. One is shown as a row: `id` is its path, `title` the first line of its text and
`note` the rest, `by` who created it (`who.called`).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.app import APP
from harness_agent.app.calendar import CHANGE, CREATE, KEPT, NAME, REMOVE, REPEATS, _around, _nth
from harness_agent.app.exchange import created_for, event_key
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life_component import LifeComponent
from harness_agent.runtime.unopened_world import UnopenedWorld
from harness_agent.runtime.who import AGENT_ITSELF, PERSON, called
from harness_agent.runtime.world_outside import Held
from harness_agent.world import Occurred
from harness_agent.world.programs import RECORDED_TEXT

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

CALENDAR = f"/{APP}/{NAME}"
KINDS = ("goal", "task", "reminder", "plan")  # that the frontends give; an entry can have any
REMOVED = 50  # removals that are looked back on for one to be put back
FIELDS = ("text", "time", "repeat", "lasts", "kind")  # of an entry, that it is created with


def seconds(value: Any, now: float) -> float:
    """Seconds from a number, an ISO time, or HH:MM (today, or tomorrow when it has passed)."""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if len(text) <= 5 and ":" in text:
        hour, minute = map(int, text.split(":"))
        moment = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
        # Tomorrow is the next local date at that time, which is not always 24 hours later.
        return moment.timestamp() if moment.timestamp() > now else (moment + timedelta(days=1)).timestamp()
    return datetime.fromisoformat(text).timestamp()


def iso(at: float) -> str:
    return datetime.fromtimestamp(at).isoformat(timespec="minutes")


def text_of(title: Any, note: Any) -> str:
    title, note = " ".join(str(title or "").split()), str(note or "").strip()
    return f"{title}\n{note}" if note else title


def _times(row: dict[str, Any], low: float, high: float) -> list[float]:
    """The times of an entry in [low, high)."""
    first, repeat = row["at"], row["repeat"]
    if repeat is None:
        return [first] if low <= first < high else []
    n = max(0, int((low - first) // (REPEATS[repeat] * 86400)) - 1)  # a day can have an hour more or less
    found = []
    while (at := _nth(first, repeat, n)) < high:
        if at >= low:
            found.append(at)
        n += 1
    return found


class LifeCalendar(LifeComponent):
    KEEPS = "entries of the calendar"

    def __init__(self, life: Life) -> None:
        super().__init__(life)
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
        by = called(own["by"])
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
        end = seconds(end, now) if end is not None else start + 7 * 86400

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
                               | {"start": at, "end": at + lasts, "first": row["at"], "has_end": bool(row["until"]), "who": row["by"], "planned": True,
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
        try:
            at = before["at"] if before is not None and changes.get("at") in (None, "") else seconds(changes.get("at"), now)
            if before is None or at != before["at"]:
                given["time"] = at
            if "until" in changes:
                given["lasts"] = None if changes["until"] in (None, "") else seconds(changes["until"], at) - at
        except (ValueError, TypeError, OverflowError, OSError):
            raise Problem("a time is an ISO time (2026-11-26T15:00), HH:MM, or seconds",
                          f"not {changes.get('at') or changes.get('until')!r}", code="calendar_time") from None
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
        folder = self._life.identity.directory
        self._bring_files(folder / "calendar.json", marker="calendar-moved.json", called="entries", rows=lambda entries: entries, bring=self._bring_earlier,
                          with_it=[folder / "calendar-removed.json"])

    def _bring_earlier(self, old: dict[str, Any]) -> str | None:
        lasts = old["until"] - old["at"] if old.get("until") else None
        return self._bring({"text": text_of(old["title"], old.get("note")), "time": old["at"], "repeat": old.get("repeat"), "lasts": lasts if lasts and lasts > 0 else None,
                            "kind": old.get("kind")}, by=AGENT_ITSELF if old.get("by") == "agent" else PERSON, id=f"calendar.json {old['id']}")

    def bring_from(self, before: UnopenedWorld) -> None:
        for name, own in before.contents(NAME):
            path = self._bring({field: own.get(field) for field in FIELDS}, by=own["by"], id=f"{before.name} {name}")
            if path is not None:
                before.moved[f"{CALENDAR}/{name}"] = path

    def _bring(self, given: dict[str, Any], *, by: dict[str, str], id: str) -> str | None:
        now = self._life.clock()
        if given["time"] <= now:
            if given["repeat"] is None:
                return None
            given = given | {"time": _around(given["time"], given["repeat"], now)[1]}
        if "object" in by:
            return self._must_occur(NAME, KEPT, content=given | {"by": by})["object"]
        return self._must_occur(NAME, CREATE, participant=by, content=given, id=id)["object"]

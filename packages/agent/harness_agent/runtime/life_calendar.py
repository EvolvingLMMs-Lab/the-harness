"""The calendar of an agent as what is outside its world has it: the frontends, the blackboard and the behaviour tree.

The entries are objects of the world, `/App/calendar/<number>` (`harness_agent.app.calendar`), and are kept nowhere else. They are
read here without a program being executed. One is shown as a row: `id` is its path, `title` the first line of its text and
`note` the rest, `by` who created it (`_BY`).

What the turns of the model have to do with an entry is no part of it and is kept beside the world: the chat it was asked for in,
which is woken when it is due, and what came of each time.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.app import AGENT, APP, ObjectStore, exchanged, natives, participant_name
from harness_agent.app.calendar import CHANGE, CREATE, NAME, REMOVE, REPEATS, _around, _nth
from harness_agent.app.exchange import created_for, event_key
from harness_agent.memory.state import read, save
from harness_agent.places.chats import MAIN
from harness_agent.runtime.world_exchange import PLATFORM, USER
from harness_agent.world import Execution, Occurred, WorldError
from harness_agent.world.programs import RECORDED_TEXT

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

CALENDAR = f"/{APP}/{NAME}"
COME_DUE = "come_due"  # the program of an entry that a clock event has executed
KINDS = ("goal", "task", "reminder", "plan")  # that the frontends give; an entry can have any
REMOVED = 50  # removals that are looked back on for one to be put back
FIELDS = ("text", "time", "repeat", "lasts", "kind")  # of an entry, that it is created with
TURNS = 1000  # entries of which it is known what turns had to do with them, before those that are gone are forgotten
PERSON = {"platform": PLATFORM, "account": USER}

# How the behaviour tree and the frontends call who created an entry; everybody else by the name of the participant.
_BY = {participant_name(PERSON): "owner", f"/{AGENT}": "agent"}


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
    while (at := _nth(first, repeat, n)) < high:
        if at >= low:
            found.append(at)
        n += 1
    return found


class LifeCalendar:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._rows: list[dict[str, Any]] | None = None  # as they were read last, until something is done in the world
        self._file: Path | None = None
        self._turns: dict[str, dict[str, Any]] = {}  # by the path of an entry

    def open(self, folder: Path) -> None:
        """A world was opened, in this folder. Its paths are those that `turns` names."""
        self._file = folder / "calendar-turns.json"
        self._turns, self._rows = read(self._file, {}, recover=True), None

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
        by, chat = _creator_name(own["creator"]), self._turns.get(path, {}).get("chat") or MAIN
        place = self._life.chats.meta(chat).get("place")
        put_late = own["created"] if own["time"] <= own["created"] else self._of(path, own["time"]).get("missed")
        return {"id": path, "title": title, "at": own["time"],
                "until": own["time"] + own["lasts"] if own.get("lasts") else None,
                "kind": own.get("kind") or ("plan" if by == "agent" else "task"), "repeat": own["repeat"], "by": by, "chat": chat,
                **({"place": place} if place else {}), "note": note, "created": own["created"],
                "done": own["due"],
                **({"missed": put_late} if put_late else {})}

    def _of(self, path: str, at: float) -> dict[str, Any]:
        """What is known of an entry as long as it has this time."""
        known = self._turns.get(path, {})
        return known if known.get("time") == at else {}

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

        planned, onward = [], self._life._world_onward
        for row in self.rows():
            if not holds(row["title"], row["note"]):
                continue
            lasts = row["until"] - row["at"] if row["until"] else 1800  # one without an end is shown as half an hour
            times = [at for at in _times(row, start - lasts, end) if at + lasts > start]  # any part of it is in the stretch
            if wanted and row["repeat"] and times:
                times = [next((at for at in times if at >= now), times[-1])]
            results = self._of(row["id"], row["at"]).get("results", {})
            taken = None if onward is not None and onward.waits(NAME, COME_DUE, row["id"]) else row["done"]
            for at in times:
                result = results.get(str(at), {})
                missed = at <= row.get("missed", float("-inf"))
                planned.append({name: row[name] for name in ("id", "title", "repeat", "note", "kind", "by", "chat", "place") if name in row}
                               | {"start": at, "end": at + lasts, "has_end": bool(row["until"]), "who": row["by"], "planned": True,
                                  "missed": missed, **({"completed_at": result["completed_at"]} if result else {}),
                                  "outcome": "missed" if missed else result.get("outcome") or ("done" if taken == at else None)})
        entries = planned + self._life.activity.shown(start, end, now, holds)
        return {"start": start, "end": end, "entries": sorted(entries, key=lambda row: row["start"]),
                "paused_own": self._life.paused_own, "paused": bool(getattr(self._life, "paused", False))}

    def slot_snapshot(self, now: float | None = None) -> dict[str, Any]:
        """What the blackboard says of the calendar at `now`:
        - `calendar_active_block`: whether an entry that has an end goes on, and was not missed or completed.
        - `upcoming_blocks_today`: how many begin later today.
        - `free_slot_minutes`: minutes from `now` until the next one (or the end of today); 0 while one goes on.
        """
        t = self._life.clock() if now is None else float(now)
        midnight = datetime.fromtimestamp(t).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = (midnight + timedelta(days=1)).timestamp()
        active, following, upcoming = None, None, 0
        for row in self.rows():
            lasts = row["until"] - row["at"] if row["until"] else 0.0
            results = self._of(row["id"], row["at"]).get("results", {})
            for at in _times(row, midnight.timestamp() - 86400.0 - lasts, day_end + 86400.0):
                if (at + lasts <= t if lasts else at <= t) or at <= row.get("missed", float("-inf")):
                    continue
                if (result := results.get(str(at))) and at <= result["completed_at"] <= t:
                    continue
                one = {name: row[name] for name in ("id", "title", "kind", "by", "note")} | {"start": at, "end": at + lasts, "has_end": bool(lasts)}
                if at <= t:
                    active = one if active is None or at < active["start"] else active
                else:
                    upcoming += at < day_end
                    following = one if following is None or at < following["start"] else following
        if active is not None:
            free = 0
        elif following is not None and following["start"] < day_end:
            free = max(0, int((following["start"] - t) // 60))
        else:
            free = max(1, int((day_end - t) // 60)) if day_end > t else 0
        return {"active_block": active, "calendar_active_block": active is not None, "upcoming_blocks_today": upcoming,
                "next_block": following, "free_slot_minutes": free}

    # What the turns had to do with an entry.

    def _note(self, path: str, at: float | None = None, **known: Any) -> None:
        """Keep something about an entry; what belongs to its time is kept with `at` and is over with another time."""
        with self._life._world_lock:
            before = self._turns.get(path, {})
            if at is not None and before.get("time") != at:
                before = {name: value for name, value in before.items() if name == "chat"} | {"time": at}
            self._turns[path] = before | known
            self._rows = None
            if len(self._turns) > TURNS:
                there = {row["id"] for row in self.rows()}
                self._turns = {entry: value for entry, value in self._turns.items() if entry in there}
            save(self._file, self._turns)

    def asked_in(self, path: str, chat: str) -> None:
        if chat != MAIN:
            self._note(path, chat=chat)

    def record_outcome(self, entry: str, outcome: str, *, due_at: float | None = None, completed_at: float | None = None) -> None:
        """What came of a time of an entry, once the turn it woke is over. What is known of that time already stays."""
        text = str(outcome or "").strip()[:500]
        row = next((row for row in self.rows() if row["id"] == entry), None)
        if not text or row is None:
            return
        at = row["done"] if due_at is None else due_at
        if at is None or _around(row["at"], row["repeat"], at)[0] != at:  # it was given another time during the turn
            return
        results = self._of(entry, row["at"]).get("results", {})
        if str(at) in results:
            return
        done = self._life.clock() if completed_at is None else float(completed_at)
        self._note(entry, row["at"], results=results | {str(at): {"outcome": text, "completed_at": done}})
        self._life._mark_active(done)

    def was_put_late(self, path: str, due: float) -> bool:
        """Whether an entry was given its time, one that came due at `due`, when that had passed already."""
        life = self._life
        with life._world_lock:
            for one in life.world.executions(object=life.world.resolve(path), program="plan", latest_first=True):
                if not one.arguments or {"time", "repeat"} & set(one.arguments):  # and not only another text
                    return due <= one.time
        return False

    # What the person at a frontend does.

    def do(self, action: str, body: dict[str, Any], event: Callable[..., Occurred]) -> dict[str, Any]:
        """Do what a frontend asks for, `add`, `update`, `move`, `remove` or `restore`, by an external event: `event(kind, content=,
        object=, id=)` has it occur as what the person did. Gives the entry as it is then, or was when it was removed."""
        if action == "add":
            return self._entered(event(CREATE, content=self._given(body, None)), "added")
        if action == "restore":
            return self._restore(body.get("id"), event)
        before = self.find(body["id"])
        if action == "remove":
            self._entered(event(REMOVE, object=before["id"]))
            self._recorded("removed", before)
            if before["by"] == "agent":
                self._memory(before["title"], f"My owner removed \"{before['title']}\", which I had put on my calendar for {iso(before['at'])}. "
                                              "Do not plan this kind of thing on my own again unless asked.")
            return before
        given = self._given(body, before)
        if not given:
            return before
        row = self._entered(event(CHANGE, content=given, object=before["id"]), "changed")
        if before["by"] == "agent" and row["at"] != before["at"]:
            self._memory(row["title"], f"My owner moved \"{row['title']}\", which I had planned for {iso(before['at'])}, to "
                                       f"{iso(row['at'])}. Plan such things for times like that.")
        return row

    def _entered(self, occurred: Occurred, action: str | None = None) -> dict[str, Any] | None:
        """The entry that an event was about, once it entered. One put at a time that has passed is marked so at once."""
        if not occurred.entered:
            raise Problem(occurred.reason or "it did not enter", "the calendar is as it was", code="calendar_refused")
        if action is None:
            return None
        row = self.find(self._life.world_happened(occurred)["object"])
        now = self._life.clock()
        if row["done"] is None and row["at"] <= now and "missed" not in row:
            self._note(row["id"], row["at"], missed=now)
            row = self.find(row["id"])
        self._recorded(action, row)
        return row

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
            for removal in world.executions(object=calendar, program=REMOVE, latest_first=True, limit=REMOVED):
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
        row = self._entered(event(CREATE, content=fields, id=id), "restored")
        self.asked_in(row["id"], self._turns.get(removed, {}).get("chat") or MAIN)
        if _creator_name(was["creator"]) == "agent":
            self._memory(row["title"], None)
        return self.find(row["id"])

    def _recorded(self, action: str, row: dict[str, Any]) -> None:
        self._life.chats.record(row["chat"], "calendar", action=action, entry=row)

    def _memory(self, title: str, text: str | None) -> None:
        """What the agent is to remember of an entry it had planned, or with None no longer."""
        identity, key = self._life.identity, f"calendar: {title}"[:160]
        for _ in range(3):
            try:
                if text is not None or key in identity.memory()["entries"]:
                    identity.remember(key, text and text[:1200], source="calendar", expected=identity.memory()["revision"])
                return
            except ValueError:
                continue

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
                place = self._life._resolve_place_id(old.get("place"))
                path = self._bring(
                    {"text": text_of(old["title"], old.get("note")), "time": old["at"], "repeat": old.get("repeat"),
                     "lasts": lasts if lasts and lasts > 0 else None, "kind": old.get("kind")},
                    by_agent=old.get("by") == "agent", participant=PERSON, id=f"calendar.json {old['id']}",
                    chat=self._life._autonomous_target_chat(place, fallback_chat=old.get("chat")) if place else old.get("chat"))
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
        turns, moved = read(aside / "calendar-turns.json", {}, recover=True), {}
        for name, own in sorted(entries, key=lambda one: int(one[0])):
            creator = own["creator"]
            path = self._bring({field: own.get(field) for field in FIELDS}, by_agent="object" in creator, participant=creator,
                               id=f"{aside.name} {name}", chat=turns.get(f"{CALENDAR}/{name}", {}).get("chat"))
            if path is not None:
                moved[f"{CALENDAR}/{name}"] = path
        return moved

    def _bring(self, given: dict[str, Any], *, by_agent: bool, participant: dict[str, str], id: str, chat: str | None) -> str | None:
        life, now = self._life, self._life.clock()
        if given["time"] <= now:
            if given["repeat"] is None:
                return None
            given = given | {"time": _around(given["time"], given["repeat"], now)[1]}
        if by_agent:
            path = life._agent_in_world().call(CALENDAR, CREATE, given)
            life._world_changed()
        else:
            occurred = life._world_event(exchanged(NAME, CREATE, participant=participant, content=given, id=id))
            if not occurred.entered:
                raise WorldError(occurred.reason)
            path = life.world_happened(occurred)["object"]
        self.asked_in(path, chat or MAIN)
        return path


# The lines of the calendar in the tables of `world_onward`.


def came_due(life: Life, happened: dict[str, Any]) -> bool:
    """An entry came due: the event `calendar.due`, for the chat it was asked for in."""
    calendar, path = life.calendar, happened["object"]
    row = next((row for row in calendar.rows() if row["id"] == path), None)
    if row is None or row["done"] is None:  # it was removed, or given another time, before the tree took it
        return True
    if calendar.was_put_late(path, row["done"]):
        calendar._note(path, row["at"], missed=row["done"])
        return True
    place = life._resolve_place_id(row.get("place"))
    event = {"kind": "calendar.due", "scope": "internal", "by": row["by"], "time": life.clock(), **({"place": place} if place else {}),
             "data": {"id": path, "due_at": row["done"], "by": row["by"], "kind": row["kind"], "title": row["title"][:200]}}
    return life.world_event_for_tree(event, lambda: life._autonomous_target_chat(place, fallback_chat=row["chat"]))


def _entry_path(life: Life, entry: Any) -> str | None:
    """The path of what the argument `entry` of a program of the calendar names."""
    try:
        with life._world_lock:
            return life.world.path(life.world.resolve(entry, life.world.resolve(CALENDAR)))
    except WorldError:
        return None


def may_change(life: Life, chat: str, _path: str, arguments: dict[str, Any]) -> None:
    """A turn without the authority of the owner changes and removes only what the Agent created."""
    if life.levels.get(chat, "own") == "owner":
        return
    entry = _entry_path(life, arguments.get("entry"))
    if any(row["id"] == entry and row["by"] != "agent" for row in life.calendar.rows()):
        raise WorldError("only your owner may change or remove a calendar entry that you did not create")


def turn_created(life: Life, chat: str, execution: Execution) -> None:
    life.calendar.asked_in(execution.result, chat)
    life._record_turn_followup_scheduled(chat)
    _turn_did(life, chat, "added", execution.result)


def turn_changed(life: Life, chat: str, execution: Execution) -> None:
    _turn_did(life, chat, "changed", _entry_path(life, execution.arguments["entry"]))


def _turn_did(life: Life, chat: str, action: str, path: str | None) -> None:
    for row in life.calendar.rows():
        if row["id"] == path:
            life.chats.record(chat, "calendar", action=action, entry=row)


def turn_removed(life: Life, chat: str, execution: Execution) -> None:
    removed = next(change.path for change in execution.changed if change.how == "removed")
    life.chats.record(chat, "calendar", action="removed", entry=life.calendar._row(removed, execution.result))

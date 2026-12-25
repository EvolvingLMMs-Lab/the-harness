"""Entries of the calendar in the world of a `Life`, for tests: created, changed and removed as the person at a frontend does it, by an
external event, or as the Agent does it, by its execution."""

from datetime import datetime

from harness_agent.app import exchanged
from harness_agent.runtime.life_calendar import CALENDAR, PERSON


def opened(life):
    """A life that is not started has no world until this."""
    if life.world is None:
        life._open_world()
    return life


def _done(life, program, by, entry=None, **given):
    opened(life)
    if by == "agent":
        result = life._agent_in_world().call(CALENDAR, program, given | ({} if entry is None else {"entry": entry}))
        life._world_changed()
        return result
    participant = PERSON if by == "owner" else {"platform": "harness", "account": by}
    occurred = life.world_event(exchanged("calendar", program, participant=participant, content=given, object=entry), wait=20) \
        if life.alive else life._world_event(exchanged("calendar", program, participant=participant, content=given, object=entry))
    assert occurred.entered, occurred.reason
    return life.world_happened(occurred)["object"]


def add(life, text, time, *, until=None, by="owner", chat=None, **more):
    """Create an entry; gives its row."""
    at = time.timestamp() if isinstance(time, datetime) else time
    if until is not None:
        more["lasts"] = (until.timestamp() if isinstance(until, datetime) else until) - at
    path = _done(life, "create", by, text=text, time=at, **more)
    if chat is not None:
        life.calendar.asked_in(path, chat)
    return life.calendar.find(path)


def change(life, entry, *, by="owner", **given):
    _done(life, "change", by, entry, **given)
    return life.calendar.find(entry)


def remove(life, entry, *, by="owner"):
    _done(life, "remove", by, entry)

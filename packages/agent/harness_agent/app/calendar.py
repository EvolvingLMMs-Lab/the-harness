"""The calendar: entries, each a text with a time, which can repeat. How long an entry lasts, and a word for what kind of entry
it is, are in it only if they were given.

An entry is `/App/calendar/<number>`, numbered from 1 in the order they were created; the number of one that was removed
is not given again. The programs `create`, `change`, `remove` and `read` of the calendar are for every object. The others
are steps of these and of what the App hands in, and only the object that needs a step may call it.

An entry itself waits for the clock to reach its time. The program executed then, `come_due`, writes down that the entry
came due and, if it repeats, waits for the next time. It also creates an object in the entry, `/App/calendar/<number>/due`, whose signal
arrives where it is received; one that is there from the time before is removed first. CHOICE, REPLACEABLE.

External events for the calendar: `CREATE`, `CHANGE` and `REMOVE`, a participant did that with an entry. The content is
what the program of that name is given, except for the entry, which `object` names. The object of each is the entry. `KEPT`, which no
participant can bring about, has an entry of an earlier world: the content is that of `CREATE`, with its `creator`. The calendar sends nothing
out.
"""

from __future__ import annotations

import heapq
from datetime import datetime, timedelta
from typing import Any

from harness_agent.app.component import ANYONE, NOBODY, Component, having, mine, native, only, takes
from harness_agent.app.exchange import created_for, event_key, participant_name, remembering
from harness_agent.world.events import CLOCK_EVENT, check_time
from harness_agent.world.parameters import A_NUMBER, A_PATH, A_TEXT, A_TIME, SOME_SECONDS, list_of, one_of, or_null, up_to

NAME = "calendar"
CREATE = "create"
CHANGE = "change"
REMOVE = "remove"
KEPT = "kept"

# The states of an entry. One that repeats stays `DUE` from its first time on.
PLANNED = "planned"
DUE = "due"

REPEATS = {"daily": 1, "weekly": 7}  # the days from one time to the next

DUE_NOW = "due"  # the name of what an entry contains once it came due

READ = 50  # entries at once, if the reader does not say
READ_AT_MOST = 100

KIND_AT_MOST = 40  # characters

# What the programs take that several have.
ENTRY = {"entry": ("the path of an entry", A_PATH)}
_A_TIME = A_TIME | {"type": ["number", "string"]}
TEXT = {"text": ("text", A_TEXT)}
TIME = {"time": ("seconds since the epoch, or a local time such as 2026-12-25T09:00", _A_TIME)}
MORE = {"repeat": ('"daily", "weekly" or null', one_of(*REPEATS, None)), "lasts": ("how many seconds, or null", or_null(SOME_SECONDS)),
        "kind": ('a word, such as "task" or "reminder", or null', or_null(A_TEXT | {"maxLength": KIND_AT_MOST}))}
ALWAYS = ("text", "time", "repeat")  # the fields that an entry has whether or not they were given


def _calendar(app: str) -> dict[str, Any]:
    # `last` is the number given last; `entries` holds the time and the repeat of each entry by its number, so that
    # those of a range are found without reading every entry.
    return {"last": 0, "entries": {}} | having(
        create=(native("calendar.create"), ANYONE), change=(native("calendar.change"), ANYONE),
        remove=(native("calendar.remove"), ANYONE), read=(native("calendar.read"), ANYONE),
        receive=(native("calendar.receive"), only(app)))


def _entry(fields: dict[str, Any], calendar: str) -> dict[str, Any]:
    return _kept(fields) | {"state": PLANNED, "due": None} | having(
        read=(native("calendar.entry.read"), ANYONE), plan=(native("calendar.entry.plan"), only(calendar)),
        come_due=(native("calendar.entry.come_due"), NOBODY))


def _due(time: float) -> dict[str, Any]:
    return {"due": time} | having(read=(native("calendar.entry.due.read"), ANYONE))


def _kept(fields: dict[str, Any]) -> dict[str, Any]:
    """The fields of an entry without those of `MORE` that it does not have."""
    return {name: value for name, value in fields.items() if value is not None or name not in MORE or name in ALWAYS}


# The times of an entry. A time that repeats keeps its local time of day: it goes on in days of the calendar, not in
# elapsed seconds, so 09:00 stays 09:00 when daylight saving begins or ends.


def _nth(first: float, repeat: str, n: int) -> float:
    """The time `n` repeats after the first. A local time that is skipped on that day is just after the gap; of one that
    is there twice it is the earlier."""
    if n == 0:
        return first  # as given: which of two equal local times it was would be lost
    return (datetime.fromtimestamp(first) + timedelta(days=REPEATS[repeat] * n)).timestamp()


def _around(first: float, repeat: str | None, now: float) -> tuple[float | None, float | None]:
    """The last time up to `now` and the next one after it; None where there is none."""
    if now < first:
        return None, first
    if repeat is None:
        return first, None
    n = int((now - first) // (REPEATS[repeat] * 86400))  # a day can have an hour more or less
    while n > 0 and _nth(first, repeat, n) > now:
        n -= 1
    while (following := _nth(first, repeat, n + 1)) <= now:
        n += 1
    return _nth(first, repeat, n), following


# Programs of the calendar.


@takes(TEXT | TIME, MORE)
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create an entry: `text`, `time`, and what of `MORE` it is to have. Gives the path of the entry."""
    given, creator = _asked(me, arguments)
    _check(given)
    if not {"text", "time"} <= set(given):
        raise ValueError("an entry has a text and a time")
    own, repeat = me.content(), given.get("repeat")
    number = own["last"] + 1
    name = str(number)
    me.change(own | {"last": number, "entries": own["entries"] | {name: _times(given["time"], repeat)}})
    me.create(name, _entry(given | {"repeat": repeat, "creator": creator, "created": me.time()}, me.id()))
    me.call(mine(me, name), "plan")
    return mine(me, name)


@takes(ENTRY, TEXT | TIME | MORE)
def _change(me: Any, arguments: dict[str, Any]) -> None:
    """Change an `entry`, given by its path; what is left out stays. With another time the entry is planned again."""
    given, _ = _asked(me, arguments)
    name = _name(me, given.pop("entry"))
    _check(given)
    if not given:
        raise ValueError("nothing is given that the entry is to have")
    own = me.content()
    time, repeat = own["entries"][name]
    times = _times(given.get("time", time), given.get("repeat", repeat))
    me.change(own | {"entries": own["entries"] | {name: times}})
    me.call(mine(me, name), "plan", given)


@takes(ENTRY)
def _remove(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Remove an `entry`, given by its path. What it waited for is gone with it. Gives its fields as they were."""
    given, _ = _asked(me, arguments)
    name = _name(me, given.pop("entry"))
    _check(given, ())
    own, removed = me.content(), me.call(mine(me, name), "read")
    me.change(own | {"entries": {other: times for other, times in own["entries"].items() if other != name}})
    me.remove(name)
    return removed


@takes(optional={
    "from": ("only at this time or later", or_null(_A_TIME)),
    "until": ("only before this time", or_null(_A_TIME)),
    "after": ("what the result before this one gave as `after`", or_null(list_of(A_NUMBER))),
    "limit": (f"how many at most, up to {READ_AT_MOST}; {READ} if not given", up_to(READ_AT_MOST))})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The entries with a time in a range, the earliest first: not before `from`, and before `until`; at most `limit`,
    and only those that follow `after`. Each is there once, with its path as `entry` and its first time in the range as
    `at`. `after` in the result is what to give, with the same range, for those that follow, None if there are no more."""
    _check(arguments, ("from", "until", "after", "limit"), "entries are not read by")
    start, until, after = _seconds(arguments.get("from")), _seconds(arguments.get("until")), arguments.get("after")
    limit = arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {READ_AT_MOST}")
    for time in (start, until):
        if time is not None:
            check_time(time)
    if after is not None:
        if not isinstance(after, list) or len(after) != 2 or type(after[1]) is not int:
            raise ValueError("after is what the result before this one gave")
        check_time(after[0])

    found = []
    for name, (time, repeat) in me.content()["entries"].items():
        if start is None:
            at = time
        else:
            last, following = _around(time, repeat, start)
            at = last if last == start else following
        if at is not None and (until is None or at < until) and (after is None or [at, int(name)] > after):
            found.append([at, int(name)])
    found = heapq.nsmallest(limit + 1, found)
    entries = [{"entry": mine(me, str(number)), "at": at} | me.call(mine(me, str(number)), "read") for at, number in found[:limit]]
    return {"entries": entries, "after": found[limit - 1] if len(found) > limit else None}


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """Take what an external event brought: it is done by the program that every object calls. Gives its kind and the
    entry, of one that was removed the path it had."""
    kind, participant = value["kind"], value["participant"]
    if kind == KEPT and participant is None:
        kept = dict(value["content"])
        return {"kind": kind, "object": me.call(me.path(), CREATE, kept | {"participant": kept.pop("creator")})}
    if kind not in (CREATE, CHANGE, REMOVE):
        raise ValueError(f"nothing of the kind {kind!r} happens to the calendar")
    participant_name(participant)  # it is one
    given = {} if value["content"] is None else value["content"]
    given |= {"participant": participant}
    if kind == CREATE:
        path = _create_once(me, given, event_key(value))
    else:
        path = mine(me, _name(me, value["object"]))
        me.call(me.path(), kind, given | {"entry": path})
    return {"kind": kind, "object": path}


def _create_once(me: Any, given: dict[str, Any], event: str | None) -> str | None:
    """The path of the entry for an event. If the entry was removed since, that stays so, and there is none."""
    if name := created_for(me.content(), event):
        return me.path(mine(me, name))
    path = me.call(me.path(), CREATE, given)
    if event is not None:
        me.change(remembering(me.content(), event, _name(me, path)))
    return path


def _asked(me: Any, arguments: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """What a program of the calendar is given, and who asked for it: the object that calls, or the participant when
    it is the calendar that calls, with an external event. From no other caller a participant is taken."""
    given, caller = dict(arguments), me.caller()
    if caller["id"] == me.id():
        return given, given.pop("participant")
    return given, {"object": caller["path"]}


def _name(me: Any, entry: Any) -> str:
    """The name of the entry at a path."""
    path = me.given_path(entry)
    if path is None or not path.startswith(me.path() + "/"):
        raise ValueError(f"the calendar contains no {entry!r}")
    return path.rpartition("/")[2]


def _seconds(time: Any) -> Any:
    """A time given as local time, in seconds since the epoch; anything else as it is."""
    return datetime.fromisoformat(time).timestamp() if isinstance(time, str) else time


def _check(given: dict[str, Any], known: tuple[str, ...] = tuple(TEXT | TIME | MORE), saying: str = "not a part of it:") -> None:
    if unknown := set(given) - set(known):
        raise ValueError(f"{saying} {', '.join(sorted(unknown))}")
    if "text" in given and (not isinstance(given["text"], str) or not given["text"].strip()):
        raise ValueError("the text of an entry is text and not empty")
    if "time" in given:
        given["time"] = _seconds(given["time"])
        check_time(given["time"])
    if (repeat := given.get("repeat")) is not None and (not isinstance(repeat, str) or repeat not in REPEATS):
        raise ValueError(f"an entry repeats {' or '.join(REPEATS)} or not at all, not {repeat!r}")
    if (lasts := given.get("lasts")) is not None:
        check_time(lasts)
        if lasts <= 0:
            raise ValueError("an entry lasts more than 0 seconds")
    if (kind := given.get("kind")) is not None and (not isinstance(kind, str) or not 0 < len(kind.strip()) <= KIND_AT_MOST):
        raise ValueError(f"the kind of an entry is a word of at most {KIND_AT_MOST} characters")


def _times(time: float, repeat: str | None) -> list[Any]:
    try:
        _around(time, repeat, time)
    except (ValueError, OverflowError, OSError) as err:
        raise ValueError(f"no date can be given to a time that repeats from {time!r}: {err}") from None
    return [time, repeat]


# Programs of an entry.


@takes()
def _read_entry(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """The fields of the entry, of `MORE` those that it has. `due` is the last time it came due at, `next` the one it waits for; None if there is none."""
    own = me.content()
    fields = (*ALWAYS, *MORE, "creator", "created", "state", "due")
    return {name: own[name] for name in fields if name in own} | {"next": _awaited(own)}


def _plan(me: Any, given: dict[str, Any]) -> None:
    """Have the entry be what is given, and wait for its next time."""
    before = me.content()
    own = _kept(before | given)
    if own["time"] != before["time"]:
        own |= {"state": PLANNED, "due": None}
    me.change(own)
    awaited = following = _awaited(before)
    if own["due"] is None:
        following = own["time"]
    elif own["repeat"] != before["repeat"]:
        following = _around(own["time"], own["repeat"], me.time())[1]
    if following != awaited:
        if awaited is not None:
            me.cancel_wait(CLOCK_EVENT, "come_due", awaited)
        if following is not None:
            me.wait(CLOCK_EVENT, "come_due", following)


def _come_due(me: Any, arguments: dict[str, Any]) -> None:
    """The clock reached the time of the entry. If it passed several, the entry came due once, at the last of them."""
    own = me.content()
    last, following = _around(own["time"], own["repeat"], arguments["value"])
    me.change(own | {"state": DUE, "due": last})
    if following is not None:
        me.wait(CLOCK_EVENT, "come_due", following)
    if me.path(mine(me, DUE_NOW)) is not None:
        me.remove(DUE_NOW)
    me.create(DUE_NOW, _due(last))


@takes()
def _read_due(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """The path of the `entry` that came due, and the time it was `due` at."""
    return {"entry": me.path(mine(me, "..")), "due": me.content()["due"]}


def _awaited(own: dict[str, Any]) -> float | None:
    """The time an entry waits for, as its content shows."""
    return next((wait["time"] for wait in own.get("waits", ())), None)


CALENDAR = Component(NAME, _calendar, "receive", {
    "calendar.create": _create,
    "calendar.change": _change,
    "calendar.remove": _remove,
    "calendar.read": _read,
    "calendar.receive": _receive,
    "calendar.entry.read": _read_entry,
    "calendar.entry.plan": _plan,
    "calendar.entry.come_due": _come_due,
    "calendar.entry.due.read": _read_due,
}, open=("create", "change", "remove", "read"))

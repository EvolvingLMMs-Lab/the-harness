"""The programs of the tasks.

A task is judged in one of two ways. With `done_when` it is completed by a call: whoever claimed it called one of the
programs of an object, after the claim and before its end, and what was asked for by that came about (`_came_about`). The records of executions tell, so no object
reports anything here. Without, it is completed by acceptance: whoever claimed it creates a task that `delivers` it, which is
assigned to the creator; claiming that one accepts. The creator who does not accept creates a task whose target is
that one, assigned to who delivered. When the time to answer is over and neither was done, it is accepted.

A task is an object from when it appears, and so its signal arrives then, as that of anything new. One that is still to appear is only
known to the object of the tasks (`coming`): its number is given, and by the path that it will have it can be read, not claimed.

The state of a task that has appeared is not kept. It follows from the content of the task, the time of the world and the records each
time it is asked for. What has to change at a time, the clock is waited for by the object of the tasks: `day` each
morning until the App has nothing more to suggest, and `due` when a task appears or an object that comes with a task may have to be
created. A group of the introduction also appears when the one before it is completed, by a call or as it becomes known what became of
that. Either brings a signal or an external event, so until the introduction is over `appear` is executed for these.

A participant is `{"object": path}` in this world and `{"platform": text, "account": text}` outside. Who creates or
claims is the object that calls, or for an external event the participant it is from, in no case what an argument says.

External events for the tasks: `CREATE`, whose content is what `create` is given, and `CLAIM` with the task as the
`object`. The object of each is the task; of one that is still to appear it is that of the tasks, with what to `read` there. The tasks send nothing out. `KEPT`, which no participant can bring about, has the
tasks of an earlier world, which take the place of those there are: `{"own": the content of the object of the tasks, "waits":
what it waited for}` first, and then, as often as it takes, `{"tasks": {number: {"content": content, "links": {name: path},
"nowhere": {name: path}}}}`, the lower numbers first. The records of that world are not in this one, so a claim there has `done`, the
call that completed the task.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from datetime import time as time_of_day
from heapq import merge
from math import inf
from typing import Any

from harness_agent.app import browser, chat, group_chat, showcase, terminal
from harness_agent.app.component import ANYONE, NOBODY, Component, having, native, only, takes
from harness_agent.app.consent import REQUEST
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, participant_name, remembering
from harness_agent.app.tasks import defaults
from harness_agent.world.backends import is_text
from harness_agent.world.events import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, check_time
from harness_agent.world.programs import copied

NAME = "tasks"
CREATE = "create"
CLAIM = "claim"
KEPT = "kept"
RECEIVE = "receive"  # the program by which a component of the App takes the external events for it and for all it contains
AGENT = "/Agent"  # whose the tasks are that the App itself creates

# The states of a task.
NOT_APPEARED = "not appeared"
OPEN = "open"
CLAIMED = "claimed"
COMPLETED = "completed"
EXPIRED = "expired"

# What comes back into the world of something that was sent out of it (`exchange`): whether it was done. Until then its state is one of `UNDER_WAY`.
DONE = {SENT: True, browser.OPENED: True, terminal.ENDED: True, NOT_SENT: False, browser.NOT_OPENED: False, terminal.FAILED: False}
UNDER_WAY = (chat.SENDING, browser.OPENING, browser.SEARCHING, group_chat.JOINING, group_chat.LEAVING, showcase.PUBLISHING, showcase.REMOVING, terminal.STARTED)

LISTS = ("assigned", "claimed", "created", "open")  # what a reader is given, in this order


def _tasks(app: str) -> dict[str, Any]:
    """`tasks` is the number given last, `began` the first time of the clock, `introduction` the calls that complete each
    group of it, `days` which component each task of the day was about and when, `gift` the path of what was created
    after the introduction, `due` when to look at a task again. `lists` has the tasks that may not have ended, by
    number, for each participant what is assigned to, claimed by and created by it, and what is open: from when, and
    until when, each belongs there (`_place`). So a few are found without reading the others. `coming` has the tasks that
    are still to appear, by number: the content of each, and its links by name, each with the id or the path it leads to."""
    return {"tasks": 0, "began": None, "introduction": [], "days": [], "gift": None, "due": {}, "lists": {}, "coming": {}, "startup": "start"} | having(
        create=(native("tasks.create"), ANYONE), claim=(native("tasks.claim"), ANYONE), read=(native("tasks.read"), ANYONE),
        receive=(native("tasks.receive"), only(app)), start=(native("tasks.start"), NOBODY), day=(native("tasks.day"), NOBODY),
        due=(native("tasks.due"), NOBODY), appear=(native("tasks.appear"), NOBODY))


def _task(fields: dict[str, Any], tasks: str) -> dict[str, Any]:
    return fields | having(**{name: (native(f"tasks.task.{name}"), only(tasks)) for name in ("tell", "note", "point")})


# Programs of the tasks.


@takes({"text": "what is to be done; with `delivers`, a word on what was made, which can be left out"}, {
    "target": "a path the task has a link to",
    "assigned_to": 'the only one who can claim it: {"object": path} or {"platform": text, "account": text}',
    "done_when": '{"object": path, "program": name}: it is completed by this call; without, by acceptance of what is delivered',
    "appears": "a time, in seconds since the epoch",
    "open_until": "a time, in seconds since the epoch",
    "deliver_within": "seconds after the claim",
    "attached": '{"name": name, "content": fields}: an object that is created at the top level when the task is completed',
    "delivers": "the path of the task you claimed, which this one delivers; besides it only `text` and `target`"})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create a task: its `text`. Also, where it is not to be as `defaults` says: the `target`, a path the task contains a
    link to; `assigned_to`, the only participant who can claim it; `done_when`, `{"object": path, "program": name}`,
    the call that completes it; `appears` and `open_until`, times; `deliver_within`, seconds after the claim;
    `attached`, `{"name": name, "content": fields}`, an object that is created at the top level when the task is
    completed. A task that `delivers` another, given by its path, has besides only a `text` and a `target`, what was
    made. Gives the path of the task, where it is from when it appears."""
    who, asked = _participant(me, arguments)
    now = _time(me)
    if "delivers" in asked:
        return _deliver(me, who, asked, now)
    task = _asked_for(me, who, asked, now)
    own = me.content()
    number = _add(me, own, task, {"target": task["target"]})
    path = _path(me, number)
    _return(me, own, task, path, now)
    if number in own["coming"]:
        _change(me, own, number, task["appears"])
        _appear_soon(me, own, now)
    else:
        _change(me, own)
    return path


@takes({"task": "the path of a task"})
def _claim(me: Any, arguments: dict[str, Any]) -> None:
    """Claim the `task` at a path."""
    who, asked = _participant(me, arguments)
    _only(asked, "task")
    now = _time(me)
    number = _number(me, asked["task"])
    own = me.content()
    task = _told(me, own, number)
    state, _ = _state(me, own, number, task)
    if state != OPEN:
        raise ValueError(f"only a task that is {OPEN} can be claimed, and this one is {state!r}")
    if task["assigned_to"] not in (None, who):
        raise ValueError("the task is assigned to another participant")
    if task["done_when"] and "object" not in who:
        raise ValueError("the task is completed by a call, and only an object of this world calls")
    task |= {"delivery": None, "claim": {"participant": who, "time": now, "after": _last_execution(me, now) if task["done_when"] else 0,
                                         "until": None if task["delivers"] else now + task["deliver_within"]}}
    me.call(number, "note", {"claim": task["claim"], "delivery": None})
    _place(own, number, task)
    if task["delivers"]:
        _accept(me, own, task["delivers"], me.path(number), now)
    _change(me, own, number, task["claim"]["until"] if task["done_when"] and task["attached"] else None)
    _appear_soon(me, own, now)


@takes(optional={
    "task": "the path of a task, to read everything about it; without it the tasks that concern you",
    "after": "what the result before this one gave as `after`",
    "limit": f"how many at most, up to {defaults.READ_AT_MOST}; {defaults.READ} if not given"})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The tasks that concern the reader now: those assigned to it, claimed by it, created by it and open to all, in this
    order, each group in the order they were created; none that has not appeared or has ended. At most `limit`, and
    only those that follow `after`, which in the result is what to give for the next ones, None if there are no more.
    With a `task`, a path, everything about that one instead."""
    who, asked = _participant(me, arguments)
    own = me.content()
    if "task" in asked:
        _only(asked, "task")
        number = _number(me, asked["task"])
        return _all_of(me, own, _path(me, number), *_looked_at(me, own, number))
    return _listed(me, own, who, asked)


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """Take what an external event brought: the same as a call, for the participant it is from. Gives its kind and the
    task."""
    if value["kind"] == KEPT and value["participant"] is None:
        _keep(me, value["content"])
        return {"kind": KEPT, "object": me.path()}
    participant_name(value["participant"])
    event = None
    if value["kind"] == CREATE:
        given, event = value["content"], event_key(value)
        _only(given, *_ASKED, "delivers")
        if name := created_for(me.content(), event):
            return _happened(me, CREATE, name)
    elif value["kind"] == CLAIM:
        given = {"task": value["object"]}
    else:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the tasks")
    made = me.call(".", value["kind"], given | {"participant": value["participant"]})
    if made is None:
        return {"kind": CLAIM, "object": me.path(value["object"])}
    number = _number(me, made)
    if event is not None:
        me.change(remembering(me.content(), event, number))
    return _happened(me, CREATE, number)


def _happened(me: Any, kind: str, number: str) -> dict[str, Any]:
    """What happened to a task. One that is still to appear is a part of the content of the tasks; one that is gone has no path."""
    if number in me.content()["coming"]:
        return {"kind": kind, "object": me.path(), "read": {"task": _path(me, number)}}
    return {"kind": kind, "object": me.path(number)}


def _keep(me: Any, kept: dict[str, Any]) -> None:
    if "own" in kept:
        own = me.content()
        _watch(me, over=True)
        for wait in me.content().get("waits", ()):
            me.cancel_wait(**wait)
        own.pop("waits", None)
        for number in me.components():
            me.remove(number)
        me.change(me.content() | {"coming": {}} | kept["own"])
        for wait in kept["waits"]:
            if not _is_of_watching(wait):
                me.wait(**wait)
        _watch(me)
    for number, task in kept.get("tasks", {}).items():
        links = {name: me.id(path) or path for name, path in task["links"].items()} | task["nowhere"]
        _bring(me, number, task["content"], links)


def _renewed(me: Any, _content: dict[str, Any]) -> None:
    """In an earlier version a task was an object before it appeared. Such a one is still to come."""
    own = me.content()
    for number in me.components():
        task = me.call(number, "tell")
        if _appears(me, own, task) > _now(me):
            me.remove(number)
            _bring(me, number, task, {name: me.id(task[name]) or task[name] for name in ("delivers", "target") if task[name]})
    _watch(me)


def _bring(me: Any, number: str, task: dict[str, Any], links: dict[str, str]) -> None:
    """Have a task here that was there before, in this world or another: `lists` knows it already."""
    own = me.content()
    if _put(me, own, number, task, links):
        me.change(own)
    else:
        _change(me, own, number, None if task["group"] else task["appears"])


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    """The world begins: the introduction is there, and claimed. It has no end."""
    own = me.content()
    own["introduction"] = [[] for _ in defaults.GROUPS_APPEAR_ON]
    for name, (group, text, programs, _) in defaults.COMPONENTS.items():
        task = _suggested(me, name, text, programs, {"time": None, "after": 0, "until": None}) | {"group": group}
        own["introduction"][group - 1].append(task["done_when"])
        _add(me, own, task, {"target": task["target"]})
    me.change(own)
    me.wait(CLOCK_EVENT, "day", 0)  # the clock shows a time for the first time
    _watch(me)


def _day(me: Any, _arguments: dict[str, Any]) -> None:
    """A morning, or the first time of the clock."""
    own, now = me.content(), me.time()
    if own["began"] is None:
        own["began"] = now
    groups = _groups(me, own)
    _go_on(me, own, groups)
    more = _suggest(me, own, groups[-1], now)
    _change(me, own)
    _watch(me)
    if more or own["gift"] is None:
        me.wait(CLOCK_EVENT, "day", _morning_after(now))


def _due(me: Any, _arguments: dict[str, Any]) -> None:
    """Tasks appear, or the time to deliver or to answer is over for tasks that something is attached to."""
    own, now = me.content(), me.time()
    for number in [number for number, time in own["due"].items() if time <= now]:
        if number in own["coming"]:
            _begin(me, own, number)
        else:
            _looked_at(me, own, number)
        del own["due"][number]
    _change(me, own)


def _appear(me: Any, _arguments: dict[str, Any]) -> None:
    """Something happened, by which a part of the introduction can be completed."""
    own = me.content()
    if _go_on(me, own, _groups(me, own)):
        _change(me, own)
        _watch(me)


# Who, and what was asked for.

_ASKED = ("text", "target", "assigned_to", "done_when", "appears", "open_until", "deliver_within", "attached")


def _participant(me: Any, arguments: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
    """Who calls, and what is asked. Only the object of the tasks itself says for whom it calls."""
    caller, asked = me.caller(), dict(arguments)
    if caller["id"] == me.id():
        return asked.pop("participant"), asked
    return {"object": caller["path"]}, asked


def _name(participant: dict[str, str]) -> str:
    """What `lists` knows a participant by. The name of one outside has no `/`."""
    return participant["object"] if "object" in participant else participant_name(participant)


def _time(me: Any) -> float:
    if (now := me.time()) is None:
        raise ValueError("the clock has shown no time yet, and a task has times")
    return now


def _only(asked: Any, *names: str) -> None:
    if not isinstance(asked, dict):
        raise ValueError("what is asked for is named fields")
    if unknown := set(asked) - set(names):
        raise ValueError(f"the tasks are not asked with {', '.join(sorted(unknown))}")


def _number(me: Any, path: Any) -> str:
    """The name of the task at a path, or of the one that will be there."""
    number = _number_or_none(me, path)
    if number is None:
        raise ValueError(f"there is no task {path!r}")
    return number


def _number_or_none(me: Any, path: Any) -> str | None:
    if (there := me.path(path)) is None:
        number = path.removeprefix(f"{me.path()}/")
        return number if number in me.content()["coming"] else None
    container, _, name = there.rpartition("/")
    return name if container == me.path() else None


def _path(me: Any, number: str) -> str:
    """The path of a task, also of one that is still to appear."""
    return f"{me.path()}/{number}"


def _asked_for(me: Any, who: dict[str, str], asked: dict[str, Any], now: float) -> dict[str, Any]:
    """A new task by its creator."""
    _only(asked, *_ASKED)
    text, target, assigned, done_when, attached = (asked.get(name) for name in ("text", "target", "assigned_to", "done_when", "attached"))
    if not isinstance(text, str) or not text.strip():
        raise ValueError("the text of a task is text and not empty")
    if assigned is not None:
        assigned = _checked_participant(me, assigned)
    if done_when is not None:
        if not isinstance(done_when, dict) or set(done_when) != {"object", "program"} or not isinstance(done_when["program"], str):
            raise ValueError("a task is done when a `program` of an `object` was called")
        if done_when["program"] not in me.programs(done_when["object"]):
            raise ValueError(f"{done_when['object']!r} has no program {done_when['program']!r}")
        done_when = {"object": me.path(done_when["object"]), "programs": [done_when["program"]]}
    appears = asked.get("appears", now)
    check_time(appears)
    open_until = asked.get("open_until", max(appears, now) + defaults.OPEN_FOR)
    check_time(open_until)
    if open_until <= max(appears, now):
        raise ValueError("a task is open until a time after it appears, and not a past one")
    deliver_within = asked.get("deliver_within", defaults.DELIVER_WITHIN)
    check_time(deliver_within)
    if deliver_within <= 0:
        raise ValueError("deliver_within is a number of seconds above 0")
    if attached is not None:
        _check_attached(attached)
    return _fields(text, who, target=_checked_target(me, target), assigned_to=assigned, done_when=done_when, appears=appears,
                   open_until=open_until, deliver_within=deliver_within, attached=attached)


def _fields(text: str, creator: dict[str, str], **others: Any) -> dict[str, Any]:
    """The content of a task, besides its programs: `group` is that of the introduction, `claim` who claimed it, when, after
    which execution, and until when; `delivery` the task that delivers it, when, until when it can be answered, when
    it was accepted, and the task that returned it."""
    return dict.fromkeys(("target", "assigned_to", "done_when", "delivers", "appears", "open_until", "deliver_within", "group", "attached",
                          "claim", "delivery")) | {"text": text, "creator": creator} | others


def _checked_participant(me: Any, participant: Any) -> dict[str, str]:
    if isinstance(participant, dict) and set(participant) == {"object"}:
        if me.id(participant["object"]) is None:
            raise ValueError(f"there is no object {participant['object']!r}")
        return {"object": me.path(participant["object"])}
    participant_name(participant)
    return participant


def _checked_target(me: Any, target: Any) -> str | None:
    """The path of a target. There may be nothing at it."""
    return None if target is None else me.path(target) or target


def _check_attached(attached: Any) -> None:
    """The world would refuse such an object, but only when the task is completed."""
    if not isinstance(attached, dict) or set(attached) != {"name", "content"}:
        raise ValueError("what is attached to a task has a name and a content")
    name, content = attached["name"], attached["content"]
    if not isinstance(name, str) or not is_text(name) or name in ("", ".", "..") or "/" in name:
        raise ValueError(f"{name!r} cannot name an object")
    if not isinstance(content, dict) or content.keys() & {"location", "waits", "startup"}:
        raise ValueError("the content of what is attached is named fields, without a location, waits or a startup")


# The state of a task.


def _told(me: Any, own: dict[str, Any], number: str) -> dict[str, Any]:
    """The content of a task, whether or not it has appeared."""
    coming = own["coming"].get(number)
    return copied(coming["task"]) if coming else me.call(number, "tell")


def _state(me: Any, own: dict[str, Any], number: str, task: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The state of a task, and if it is completed, what completed it."""
    return (NOT_APPEARED, None) if number in own["coming"] else _judged(me, task)


def _judged(me: Any, task: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The same of one that has appeared."""
    now, claim, delivery = _now(me), task["claim"], task["delivery"]
    if claim:
        if task["delivers"]:
            return COMPLETED, {"time": claim["time"]}
        if task["done_when"]:
            if done := _first_call(me, task["done_when"], claim):
                return COMPLETED, done
        elif delivery:
            if delivery["accepted"] is not None:
                return COMPLETED, {"task": delivery["task"], "time": delivery["accepted"]}
            if delivery["returned"] is None:
                over = delivery["until"] <= now
                return (COMPLETED, {"task": delivery["task"], "time": delivery["until"]}) if over else (CLAIMED, None)
        if now < _or(claim["until"], inf):
            return CLAIMED, None
    return (OPEN if now < _or(task["open_until"], inf) else EXPIRED), None


def _now(me: Any) -> float:
    return _or(me.time(), -inf)


def _or(time: float | None, otherwise: float) -> float:
    return otherwise if time is None else time


def _appears(me: Any, own: dict[str, Any], task: dict[str, Any], groups: list[float] | None = None) -> float:
    if task["group"] is None:
        return _or(task["appears"], -inf)
    return (groups or _groups(me, own))[task["group"] - 1]


def _groups(me: Any, own: dict[str, Any]) -> list[float]:
    """When each group of the introduction appears: with the last call that completes the one before it, or on its day,
    whichever is earlier. Infinite if neither is known."""
    found = [-inf]
    for day, before in zip(defaults.GROUPS_APPEAR_ON[1:], own["introduction"]):
        completed = max(found[-1], _completed(me, before))
        found.append(min(completed, inf if own["began"] is None else _morning(own["began"], day - 1)))
    return found


def _completed(me: Any, group: list[dict[str, Any]]) -> float:
    """When a group of the introduction was completed; infinite if it is not."""
    done = [_first_call(me, call, {"participant": {"object": AGENT}, "time": None, "after": call.get("after", 0), "until": None,
                                   "done": call.get("done")}) for call in group]
    return max((_or(first["time"], -inf) for first in done), default=-inf) if all(done) else inf


def _first_call(me: Any, done_when: dict[str, Any], claim: dict[str, Any]) -> dict[str, Any] | None:
    """The first call that completes what was claimed, from the records of executions, or as an earlier world had it."""
    if claim.get("done"):
        return claim["done"]
    path, who = done_when["object"], claim["participant"]["object"]
    if me.id(path) is None or me.id(who) is None:
        return None
    calls = [_records(me, claim["after"], path=path, program=program, since=claim["time"], caller=who, failed=False) for program in done_when["programs"]]
    for call in merge(*calls, key=lambda record: record["number"]):
        if _or(call["time"], -inf) >= _or(claim["until"], inf):
            return None
        if _came_about(me, call):
            return {name: call[name] for name in ("path", "program", "number", "time")}
    return None


def component_of(path: str) -> str:
    """The path of the component of the App that is the object at a path, or that contains it."""
    return "/".join(path.split("/")[:3])


def _records(me: Any, after: int, **asked: Any) -> Iterator[dict[str, Any]]:
    """All records that are asked for, the earliest first, read as far as they are looked at."""
    while found := me.executions(after=after, **asked):
        yield from found
        after = found[-1]["number"]


def _came_about(me: Any, call: dict[str, Any]) -> bool:
    """Whether what a call asked for was done, and not only the call, which is over before anything is sent out of the world. Of what was sent out an event says that,
    whose object is the one that the call gave, or of a command the one that has the number it gave. What is for a participant is not done if that is the account that the App itself has there:
    then it reached nobody else. A `REQUEST` is all that who calls can do."""
    path, given, number = call["path"], call["result"], None
    if type(given) is int and call["program"] != REQUEST:
        given, number = path, given
    if not path.startswith(f"{me.path('..')}/") or not isinstance(given, str) or not given.startswith(f"{path}/") and number is None:
        return True  # only the App sends anything out
    to = call["arguments"].get("participant")
    if to and any({"platform": platform, "account": own["account"]} == to for platform, own in (me.reads(path, "accounts") or {}).items()):
        return False
    for event in _records(me, call["number"], path=component_of(path), program=RECEIVE, failed=False):
        value = event["arguments"]
        if value.get("object") == given and value.get("kind") in DONE and (number is None or value["content"]["number"] == number):
            return DONE[value["kind"]]
    there = me.reads(given, "read", {} if number is None else {"number": number})
    there = there if isinstance(there, dict) else {}
    return there.get(showcase.WORK, there).get("state") not in UNDER_WAY  # a work is given beside its comments


def _last_execution(me: Any, now: float) -> int:
    """The number of the last finished execution: a call that was made before a claim does not count, even at the same time."""
    last = 0
    while found := me.executions(since=now, after=last):
        last = found[-1]["number"]
    return last


# Reading.


def _looked_at(me: Any, own: dict[str, Any], number: str) -> tuple[dict[str, Any], str, Any]:
    """A task, its state and what completed it. If it is completed, what is attached to it is there from now on."""
    task = _told(me, own, number)
    state, done = _state(me, own, number, task)
    attached = task["attached"]
    if state == COMPLETED and attached and "path" not in attached:
        task["attached"] = attached | {"path": _create_at_top_level(me, attached["name"], attached["content"])}
        me.call(number, "note", {"attached": task["attached"]})
    return task, state, done


def _listed(me: Any, own: dict[str, Any], who: dict[str, str], asked: dict[str, Any]) -> dict[str, Any]:
    _only(asked, "after", "limit")
    limit = asked.get("limit", defaults.READ)
    if type(limit) is not int or not 1 <= limit <= defaults.READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {defaults.READ_AT_MOST}")
    first = _position(asked.get("after"))
    now, passed, found, last = _now(me), set(), [], None
    for place, name in enumerate(LISTS):
        entries = own["lists"].get(name if name == OPEN else f"{name} {_name(who)}", {})
        here = sorted(int(number) for number, (since, until) in entries.items() if _or(since, -inf) <= now < _or(until, inf))
        for number in here:
            if number in passed or (place, number) <= first:
                continue
            task, state, _ = _looked_at(me, own, str(number))
            if state not in (OPEN, CLAIMED):
                continue
            if len(found) == limit:
                return {"tasks": found, "after": last}
            found.append({"task": me.path(str(number)), "text": task["text"], "creator": task["creator"], "state": state})
            last = f"{name} {number}"
        passed.update(here)
    return {"tasks": found, "after": None}


def _position(after: Any) -> tuple[int, int]:
    """The place in the order of a list that `after` names."""
    if after is None:
        return -1, 0
    name, _, number = after.partition(" ") if isinstance(after, str) else ("", "", "")
    if name not in LISTS or not (number.isascii() and number.isdigit()):
        raise ValueError("after is what the tasks were read with before gave for it")
    return LISTS.index(name), int(number)


def done_by_call(me: Any, task: dict[str, Any]) -> dict[str, Any] | None:
    """The call that completed a task with this content, also before it appeared, for who looks at the world from outside as with `shown`; None if none did."""
    return _first_call(me, task["done_when"], task["claim"]) if task["done_when"] and task["claim"] else None


def _all_of(me: Any, own: dict[str, Any], path: str, task: dict[str, Any], state: str, done: Any) -> dict[str, Any]:
    if task["group"] is not None:
        appears = _appears(me, own, task)
        task["appears"] = None if appears in (inf, -inf) else appears
    del task["group"]
    if task["claim"]:
        del task["claim"]["after"]
        task["claim"].pop("done", None)  # it is `done` besides
    return {"task": path, "state": state, "done": done} | task


def shown(me: Any, participant: dict[str, str]) -> list[dict[str, Any]]:
    """Every task that has appeared, in the order they were created, with its state now, for a participant that looks at them from
    outside: `claimable` says whether it could claim the task. `me` reads as in a program; nothing is changed, and what
    is attached to a completed task is not created by this."""
    own = me.content()
    groups, found = _groups(me, own), []
    for number in me.components():
        task = me.content(number)
        state, _ = _judged(me, task)
        appeared = _appears(me, own, task, groups)
        # One that was claimed and not delivered in time is open again.
        claim = task["claim"] if state in (CLAIMED, COMPLETED) else None
        found.append({"task": me.path(number), "text": task["text"], "state": state, "creator": task["creator"],
                      "claimed_by": claim and claim["participant"], "assigned_to": task["assigned_to"], "delivers": task["delivers"],
                      "appeared": None if appeared in (inf, -inf) else appeared,
                      "claimable": state == OPEN and task["assigned_to"] in (None, participant)
                      and not (task["done_when"] and "object" not in participant)})
    return found


# Changes.


def _add(me: Any, own: dict[str, Any], task: dict[str, Any], links: dict[str, str | None]) -> str:
    """A new task, which is created when it appears, now or later. Gives its name. A link to what is not there holds the path and leads nowhere."""
    own["tasks"] += 1
    number = str(own["tasks"])
    _put(me, own, number, task, {name: me.id(path) or path for name, path in links.items() if path is not None})
    _place(own, number, task)
    return number


def _put(me: Any, own: dict[str, Any], number: str, task: dict[str, Any], links: dict[str, str]) -> bool:
    """Whether the task has appeared. If not it is still to come."""
    own["coming"][number] = {"task": task, "links": links}
    if there := _appears(me, own, task) <= _now(me):
        _begin(me, own, number)
    return there


def _begin(me: Any, own: dict[str, Any], number: str) -> None:
    """A task appears: from now on it is an object."""
    coming = own["coming"].pop(number)
    me.create(number, _task(coming["task"], me.id()))
    if coming["links"]:
        me.call(number, "point", coming["links"])


def _place(own: dict[str, Any], number: str, task: dict[str, Any]) -> None:
    """Write into `lists` where a task belongs and at which times, from what is known of it now."""
    lists, claim, delivery = own["lists"], task["claim"], task["delivery"]
    for entries in lists.values():
        entries.pop(number, None)
    if claim and task["delivers"] or delivery and delivery["accepted"] is not None:
        return  # completed

    def put(name: str, since: float | None, until: float | None) -> None:
        lists.setdefault(name, {})[number] = [since, until]

    since, until = task["appears"], task["open_until"]  # open to all
    end = until
    if claim:
        unanswered = delivery and delivery["returned"] is None
        held = delivery["until"] if unanswered else claim["until"]
        put(f"claimed {_name(claim['participant'])}", None, held)
        if unanswered or held is None:
            since = until = end = held  # it is not open again
        else:
            since, end = held, max(held, until)
    if task["assigned_to"]:
        put(f"assigned {_name(task['assigned_to'])}", task["appears"], end)
    else:
        put(OPEN, since, until)
    put(f"created {_name(task['creator'])}", task["appears"], end)


def _change(me: Any, own: dict[str, Any], number: str | None = None, due: float | None = None) -> None:
    """Write what the tasks know, without those in `lists` whose time is over. The task with the `number` is looked at when
    it is `due`."""
    now = _now(me)
    own["lists"] = {name: left for name, entries in own["lists"].items()
                    if (left := {number: times for number, times in entries.items() if now < _or(times[1], inf)})}
    if due is not None:
        own["due"][number] = due
    me.change(own)
    if due is not None:
        me.wait(CLOCK_EVENT, "due", due)


def _watch(me: Any, over: bool = False) -> None:
    """Have `appear` be executed for what happens in the world, until the introduction is over. What the Agent consists of, as its records,
    is nothing that was asked for."""
    own = me.content()
    waits, over = [wait for wait in own.get("waits", ()) if _is_of_watching(wait)], over or own["gift"] is not None
    if not over and not waits:
        me.wait(EXTERNAL_EVENT, "appear", together=True)
        me.wait(SIGNAL, "appear", without=AGENT, together=True)
    elif over:
        for wait in waits:
            me.cancel_wait(**wait | ({"without": {"id": wait["without"]}} if "without" in wait else {}))


def _is_of_watching(wait: dict[str, Any]) -> bool:
    return wait["program"] == "appear" and wait["event"] != CLOCK_EVENT


def _appear_soon(me: Any, own: dict[str, Any], now: float) -> None:
    """A call of the tasks that creates no object can complete a part of the introduction, and that is recorded only when it is over."""
    if own["gift"] is None:
        me.wait(CLOCK_EVENT, "appear", now)


def _create_at_top_level(me: Any, name: str, content: dict[str, Any]) -> str:
    """The path of a new object, whose name gets a number if there is one of that name."""
    free, number = name, 1
    while me.path(f"/{free}") is not None:
        number += 1
        free = f"{name} {number}"
    me.create_at_top_level(free, content)
    return f"/{free}"


# Delivering.


def _deliver(me: Any, who: dict[str, str], asked: dict[str, Any], now: float) -> str:
    """Whoever claimed a task delivers it, by a task for its creator to accept."""
    _only(asked, "delivers", "text", "target", "assigned_to")
    text = asked.get("text", "")
    if not isinstance(text, str):
        raise ValueError("the text of a task is text")
    own = me.content()
    number = _number(me, asked["delivers"])
    path, task = _path(me, number), _told(me, own, number)
    if task["done_when"] or task["delivers"]:
        raise ValueError(f"{path!r} is not completed by acceptance")
    if _state(me, own, number, task)[0] != CLAIMED or task["claim"]["participant"] != who:
        raise ValueError(f"{path!r} is not claimed by who delivers it")
    if task["delivery"] and task["delivery"]["returned"] is None:
        raise ValueError(f"{path!r} was delivered and is not answered yet")
    creator = task["creator"]
    if asked.get("assigned_to", creator) != creator:
        raise ValueError(f"what is delivered is for the creator of {path!r} to accept")
    until = now + defaults.ACCEPT_WITHIN
    own_accord = {"participant": who, "time": now, "after": 0, "until": None} if who == creator else None  # nobody else is asked
    target = _checked_target(me, asked.get("target"))
    acceptance = _fields(f"{text.strip()}\n{defaults.ACCEPTANCE}".strip(), who, target=target, assigned_to=creator, delivers=path,
                         appears=now, open_until=until, claim=own_accord)
    made = me.path(_add(me, own, acceptance, {"delivers": path, "target": target}))
    delivery = {"task": made, "time": now, "until": until, "accepted": None, "returned": None}
    me.call(number, "note", {"delivery": delivery})
    if own_accord:
        _accept(me, own, path, made, now)
    else:
        _place(own, number, task | {"delivery": delivery})
    _change(me, own, number, until if task["attached"] and not own_accord else None)
    return made


def _accept(me: Any, own: dict[str, Any], path: str, by: str, now: float) -> None:
    """The creator of the task at a path accepts what the task `by` delivers."""
    number = _number(me, path)
    delivery = me.call(number, "tell")["delivery"]
    if delivery is None or delivery["task"] != by:
        raise ValueError(f"{path!r} was claimed or delivered again since")
    me.call(number, "note", {"delivery": delivery | {"accepted": now}})
    task, _, _ = _looked_at(me, own, number)
    _place(own, number, task)


def _return(me: Any, own: dict[str, Any], task: dict[str, Any], made: str, now: float) -> None:
    """If a new task is the answer of a creator who does not accept what was delivered, write it down."""
    answered = _number_or_none(me, task["target"]) if task["target"] else None
    if answered is None:
        return
    acceptance = _told(me, own, answered)
    if not acceptance["delivers"] or (acceptance["assigned_to"], acceptance["creator"]) != (task["creator"], task["assigned_to"]):
        return
    number = _number(me, acceptance["delivers"])
    delivered = me.call(number, "tell")
    delivery = delivered["delivery"]
    if delivery is None or delivery["task"] != me.path(answered) or delivery["accepted"] is not None \
            or delivery["returned"] is not None or delivery["until"] <= now:
        return
    delivery["returned"] = made
    me.call(number, "note", {"delivery": delivery})
    _place(own, number, delivered)


# What the App suggests.


def _suggested(me: Any, name: str, text: str, programs: tuple[str, ...], claim: dict[str, Any]) -> dict[str, Any]:
    """A task of the App for the agent about a component, claimed from the beginning."""
    app, agent = me.path(".."), {"object": AGENT}
    path = f"{app}/{name}"
    return _fields(text, {"object": app}, target=path, assigned_to=agent, done_when={"object": path, "programs": list(programs)},
                   claim={"participant": agent} | claim)


def _go_on(me: Any, own: dict[str, Any], groups: list[float]) -> bool:
    """The groups of the introduction whose time it is appear, and what follows it is created. False if there was nothing to do."""
    there = [number for number, coming in own["coming"].items() if coming["task"]["group"] and groups[coming["task"]["group"] - 1] <= _now(me)]
    for number in there:
        _begin(me, own, number)
    return _give(me, own, groups) or bool(there)


def _give(me: Any, own: dict[str, Any], groups: list[float]) -> bool:
    """Once the introduction is completed something is created, once."""
    if own["gift"] is not None or groups[-1] > _now(me) or any(_completed(me, group) == inf for group in own["introduction"]):
        return False
    own["gift"] = _create_at_top_level(me, *defaults.GIFT)
    for entries in own["lists"].values():
        for number in range(1, sum(map(len, own["introduction"])) + 1):
            entries.pop(str(number), None)
    return True


def _suggest(me: Any, own: dict[str, Any], appeared: float, now: float) -> bool:
    """Create the task of this day, if there is one. False if there will be none any more."""
    began, days = own["began"], own["days"]
    if appeared > now:
        return True
    if len(days) >= defaults.TASKS_OF_THE_DAY:
        return False
    left = []
    for place, name in enumerate(defaults.COMPONENTS):
        times = sum(day["component"] == name for day in days)
        used, last = _used(me, f"{me.path('..')}/{name}", began)
        if times < defaults.TASKS_OF_THE_DAY_FOR_ONE and used < defaults.DAYS_UNTIL_FAMILIAR:
            left.append((used, last, place, name, times))
    if not left:
        return False
    morning = _morning(now)
    if morning > now:
        morning = _morning(now, -1)
    if morning <= max(appeared, began):
        return True
    if days and _date(days[-1]["time"]) >= _date(now) - timedelta(1):
        left = [one for one in left if one[3] != days[-1]["component"]]
    if left:
        _, _, _, name, times = min(left)
        _, _, programs, texts = defaults.COMPONENTS[name]
        text, others = texts[times]
        claim = {"time": now, "after": _last_execution(me, now), "until": _morning_after(now)}
        task = _suggested(me, name, text, others or programs, claim) | {"appears": now, "open_until": claim["until"]}
        _add(me, own, task, {"target": task["target"]})
        days.append({"component": name, "time": now})
    return True


def _used(me: Any, path: str, began: float) -> tuple[int, float]:
    """On how many different days the agent called a program of the object at a path, and when last. It is not counted further
    than what makes it familiar."""
    if me.id(path) is None or me.id(AGENT) is None:
        return 0, -inf
    days, last, after = set(), -inf, 0
    while records := me.executions(path=path, caller=AGENT, after=after, failed=False):
        for record in records:
            last = _or(record["time"], began)
            days.add(_date(last))
            if len(days) >= defaults.DAYS_UNTIL_FAMILIAR:
                return len(days), last
        after = records[-1]["number"]
    return len(days), last


# Days of the calendar, in local time.


def _date(time: float) -> Any:
    return datetime.fromtimestamp(time).date()


def _morning(time: float, days: int = 0) -> float:
    """The morning of the day a time is on, or so many days later."""
    here = datetime.fromtimestamp(time)
    wanted = datetime.combine(here.date() + timedelta(days), time_of_day(defaults.MORNING))
    found = time + (wanted - here).total_seconds()
    if found > 0:  # daylight saving may begin or end in between
        found += (wanted - datetime.fromtimestamp(found)).total_seconds()
    return found


def _morning_after(time: float) -> float:
    """The first morning after a time."""
    today = _morning(time)
    return today if today > time else _morning(time, 1)


# Programs of a task.


def _tell(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in me.content().items() if name not in ("programs", "permissions")}


def _note(me: Any, arguments: dict[str, Any]) -> None:
    me.change(me.content() | arguments)


def _point(me: Any, arguments: dict[str, Any]) -> None:
    """Contain links, by name, to the objects with these ids."""
    for name, id in arguments.items():
        me.create(name, {"link": id})


TASKS = Component(NAME, _tasks, "receive", {
    "tasks.create": _create,
    "tasks.claim": _claim,
    "tasks.read": _read,
    "tasks.receive": _receive,
    "tasks.start": _start,
    "tasks.day": _day,
    "tasks.due": _due,
    "tasks.appear": _appear,
    "tasks.task.tell": _tell,
    "tasks.task.note": _note,
    "tasks.task.point": _point,
}, open=("create", "claim", "read"), renewed=_renewed)

"""The programs of the tasks.

A task is judged in one of two ways. With `done_when` it is completed by a call: whoever claimed it called one of the
programs of an object, after the claim and before its end, and what was asked for by that came about (`_came_about`). The records of executions tell, so no object
reports anything here. Without, it is completed by acceptance: whoever claimed it creates a task that `delivers` it, which is
assigned to the creator; claiming that one accepts. The creator who does not accept creates a task whose target is
that one, assigned to who delivered. When the time to answer is over and neither was done, it is accepted.

A task is an object from when it appears, and so its signal arrives then, as that of anything new. Before that there is no object: one of the introduction
is only in `defaults`, and one that was created for later is a part of the content of the tasks (`coming`), which has its number.

The state of a task is not kept. It follows from the content of the task, the time of the world and the records each
time it is asked for. What has to change at a time, the clock is waited for by the object of the tasks: `day` each
morning until the App has nothing more to suggest, and `due` when a task appears or an object that comes with a task may have to be
created. A group of the introduction also appears once the one before it is completed, by a call or as it becomes known what became of that. Either is about an external event or a
signal, so `appear` is executed for these until the introduction is over. A call of the tasks that brings neither has the clock waited for, which is looked at next (`_look_soon`).
CHOICES, REPLACEABLE: which events these are; that the introduction counts from the beginning of the world, so that a task of it can be completed when it appears; and that a task
which is to appear later can be read by the path it will have, and not be claimed.

A participant is `{"object": path}` in this world and `{"platform": text, "account": text}` outside. Who creates or
claims is the object that calls, or for an external event the participant it is from, in no case what an argument says.

External events for the tasks: `CREATE`, whose content is what `create` is given, and `CLAIM` with the task as the
`object`. The object of each is the task; for one that is to appear later it is that of the tasks, with what to `read` there.

The tasks here are a board, and every agent has one in its own world. An object of this world creates a task on the board of another participant by
`create` with `board`, and claims one that is there by `claim`. The tasks send that out, as `CREATE` with what the task is to be and as `CLAIM` with
`{"task": its path there}`, and there it is what it is from everybody. The `object` that is sent is the task here, which waits to know what became of it: `sent` in its content has the `kind`,
the `state` and the `reason` if it was not done. `SENT` answers `CREATE` with `{"event": what that board remembers the event by}`.

`TOLD` has a task of the board of the participant it is from, as it is now, if it concerns the account of this world or did: whoever hands it on calls that account `/Agent` and all of
that world by its account. That is a task here, too, whose content says in `board` where it is and what is only a text here, since it is about objects of that world: its `task`, `target`, `done_when`,
`delivers` and `attached`; the tasks that its `delivery` names are there too. Whether it can be claimed and whether it is completed is for that board, which says in `ended` how it ended. It is handed on to nobody, and who is
outside of this world claims it there. `told_to` gives the contents of `TOLD` for who hands them on.
CHOICES, REPLACEABLE: whoever a task concerns is told of it without asking; a task that is the answer to what was delivered is for the board where that is, without a `board` given.

`KEPT`, which no participant can bring about, has the
tasks of an earlier world, which take the place of those there are: `{"own": the content of the object of the tasks, "waits":
what it waited for, "introduction": {"after": number, "done": {component: call}}}` first, and with it and then, as often as it takes, `{"tasks": {number: {"content": content, "links": {name: path},
"nowhere": {name: path}}}}`, the lower numbers first. The records of that world are not in this one, so a claim there has `done`, the
call that completed the task, and so has the introduction for each component; `after` is the last execution here before that.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from datetime import time as time_of_day
from heapq import merge
from math import inf
from typing import Any

from harness_agent.app import browser, chat, group_chat, showcase, terminal
from harness_agent.app.component import ANYONE, NOBODY, Component, given_object, having, mine, native, only, takes
from harness_agent.app.consent import REQUEST
from harness_agent.app.exchange import A_PARTICIPANT, EVENTS_KEPT, NOT_SENT, SENT, created_for, event_key, exchanged, participant_name, remembering
from harness_agent.app.given import to_give
from harness_agent.app.tasks import defaults
from harness_agent.world.backends import is_text
from harness_agent.world.events import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, check_time
from harness_agent.world.parameters import A_PATH, A_TEXT, A_TIME, SOME_FIELDS, SOME_SECONDS, either, fields_of, or_null, up_to

NAME = "tasks"
CREATE = "create"
CLAIM = "claim"
KEPT = "kept"
TOLD = "told"
RECEIVE = "receive"  # the program by which a component of the App takes the external events for it and for all it contains
AGENT = "/Agent"  # whose the tasks are that the App itself creates

# The states of a task.
NOT_APPEARED = "not appeared"  # there is no object yet
OPEN = "open"
CLAIMED = "claimed"
COMPLETED = "completed"
EXPIRED = "expired"

# What comes back into the world of something that was sent out of it (`exchange`): whether it was done. Until then its state is one of `UNDER_WAY`.
DONE = {SENT: True, browser.OPENED: True, terminal.ENDED: True, NOT_SENT: False, browser.NOT_OPENED: False, terminal.FAILED: False}
UNDER_WAY = (chat.SENDING, browser.OPENING, browser.SEARCHING, group_chat.JOINING, group_chat.LEAVING, showcase.PUBLISHING, showcase.REMOVING, terminal.STARTED)

ENDED_KNOWN = EVENTS_KEPT  # tasks of a board that have ended, of which it is still known which ones they are here

LISTS = ("assigned", "claimed", "created", "open")  # what a reader is given, in this order


def _tasks(app: str) -> dict[str, Any]:
    """`tasks` is the number given last, `began` the first time of the clock, `introduction` what is known of it: when each group that is there `appeared`, None for the first, and for what was done in
    an earlier world the calls that are `done`, by component, and `after` which execution those here count; `days` which component each task of the day was about and when, `gift` the path of what was created
    after the introduction, `due` when to look at a task again. `lists` has the tasks that may not have ended, by
    number, for each participant what is assigned to, claimed by and created by it, and what is open: from when, and
    until when, each belongs there (`_place`). So a few are found without reading the others. `coming` has by its number each task that was created
    and is to appear later: its content as `task`, and `links`, by name the path that each is to lead to. `boards` has for each participant whose
    board one here is on, by its name, `tasks`: by the path there the number here, what it was when that board told of it last (`_mark`) and whether it has ended; `created`: the
    number of those that were created there from here and not told of yet, by the event; and `sending`: the numbers of those of which it is not known yet what became of them."""
    return {"tasks": 0, "began": None, "introduction": {}, "days": [], "gift": None, "due": {}, "lists": {}, "coming": {}, "startup": "start"} | having(
        create=(native("tasks.create"), ANYONE), claim=(native("tasks.claim"), ANYONE), read=(native("tasks.read"), ANYONE),
        receive=(native("tasks.receive"), only(app)), start=(native("tasks.start"), NOBODY), day=(native("tasks.day"), NOBODY),
        due=(native("tasks.due"), NOBODY), appear=(native("tasks.appear"), NOBODY), renewed=(native("tasks.renewed"), NOBODY))


def _task(fields: dict[str, Any], tasks: str) -> dict[str, Any]:
    return fields | having(**{name: (native(f"tasks.task.{name}"), only(tasks)) for name in ("tell", "note", "point")})


# Programs of the tasks.


@takes({"text": ("what is to be done; with `delivers`, a word on what was made, which can be left out", A_TEXT)}, {
    "target": ("a path the task has a link to", or_null(A_PATH)),
    "assigned_to": ('the only one who can claim it: {"object": path} or {"platform": text, "account": text}', or_null(either(A_PARTICIPANT, fields_of(object=A_PATH)))),
    "done_when": ('{"object": path, "program": name}: it is completed by this call; without, by acceptance of what is delivered', or_null(fields_of(object=A_PATH, program=A_TEXT))),
    "appears": ("a time, in seconds since the epoch", A_TIME),
    "open_until": ("a time, in seconds since the epoch", A_TIME),
    "deliver_within": ("seconds after the claim", SOME_SECONDS),
    "attached": ('{"name": name, "content": fields}: an object that is created at the top level when the task is completed', or_null(fields_of(name=A_TEXT, content=SOME_FIELDS))),
    "delivers": ("the path of the task you claimed, which this one delivers; besides it only `text` and `target`", A_PATH),
    "board": ('the participant on whose board of tasks it is to be, {"platform": text, "account": text}; without it, on yours. `target`, `done_when` and `attached` are then about the objects of that world', or_null(A_PARTICIPANT))})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create a task: its `text`. Also, where it is not to be as `defaults` says: the `target`, a path the task contains a
    link to; `assigned_to`, the only participant who can claim it; `done_when`, `{"object": path, "program": name}`,
    the call that completes it; `appears` and `open_until`, times; `deliver_within`, seconds after the claim;
    `attached`, `{"name": name, "content": fields}`, an object that is created at the top level when the task is
    completed. A task that `delivers` another, given by its path, has besides only a `text` and a `target`, what was
    made. With `board`, another participant, it is on the board of that one. Gives the path of the task, which is there from when it appears."""
    who, asked = _participant(me, arguments)
    now = _time(me)
    if (board := _board(me, who, asked)) is not None:
        return _create_there(me, who, asked, board, now)
    if "delivers" in asked:
        return _deliver(me, who, asked, now)
    task = _asked_for(me, who, asked, now)
    own = me.content()
    later = task["appears"] > now
    number = _add(me, own, task, {"target": task["target"]}, later)
    _return(me, own, task, mine(me, number), now)
    _change(me, own, number, task["appears"] if later else None)
    if later:
        _look_soon(me, who, now)
    return mine(me, number)


@takes({"task": ("the path of a task", A_PATH)})
def _claim(me: Any, arguments: dict[str, Any]) -> str | None:
    """Claim the `task` at a path. If it is on the board of another participant that one is asked for it, and this gives its path."""
    who, asked = _participant(me, arguments)
    _only(asked, "task")
    now = _time(me)
    number = _number(me, asked["task"])
    own = me.content()
    task = _content(me, own, number)
    if task.get("board"):
        return _claim_there(me, own, who, number, task)
    state, _ = _state(me, own, number, task)
    if state != OPEN:
        raise ValueError(f"only a task that is {OPEN} can be claimed, and this one is {state!r}")
    if task["assigned_to"] not in (None, who):
        raise ValueError("the task is assigned to another participant")
    if task["done_when"] and "object" not in who:
        raise ValueError("the task is completed by a call, and only an object of this world calls")
    task |= {"delivery": None, "claim": {"participant": who, "time": now, "after": _last_execution(me, now) if task["done_when"] else 0,
                                         "until": None if task["delivers"] else now + task["deliver_within"]}}
    me.call(mine(me, number), "note", {"claim": task["claim"], "delivery": None})
    _place(own, number, task)
    if task["delivers"]:
        _accept(me, own, task["delivers"], mine(me, number), now)
    _change(me, own, number, task["claim"]["until"] if task["done_when"] and task["attached"] else None)
    _look_soon(me, who, now)
    return None


@takes(optional={
    "task": ("the path of a task, to read everything about it; without it the tasks that concern you", A_PATH),
    "after": ("what the result before this one gave as `after`", or_null(A_TEXT)),
    "limit": (f"how many at most, up to {defaults.READ_AT_MOST}; {defaults.READ} if not given", up_to(defaults.READ_AT_MOST))})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The tasks that concern the reader now: those assigned to it, claimed by it, created by it and open to all, in this
    order, each group in the order they were created; none that has ended. At most `limit`, and
    only those that follow `after`, which in the result is what to give for the next ones, None if there are no more.
    With a `task`, a path, everything about that one instead."""
    who, asked = _participant(me, arguments)
    own = me.content()
    if "task" in asked:
        _only(asked, "task")
        number = _number(me, asked["task"])
        return _all_of(me, mine(me, number), *_looked_at(me, own, number))
    return _listed(me, own, who, asked)


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Take what an external event brought: the same as a call, for the participant it is from. Gives its kind and the
    task."""
    if value["kind"] == KEPT and value["participant"] is None:
        _keep(me, value["content"])
        return {"kind": KEPT, "object": me.path()}
    if value["kind"] in (SENT, NOT_SENT):
        return {"kind": value["kind"], "object": _became(me, value["object"], value["kind"], value["content"] or {})}
    participant_name(value["participant"])
    event = None
    if value["kind"] == TOLD:
        return _told(me, value["participant"], value["content"])
    if value["kind"] == CREATE:
        given, event = value["content"], event_key(value)
        _only(given, *_ASKED, "delivers")
        if name := created_for(me.content(), event):
            return _happened(me, CREATE, name)
    elif value["kind"] == CLAIM:
        given = {"task": value["object"]}
    else:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the tasks")
    made = me.call(me.path(), value["kind"], given | {"participant": value["participant"]}, given_from=me.given_from())
    if made is None:
        return {"kind": value["kind"], "object": me.given_path(value["object"])}
    number = _number(me, made)
    if event is not None:
        me.change(remembering(me.content(), event, number))
    return _happened(me, value["kind"], number)


def _happened(me: Any, kind: str, number: str) -> dict[str, Any]:
    """What happened to a task. One that is to appear later is a part of the content of the tasks."""
    if number in me.content()["coming"]:
        return {"kind": kind, "object": me.path(), "read": {"task": mine(me, number)}}
    return {"kind": kind, "object": me.path(mine(me, number))}


def _keep(me: Any, kept: dict[str, Any]) -> None:
    if "own" in kept:
        for wait in me.content().get("waits") or ():
            _cancel(me, wait)
        for number in me.components():
            me.remove(number)
        own = me.content() | {"coming": {}} | kept["own"]
        _know(me, own, **kept["introduction"])
        me.change(own)
        for wait in kept["waits"]:
            if wait["program"] != "appear":
                me.wait(**wait)
        _watch(me)
    own = me.content()
    for number, task in kept.get("tasks", {}).items():
        content = task["content"]
        if _is_to_come(me, own, number, content, task["links"]):
            continue
        me.create(number, _task(content, me.id()))
        if links := {name: me.id(path) or path for name, path in task["links"].items()} | task["nowhere"]:
            me.call(mine(me, number), "point", links)
    _change(me, own)
    _await(me, own)


def _renewed(me: Any, _arguments: dict[str, Any]) -> None:
    """An earlier version stored this world. In one where each task was an object from the beginning, those that have not appeared are none any more."""
    own = me.content()
    if isinstance(own["introduction"], dict):
        return
    _know(me, own)
    for number in me.components():
        task = me.call(mine(me, number), "tell")
        if _is_to_come(me, own, number, task, {name: task[name] for name in ("delivers", "target")}):
            me.remove(number)
        elif task["group"]:
            me.call(mine(me, number), "note", {"appears": task["appears"]})
    _change(me, own)
    _await(me, own)
    _watch(me)


def _know(me: Any, own: dict[str, Any], after: int | None = None, done: dict[str, Any] | None = None) -> None:
    """Have the content of the tasks of another world or version say what is known of the introduction. `after` and `done` are as there, if it is of another world. Where each task was
    an object from the beginning there were only the calls that complete them."""
    known, there = own["introduction"], isinstance(own["introduction"], dict)
    if not there:
        calls = {call["object"].rpartition("/")[2]: call for group in known for call in group}
        known = {"appeared": [], "after": max((call.get("after", 0) for call in calls.values()), default=0), "done": {name: call["done"] for name, call in calls.items() if call.get("done")}}
    own["introduction"] = known if after is None else known | {"after": after, "done": known["done"] | done}
    while not there and (when := _next_group(me, own)) <= _now(me):
        known["appeared"].append(None if when == -inf else when)


def _is_to_come(me: Any, own: dict[str, Any], number: str, task: dict[str, Any], links: dict[str, str | None]) -> bool:
    """Whether a task of another world or version has not appeared, so that it is to be no object. One of the introduction is created with its group then, and any other is among the `coming` from now on."""
    if task["group"]:
        appeared = own["introduction"]["appeared"]
        if task["group"] <= len(appeared):
            task["appears"] = appeared[task["group"] - 1]
            return False
        _forget(own, number)
        return True
    if task.get("board") or _or(task["appears"], -inf) <= _now(me):
        return False
    own["coming"][number], own["due"][number] = {"task": task, "links": links}, task["appears"]
    return True


def _await(me: Any, own: dict[str, Any]) -> None:
    for one in own["coming"].values():
        me.wait(CLOCK_EVENT, "due", one["task"]["appears"])


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    """The world begins, and the first group of the introduction appears."""
    own = me.content()
    own["introduction"] = {"appeared": [], "after": 0, "done": {}}
    _go_on(me, own)
    me.change(own)
    me.wait(CLOCK_EVENT, "day", 0)  # the clock shows a time for the first time
    _watch(me)


def _day(me: Any, _arguments: dict[str, Any]) -> None:
    """A morning, or the first time of the clock."""
    own, now = me.content(), me.time()
    if own["began"] is None:
        own["began"] = now
    _go_on(me, own)
    more = _suggest(me, own, now)
    _change(me, own)
    _watch(me)
    if more or own["gift"] is None:
        me.wait(CLOCK_EVENT, "day", _morning_after(now))


def _due(me: Any, _arguments: dict[str, Any]) -> None:
    """Tasks appear, or the time to deliver or to answer is over for tasks that something is attached to."""
    own, now = me.content(), me.time()
    for number in [number for number, time in own["due"].items() if time <= now]:
        if (coming := own["coming"].pop(number, None)) is not None:
            _put(me, number, coming["task"], coming["links"])
        else:
            _looked_at(me, own, number)
        del own["due"][number]
    _change(me, own)


def _appear(me: Any, _arguments: dict[str, Any]) -> None:
    """Something happened by which a group of the introduction can be completed."""
    own = me.content()
    if _go_on(me, own):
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
    if (there := me.given_path(path)) is None:
        within, slash, name = path.rpartition("/")
        return name if name in me.content()["coming"] and me.given_path(within or slash or ".") == me.path() else None
    container, _, name = there.rpartition("/")
    return name if container == me.path() else None


def _content(me: Any, own: dict[str, Any], number: str) -> dict[str, Any]:
    """The content of a task, also of one that is to appear later."""
    return own["coming"][number]["task"] if number in own["coming"] else me.call(mine(me, number), "tell")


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
        object = given_object(me, done_when["object"])
        if done_when["program"] not in me.programs(object):
            raise ValueError(f"{object!r} has no program {done_when['program']!r}")
        done_when = {"object": object, "programs": [done_when["program"]]}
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
        return {"object": given_object(me, participant["object"])}
    participant_name(participant)
    return participant


def _checked_target(me: Any, target: Any) -> str | None:
    """The path of a target, which is there."""
    return None if target is None else given_object(me, target)


def _check_attached(attached: Any) -> None:
    """The world would refuse such an object, but only when the task is completed."""
    if not isinstance(attached, dict) or set(attached) != {"name", "content"}:
        raise ValueError("what is attached to a task has a name and a content")
    name, content = attached["name"], attached["content"]
    if not isinstance(name, str) or not is_text(name) or name in ("", ".", "..") or "/" in name:
        raise ValueError(f"{name!r} cannot name an object")
    if not isinstance(content, dict) or content.keys() & {"location", "waits", "startup"}:
        raise ValueError("the content of what is attached is named fields, without a location, waits or a startup")


# The boards of others.


def _board(me: Any, who: dict[str, str], asked: dict[str, Any]) -> dict[str, str] | None:
    """The participant on whose board a task is to be created, which is no longer in what is `asked` then; None for this board."""
    given = asked.pop("board", None)
    if given is not None:
        participant_name(given)  # it is one
        if _is_own(me, given):
            given = None
    there = None
    if "delivers" in asked and (task := _task_there(me, asked["delivers"])) is not None:
        if "object" not in who:
            raise ValueError(f"{asked['delivers']!r} is on the board of {participant_name(task['board']['participant'])!r}, and is delivered there")
        there = task["board"]["participant"]
    elif given is None and "object" in who and asked.get("target") is not None and (task := _task_there(me, asked["target"])) is not None \
            and task["board"]["delivers"] and (task["assigned_to"], task["creator"]) == ({"object": AGENT}, asked.get("assigned_to")):
        there = task["board"]["participant"]  # it is the answer of a creator who does not accept what was delivered
    if there is not None and given not in (None, there):
        raise ValueError(f"that task is on the board of {participant_name(there)!r}")
    return there or given


def _is_own(me: Any, participant: dict[str, str]) -> bool:
    """Whether this App itself has that account."""
    accounts = me.reads(f"{me.path(mine(me, '..'))}/{chat.NAME}", "accounts") or {}
    return accounts.get(participant["platform"], {}).get("account") == participant["account"]


def _task_there(me: Any, path: Any) -> dict[str, Any] | None:
    """The task at a path here, if it is on the board of another and that one has told of it."""
    number = _number_or_none(me, path) if isinstance(path, str) and path else None
    task = None if number is None else _content(me, me.content(), number)
    return task if task and (task.get("board") or {}).get("task") else None


def _create_there(me: Any, who: dict[str, str], asked: dict[str, Any], board: dict[str, str], now: float) -> str:
    """Send out a task for the board of another participant. What that one refuses is known later."""
    _only(asked, *_ASKED, "delivers")
    text = asked.get("text", "")
    if not isinstance(text, str) or not (text.strip() or "delivers" in asked):
        raise ValueError("the text of a task is text and not empty")
    content, here = dict(asked), {}
    for name in ("delivers", "target"):
        if asked.get(name) is not None and (task := _task_there(me, asked[name])) is not None and task["board"]["participant"] == board:
            content[name], here[name] = task["board"]["task"], me.given_path(asked[name])
        elif name == "delivers" and name in asked:
            raise ValueError(f"there is no task {asked[name]!r} on the board of {participant_name(board)!r}")
    task = _fields(text, who, delivers=here.get("delivers"), assigned_to=asked.get("assigned_to"), appears=now) | {
        "board": _on_board(board), "sent": {"kind": CREATE, "state": chat.SENDING}, "ended": None, "done": None}
    own = me.content()
    number = _add(me, own, task, here)
    _known_of(own, board)["sending"].append(number)
    _change(me, own)
    me.send(exchanged(NAME, CREATE, participant=board, content=content, object=mine(me, number)))
    return mine(me, number)


def _on_board(participant: dict[str, str], **others: Any) -> dict[str, Any]:
    """Where a task is, and what of it is about the objects of that world."""
    return {"participant": participant} | dict.fromkeys(("task", "target", "done_when", "delivers", "attached")) | others


def _known_of(own: dict[str, Any], participant: dict[str, str]) -> dict[str, Any]:
    """What the content of the tasks has of the board of a participant, from now on."""
    return own.setdefault("boards", {}).setdefault(participant_name(participant), {"tasks": {}, "created": {}, "sending": []})


def _claim_there(me: Any, own: dict[str, Any], who: dict[str, str], number: str, task: dict[str, Any]) -> str:
    board, path = task["board"], mine(me, number)
    if "object" not in who:
        raise ValueError(f"{path!r} is on the board of {participant_name(board['participant'])!r}, and is claimed there")
    if board["task"] is None or (task.get("sent") or {}).get("state") == chat.SENDING:
        raise ValueError(f"{path!r} cannot be claimed now: it is {task['sent']['state']!r}")
    me.call(path, "note", {"sent": {"kind": CLAIM, "state": chat.SENDING}})
    _known_of(own, board["participant"])["sending"].append(number)
    _change(me, own)
    me.send(exchanged(NAME, CLAIM, participant=board["participant"], content={"task": board["task"]}, object=path))
    return path


def _became(me: Any, path: Any, kind: str, content: dict[str, Any]) -> str:
    """What became of what was sent out for a task."""
    number = _number(me, path)
    sent, own = (task := me.call(mine(me, number), "tell")).get("sent"), me.content()
    if not sent or sent["state"] != chat.SENDING:
        raise ValueError(f"nothing is being sent for {path!r}")
    known = _known_of(own, task["board"]["participant"])
    known["sending"].remove(number)
    if kind == SENT and sent["kind"] == CREATE and content.get("event"):
        known["created"][content["event"]] = number
    me.call(mine(me, number), "note", {"sent": {"kind": sent["kind"], "state": kind} | ({"reason": content["reason"]} if content.get("reason") else {})})
    _change(me, own)
    return mine(me, number)


def _told(me: Any, board: dict[str, str], told: dict[str, Any]) -> dict[str, Any] | None:
    """A task of the board of a participant as it is now. Gives what happened, None if it is nothing that others did and that concerns this one."""
    told = dict(told)
    event, there, own = told.pop("event", None), told["task"], me.content()
    known, mark = _known_of(own, board), _mark(told)
    number, before, _ = known["tasks"].pop(there, None) or (known["created"].pop(event, None), None, False)
    if before == mark:
        return None
    delivery, delivered = told["delivery"], known["tasks"].get(told["delivers"])
    fields = {name: told[name] for name in ("text", "creator", "assigned_to", "appears", "open_until", "deliver_within", "claim", "ended", "done")} | {
        "delivers": delivered and mine(me, delivered[0]), "delivery": delivery,
        "board": _on_board(board, task=there, target=told["target"], done_when=told["done_when"], delivers=told["delivers"], attached=told["attached"])}
    was = None if number is None else me.call(mine(me, number), "tell")
    if number is None:
        number = _add(me, own, _fields(**{"creator": None, "text": None} | fields), {"delivers": fields["delivers"]})
    else:
        me.call(mine(me, number), "note", fields)
        _place(own, number, was | fields)
    known["tasks"][there] = [number, mark, told["ended"] is not None]
    ended = [one for one, (_, _, over) in known["tasks"].items() if over]
    for one in ended[:-ENDED_KNOWN]:
        del known["tasks"][one]
    _change(me, own)
    if was is None:
        return {"kind": CREATE, "object": mine(me, number)}
    return {"kind": TOLD, "object": mine(me, number)} if (now := _by_others(fields)) and now != _by_others(was) else None


def _by_others(task: dict[str, Any]) -> list[Any]:
    """What others have done with a task that is on the board of another, if this one created or claimed it."""
    me, claimed, delivery = {"object": AGENT}, task["claim"] and task["claim"]["participant"], task["delivery"] or {}
    if me not in (task["creator"], claimed):
        return []
    answered = task["creator"] != me
    found = {"claimed": claimed if claimed != me else None, "accepted": answered and delivery.get("accepted"), "returned": answered and delivery.get("returned"),
             "completed": task["ended"] == COMPLETED and (answered or not delivery.get("accepted"))}
    return [[what, value] for what, value in found.items() if value]


def _mark(told: dict[str, Any]) -> str:
    """What says whether two contents of `TOLD` are the same."""
    return hashlib.blake2b(json.dumps(told, sort_keys=True).encode(), digest_size=8).hexdigest()


def told_to(me: Any, participant: dict[str, str]) -> Iterator[dict[str, Any]]:
    """The contents of `TOLD` for a participant, of the tasks that concern it, in the order they were created, with every participant and path as this world has it. `me` reads as in `shown`."""
    own, now, name = me.content(), _now(me), _name(participant)
    concerned = {number for kind in LISTS for number, (since, until) in own["lists"].get(kind if kind == OPEN else f"{kind} {name}", {}).items()
                 if _or(since, -inf) <= now < _or(until, inf)}
    for number in sorted(concerned, key=int):
        if (one := told_of(me, number)) is not None and one["ended"] is None:
            yield one


def told_of(me: Any, number: str) -> dict[str, Any] | None:
    """The content of `TOLD` for a task; None if it is on the board of another, or not there, as before it appears."""
    if me.path(mine(me, number)) is None:
        return None
    own, task = me.content(), me.content(mine(me, number))
    if task.get("board"):
        return None
    state, done = _judged(me, task)
    claim, delivery = task["claim"], task["delivery"]
    event = next((event for event, name in own.get("events", ()) if name == number), None)
    return {"task": mine(me, number), **{name: task[name] for name in ("text", "creator", "assigned_to", "target", "done_when", "delivers", "appears", "open_until", "deliver_within")},
            "attached": task["attached"] and {name: task["attached"][name] for name in ("name", "content")},
            "claim": claim and {name: claim[name] for name in ("participant", "time", "until")}, "delivery": delivery,
            "ended": state if state in (COMPLETED, EXPIRED) else None, "done": done and {"time": done["time"]}} | ({} if event is None else {"event": event})


def told_before(me: Any, participant: dict[str, str]) -> dict[str, str] | None:
    """What this world has of the board of a participant: by the path there the mark of each task that has not ended. None as long as it is not known what became of something that
    was sent there: what that board tells of it could not be told from another."""
    known = me.content().get("boards", {}).get(participant_name(participant), {"tasks": {}, "sending": []})
    return None if known["sending"] else {there: mark for there, (_, mark, ended) in known["tasks"].items() if not ended}


def is_new(told: dict[str, Any], mark: str | None) -> bool:
    return _mark({name: value for name, value in told.items() if name != "event"}) != mark


# The state of a task.


def _state(me: Any, own: dict[str, Any], number: str, task: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The state of a task, and if it is completed, what completed it."""
    return (NOT_APPEARED, None) if number in own["coming"] else _judged(me, task)


def _judged(me: Any, task: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The same of one that is there."""
    if board := task.get("board"):
        if board["task"] is None:
            return task["sent"]["state"], None
        if task["ended"]:
            return task["ended"], task["done"]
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
    if not path.startswith(f"{me.path(mine(me, '..'))}/") or not isinstance(given, str) or not given.startswith(f"{path}/") and number is None:
        return True  # only the App sends anything out
    to = call["arguments"].get("participant")
    if to and any({"platform": platform, "account": own["account"]} == to for platform, own in (me.reads(path, "accounts") or {}).items()):
        return False
    for event in _records(me, call["number"], path=component_of(path), program=RECEIVE, failed=False):
        value = event["arguments"]
        if value.get("object") == given and value.get("kind") in DONE and (number is None or value["content"]["number"] == number):
            return DONE[value["kind"]]
    there = me.reads(given, "tell") if path == me.path() else me.reads(given, "read", {} if number is None else {"number": number})
    there = there if isinstance(there, dict) else {}
    there = there.get("sent") or there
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
    task = _content(me, own, number)
    state, done = _state(me, own, number, task)
    attached = task["attached"]
    if state == COMPLETED and attached and "path" not in attached:
        task["attached"] = attached | {"path": _create_at_top_level(me, attached["name"], to_give(attached["content"]))}
        me.call(mine(me, number), "note", {"attached": task["attached"]})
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
        here = sorted(int(number) for number, (since, until) in entries.items() if _or(since, -inf) <= now < _or(until, inf) and number not in own["coming"])
        for number in here:
            if number in passed or (place, number) <= first:
                continue
            task, state, _ = _looked_at(me, own, str(number))
            if state not in (OPEN, CLAIMED):
                continue
            if len(found) == limit:
                return {"tasks": found, "after": last}
            found.append({"task": mine(me, str(number)), "text": task["text"], "creator": task["creator"], "state": state}
                         | ({"board": task["board"]["participant"]} if task.get("board") else {}))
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
    """The call that completed a task with this content, for who looks at the world from outside as with `shown`; None if none did."""
    return _first_call(me, task["done_when"], task["claim"]) if task["done_when"] and task["claim"] else None


def _all_of(me: Any, path: str, task: dict[str, Any], state: str, done: Any) -> dict[str, Any]:
    if (board := task.get("board")) and task["delivery"]:  # it names tasks of that board: those that are here have another path
        known = _known_of(me.content(), board["participant"])["tasks"]
        task["delivery"] |= {name: mine(me, known[there][0]) if (there := task["delivery"][name]) in known else None for name in ("task", "returned")}
    del task["group"]
    if task["claim"]:
        task["claim"].pop("after", None)
        task["claim"].pop("done", None)  # it is `done` besides
    return {"task": path} | task | {"state": state, "done": done}


def shown(me: Any, participant: dict[str, str]) -> list[dict[str, Any]]:
    """Every task, in the order they were created, with its state now, for a participant that looks at them from
    outside: `claimable` says whether it could claim the task. `me` reads as in a program; nothing is changed, and what
    is attached to a completed task is not created by this."""
    found = []
    for number in me.components():
        task = me.content(mine(me, number))
        state, _ = _judged(me, task)
        # One that was claimed and not delivered in time is open again.
        claim = task["claim"] if state in (CLAIMED, COMPLETED) else None
        found.append({"task": mine(me, number), "text": task["text"], "state": state, "creator": task["creator"],
                      "claimed_by": claim and claim["participant"], "assigned_to": task["assigned_to"], "delivers": task["delivers"],
                      "appeared": task["appears"],
                      "claimable": state == OPEN and not task.get("board") and task["assigned_to"] in (None, participant)
                      and not (task["done_when"] and "object" not in participant)})
    return found


# Changes.


def _add(me: Any, own: dict[str, Any], task: dict[str, Any], links: dict[str, str | None], later: bool = False) -> str:
    """Create a task, or if it is to appear `later` have it be created then, and give its name. It contains links to these objects, by the names of the links."""
    own["tasks"] += 1
    number = str(own["tasks"])
    if later:
        own["coming"][number] = {"task": task, "links": links}
    else:
        _put(me, number, task, links)
    _place(own, number, task)
    return number


def _put(me: Any, number: str, task: dict[str, Any], links: dict[str, str | None]) -> None:
    """Create the object of a task, which appears by that, with links to those of these objects that are there."""
    me.create(number, _task(task, me.id()))
    if links := {name: id for name, path in links.items() if path is not None and (id := me.id(path)) is not None}:
        me.call(mine(me, number), "point", links)


def _place(own: dict[str, Any], number: str, task: dict[str, Any]) -> None:
    """Write into `lists` where a task belongs and at which times, from what is known of it now."""
    lists, claim, delivery = own["lists"], task["claim"], task["delivery"]
    _forget(own, number)
    if claim and task["delivers"] or delivery and delivery["accepted"] is not None:
        return  # completed
    if (board := task.get("board")) and (task["ended"] or board["task"] is None):
        return  # it ended there, or is not there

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


def _forget(own: dict[str, Any], number: str) -> None:
    for entries in own["lists"].values():
        entries.pop(number, None)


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


def _watch(me: Any) -> None:
    """Have `appear` be executed for what happens in the world until the introduction is over. What the Agent contains, as its records, is nothing that was asked for."""
    own = me.content()
    waits = [wait for wait in own.get("waits", ()) if wait["program"] == "appear" and wait["event"] != CLOCK_EVENT]
    if own["gift"] is not None:
        for wait in waits:
            _cancel(me, wait)
    elif not waits:
        me.wait(EXTERNAL_EVENT, "appear", together=True)
        me.wait(SIGNAL, "appear", without=AGENT, together=True)


def _cancel(me: Any, wait: dict[str, Any]) -> None:
    me.cancel_wait(**wait | ({"without": {"id": wait["without"]}} if "without" in wait else {}))


def _look_soon(me: Any, who: dict[str, str], now: float) -> None:
    """A call of the tasks by the Agent that creates no object can complete a group of the introduction too. That it was made is only recorded when it is over, so it is looked right after it."""
    if who == {"object": AGENT} and me.content()["gift"] is None:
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
    path, task = mine(me, number), _content(me, own, number)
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
    made = mine(me, _add(me, own, acceptance, {"delivers": path, "target": target}))
    delivery = {"task": made, "time": now, "until": until, "accepted": None, "returned": None}
    me.call(mine(me, number), "note", {"delivery": delivery})
    if own_accord:
        _accept(me, own, path, made, now)
    else:
        _place(own, number, task | {"delivery": delivery})
    _change(me, own, number, until if task["attached"] and not own_accord else None)
    return made


def _accept(me: Any, own: dict[str, Any], path: str, by: str, now: float) -> None:
    """The creator of the task at a path accepts what the task `by` delivers."""
    number = _number(me, path)
    delivery = me.call(mine(me, number), "tell")["delivery"]
    if delivery is None or delivery["task"] != by:
        raise ValueError(f"{path!r} was claimed or delivered again since")
    me.call(mine(me, number), "note", {"delivery": delivery | {"accepted": now}})
    task, _, _ = _looked_at(me, own, number)
    _place(own, number, task)


def _return(me: Any, own: dict[str, Any], task: dict[str, Any], made: str, now: float) -> None:
    """If a new task is the answer of a creator who does not accept what was delivered, write it down."""
    answered = _number_or_none(me, task["target"]) if task["target"] else None
    if answered is None:
        return
    acceptance = me.call(mine(me, answered), "tell")
    if acceptance.get("board") or not acceptance["delivers"] or (acceptance["assigned_to"], acceptance["creator"]) != (task["creator"], task["assigned_to"]):
        return
    number = _number(me, acceptance["delivers"])
    delivered = me.call(mine(me, number), "tell")
    delivery = delivered["delivery"]
    if delivery is None or delivery["task"] != mine(me, answered) or delivery["accepted"] is not None \
            or delivery["returned"] is not None or delivery["until"] <= now:
        return
    delivery["returned"] = made
    me.call(mine(me, number), "note", {"delivery": delivery})
    _place(own, number, delivered)


# What the App suggests.


def _suggested(me: Any, name: str, text: str, programs: tuple[str, ...], claim: dict[str, Any]) -> dict[str, Any]:
    """A task of the App for the agent about a component, claimed from the beginning."""
    app, agent = me.path(mine(me, "..")), {"object": AGENT}
    path = f"{app}/{name}"
    return _fields(text, {"object": app}, target=path, assigned_to=agent, done_when={"object": path, "programs": list(programs)},
                   claim={"participant": agent} | claim)


def _introducing(me: Any, own: dict[str, Any], name: str) -> dict[str, Any]:
    """The task of the introduction about a component. It is claimed from the beginning of the world, so what was done before it appears completes it, and it has no end."""
    (group, text, programs, _), known = defaults.COMPONENTS[name], own["introduction"]
    return _suggested(me, name, text, programs, {"time": None, "after": known["after"], "until": None} | ({"done": known["done"][name]} if name in known["done"] else {})) | {"group": group}


def introduction(me: Any) -> dict[str, dict[str, Any]]:
    """The content of each task of the introduction by the name of its component, whether or not it has appeared, for who looks at the world from outside as with `shown`; none before the world begins and once it is over."""
    own = me.content()
    return {} if own["gift"] is not None or not own["introduction"] else {name: _introducing(me, own, name) for name in defaults.COMPONENTS}


def _completed(me: Any, own: dict[str, Any], group: int) -> float:
    """When a group of the introduction was completed; infinite if it is not."""
    tasks = [_introducing(me, own, name) for name, (its, *_) in defaults.COMPONENTS.items() if its == group]
    done = [_first_call(me, task["done_when"], task["claim"]) for task in tasks]
    return max(_or(first["time"], -inf) for first in done) if all(done) else inf


def _next_group(me: Any, own: dict[str, Any]) -> float:
    """When the next group of the introduction appears: with the last call that completes the one before it, or on its day,
    whichever is earlier. Infinite if neither is known, or if there is none."""
    appeared = own["introduction"]["appeared"]
    if not appeared:
        return -inf
    if len(appeared) == len(defaults.GROUPS_APPEAR_ON):
        return inf
    completed = max(_or(appeared[-1], -inf), _completed(me, own, len(appeared)))
    return min(completed, inf if own["began"] is None else _morning(own["began"], defaults.GROUPS_APPEAR_ON[len(appeared)] - 1))


def _go_on(me: Any, own: dict[str, Any]) -> bool:
    """The groups of the introduction whose time it is appear, and what follows it is created. False if there was nothing to do."""
    appeared = own["introduction"]["appeared"]
    before = len(appeared)
    while (when := _next_group(me, own)) <= _now(me):
        appeared.append(None if when == -inf else when)
        for name, (group, *_) in defaults.COMPONENTS.items():
            if group == len(appeared):
                task = _introducing(me, own, name) | {"appears": appeared[-1]}
                _add(me, own, task, {"target": task["target"]})
    return _give(me, own) or len(appeared) > before


def _give(me: Any, own: dict[str, Any]) -> bool:
    """Once the introduction is completed something is created, once."""
    groups = range(1, len(defaults.GROUPS_APPEAR_ON) + 1)
    if own["gift"] is not None or len(own["introduction"]["appeared"]) < len(groups) or any(_completed(me, own, group) == inf for group in groups):
        return False
    own["gift"] = _create_at_top_level(me, *defaults.GIFT)
    for number in list(own["lists"].get(f"created {me.path(mine(me, '..'))}", {})):
        if _content(me, own, number)["group"]:
            _forget(own, number)
    return True


def _suggest(me: Any, own: dict[str, Any], now: float) -> bool:
    """Create the task of this day, if there is one. False if there will be none any more."""
    began, days, appeared = own["began"], own["days"], own["introduction"]["appeared"]
    if len(appeared) < len(defaults.GROUPS_APPEAR_ON):
        return True
    if len(days) >= defaults.TASKS_OF_THE_DAY:
        return False
    left = []
    for place, name in enumerate(defaults.COMPONENTS):
        times = sum(day["component"] == name for day in days)
        used, last = _used(me, f"{me.path(mine(me, '..'))}/{name}", began)
        if times < defaults.TASKS_OF_THE_DAY_FOR_ONE and used < defaults.DAYS_UNTIL_FAMILIAR:
            left.append((used, last, place, name, times))
    if not left:
        return False
    morning = _morning(now)
    if morning > now:
        morning = _morning(now, -1)
    if morning <= max(_or(appeared[-1], -inf), began):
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
    "tasks.renewed": _renewed,
    "tasks.task.tell": _tell,
    "tasks.task.note": _note,
    "tasks.task.point": _point,
}, open=("create", "claim", "read"), renewed="renewed")

"""The memory: an object that the Agent contains. It contains records, numbered from 1 in the order they were created, each an object with the
time it was created, or of what the Agent had recorded before it had this memory, the time it was recorded.

There is one kind of record. What the model records has a `text`, and so has what was recorded before. What is recorded of a trigger has the
`node` that was triggered, the `situation` then, all of it, the number of the `tick`, and the `result`. That is, of a leaf, `{"calls":
[{"path", "program", "arguments", "result" or "failed"}, ...]}`, only the beginning if they are long, how many of them `failed`, `changed_by`, which
has each of those by which objects changed as `{"path", "program"}`, with the paths of what was `created`, `changed` and `removed` by it and by what
it called, and what it `returned`; if it woke the model, in place of that how the wake `ended`, the `reason`, whether the model `executed` at all,
whether it `said` something that is no call, and if it executed whether it was `due` to be woken. Of another node it is only what it `returned`.
The record is created with the trigger, and has None as the result until that is over.

What a record is about is in `is_about`. The model creates one in a wake, and that is about what the record of the trigger is about which began it.
So that `find` reads only the records it gives, the memory has in its own content, as `about`, what each is about: a text with one line for each
record, its number and then, as JSON, of a trigger the kind of the cause and the paths of the objects it is about, of a record that the model created
the number of the record of that trigger, and null of any other. The memory writes a line when it creates the record, and anew when the result
is known. A memory of an earlier version has no such text: it is made of the records when the next one is created, once.

CHOICE, REPLACEABLE: that this is one text. A change of a content is checked and written as a whole, and a text is one value however long it is.

CHOICE, REPLACEABLE: a record is never removed and never joined with another. The records of one node are found by the executions of its
program `trigger`, which the world gives without looking at others."""

from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterator
from typing import Any

from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import CONCLUDE, TRIGGER, WAKE
from harness_agent.agent.situation import cause
from harness_agent.app.component import ANYONE, having, native, only, takes

NAME = "memory"
ABOUT = "about"
FOUND = 20  # records at once, if the caller does not say
FOUND_AT_MOST = 100
CHANGES = ("changed", "created", "removed")  # what a call can do to an object, as the world records it
LOOKED_AT = 200  # records at most, for one `find` that is not told what they are to be about


def content(agent: str) -> dict[str, Any]:
    return {"records": 0, ABOUT: ""} | having(**{name: (native(f"Agent.memory.{name}"), only(agent)) for name in ("create", "find", "keep", "read", "record")})


@takes({"text": "what the record says"})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create a record. Gives its path."""
    text = arguments.get("text")
    if set(arguments) != {"text"} or not isinstance(text, str) or not text:
        raise ValueError("a record is created with a text")
    cause = me.execution()["cause"]
    in_wake = cause["kind"] == "call" and cause["object"] == me.id("..") and cause["program"] == WAKE
    return _new(me, {"text": text}, _began(me, cause["number"]) if in_wake else None)


def _keep(me: Any, arguments: dict[str, Any]) -> None:
    """Create the records that the Agent had before it had this memory, each with its `text` and its `time`. That is only while there are no
    others: the records are in the order of their times."""
    if me.content()["records"]:
        raise ValueError("what was recorded before comes before all other records")
    for one in sorted(arguments["records"], key=lambda one: one["time"]):
        _new(me, {"text": one["text"]}, None, time=min(one["time"], me.time()))


def _record(me: Any, arguments: dict[str, Any]) -> str:
    """Record that a `node` is triggered in a `situation`. Gives the path of the record. Or the result of a record is known now, of that which
    `completed` names: then what it is about is written down anew."""
    if (path := arguments.get("completed")) is not None:
        only_in(me, me.id(".."), CONCLUDE)
        own, number = me.content(), _number(path)
        about = _about_all(me, own)
        begins = f"\n{number} "
        start = f"\n{about}".rindex(begins)
        end = about.index("\n", start)
        line = _line(number, _paths_of(me.call(path, "read", {"brief": True})))
        if about[start:end + 1] != line or ABOUT not in own:
            me.change(own | {ABOUT: about[:start] + line + about[end + 1:]})
        return path
    only_in(me, me.id(".."), TRIGGER)
    fields = {"node": arguments["node"], "tick": arguments["tick"], "situation": arguments["situation"], "result": None}
    return _new(me, fields, _paths_of(in_brief(fields)))


def _new(me: Any, fields: dict[str, Any], about: Any, *, time: float | None = None) -> str:
    own = me.content()
    number = own["records"] + 1
    name = str(number)
    me.change(own | {"records": number, ABOUT: _about_all(me, own) + _line(number, about)})
    me.create(name, fields | {"time": me.time() if time is None else time} | having(
        read=(native("Agent.memory.record.read"), ANYONE), complete=(native("Agent.memory.record.complete"), only(me.id("..")))))
    return me.path(name)


@takes(optional={"text": "only records that say this, in upper or lower case",
                 "node": "the path of a node, for only the records of its triggers",
                 "since": "only what was recorded at this time or later, in seconds since the epoch",
                 "until": "only what was recorded at this time or earlier",
                 "before": "only records with a lower number than this",
                 "objects": "a list of paths, for only the records about one of these objects or what it contains",
                 "cause": "what caused the tick, such as \"clock event\", for only the records about that",
                 "also": "with `objects` or `cause`: a list of the paths of records that are to count as being about that",
                 "limit": f"how many at most, up to {FOUND_AT_MOST}; {FOUND} if not given"})
def _find(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last records, the latest of them first. Of a situation only what caused the tick is given, as `cause`; `read` gives all. `before`
    in the result is what to give to look on from there, None if there is no more; it can be a number also when few or no records are
    given, as at most `LOOKED_AT` are looked at. With `objects` or `cause` only records about that are looked at, however many there are."""
    if unknown := set(arguments) - set(_find.parameters):
        raise ValueError(f"records are not found by {', '.join(sorted(unknown))}")
    text, node, since, until, before = (arguments.get(name) for name in ("text", "node", "since", "until", "before"))
    limit = arguments.get("limit", FOUND)
    if text is not None and not isinstance(text, str):
        raise ValueError("the text is text")
    if node is not None and me.path(node) is None:
        raise ValueError(f"there is no node {node!r}")
    if any(time is not None and type(time) not in (int, float) for time in (since, until)):
        raise ValueError("since and until are times")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a record")
    if type(limit) is not int or not 1 <= limit <= FOUND_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {FOUND_AT_MOST}")
    objects, what, also = (arguments.get(name) for name in ("objects", "cause", "also"))
    if any(paths is not None and not (isinstance(paths, list) and all(isinstance(path, str) and path.startswith("/") for path in paths)) for paths in (objects, also)):
        raise ValueError("objects and records are given as a list of their paths from the top level")
    if what is not None and not isinstance(what, str):
        raise ValueError("a cause is given by what it is of")
    own = me.content()
    last = own["records"]
    if before is not None:
        last = min(last, before - 1)
    if until is not None:  # the time of the world goes on, so the records are in the order of their times
        last = bisect_right(range(1, last + 1), until, key=lambda number: me.call(str(number), "read", {"brief": True})["time"])
    found: list[dict[str, Any]] = []
    numbers = range(last, 0, -1) if node is None else (one for one in _of_node(me, node) if one <= last)
    if narrowed := objects is not None or what is not None:
        about = _numbers_about(_about_all(me, own), objects or [], what, {_number(path) for path in also or [] if path.rpartition("/")[0] == me.path()})
        numbers = (one for one in (about if node is None else numbers) if one <= last and one in about)
    for looked_at, number in enumerate(numbers):
        if len(found) == limit or not narrowed and looked_at == LOOKED_AT:
            return {"records": found, "before": number + 1}
        record = me.call(str(number), "read", {"brief": True})
        if since is not None and record["time"] < since:
            break
        if text is None or text.casefold() in (record["text"] if "text" in record else json.dumps(record, ensure_ascii=False)).casefold():
            found.append({"record": me.path(str(number))} | record)
    return {"records": found, "before": None}


def _of_node(me: Any, node: str) -> Iterator[int]:
    """The numbers of the records of a node, the latest first."""
    before = None
    while page := me.executions(node, "trigger", before=before, latest_first=True, limit=LOOKED_AT):
        for one in page:
            before = one["number"]
            yield int(one["arguments"]["record"].rpartition("/")[2])


def is_about(record: dict[str, Any], objects: list[str] | None = None, cause: str | None = None) -> bool:
    """Whether a record of a trigger is about one of these objects, or about ticks with this cause.

    CHOICE, REPLACEABLE: it is about an object if the tick was about that or about what it contains, or if one of the calls that followed created, changed
    or removed one of these. An earlier record does not have what the calls changed, and there it is the objects whose programs were called."""
    return _is_about(_paths_of(record), objects or [], cause)


def _is_about(about: list[Any], objects: list[str], cause: str | None) -> bool:
    what, *paths = about
    return what == cause or any(f"{path}/".startswith(f"{one.rstrip('/')}/") for path in paths for one in objects)


def _paths_of(record: dict[str, Any]) -> list[Any]:
    """The kind of the cause of a record of a trigger, and the paths of the objects it is about. What contains one of these is not named, as its path is
    in that of the other."""
    result = record["result"] or {}
    by, calls = result.get("changed_by"), result.get("calls", [])
    if by is None or any(not set(CHANGES) & set(one) for one in by):
        paths = [one.get("path") for one in calls if isinstance(one, dict)]
    else:
        paths = [path for one in by for how in CHANGES for path in one.get(how, ())]
    kept: list[str] = []
    for path in sorted({path for path in (record["cause"]["object"], *paths) if isinstance(path, str)}, key=lambda path: f"{path}/", reverse=True):
        if not kept or not kept[-1].startswith(f"{path.rstrip('/')}/"):  # those that begin with a path follow each other, and it comes last
            kept.append(path)
    return [record["cause"]["what"], *kept]


# The text `about` in the content of the memory.


def _line(number: int, about: Any) -> str:
    return f"{number} {json.dumps(about, ensure_ascii=False)}\n"


def _number(path: str) -> int:
    """The number of a record, by its path."""
    return int(path.rpartition("/")[2])


def _numbers_about(about: str, objects: list[str], cause: str | None, also: set[int]) -> dict[int, None]:
    """The numbers of the records about something, the latest first."""
    judged, created = set(also), {}
    for line in about.split("\n")[:-1]:  # the record of a trigger comes before those that the model created in that wake
        number, _, text = line.partition(" ")
        of = json.loads(text)
        if isinstance(of, list):
            if _is_about(of, objects, cause):
                judged.add(int(number))
        elif of is not None:
            created[int(number)] = of
    return dict.fromkeys(sorted({*judged, *(number for number, of in created.items() if of in judged)}, reverse=True))


def _about_all(me: Any, own: dict[str, Any]) -> str:
    """The text, made of the records if there is none yet."""
    if ABOUT in own:
        return own[ABOUT]
    wakes, lines = dict(_created_in_wakes(me)), []
    for number in range(1, own["records"] + 1):
        record = me.call(str(number), "read", {"brief": True})
        lines.append(_line(number, _paths_of(record) if "text" not in record else _began(me, wakes[number]) if number in wakes else None))
    return "".join(lines)


def _began(me: Any, wake: int) -> int:
    """The number of the record of the trigger that began a wake, by the number of its execution."""
    [begun] = me.executions(after=wake - 1, limit=1)
    return _number(begun["arguments"]["record"])


def _created_in_wakes(me: Any) -> Iterator[tuple[int, int]]:
    """The numbers of the records that the model created, the latest first, each with that of the execution of the wake."""
    before = None
    while page := me.executions(".", "create", before=before, latest_first=True, limit=LOOKED_AT):
        for one in page:
            before, cause = one["number"], one["cause"]
            if cause["kind"] == "call" and cause["object"] == me.id("..") and cause["program"] == WAKE:
                yield _number(one["result"]), cause["number"]


@takes({"record": "the path of the record"})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    path = me.path(arguments["record"])
    if path is None or path.rpartition("/")[0] != me.path():
        raise ValueError(f"the memory contains no {arguments['record']!r}")
    return me.call(path, "read")


@takes(optional={"brief": "true for only what caused the tick, as `cause`, in place of the situation"})
def _read_record(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    own = {name: value for name, value in me.content().items() if name in ("text", "node", "tick", "situation", "result", "time")}
    return in_brief(own) if arguments.get("brief") and "situation" in own else own


def in_brief(record: dict[str, Any]) -> dict[str, Any]:
    """What a record of a trigger has, with only what caused the tick in place of the situation."""
    return {name: value for name, value in record.items() if name != "situation"} | {"cause": cause(record["situation"])}


def _complete(me: Any, arguments: dict[str, Any]) -> None:
    """What the trigger led to is known."""
    only_in(me, me.id("../.."), CONCLUDE)
    me.change(me.content() | {"result": arguments["result"]})


NATIVES = {"Agent.memory.create": _create, "Agent.memory.keep": _keep, "Agent.memory.record": _record, "Agent.memory.record.complete": _complete,
           "Agent.memory.find": _find, "Agent.memory.read": _read, "Agent.memory.record.read": _read_record}

"""The memory: an object that the Agent contains. It contains records, numbered from 1 in the order they were created, each an object with the
time it was created, or of what the Agent had recorded before it had this memory, the time it was recorded.

There is one kind of record. What the model records has a `text`, and so has what was recorded before. What is recorded of a trigger has the
`node` that was triggered, the `situation` then, all of it, the number of the `tick`, and the `result`. That is, of a leaf, `{"calls":
[{"path", "program", "arguments", "result" or "failed"}, ...]}`, only the beginning if they are long, how many of them `failed`, `changed_by`, which
has each of those by which objects changed as `{"path", "program"}`, with the paths of what was `created`, `changed` and `removed` by it and by what
it called, and what it `returned`; if it woke the model, in place of that how the wake `ended`, the `reason`, whether the model `executed` at all,
whether it `said` something that is no call, and if it executed whether it was `due` to be woken. Of another node it is only what it `returned`.
The record is created with the trigger, and has None as the result until that is over.

A record of a trigger also has the `participant` that the cause is of, if there is one, and in the `result` the `participants` that the objects are of
that changed; and that of a trigger which wakes the model has, from when the wake begins, in `came` what the node had read for it of what came: of each
the `object`, the `event` that the App gave, and what the object gave as `read`, only the beginning if all of it is long.

What a record is about is in `is_about`. The model creates one in a wake, and that is about what the record of the trigger is about which began it.
So that `find` reads only the records it gives, the memory has in its own content, as `index`, what each is about: a text with one line for each
record, its number and then, as JSON, of a trigger what `About` has, of a record that the model created
the number of the record of that trigger, and null of any other. The memory writes a line when it creates the record, and anew when the result
is known. A memory of an earlier version has no such text: it is made of the records when the next one is created, once, and the participants are asked
for then and with those that follow, `LOOKED_AT` objects each time (`unasked`).

CHOICE, REPLACEABLE: that this is one text. A change of a content is checked and written as a whole, and a text is one value however long it is.

CHOICE, REPLACEABLE: a record is never removed and never joined with another. The records of one node are found by the executions of its
program `trigger`, which the world gives without looking at others."""

from __future__ import annotations

import functools
import json
from bisect import bisect_right
from collections.abc import Iterator
from typing import Any, NamedTuple

from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import CONCLUDE, TRIGGER, WAKE
from harness_agent.agent.situation import cause
from harness_agent.agent.tick import FAILURE
from harness_agent.agent.wake import NOT_BEGUN
from harness_agent.app.component import ANYONE, having, native, only, takes
from harness_agent.app.exchange import participant_name
from harness_agent.app.participants import participant_of

NAME = "memory"
INDEX = "index"
UNASKED = "unasked"
APP = "/App/"  # where the objects are that are of participants
WRITES = "write"  # what the names of the programs of the Agent begin with that write to a context
TEXT = "text"  # the kinds of records, for `find`
OF_TRIGGER = "trigger"
FOUND = 20  # records at once, if the caller does not say
FOUND_AT_MOST = 100
CHANGES = ("changed", "created", "removed")  # what a call can do to an object, as the world records it
LOOKED_AT = 200  # records at most, for one `find` that is not told what they are to be about


def content(agent: str) -> dict[str, Any]:
    return {"records": 0, INDEX: ""} | having(**{name: (native(f"Agent.memory.{name}"), only(agent)) for name in ("create", "find", "keep", "read", "record")})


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
        new = _made(me, own)
        lines = new[INDEX]
        start = f"\n{lines}".rindex(f"\n{number} ")
        line = _line(number, about_of(me.call(path, "read", {"brief": True}), me.path("..")))
        me.change(new | {INDEX: lines[:start] + line + lines[lines.index("\n", start) + 1:]})
        return path
    only_in(me, me.id(".."), TRIGGER)
    fields = {name: arguments[name] for name in ("node", "tick", "situation", "participant") if arguments.get(name) is not None} | {"result": None}
    return _new(me, fields, about_of(in_brief(fields), me.path("..")))


def _new(me: Any, fields: dict[str, Any], about: Any, *, time: float | None = None) -> str:
    own = me.content()
    number = own["records"] + 1
    name = str(number)
    own = _asked_some(me, _made(me, own))
    me.change(own | {"records": number, INDEX: own[INDEX] + _line(number, about)})
    me.create(name, fields | {"time": me.time() if time is None else time} | having(
        read=(native("Agent.memory.record.read"), ANYONE), complete=(native("Agent.memory.record.complete"), only(me.id("..")))))
    return me.path(name)


@takes(optional={"text": "only records that say this, in upper or lower case",
                 "node": "the path of a node, for only the records of its triggers",
                 "since": "only what was recorded at this time or later, in seconds since the epoch",
                 "until": "only what was recorded at this time or earlier",
                 "before": "only records with a lower number than this",
                 "objects": "a list of paths, for only the records about one of these objects or what it contains",
                 "participant": '{"platform": text, "account": text}, for only the records about that participant; with `objects`, about either',
                 "cause": 'what caused the tick, such as "clock event", for only the records about that',
                 "also": "a list of the paths of records that are to count as being about what `objects`, `participant` and `cause` say",
                 "without": "an object with `objects`, `participant` and `cause`, for only the records that are about none of these",
                 "kind": '"text" for only the records that were created with a text, "trigger" for only those of triggers',
                 "acted": "true for only those of triggers in which the model executed or a program was called that did not only write to the context",
                 "limit": f"how many at most, up to {FOUND_AT_MOST}; {FOUND} if not given"})
def _find(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last records, the latest of them first. Of a situation only what caused the tick is given, as `cause`; `read` gives all. A record with a text
    has the paths of the objects it is `about`. `before` in the result is what to give to look on from there, None if there is no more; it can be a
    number also when few or no records are given, as at most `LOOKED_AT` are looked at. With `objects`, `participant`, `cause`, `without`, `kind` or
    `acted` only records of which that is so are looked at, however many there are."""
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
    kind, acted, also = arguments.get("kind"), arguments.get("acted", False), _paths(arguments.get("also"))
    if kind not in (None, TEXT, OF_TRIGGER) or type(acted) is not bool:
        raise ValueError(f"the kind of a record is {TEXT!r} or {OF_TRIGGER!r}, and `acted` is true or false")
    about, without = _scope(arguments), _scope(arguments["without"], only=True) if arguments.get("without") is not None else None
    own = me.content()
    last = own["records"]
    if before is not None:
        last = min(last, before - 1)
    if until is not None:  # the time of the world goes on, so the records are in the order of their times
        last = bisect_right(range(1, last + 1), until, key=lambda number: me.call(str(number), "read", {"brief": True})["time"])
    found: list[dict[str, Any]] = []
    numbers = range(last, 0, -1) if node is None else (one for one in _of_node(me, node) if one <= last)
    lines = _parsed(own[INDEX] if INDEX in own else _made(me, own)[INDEX])
    if narrowed := bool(about or without or kind or acted):
        these = lines.numbers(about, without, kind, acted, {_number(path) for path in also if path.rpartition("/")[0] == me.path()})
        numbers = (one for one in (these if node is None else numbers) if one <= last and one in these)
    for looked_at, number in enumerate(numbers):
        if len(found) == limit or not narrowed and looked_at == LOOKED_AT:
            return {"records": found, "before": number + 1}
        record = me.call(str(number), "read", {"brief": True})
        if since is not None and record["time"] < since:
            break
        if text is None or text.casefold() in (record["text"] if "text" in record else json.dumps(record, ensure_ascii=False)).casefold():
            if (of := lines.created.get(number)) is not None:
                record["about"] = _outermost_left_out(lines.triggers[of].paths)
            found.append({"record": me.path(str(number))} | record)
    return {"records": found, "before": None}


def _of_node(me: Any, node: str) -> Iterator[int]:
    """The numbers of the records of a node, the latest first."""
    before = None
    while page := me.executions(node, "trigger", before=before, latest_first=True, limit=LOOKED_AT):
        for one in page:
            before = one["number"]
            yield int(one["arguments"]["record"].rpartition("/")[2])


def _paths(given: Any) -> list[str]:
    if given is None:
        return []
    if not isinstance(given, list) or not all(isinstance(path, str) and path.startswith("/") for path in given):
        raise ValueError("objects and records are given as a list of their paths from the top level")
    return given


class Scope(NamedTuple):
    """What records can be about: objects, a participant by its name, the kind of a cause."""

    objects: tuple[str, ...] = ()
    participant: str | None = None
    cause: str | None = None


def _scope(given: Any, only: bool = False) -> Scope | None:
    """The scope that is given among other arguments, None if none is; with `only`, among no others."""
    names = ("objects", "participant", "cause")
    if not isinstance(given, dict) or only and not set(given) <= set(names):
        raise ValueError(f"what records are not to be about is given by {', '.join(names)}")
    objects, participant, cause = map(given.get, names)
    if cause is not None and not isinstance(cause, str):
        raise ValueError("a cause is given by what it is of")
    if objects is participant is cause is None:
        return None
    return Scope(tuple(_paths(objects)), None if participant is None else participant_name(participant), cause)


# What a record is about.


class About(NamedTuple):
    """What a record of a trigger is about, and whether something was done (`acted`)."""

    tick: int
    acted: bool
    cause: str
    participants: list[str]
    paths: list[str]


def is_about(about: About, scope: Scope) -> bool:
    """CHOICE, REPLACEABLE: a record of a trigger is about an object if the tick was about that or about what it contains, or if one of the calls that
    followed created, changed or removed one of these; and about a participant if what the tick was about, or one of the objects that changed, is of
    that participant. An earlier record does not have what the calls changed, and there it is the objects whose programs were called."""
    return about.cause == scope.cause or scope.participant in about.participants or any(
        f"{path}/".startswith(f"{one.rstrip('/')}/") for path in about.paths for one in scope.objects)


def about_of(record: dict[str, Any], agent: str) -> About:
    """What a record of a trigger is about, from what it has. `agent` is the path of the Agent."""
    result = record["result"] or {}
    by, calls = result.get("changed_by"), result.get("calls", [])
    if by is None or any(not set(CHANGES) & set(one) for one in by):
        paths = [one.get("path") for one in calls if isinstance(one, dict)]
    else:
        paths = [path for one in by for how in CHANGES for path in one.get(how, ())]
    participants = [participant_name(one) for one in (record.get("participant"), *result.get("participants", ())) if one is not None]
    return About(record["tick"], _acted(result, agent), record["cause"]["what"], list(dict.fromkeys(participants)),
                 list(dict.fromkeys(path for path in (record["cause"]["object"], *paths) if isinstance(path, str))))


def _acted(result: dict[str, Any], agent: str) -> bool:
    """Whether the model executed, also if it was stopped or cut off, or a program was called that did not only write to the context. An action that
    failed left the situation to another node."""
    if "executed" in result or "due" in result:  # of a wake
        return result["ended"] != NOT_BEGUN
    return result.get("returned") not in (None, FAILURE) and any(
        isinstance(one, dict) and not (one.get("path") == agent and str(one.get("program")).startswith(WRITES)) for one in result.get("calls", ()))


def _outermost_left_out(paths: list[str]) -> list[str]:
    """Some paths without those of what contains another of them."""
    return [path for path in paths if not any(other != path and other.startswith(f"{path.rstrip('/')}/") for other in paths)]


class Lines:
    """The text `index` in the content of the memory, read: what each record of a trigger is about, and for each record with a text the number of that
    of the trigger which began the wake it was created in, None if it was not in one."""

    def __init__(self, text: str) -> None:
        self.triggers: dict[int, About] = {}
        self.created: dict[int, int | None] = {}
        for line in text.split("\n")[:-1]:
            number, _, of = line.partition(" ")
            if isinstance(found := json.loads(of), list):
                self.triggers[int(number)] = About(*found)
            else:
                self.created[int(number)] = found

    def numbers(self, about: Scope | None, without: Scope | None, kind: str | None, acted: bool, also: set[int]) -> dict[int, None]:
        """The numbers of some records, the latest first."""
        def of(scope: Scope) -> set[int]:
            triggers = {number for number, one in self.triggers.items() if is_about(one, scope)} | also
            return triggers | {number for number, one in self.created.items() if one in triggers}

        found = {*self.triggers, *self.created} if about is None else of(about)
        if without is not None:
            found -= of(without)
        if kind is not None:
            found &= set(self.created if kind == TEXT else self.triggers)
        if acted:  # of one tick it is the last that did something, which is the node that handled the situation
            found &= set({one.tick: number for number, one in sorted(self.triggers.items()) if one.acted}.values())
        return dict.fromkeys(sorted(found, reverse=True))


@functools.lru_cache(maxsize=2)
def _parsed(text: str) -> Lines:
    return Lines(text)


def _line(number: int, about: Any) -> str:
    return f"{number} {json.dumps(about, ensure_ascii=False)}\n"


def _number(path: str) -> int:
    """The number of a record, by its path."""
    return int(path.rpartition("/")[2])


# A memory of an earlier version.


def _made(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """The content of a memory with the lines, made of the records if there are none yet. The records stay as they are. They do not have which
    participants they are about, so that is still to be asked of the objects (`_asked_some`)."""
    if INDEX in own:
        return own
    wakes, lines, asked = dict(_created_in_wakes(me)), [], {}
    for number in range(own["records"], 0, -1):
        record = me.call(str(number), "read", {"brief": True})
        if "text" in record:
            about = _began(me, wakes[number]) if number in wakes else None
        else:
            about = about_of(record, me.path(".."))
            asked |= dict.fromkeys(path for path in about.paths if path.startswith(APP))
        lines.append(_line(number, about))
    return {name: value for name, value in own.items() if name != "about"} | {INDEX: "".join(reversed(lines))} | (
        {UNASKED: {"until": own["records"], "paths": json.dumps(list(asked), ensure_ascii=False)}} if asked else {})


def _asked_some(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """The content of a memory after some of the objects that are still to be asked were, each once. One that is gone, or does not say, leaves the
    participant out for good. What is not asked yet counts as having none."""
    if UNASKED not in own:
        return own
    until, paths = own[UNASKED]["until"], json.loads(own[UNASKED]["paths"])
    names = {path: participant_name(of) for path in paths[:LOOKED_AT] if (of := participant_of(me, path)) is not None}
    lines = own[INDEX].split("\n")
    for place, line in enumerate(lines[:-1] if names else ()):
        number, _, of = line.partition(" ")
        if int(number) <= until and isinstance(found := json.loads(of), list) and (more := [names[path] for path in found[4] if path in names]):
            lines[place] = _line(int(number), [*found[:3], list(dict.fromkeys([*found[3], *more])), found[4]])[:-1]
    left = {UNASKED: {"until": until, "paths": json.dumps(paths[LOOKED_AT:], ensure_ascii=False)}} if len(paths) > LOOKED_AT else {}
    return {name: value for name, value in own.items() if name != UNASKED} | {INDEX: "\n".join(lines)} | left


def _began(me: Any, wake: int) -> int | None:
    """The number of the record of the trigger that began a wake, by the number of its execution."""
    [begun] = me.executions(after=wake - 1, limit=1)
    return _number(begun["arguments"]["record"]) if begun["program"] == WAKE else None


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
    own = {name: value for name, value in me.content().items() if name in ("text", "node", "tick", "participant", "situation", "came", "result", "time")}
    return in_brief(own) if arguments.get("brief") and "situation" in own else own


def in_brief(record: dict[str, Any]) -> dict[str, Any]:
    """What a record of a trigger has, with only what caused the tick in place of the situation."""
    return {name: value for name, value in record.items() if name != "situation"} | {"cause": cause(record["situation"])}


def _complete(me: Any, arguments: dict[str, Any]) -> None:
    """What the trigger led to is known, the `result`. Or a wake is about to begin, and what `came` is."""
    only_in(me, me.id("../.."), CONCLUDE)
    me.change(me.content() | {name: arguments[name] for name in ("result", "came") if name in arguments})


NATIVES = {"Agent.memory.create": _create, "Agent.memory.keep": _keep, "Agent.memory.record": _record, "Agent.memory.record.complete": _complete,
           "Agent.memory.find": _find, "Agent.memory.read": _read, "Agent.memory.record.read": _read_record}

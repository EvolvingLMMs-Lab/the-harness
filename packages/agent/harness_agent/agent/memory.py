"""The memory: an object that the Agent contains. It contains records, numbered from 1 in the order they were created, each an object with the
time it was created, or of what the Agent had recorded before it had this memory, the time it was recorded.

There is one kind of record. What the model records has a `text`, and so has what was recorded before. What is recorded of a trigger has the
`node` that was triggered, the `situation` then, all of it, the number of the `tick`, and the `result`. That is, of a leaf, `{"calls":
[{"path", "program", "arguments", "result" or "failed"}, ...]}`, only the beginning if they are long, how many of them `failed`, `changed_by`, which
has each of those by which objects changed as `{"path", "program"}`, with the paths of what was `created`, `changed` and `removed` by it and by what
it called, and what it `returned`; if it woke the model, in place of that how the wake `ended`, the `reason`, whether the model `executed` at all,
whether it `said` something that is no call, if it executed whether it was `due` to be woken, and if it is known what it `used` (`world.model.tokens_of`). Of another node it is only what it `returned`.
The record is created with the trigger, and has None as the result until that is over.

A record of a trigger also has the `participant` that what came is of, if there is one, or a list of them if there are several, and in the `result` the `participants` that the objects are of
that changed; and that of a trigger which wakes the model has, from when the wake begins, in `came` what the nodes had read for it of what came: of each
the `object`, the `event` that the App gave, and what the object gave as `read`, only the beginning if all of it is long.

What a record is about is in `is_about`. The model creates one in a wake, and that is about what the record of the trigger is about which began it.
So that `find` reads only the records it gives, the memory writes down what each is about: one line for each
record, its number and then, as JSON, of a trigger what `About` has, of a record that the model created
the number of the record of that trigger, and null of any other. It writes a line when it creates the record, and anew when the result
is known; of two lines for one record the later one holds.

The last lines are in its own content, as `lines`, from the record on whose number is `first`. When there are `LOOKED_AT` of them they are put away: the
memory calls its own program `record` with them, and there they stay, in the records of its executions (`_segments`). So what is written for one
record is as much however many there are, and `find` looks at the lines from the latest back until it has enough. They are not the only place where
this is known: how many times lines were put away is in the content, as `put_away`, and if one of these is not found when it is read, all lines are made
of the records anew, and put away again (`Missing`).

CHOICE, REPLACEABLE: that lines are put away there. A content is written as a whole with each change, so not in it; and the memory contains nothing
but records.

CHOICE, REPLACEABLE: a record is removed when somebody calls `remove`, and never by itself, nor joined with another; and one with a text can be given another by `change`. That is so of either kind, but one of a
trigger is there until its result is known, as that is still to go into it. The number of one that was removed is given to no other, and its line is `false` from then on: nothing is about it any more, and of
what the model created in the wake that it was of it is not known what it is about. At first every object may call these two, for whichever participant, and who may is for the Agent to say, by `permit`
(`permission`). So a record changes only by the memory or the Agent: no other object may call the programs by which it does.

The records of one node are found by the executions of its program `trigger`, which the world gives without looking at others, unless the node was removed."""

from __future__ import annotations

import functools
import json
import math
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from typing import Any, NamedTuple

from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import CONCLUDE, TRIGGER, WAKE, WRITES, there_or_gone
from harness_agent.agent.permission import PERMIT, for_whom, permitting
from harness_agent.agent.situation import cause
from harness_agent.agent.tick import FAILURE
from harness_agent.agent.wake import NOT_BEGUN
from harness_agent.app.component import ANYONE, having, mine, native, only, takes
from harness_agent.app.exchange import A_PARTICIPANT, participant_name
from harness_agent.world.parameters import ANY_TEXT, A_PATH, A_TEXT, A_TIME, WHOLE, YES_OR_NO, either, fields_of, list_of, one_of, or_null, up_to
from harness_agent.world.programs import RECORDED_SIZE, RECORDED_TEXT, ReadingOwn

NAME = "memory"
CHANGE = "change"
REMOVE = "remove"
BY_PERMISSION = (CHANGE, REMOVE)
LINES = "lines"
FIRST = "first"
PUT_AWAY = "put_away"
APP = "/App/"  # where the objects are that are of participants
TEXT = "text"  # the kinds of records, for `find`
OF_TRIGGER = "trigger"
FOUND = 20  # records at once, if the caller does not say
FOUND_AT_MOST = 100
CHANGES = ("changed", "created", "removed")  # what a call can do to an object, as the world records it
LOOKED_AT = 200  # records at most, for one `find` that is not told what they are to be about; also how many lines are put away at once


def content(agent: str) -> dict[str, Any]:
    who = dict.fromkeys(("create", "find", "keep", PERMIT, "read", "record"), only(agent)) | dict.fromkeys(BY_PERMISSION, ANYONE | {agent: True})
    return {"records": 0, LINES: "", FIRST: 1, PUT_AWAY: 0} | having(**{name: (native(f"Agent.memory.{name}"), may) for name, may in who.items()})


def of_record(agent: str, memory: str) -> dict[str, Any]:
    """The programs of a record, by the ids of the Agent and the memory."""
    theirs = only(agent) | {memory: True}
    return having(read=(native("Agent.memory.record.read"), ANYONE), **{name: (native(f"Agent.memory.record.{name}"), theirs) for name in ("complete", CHANGE)})


@takes({"text": ("what the record says", A_TEXT)})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create a record. Gives its path."""
    text = arguments.get("text")
    if set(arguments) != {"text"} or not isinstance(text, str) or not text:
        raise ValueError("a record is created with a text")
    cause = me.execution()["cause"]
    in_wake = cause["kind"] == "call" and cause["object"] == me.id(mine(me, "..")) and cause["program"] == WAKE
    return _new(me, {"text": text}, _began(me, cause["number"]) if in_wake else None)


def _keep(me: Any, arguments: dict[str, Any]) -> None:
    """Create the records that the Agent had before it had this memory, each with its `text` and its `time`. That is only while there are no
    others: the records are in the order of their times."""
    if me.content()["records"]:
        raise ValueError("what was recorded before comes before all other records")
    for one in sorted(arguments["records"], key=lambda one: one["time"]):
        _new(me, {"text": one["text"]}, None, time=min(one["time"], me.time()))


def _record(me: Any, arguments: dict[str, Any]) -> str | None:
    """Record that a `node` is triggered in a `situation`. Gives the path of the record. Or the result of a record is known now, of that which
    `completed` names: then what it is about is written down anew. Or the memory itself calls it with `lines`, to have them put away."""
    if "lines" in arguments:
        if me.caller()["id"] != me.id():
            raise ValueError("only the memory puts lines away")
        return None
    if (path := arguments.get("completed")) is not None:
        only_in(me, me.id(mine(me, "..")), CONCLUDE)
        own, number = me.content(), _number(path)
        _write_line(me, own, number, about_of(me.call(path, "read", {"brief": True}), me.path(mine(me, ".."))))
        return path
    only_in(me, me.id(mine(me, "..")), TRIGGER)
    fields = {name: arguments[name] for name in ("node", "tick", "situation", "participant") if arguments.get(name) is not None} | {"result": None}
    return _new(me, fields, about_of(in_brief(fields), me.path(mine(me, ".."))))


def _write_line(me: Any, own: dict[str, Any], number: int, about: Any) -> None:
    """Have the line of a record be another."""
    line, lines = _line(number, about), own[LINES]
    if (start := f"\n{lines}".rfind(f"\n{number} ")) < 0:
        lines += line  # the one there was is put away already
    else:
        lines = lines[:start] + line + lines[lines.index("\n", start) + 1:]
    if lines != own[LINES]:
        _keep_lines(me, own | {LINES: lines})


@for_whom(CHANGE)
@takes({"record": ("the path of a record that has a text", A_PATH), "text": ("what it says from now on", A_TEXT)})
def _change(me: Any, arguments: dict[str, Any]) -> None:
    """Have a record say something else. When it was recorded, and what it is about, stay."""
    if set(arguments) != {"record", "text"}:
        raise ValueError("a record is changed by its path and a text")
    me.call(_there(me, arguments["record"]), CHANGE, {"text": arguments["text"]})


@for_whom(REMOVE)
@takes({"record": ("the path of the record", A_PATH)})
def _remove(me: Any, arguments: dict[str, Any]) -> None:
    """Remove a record, of whichever kind. One of a trigger is there until its result is known."""
    if set(arguments) != {"record"}:
        raise ValueError("a record is removed by its path")
    path = _there(me, arguments["record"])
    record = me.call(path, "read", {"brief": True})
    if "text" not in record and record["result"] is None:
        raise ValueError(f"what {path} records is not over, and its result is still to go into it")
    _write_line(me, me.content(), _number(path), REMOVED)
    me.remove(str(_number(path)))


def _new(me: Any, fields: dict[str, Any], about: Any, *, time: float | None = None) -> str:
    own = me.content()
    number = own["records"] + 1
    name = str(number)
    _keep_lines(me, own | {"records": number, LINES: own[LINES] + _line(number, about)})
    me.create(name, fields | {"time": me.time() if time is None else time} | of_record(me.id(mine(me, "..")), me.id()))
    return mine(me, name)


# What names one or several things that records can be about.
OBJECTS = or_null(list_of(A_PATH))
PARTICIPANTS = or_null(either(A_PARTICIPANT, list_of(A_PARTICIPANT)))
CAUSES = or_null(either(A_TEXT, list_of(A_TEXT)))


@takes(optional={"text": ("only records that say this, in upper or lower case", or_null(ANY_TEXT)),
                 "node": ("the path of a node, also of one that was removed, for only the records of its triggers", or_null(A_PATH)),
                 "since": ("only what was recorded at this time or later, in seconds since the epoch", or_null(A_TIME)),
                 "until": ("only what was recorded at this time or earlier", or_null(A_TIME)),
                 "before": ("only records with a lower number than this", or_null(WHOLE)),
                 "objects": ("a list of paths, for only the records about one of these objects or what it contains", OBJECTS),
                 "participant": ('{"platform": text, "account": text}, or a list of these, for only the records about that participant; with `objects`, about either', PARTICIPANTS),
                 "cause": ('what caused the tick, such as "clock event", or a list of such, for only the records about that', CAUSES),
                 "also": ("a list of the paths of records that are to count as being about what `objects`, `participant` and `cause` say", OBJECTS),
                 "without": ("an object with `objects`, `participant` and `cause`, for only the records that are about none of these",
                             or_null(fields_of(more={"objects": OBJECTS, "participant": PARTICIPANTS, "cause": CAUSES}))),
                 "kind": ('"text" for only the records that were created with a text, "trigger" for only those of triggers', one_of(TEXT, OF_TRIGGER, None)),
                 "acted": ("true for only those of triggers in which the model executed or a program was called that did not only write to the context", YES_OR_NO),
                 "limit": (f"how many at most, up to {FOUND_AT_MOST}; {FOUND} if not given", up_to(FOUND_AT_MOST))})
def _find(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last records, the latest of them first. Of a situation only what caused the tick is given, as `cause`, with `each` of it if that was more than one; `read` gives all. A record with a text
    has the paths of the objects it is `about`. `before` in the result is what to give to look on from there, None if there is no more; it can be a
    number also when few or no records are given, as at most `LOOKED_AT` are looked at. With `objects`, `participant`, `cause`, `without`, `kind` or
    `acted` only records of which that is so are looked at, however many there are."""
    if unknown := set(arguments) - set(_find.parameters):
        raise ValueError(f"records are not found by {', '.join(sorted(unknown))}")
    text, node, since, until, before = (arguments.get(name) for name in ("text", "node", "since", "until", "before"))
    limit = arguments.get("limit", FOUND)
    if text is not None and not isinstance(text, str):
        raise ValueError("the text is text")
    if node is not None:
        node = there_or_gone(me.given_path, node)
        if me.path(node) is None and not node.startswith(f"{me.path(mine(me, '..'))}/behavior_tree/"):  # there one can have been removed
            raise ValueError(f"there is no node {node!r}")
    if any(time is not None and type(time) not in (int, float) for time in (since, until)):
        raise ValueError("since and until are times")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a record")
    if type(limit) is not int or not 1 <= limit <= FOUND_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {FOUND_AT_MOST}")
    kind, acted, also = arguments.get("kind"), arguments.get("acted", False), paths(me, arguments.get("also"))
    if kind not in (None, TEXT, OF_TRIGGER) or type(acted) is not bool:
        raise ValueError(f"the kind of a record is {TEXT!r} or {OF_TRIGGER!r}, and `acted` is true or false")
    about, without = _scope(me, arguments), _scope(me, arguments["without"], only=True) if arguments.get("without") is not None else None
    own = me.content()
    last = own["records"]
    if before is not None:
        last = min(last, before - 1)
    if until is not None:  # the time of the world goes on, so the records are in the order of their times
        last = bisect_right(range(1, last + 1), until, key=lambda number: _time(me, number))

    def found_by(lines: Lines) -> dict[str, Any]:
        found: list[dict[str, Any]] = []
        numbers = range(last, 0, -1) if node is None else (one for one in _of_node(me, node) if one <= last)
        if narrowed := bool(about or without or kind or acted):
            these = lines.numbers(own["records"], about, without, kind, acted, {_number(path) for path in also if path.rpartition("/")[0] == me.path()})
            numbers = _in_both(numbers, these)
        for looked_at, number in enumerate(numbers):
            if len(found) == limit or not narrowed and looked_at == LOOKED_AT:
                return {"records": found, "before": number + 1}
            if me.path(mine(me, str(number))) is None:  # it was removed
                continue
            record = me.call(mine(me, str(number)), "read", {"brief": True})
            if since is not None and record["time"] < since:
                break
            if text is None or text.casefold() in (record["text"] if "text" in record else json.dumps(record, ensure_ascii=False)).casefold():
                if (of := lines.created_in(number)) is not None:
                    record["about"] = _outermost_left_out(of.paths)
                found.append({"record": mine(me, str(number))} | record)
        return {"records": found, "before": None}

    try:
        return found_by(Lines(_segments(me, own)))
    except Missing:
        own = _made_anew(me, own)
        if not isinstance(me, ReadingOwn):  # what only reads finds the same, and leaves it to the next
            _keep_lines(me, own)
        return found_by(Lines(_segments(me, own)))


def _time(me: Any, number: int) -> float:
    """When the record with a number was recorded, or if it was removed the last one before it."""
    while number and me.path(mine(me, str(number))) is None:
        number -= 1
    return me.call(mine(me, str(number)), "read", {"brief": True})["time"] if number else -math.inf


def _of_node(me: Any, node: str) -> Iterator[int]:
    """The numbers of the records of a node, the latest first. Those of one that was removed are found by the triggers of all nodes."""
    before, gone = None, me.path(node) is None
    while page := me.executions(*((mine(me, ".."), TRIGGER) if gone else (node, "trigger")), before=before, latest_first=True, limit=LOOKED_AT, failed=False if gone else None):
        for one in page:
            before = one["number"]
            if not gone or one["arguments"]["node"] == node:
                yield int((one["result"] if gone else one["arguments"])["record"].rpartition("/")[2])


def _in_both(numbers: Iterable[int], others: Iterator[int]) -> Iterator[int]:
    """The numbers that are among both, each given from the highest down. No more of them are asked for than it takes."""
    other = next(others, 0)
    for number in numbers:
        while other > number:
            other = next(others, 0)
        if not other:
            return
        if other == number:
            yield number


def paths(me: Any, given: Any) -> list[str]:
    """The paths from the top level of objects that are given in the arguments as a list of their paths. One that begins with `/` can be of an object that is gone: there are records about it."""
    if given is None:
        return []
    if not isinstance(given, list):
        raise ValueError("objects and records are given as a list of their paths")
    return [there_or_gone(me.given_path, path) for path in given]


class Scope(NamedTuple):
    """What records can be about: objects, participants by their names, the kinds of a cause."""

    objects: tuple[str, ...] = ()
    participants: tuple[str, ...] = ()
    causes: tuple[str, ...] = ()


def _scope(me: Any, given: Any, only: bool = False) -> Scope | None:
    """The scope that is given among other arguments, None if none is; with `only`, among no others."""
    names = ("objects", "participant", "cause")
    if not isinstance(given, dict) or only and not set(given) <= set(names):
        raise ValueError(f"what records are not to be about is given by {', '.join(names)}")
    objects, participants, causes = given.get("objects"), one_or_more(given.get("participant")), one_or_more(given.get("cause"))
    if not all(isinstance(cause, str) for cause in causes):
        raise ValueError("a cause is given by what it is of")
    if objects is None and not participants and not causes:
        return None
    return Scope(tuple(paths(me, objects)), tuple(map(participant_name, participants)), tuple(causes))


def one_or_more(value: Any) -> list[Any]:
    """What is kept as it is if there is one of it, and as a list if there are several."""
    return [] if value is None else value if isinstance(value, list) else [value]


# What a record is about.


class About(NamedTuple):
    """What a record of a trigger is about, and whether something was done (`acted`)."""

    tick: int
    acted: bool
    cause: str | list[str]  # a list if several things came
    participants: list[str]
    paths: list[str]


def is_about(about: About, scope: Scope) -> bool:
    """CHOICE, REPLACEABLE: a record of a trigger is about an object if the tick was about that or about what it contains, or if one of the calls that
    followed created, changed or removed one of these; and about a participant if what the tick was about, or one of the objects that changed, is of
    that participant."""
    return not set(scope.causes).isdisjoint(one_or_more(about.cause)) or not set(scope.participants).isdisjoint(about.participants) or any(
        f"{path}/".startswith(f"{one.rstrip('/')}/") for path in about.paths for one in scope.objects)


def about_of(record: dict[str, Any], agent: str) -> About:
    """What a record of a trigger is about, from what it has. `agent` is the path of the Agent."""
    result = record["result"] or {}
    paths = [path for one in result.get("changed_by", ()) for how in CHANGES for path in one.get(how, ())]
    participants = [participant_name(one) for one in (*one_or_more(record.get("participant")), *result.get("participants", ()))]
    came = record["cause"].get("each") or [record["cause"]]
    causes = list(dict.fromkeys(one["what"] for one in came))
    return About(record["tick"], _acted(result, agent), causes[0] if len(causes) == 1 else causes, list(dict.fromkeys(participants)),
                 list(dict.fromkeys(path for path in (*(one["object"] for one in came), *paths) if isinstance(path, str))))


def _acted(result: dict[str, Any], agent: str) -> bool:
    """Whether the model executed, also if it was stopped or cut off, or a program was called that did not only write to the context. An action that
    failed left the situation to another node."""
    if "executed" in result or "due" in result:  # of a wake
        return result["ended"] != NOT_BEGUN
    return result.get("returned") not in (None, FAILURE) and bool(result.get("calls")) and not only_wrote(result, agent)


def only_wrote(result: dict[str, Any], agent: str) -> bool:
    """Whether all that was called wrote to the context, and something was."""
    return bool(calls := result.get("calls", ())) and all(
        isinstance(one, dict) and one.get("path") == agent and str(one.get("program")).startswith(WRITES) for one in calls)


def _outermost_left_out(paths: list[str]) -> list[str]:
    """Some paths without those of what contains another of them."""
    return [path for path in paths if not any(other != path and other.startswith(f"{path.rstrip('/')}/") for other in paths)]


class Lines:
    """What each record is about, read from the lines, of which segments are taken from the latest back as they are needed: of a record of a trigger what
    `About` has, and of one with a text the number of the record of the trigger that began the wake it was created in, None if it was not in one. One that was removed is in neither."""

    def __init__(self, segments: Iterator[tuple[int, Iterable[tuple[int, Any]]]]) -> None:
        self._segments = segments
        self._first: float = math.inf  # what is known are the records from this number on
        self.triggers: dict[int, About] = {}
        self.created: dict[int, int | None] = {}
        self._removed: set[int] = set()

    def reach(self, number: int) -> None:
        """Know what the record with a number is about."""
        while self._first > number and (segment := next(self._segments, None)) is not None:
            self._first, lines = segment
            for one, of in reversed(lines):  # a later line for the same record is there already
                if one in self.triggers or one in self.created or one in self._removed:
                    continue
                if of is REMOVED:
                    self._removed.add(one)
                elif isinstance(of, list):
                    self.triggers[one] = About(*of)
                else:
                    self.created[one] = of

    def created_in(self, number: int) -> About | None:
        """What a record with a text is about; None if it is not known, as when that of the trigger was removed, or if it has none."""
        self.reach(number)
        if (of := self.created.get(number)) is None:
            return None
        self.reach(of)
        return self.triggers.get(of)

    def numbers(self, last: int, about: Scope | None, without: Scope | None, kind: str | None, acted: bool, also: set[int]) -> Iterator[int]:
        """The numbers of some records, the latest first, from the `last` there is."""
        ticks = set()

        def is_of(scope: Scope, number: int) -> bool:
            if number in also:
                return True
            if number in self.created:
                return (of := self.created[number]) is not None and (self.reach(of), is_of(scope, of))[1]
            return number in self.triggers and is_about(self.triggers[number], scope)

        for number in range(last, 0, -1):
            self.reach(number)
            one = self.triggers.get(number)
            if one is None and number not in self.created:
                continue
            if acted:  # of one tick it is the last that did something, which is the node that handled the situation
                if one is None or not one.acted or one.tick in ticks:
                    continue
                ticks.add(one.tick)
            if kind is None or (kind == TEXT) == (one is None):
                if (about is None or is_of(about, number)) and (without is None or not is_of(without, number)):
                    yield number


class Missing(Exception):
    """Lines that were put away are not where they were put."""


def _segments(me: Any, own: dict[str, Any]) -> Iterator[tuple[int, Iterable[tuple[int, Any]]]]:
    """The lines, the latest first: those in the content of the memory, and then what was put away each time, read as it is asked for. With each the
    number of the first record whose line is in it or in one before."""
    first, before, time = own[FIRST], None, own[PUT_AWAY]
    yield first, _read_lines(own[LINES])
    while first > 1:
        pieces, part = [], None
        while part != 0:
            given = next((one["arguments"] | {"at": one["number"]} for one in me.executions(me.path(), "record", caller=me.path(), before=before, latest_first=True, limit=1)), None)
            if given is None or given.get("time") != time or given["part"] != (given["parts"] if part is None else part) - 1:
                raise Missing
            before, part = given["at"], given["part"]
            pieces = [*given["lines"], *pieces]
        first, time = given["first"], time - 1
        yield first, _put_away("".join(pieces))


def _read_lines(text: str) -> tuple[tuple[int, Any], ...]:
    return tuple((int(number), json.loads(of)) for number, _, of in (line.partition(" ") for line in text.split("\n")[:-1]))


_put_away = functools.lru_cache(maxsize=LOOKED_AT)(_read_lines)  # what is put away does not change


def _keep_lines(me: Any, own: dict[str, Any]) -> None:
    """Have this content. If there are enough lines in it they are put away."""
    lines, first = own[LINES].split("\n")[:-1], own[FIRST]
    if len(lines) < LOOKED_AT:
        me.change(own)
        return
    permissions = own["permissions"] | {"record": own["permissions"]["record"] | {me.id(): True}}
    places, times = range(0, len(lines), LOOKED_AT), own[PUT_AWAY]
    me.change(own | {LINES: "", FIRST: own["records"] + 1, PUT_AWAY: times + len(places), "permissions": permissions})
    for time, place in enumerate(places, times + 1):
        some = lines[place:place + LOOKED_AT]
        text = "".join(f"{line}\n" for line in some)
        # As much at once as the record of an execution keeps whole.
        pieces, most = [text[start:start + RECORDED_TEXT] for start in range(0, len(text), RECORDED_TEXT)], RECORDED_SIZE // RECORDED_TEXT - 1
        starts = range(0, len(pieces), most)
        for part, start in enumerate(starts):
            me.call(me.path(), "record", {"lines": pieces[start:start + most], "first": first, "time": time, "part": part, "parts": len(starts)})
        first = max(first, *(int(line.partition(" ")[0]) + 1 for line in some))


REMOVED = False  # in place of what a record is about, in its line, if it was removed


def _line(number: int, about: Any) -> str:
    return f"{number} {json.dumps(about, ensure_ascii=False)}\n"


def _number(path: str) -> int:
    """The number of a record, by its path."""
    return int(path.rpartition("/")[2])


def _made_anew(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """The content of a memory with all lines made of the records, whatever lines there were. The times they were put away
    are counted on, so what is left of the earlier ones is not taken for one of these."""
    # In which wake the model created a record is in what was recorded of that wake; until it has ended only the executions say it.
    lines, wakes = {}, {number: of for number, wake in _created_in_wakes(me) if (of := _began(me, wake)) is not None}
    for number in range(1, own["records"] + 1):
        if me.path(mine(me, str(number))) is None:
            lines[number] = REMOVED
            continue
        record = me.call(mine(me, str(number)), "read", {"brief": True})
        lines[number] = None if "text" in record else about_of(record, me.path(mine(me, "..")))
        if lines[number] is not None:
            wakes |= {_number(path): number for one in (record["result"] or {}).get("changed_by", ()) for path in one.get("created", ()) if path.rpartition("/")[0] == me.path()}
    return own | {LINES: "".join(_line(number, wakes.get(number) if about is None else about) for number, about in lines.items()), FIRST: 1}


def _began(me: Any, wake: int) -> int | None:
    """The number of the record of the trigger that began a wake, by the number of its execution."""
    begun = next(iter(me.executions(after=wake - 1, limit=1)), None)
    return _number(begun["arguments"]["record"]) if begun is not None and (begun["number"], begun["program"]) == (wake, WAKE) else None


def _created_in_wakes(me: Any) -> Iterator[tuple[int, int]]:
    """The numbers of the records that the model created, the latest first, each with that of the execution of the wake."""
    before = None
    while page := me.executions(me.path(), "create", before=before, latest_first=True, limit=LOOKED_AT):
        for one in page:
            before, cause = one["number"], one["cause"]
            if cause["kind"] == "call" and cause["object"] == me.id(mine(me, "..")) and cause["program"] == WAKE:
                yield _number(one["result"]), cause["number"]


@takes({"record": ("the path of the record", A_PATH)})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    return me.call(_there(me, arguments["record"]), "read")


def _there(me: Any, given: Any) -> str:
    """The path of a record that is given by a path."""
    path = me.given_path(given) if isinstance(given, str) else None
    if path is None or path.rpartition("/")[0] != me.path():
        raise ValueError(f"the memory contains no {given!r}")
    return path


@takes(optional={"brief": ("true for only what caused the tick, as `cause`, in place of the situation", YES_OR_NO)})
def _read_record(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    own = {name: value for name, value in me.content().items() if name in ("text", "node", "tick", "participant", "situation", "came", "result", "time")}
    return in_brief(own) if arguments.get("brief") and "situation" in own else own


def in_brief(record: dict[str, Any]) -> dict[str, Any]:
    """What a record of a trigger has, with only what caused the tick in place of the situation."""
    return {name: value for name, value in record.items() if name != "situation"} | {"cause": cause(record["situation"])}


def _complete(me: Any, arguments: dict[str, Any]) -> None:
    """What the trigger led to is known, the `result`. Or a wake is about to begin, and what `came` is."""
    only_in(me, me.id(mine(me, "../..")), CONCLUDE)
    me.change(me.content() | {name: arguments[name] for name in ("result", "came") if name in arguments})


def _change_record(me: Any, arguments: dict[str, Any]) -> None:
    own, text = me.content(), arguments["text"]
    if "text" not in own:
        raise ValueError(f"{me.path()} is the record of a trigger, which has no text")
    if not isinstance(text, str) or not text:
        raise ValueError("what a record says is a text")
    me.change(own | {"text": text})


NATIVES = {"Agent.memory.change": _change, "Agent.memory.remove": _remove, "Agent.memory.permit": permitting(BY_PERMISSION, BY_PERMISSION), "Agent.memory.record.change": _change_record,
           "Agent.memory.create": _create, "Agent.memory.keep": _keep, "Agent.memory.record": _record, "Agent.memory.record.complete": _complete,
           "Agent.memory.find": _find, "Agent.memory.read": _read, "Agent.memory.record.read": _read_record}

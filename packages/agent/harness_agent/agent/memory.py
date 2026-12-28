"""The memory: an object that the Agent contains. It contains records, numbered from 1 in the order they were created, each an object with the
time it was created, or of what the Agent had recorded before it had this memory, the time it was recorded.

There is one kind of record. What the model records has a `text`, and so has what was recorded before. What is recorded of a trigger has the
`node` that was triggered, the `situation` then, all of it, the number of the `tick`, and the `result`. That is, of a leaf, `{"calls":
[{"path", "program", "arguments", "result" or "failed"}, ...]}`, only the beginning if they are long, how many of them `failed`, `changed_by`, which
has each of those by which objects changed as `{"path", "program"}`, with the paths of what was `created`, `changed` and `removed` by it and by what
it called, and what it `returned`; if it woke the model, in place of that how the wake `ended`, the `reason`, whether the model `executed` at all,
whether it `said` something that is no call, and if it executed whether it was `due` to be woken. Of another node it is only what it `returned`.
The record is created with the trigger, and has None as the result until that is over.

A record of a trigger also has the `participant` that what came is of, if there is one, or a list of them if there are several, and in the `result` the `participants` that the objects are of
that changed; and that of a trigger which wakes the model has, from when the wake begins, in `came` what the nodes had read for it of what came: of each
the `object`, the `event` that the App gave, and what the object gave as `read`, only the beginning if all of it is long.

What a record is about is in `is_about`. The model creates one in a wake, and that is about what the record of the trigger is about which began it.
So that `find` reads only the records it gives, the memory writes down what each is about: one line for each
record, its number and then, as JSON, of a trigger what `About` has, of a record that the model created
the number of the record of that trigger, and null of any other. It writes a line when it creates the record, and anew when the result
is known; of two lines for one record the later one holds. A line with the number 0 has the participants of objects by their paths, for all lines
before it.

The last lines are in its own content, as `lines`, from the record on whose number is `first`. When there are `LOOKED_AT` of them they are put away: the
memory calls its own program `record` with them, and there they stay, in the records of its executions (`_segments`). So what is written for one
record is as much however many there are, and `find` looks at the lines from the latest back until it has enough. They are not the only place where
this is known: how many times lines were put away is in the content, as `put_away`, and if one of these is not found when it is read, all lines are made
of the records anew, as for an earlier version, and put away again (`Missing`).

A memory of an earlier version has all lines in one text, `index`, or none. That is changed when the next record is created, once. If there were none they
are made of the records, and then the participants are asked for, with that record and with those that follow, `LOOKED_AT` objects each time;
`unasked` is the number of the record from which on back that is still to be done.

CHOICE, REPLACEABLE: that lines are put away there. A content is written as a whole with each change, so not in it; and the memory contains nothing
but records.

CHOICE, REPLACEABLE: a record is never removed and never joined with another. The records of one node are found by the executions of its
program `trigger`, which the world gives without looking at others, unless the node was removed."""

from __future__ import annotations

import functools
import json
import math
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from typing import Any, NamedTuple

from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import CONCLUDE, TRIGGER, WAKE, WRITES, there_or_gone
from harness_agent.agent.situation import cause
from harness_agent.agent.tick import FAILURE
from harness_agent.agent.wake import NOT_BEGUN
from harness_agent.app.component import ANYONE, having, mine, native, only, takes
from harness_agent.app.exchange import participant_name
from harness_agent.app.participants import participant_of
from harness_agent.world.programs import RECORDED_SIZE, RECORDED_TEXT, ReadingOwn

NAME = "memory"
LINES = "lines"
FIRST = "first"
PUT_AWAY = "put_away"
UNASKED = "unasked"
APP = "/App/"  # where the objects are that are of participants
TEXT = "text"  # the kinds of records, for `find`
OF_TRIGGER = "trigger"
FOUND = 20  # records at once, if the caller does not say
FOUND_AT_MOST = 100
CHANGES = ("changed", "created", "removed")  # what a call can do to an object, as the world records it
LOOKED_AT = 200  # records at most, for one `find` that is not told what they are to be about; also how many lines are put away at once


def content(agent: str) -> dict[str, Any]:
    return {"records": 0, LINES: "", FIRST: 1, PUT_AWAY: 0} | having(**{name: (native(f"Agent.memory.{name}"), only(agent)) for name in ("create", "find", "keep", "read", "record")})


@takes({"text": "what the record says"})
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
        before, number = me.content(), _number(path)
        own = _with_lines(me, before)
        line = _line(number, about_of(me.call(path, "read", {"brief": True}), me.path(mine(me, ".."))))
        lines = own[LINES]
        if (start := f"\n{lines}".rfind(f"\n{number} ")) < 0:
            lines += line  # the one there was is put away already
        else:
            lines = lines[:start] + line + lines[lines.index("\n", start) + 1:]
        if own | {LINES: lines} != before:
            _keep_lines(me, own | {LINES: lines})
        return path
    only_in(me, me.id(mine(me, "..")), TRIGGER)
    fields = {name: arguments[name] for name in ("node", "tick", "situation", "participant") if arguments.get(name) is not None} | {"result": None}
    return _new(me, fields, about_of(in_brief(fields), me.path(mine(me, ".."))))


def _new(me: Any, fields: dict[str, Any], about: Any, *, time: float | None = None) -> str:
    own = _with_lines(me, me.content())
    try:
        own = _asked_some(me, own)
    except Missing:  # they were put away by the present change, which has no record yet, and the next one asks; or they are gone, and `find` makes them anew
        pass
    number = own["records"] + 1
    name = str(number)
    _keep_lines(me, own | {"records": number, LINES: own[LINES] + _line(number, about)})
    me.create(name, fields | {"time": me.time() if time is None else time} | having(
        read=(native("Agent.memory.record.read"), ANYONE), complete=(native("Agent.memory.record.complete"), only(me.id(mine(me, ".."))))))
    return mine(me, name)


@takes(optional={"text": "only records that say this, in upper or lower case",
                 "node": "the path of a node, also of one that was removed, for only the records of its triggers",
                 "since": "only what was recorded at this time or later, in seconds since the epoch",
                 "until": "only what was recorded at this time or earlier",
                 "before": "only records with a lower number than this",
                 "objects": "a list of paths, for only the records about one of these objects or what it contains",
                 "participant": '{"platform": text, "account": text}, or a list of these, for only the records about that participant; with `objects`, about either',
                 "cause": 'what caused the tick, such as "clock event", or a list of such, for only the records about that',
                 "also": "a list of the paths of records that are to count as being about what `objects`, `participant` and `cause` say",
                 "without": "an object with `objects`, `participant` and `cause`, for only the records that are about none of these",
                 "kind": '"text" for only the records that were created with a text, "trigger" for only those of triggers',
                 "acted": "true for only those of triggers in which the model executed or a program was called that did not only write to the context",
                 "limit": f"how many at most, up to {FOUND_AT_MOST}; {FOUND} if not given"})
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
    own = _with_lines(me, me.content())
    last = own["records"]
    if before is not None:
        last = min(last, before - 1)
    if until is not None:  # the time of the world goes on, so the records are in the order of their times
        last = bisect_right(range(1, last + 1), until, key=lambda number: me.call(mine(me, str(number)), "read", {"brief": True})["time"])

    def found_by(lines: Lines) -> dict[str, Any]:
        found: list[dict[str, Any]] = []
        numbers = range(last, 0, -1) if node is None else (one for one in _of_node(me, node) if one <= last)
        if narrowed := bool(about or without or kind or acted):
            these = lines.numbers(own["records"], about, without, kind, acted, {_number(path) for path in also if path.rpartition("/")[0] == me.path()})
            numbers = _in_both(numbers, these)
        for looked_at, number in enumerate(numbers):
            if len(found) == limit or not narrowed and looked_at == LOOKED_AT:
                return {"records": found, "before": number + 1}
            record = me.call(mine(me, str(number)), "read", {"brief": True})
            if since is not None and record["time"] < since:
                break
            if text is None or _says(record, text):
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


def _says(record: dict[str, Any], text: str) -> bool:
    """Whether a record says a text, in upper or lower case. That of a trigger is looked at as it is written, in which a quote, a backslash
    and the end of a line of what somebody said are written otherwise; so the text is looked for as it was said and as it is written there."""
    if "text" in record:
        return text.casefold() in record["text"].casefold()
    written = json.dumps(record, ensure_ascii=False).casefold()
    return text.casefold() in written or json.dumps(text, ensure_ascii=False)[1:-1].casefold() in written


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
    that participant. An earlier record does not have what the calls changed, and there it is the objects whose programs were called."""
    return not set(scope.causes).isdisjoint(one_or_more(about.cause)) or not set(scope.participants).isdisjoint(about.participants) or any(
        f"{path}/".startswith(f"{one.rstrip('/')}/") for path in about.paths for one in scope.objects)


def about_of(record: dict[str, Any], agent: str) -> About:
    """What a record of a trigger is about, from what it has. `agent` is the path of the Agent."""
    result = record["result"] or {}
    by, calls = result.get("changed_by"), result.get("calls", [])
    if by is None or any(not set(CHANGES) & set(one) for one in by):
        paths = [one.get("path") for one in calls if isinstance(one, dict)]
    else:
        paths = [path for one in by for how in CHANGES for path in one.get(how, ())]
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
    `About` has, and of one with a text the number of the record of the trigger that began the wake it was created in, None if it was not in one."""

    def __init__(self, segments: Iterator[tuple[int, Iterable[tuple[int, Any]]]]) -> None:
        self._segments = segments
        self._first: float = math.inf  # what is known are the records from this number on
        self.triggers: dict[int, About] = {}
        self.created: dict[int, int | None] = {}
        self.participants: dict[str, str | None] = {}  # of objects, by their paths

    def reach(self, number: int) -> None:
        """Know what the record with a number is about."""
        while self._first > number and (segment := next(self._segments, None)) is not None:
            self._first, lines = segment
            for one, of in reversed(lines):  # a later line for the same record is there already
                if one in self.triggers or one in self.created:
                    continue
                if not one:
                    self.participants = of | self.participants
                elif isinstance(of, list):
                    self.triggers[one] = About(*of)
                else:
                    self.created[one] = of

    def created_in(self, number: int) -> About | None:
        """What a record with a text is about; None if it is not known, or if it has none."""
        self.reach(number)
        if (of := self.created.get(number)) is None:
            return None
        self.reach(of)
        return self.triggers[of]

    def numbers(self, last: int, about: Scope | None, without: Scope | None, kind: str | None, acted: bool, also: set[int]) -> Iterator[int]:
        """The numbers of some records, the latest first, from the `last` there is."""
        ticks = set()

        def is_of(scope: Scope, number: int) -> bool:
            if number in also:
                return True
            if number in self.created:
                return (of := self.created[number]) is not None and (self.reach(of), is_of(scope, of))[1]
            one = self.triggers[number]
            return is_about(one, scope) or bool(scope.participants) and any(self.participants.get(path) in scope.participants for path in one.paths)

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
    first, before, time = own[FIRST], None, own.get(PUT_AWAY, 0)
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
    places, times = range(0, len(lines), LOOKED_AT), own.get(PUT_AWAY, 0)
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


def _line(number: int, about: Any) -> str:
    return f"{number} {json.dumps(about, ensure_ascii=False)}\n"


def _number(path: str) -> int:
    """The number of a record, by its path."""
    return int(path.rpartition("/")[2])


# A memory of an earlier version.


def _with_lines(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """The content of a memory with the lines, all of them if they were in one text, or made of the records if there are none yet. The records stay as they
    are. They do not have which participants they are about, so that is still to be asked of the objects (`_asked_some`)."""
    if LINES in own:
        return own
    number, unasked = own["records"], own.get(UNASKED)
    if (text := own.get("index")) is None:
        # In which wake the model created a record is in what was recorded of that wake; for one of an earlier version only the executions say it.
        unasked, lines = {"until": number}, {}
        wakes = {one: of for one, wake in _created_in_wakes(me) if (of := _began(me, wake)) is not None}
        for one in range(1, number + 1):
            record = me.call(mine(me, str(one)), "read", {"brief": True})
            lines[one] = None if "text" in record else about_of(record, me.path(mine(me, "..")))
            if lines[one] is not None:
                wakes |= {_number(path): one for path in lines[one].paths if path.rpartition("/")[0] == me.path()}
        text = "".join(_line(one, wakes.get(one) if of is None else of) for one, of in lines.items())
    return {name: value for name, value in own.items() if name not in ("about", "index", UNASKED)} | {LINES: text, FIRST: 1, PUT_AWAY: own.get(PUT_AWAY, 0)} | (
        {UNASKED: unasked["until"]} if unasked else {})


def _made_anew(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """The content of a memory with all lines made of the records, whatever lines there were. The times they were put away
    are counted on, so what is left of the earlier ones is not taken for one of these."""
    return _with_lines(me, {name: value for name, value in own.items() if name not in (LINES, FIRST, UNASKED)})


def _asked_some(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """The content of a memory after some of the objects that are still to be asked were, each once. One that is gone, or does not say, leaves the
    participant out for good. What is not asked yet counts as having none."""
    if UNASKED not in own:
        return own
    lines, number, asked = Lines(_segments(me, own)), own[UNASKED], {}
    while number and len(asked) < LOOKED_AT:
        lines.reach(number)
        left = [path for path in (lines.triggers[number].paths if number in lines.triggers else ())
                if path.startswith(APP) and path not in lines.participants and path not in asked]
        for path in left[:LOOKED_AT - len(asked)]:
            of = participant_of(me, path)
            asked[path] = None if of is None else participant_name(of)
        if all(path in asked for path in left):
            number -= 1
    return {name: value for name, value in own.items() if name != UNASKED} | ({UNASKED: number} if number else {}) | (
        {LINES: own[LINES] + _line(0, asked)} if asked else {})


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


@takes({"record": "the path of the record"})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    path = me.given_path(arguments["record"])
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
    only_in(me, me.id(mine(me, "../..")), CONCLUDE)
    me.change(me.content() | {name: arguments[name] for name in ("result", "came") if name in arguments})


NATIVES = {"Agent.memory.create": _create, "Agent.memory.keep": _keep, "Agent.memory.record": _record, "Agent.memory.record.complete": _complete,
           "Agent.memory.find": _find, "Agent.memory.read": _read, "Agent.memory.record.read": _read_record}

"""What an agent did, step by step, as the frontends draw it beside a conversation. All of it is read from what the world recorded, and nothing is executed or
written for it.

A work is what the Agent did for one thing that came: what a node called for it, or the wake that a node began, and after that whatever followed because a command
that this executed was over, or because something that it requested was answered. It is known by the number of the record of the first trigger (`agent.memory`).
A work is of a conversation if a message there caused it, or if it said something there. In the window of an object, such as a workspace, it is one that a message about
that object caused or that changed the object.

A step is a call that a program or the model made, or what an external agent did by a tool of its own. `step` names it: the number of the record it is in, and which
call that is there, counted from 0. What it sent to the conversation itself is among them with the path of that message as `said`: the frontends show the message.

What the world does not have cannot be shown here. The record of a wake keeps so many characters of all its calls together (`world.programs.shortened`). Of what is
left out there, the calls of programs have records of their own, and commands and changes by the tools of an external agent are written down elsewhere, without what such
a tool read or looked for: `not_recorded` counts these. While this life is open the calls of its wakes are known in full. A tool of an external agent has a
time only if it was written down so, and is known only once it is over, unless a participant allowed it.

Nothing here waits for what occurs in the world: one answer is of one moment (`Life.seeing_world`), and what is known of the wakes that go on was read just before that.
What is kept from one answer to the next is only what does not change any more, so it does not matter which of two threads kept it.
"""

from __future__ import annotations

import base64
import codecs
import contextlib
import re
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from harness.sdk import Problem
from harness_agent.agent import context, nodes
from harness_agent.agent.memory import CHANGES
from harness_agent.agent.nodes import WAKE
from harness_agent.agent.situation import came
from harness_agent.agent.tick import FAILURE
from harness_agent.agent.wake import INTERRUPTED, NOT_BEGUN, Wake
from harness_agent.app.consent import ALLOWED, REQUEST, WAITING
from harness_agent.app.conversations import MESSAGE, place_of
from harness_agent.app.exchange import NOT_SENT, SENT
from harness_agent.app.terminal import ENDED, EXECUTE, FAILED, NOTE, OF_A_WAKE, PATH as TERMINAL, STARTED
from harness_agent.runtime.life_component import LifeComponent
from harness_agent.runtime.own_tools import CHANGING_NOTHING
from harness_agent.runtime.world_outside import INTERRUPTED as COMMAND_INTERRUPTED
from harness_agent.world import EXTERNAL_EVENT, WorldError, tokens_of
from harness_agent.world.backends import NO_OBJECT, NO_PROGRAM, RAISED
from harness_agent.world.blocks import said_in
from harness_agent.world.events import Call
from harness_agent.world.programs import begun_of

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

MEMORY = f"{nodes.AGENT}/memory"
AT_ONCE = 100  # records that are looked for at once
WORKS = 100  # works at most in one answer
KEPT = 500  # works that are over, and wakes, of which the steps are kept while the life is open
BRIEF = 300  # characters of a text of an argument in a list of steps; all that is recorded is given for one step
DONE, IN_PROGRESS = "done", "in progress"  # states of a step, besides those of a request and `FAILED`
NO_STEPS = {*nodes.STEPS, *context.PROGRAMS}  # programs of the Agent of which a tick and a wake consist, and with which nodes write the context of the model
MORE = re.compile(r"\.\.\. \[(\d+) more\]\Z")


class GoingOn(NamedTuple):
    """What a wake that goes on had made when it was looked at: what the world has of a call is there by then."""

    made: list[Any]
    changed_by: list[dict[str, Any]]
    used: dict[str, Any]


class LifeSteps(LifeComponent):
    def __init__(self, life: Life) -> None:
        super().__init__(life)
        self._made: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()  # by the path of a record: all calls of a wake that is over
        self._over: OrderedDict[int, tuple[Any, dict[str, Any]]] = OrderedDict()  # works that nothing is added to, and what of the world they are made of
        self._origins: dict[int, int] = {}  # by the number of a record, that of the first record of its work
        self._causes: dict[str, list[str]] = {}  # by the path of the record of a wake that goes on: what caused the first of its work (`caused_by`)
        self._called: dict[int, tuple[int, tuple[Any, ...]]] = {}  # by the number of a wake that goes on: up to which execution it was read what it called, and these
        self._commands: dict[tuple[str, int], tuple[dict[str, Any], float | None]] = {}  # by the object and the number: commands that are over, and since when

    def world_opened(self, folder: Path) -> None:
        """The numbers are of others now."""
        super().world_opened(folder)
        self._made.clear()
        self._over.clear()
        self._origins.clear()
        self._causes.clear()
        self._called.clear()
        self._commands.clear()

    def ended(self, wake: Wake) -> None:
        """A wake is over. Its calls are known here in full."""
        self._made[wake.record] = list(wake.made)
        while len(self._made) > KEPT:
            self._made.popitem(last=False)
        self._called.pop(wake.execution.number, None)
        self._causes.pop(wake.record, None)

    # Which there are.

    def works(self, chat: str, about: str | None = None, *, since: float = 0, record: int = 0, before: int | None = None, limit: int = WORKS, work: int | None = None, after: str | None = None,
              whole: bool = False) -> dict[str, Any]:
        """The `works` of a conversation, the earliest first: the last ones with a number lower than `before`, at most `limit` and only those that began at the
        time `since` or later, and with `record` those to which something was added from the record with this number on, however early they began. `before` in
        the result is what to give for those that precede, None if there are none. Of `work` only the steps that follow the one named `after` are given. With
        `whole` each step has all that is known of it and its `record`."""
        wakes = self._wakes()
        with self._life.seeing_world():
            return self._works(self._places(chat, about), wakes, since, record, before, limit, work, after, whole)

    def _works(self, places: _Places, wakes: Mapping[str, GoingOn], since: float, record: int, before: int | None, limit: int, work: int | None, after: str | None, whole: bool) -> dict[str, Any]:
        found, open = {}, set()

        def add(one: dict[str, Any]) -> int:
            origin = self._origin(one)
            found.setdefault(origin, {})[_number(one["record"])] = one
            return origin

        if before is None:  # what a wake that goes on changed is not in its record yet, by which it is looked for
            going_on = [one for path in wakes if (one := self._record(_number(path))) is not None]
            open |= {origin for one in going_on if (origin := add(one)) != _number(one["record"])}
        while True:
            records, following = self._records(places.scope, before)
            for one in records:
                number = _number(one["record"])
                self._complete(found, open, number)
                settled = len(found) - len(open)
                if number not in open and (one["time"] < since or number < record or settled >= limit):
                    if not open:
                        return self._given(found, number + 1 if settled >= limit else None, wakes, places, work, after, whole)
                    continue
                origin = add(one)
                (open.discard if origin == number else open.add)(origin)
            if following is None:
                self._complete(found, open, 0)
                return self._given(found, None, wakes, places, work, after, whole)
            before = following

    def _complete(self, found: dict[int, dict[int, dict[str, Any]]], open: set[int], number: int) -> None:
        """The first records of works that were not among those that were looked at, which have come to this number."""
        for origin in [one for one in open if one > number]:
            open.discard(origin)
            if origin not in found[origin] and (record := self._record(origin)) is not None:
                found[origin][origin] = record

    def step(self, name: str) -> dict[str, Any]:
        """All that is known of one step."""
        number, _, _ = name.partition(".")
        wakes = self._wakes()
        with self._life.seeing_world():
            record = self._record(int(number)) if number.isdecimal() else None
            for one in [] if record is None else self._steps([record], wakes, whole=True)[0]:
                if one["step"] == name:
                    return {field: value for field, value in one.items() if field != "result"}
        raise Problem(f"there is no step {name!r}", "refresh the page", code="no_step")

    def file_changes(self, execution: int, part: int = 0) -> dict[str, Any]:
        """What files held before and after they were changed by an execution, or by what a tool of the model did in one `part` of it (`harness_agent.world.FileChange`)."""
        with self._life.seeing_world() as world:
            if world is None or self._execution(execution) is None:
                raise Problem(f"there is no execution {execution}", "refresh the page", code="no_execution")
            found, more = world.file_changes(execution, part)
            files = _Files(self._life.identity.world_directory, world)
            rows = [files.named(one.path if part else files.real(one.path)) | (
                {"excerpt": True} if part else {"change": "created" if one.before is None else "removed" if one.after is None else "changed"}) for one in found]
        return {"files": [row | {"before": _side(one.before), "after": _side(one.after)} for row, one in zip(rows, found)]} | ({"more": True} if more else {})

    def caused_by(self, wake: Wake) -> list[str]:
        """The paths of the objects that what caused a wake is about, and what caused the first of the work that it is of. A message is the first of one itself, so nothing is
        looked for then."""
        items = came(wake.tick.situation) if wake.tick.situation else []
        first = [] if all(one["what"].endswith(f"/{MESSAGE}") for one in items) else self._causes.get(wake.record)
        if first is None:
            with self._life.seeing_world():
                record = self._record(_number(wake.record))
                if record is not None and (origin := self._origin(record)) != _number(wake.record):
                    first = _objects(self._record(origin) or record)
            if record is not None and not wake.over:
                self._causes[wake.record] = first or []
        return [one["object"] for one in items if one["object"]] + (first or [])

    def now(self, wake: Wake) -> dict[str, Any]:
        """Which `work` a wake is of, how many calls it `made` until now, and the `step` that it is at, if one is known."""
        made = list(wake.made)
        with self._life.seeing_world():
            if (record := self._record(_number(wake.record))) is None:
                return {}
            steps = _Reader(self, record, self._wake_of(record), made, False).present()
            step = steps[-1] if steps else None
            return {"work": self._origin(record), "made": len(made)} | ({} if step is None else {"step": step})

    def _given(self, found: Mapping[int, dict[int, dict[str, Any]]], before: int | None, wakes: Mapping[str, GoingOn], places: _Places, work: int | None, after: str | None, whole: bool) -> dict[str, Any]:
        works = []
        for number in sorted(found):
            records = [found[number][one] for one in sorted(found[number])]
            if any(places.has(record, wakes.get(record["record"])) for record in records) and (one := self._work(number, records, wakes, places, whole)) is not None:
                if number == work and after:
                    names = [step["step"] for step in one["steps"]]
                    one = one | {"after": after, "steps": one["steps"][names.index(after) + 1:]} if after in names else one
                works.append(one)
        return {"works": works, "before": before}

    def _work(self, number: int, records: list[dict[str, Any]], wakes: Mapping[str, GoingOn], places: _Places, whole: bool) -> dict[str, Any] | None:
        """None if nothing was done and nothing is to be said of it."""
        settled = (places.name, [(one["record"], one["result"] is not None) for one in records])
        if not whole and (kept := self._over.get(number)) is not None and kept[0] == settled:
            with contextlib.suppress(KeyError):  # another thread has just dropped it
                self._over.move_to_end(number)
            return kept[1]
        steps, last, missing, until = self._steps(records, wakes, whole)
        for one in steps:
            if (message := one.pop("result", None)) is not None and places.is_message(message):
                one["said"] = message
        goes_on = any(record["record"] in wakes for record in records) or any(one["state"] == IN_PROGRESS for one in steps)
        ended, reason = _outcome(last)
        if not goes_on and not steps and ended in (DONE, NOT_BEGUN, None):
            return None
        work = {"work": number, "time": records[0]["time"], "ended": None if goes_on else until, "state": IN_PROGRESS if goes_on else ended or DONE, "steps": steps} | (
            {"reason": reason} | ({"why": FAILED} if "ended" not in last else {}) if reason and reason != ended and not goes_on else {}) | ({"not_recorded": missing} if missing else {}) | (
            {"used": used} if (used := self._used(records, wakes)) else {})
        if whole:
            return work | {"models": self._models(work["time"], work["ended"])}
        if not goes_on and all(ended for _, ended in settled[1]) and all(one["state"] != WAITING for one in steps):
            self._over[number] = settled, work
            while len(self._over) > KEPT:
                self._over.popitem(last=False)
        return work

    @staticmethod
    def _used(records: list[dict[str, Any]], wakes: Mapping[str, GoingOn]) -> dict[str, Any]:
        """The tokens that the wakes of a work used together, and the context of the last."""
        return tokens_of(wakes[one["record"]].used if one["record"] in wakes else (one["result"] or {}).get("used", {}) for one in records)

    def _models(self, begun: float, ended: float | None) -> list[str]:
        """The models that executed for this agent in a stretch of time, as its account has them."""
        from datetime import date, timedelta

        account, until = self._life.identity.account(), self._life.clock() if ended is None else ended
        first, last = date.fromtimestamp(begun), date.fromtimestamp(until)
        rows = (row for day in range((last - first).days + 1) for row in account.calls((first + timedelta(days=day)).isoformat()))
        return list(dict.fromkeys(str(row["model"]) for row in rows if row.get("model") and begun <= row["time"] <= until + 1))

    # Which record follows from which.

    def _wakes(self) -> dict[str, GoingOn]:
        """Those that go on, by the paths of their records. To be asked before the world is looked at."""
        executions = self._life._executions
        return {} if executions is None else {wake.record: GoingOn(list(wake.made), list(wake.changed_by), wake.used()) for wake in executions.wakes}

    def _records(self, scope: list[str], before: int | None) -> tuple[list[dict[str, Any]], int | None]:
        if (world := self._life.world_seen) is None:
            return [], None
        found = world.given_by(MEMORY, "find", {"objects": scope, "kind": "trigger", "limit": AT_ONCE} | ({} if before is None else {"before": before}))
        return found["records"], found["before"]

    def _record(self, number: int) -> dict[str, Any] | None:
        path = f"{MEMORY}/{number}"
        try:
            record = {} if (world := self._life.world_seen) is None else world.given_by(path, "read", {"brief": True})
        except (WorldError, ValueError):
            return None
        return record | {"record": path} if "node" in record else None

    def _origin(self, record: Mapping[str, Any]) -> int:
        """The number of the first record of the work that a record is of."""
        number, seen = _number(record["record"]), []
        while True:
            if (known := self._origins.get(number)) is None:
                known = self._origins[number] = self._followed(record) or number
            seen.append(number)
            if known == number:
                break
            number = known
            if number not in self._origins:
                if (earlier := self._record(number)) is None:
                    break
                record = earlier
        self._origins.update(dict.fromkeys(seen, number))
        return number

    def _followed(self, record: Mapping[str, Any]) -> int | None:
        """The number of the record of what executed the command that is over now, requested what is answered or said what is sent, if that is all that a record is about."""
        tick = self._execution(record["tick"])
        events = [one["value"] for one in (tick.arguments.get("events", ()) if tick is not None else ()) if isinstance(one, dict) and one.get("event") == EXTERNAL_EVENT]
        found = {self._begun_by(one, record["tick"]) if isinstance(one, dict) and one.get("object") else None for one in events}
        return found.pop() if len(found) == 1 else None

    def _begun_by(self, event: Mapping[str, Any], before: int) -> int | None:
        world, path = self._life.world_seen, event["object"]
        if event.get("kind") in (SENT, NOT_SENT):
            said = next((one for one in world.executions(program="send", before=before, latest_first=True, failed=False) if one.result == path), None)
            return None if said is None else self._record_of(said)
        try:
            obj = world.resolve(path)
            requests = world.content(obj).get("requests", [])
        except WorldError:
            return None
        asked = event.get("request")
        if asked is None and (command := event.get("command")) is not None:
            begun = next((one for one in world.executions(object=obj, program=EXECUTE, before=before, latest_first=True, failed=False) if one.result == command), None)
            if begun is not None and (number := self._record_of(begun)) is not None:
                return number
            asked = next((one["number"] for one in requests if one.get("result") == command), None)
        if asked is None:
            return None
        begun = next((one for one in world.executions(object=obj, program=REQUEST, before=before, latest_first=True, failed=False) if one.result == asked), None)
        return None if begun is None else self._record_of(begun)

    def _execution(self, number: int) -> Any:
        return next(self._life.world_seen.executions(number - 1, before=number + 1), None)

    def _record_of(self, execution: Any) -> int | None:
        """The number of the record of the wake that called something."""
        if not isinstance(execution.cause, Call) or (execution.cause.path, execution.cause.program) != (nodes.AGENT, WAKE):
            return None
        wake = self._execution(execution.cause.number)
        return None if wake is None else _number(wake.arguments["record"])

    def _places(self, chat: str, about: str | None) -> _Places:
        chats = self._life.world_chat
        path = chats.path(chat)
        parts = [(part, own, count) for part, own, count in chats._parts(path) if own]
        linked = None if about is None else {part: set(chats._about(part, about)) for part, _, _ in parts}
        return _Places((path, about), parts, about, linked)

    # The steps of some records.

    def _steps(self, records: list[dict[str, Any]], wakes: Mapping[str, GoingOn], whole: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any], int, float]:
        """The steps of these, then what the last of them came to, how many steps are not recorded, and when the last thing was over."""
        steps, missing, last, until = [], 0, {}, records[0]["time"]
        for record in records:
            wake = wakes.get(record["record"])
            result = record["result"] or {}
            made = wake.made if wake is not None else self._made.get(record["record"]) or result.get("calls") or []
            begun = self._wake_of(record) or self._execution(record["tick"])
            found = _Reader(self, record, begun, made, whole)
            steps += found.steps(wake.changed_by if wake is not None else result.get("changed_by") or [], wake is not None)
            missing += found.missing
            until = max(until, record["time"], *((begun.ended or 0,) if begun is not None else ()), found.until)
            last = result | ({"ended": None} if wake is not None else {})
        return steps, last, missing, until

    def _wake_of(self, record: Mapping[str, Any]) -> Any:
        """The execution of the wake that a trigger began, None if it began none."""
        world = self._life.world_seen
        begun = world.executions(record["tick"], object=world.resolve(nodes.AGENT), program=WAKE, limit=AT_ONCE)
        return next((one for one in begun if one.arguments["record"] == record["record"]), None)

    def called_by(self, begun: Any) -> list[Any]:
        """What a wake, or a tick by its nodes, had executed until now, in that order."""
        after, found = self._called.get(begun.number, (begun.number, ()))
        of = {begun.number, *(one.number for one in found if one.program == nodes.IN_ORDER)}
        read, settled = list(found), True
        for one in self._life.world_seen.executions(after, caller=begun.object):
            if begun.ended is not None and one.time > begun.ended:
                break
            of_this = isinstance(one.cause, Call) and one.cause.number in of
            of |= {one.number} if of_this and one.program == nodes.IN_ORDER else set()
            read += [one] if of_this else []
            settled = settled and not (of_this and one.ended is None)
            if settled and begun.ended is None:
                found += (one,) if of_this else ()
                self._called[begun.number] = one.number, found
        return read

    def command(self, path: str, number: int, after: int) -> tuple[dict[str, Any], float | None] | None:
        """What became of a command that was executed after an execution, and when it was over: as the object that had it executed holds it, or if it does so no more as it was told."""
        if (known := self._commands.get((path, number))) is not None:
            return known
        world = self._life.world_seen
        try:
            obj = world.resolve(path)
        except WorldError:
            return None
        held = next((one for one in world.content(obj).get("commands", ()) if one["number"] == number), None)
        if held is not None and held["state"] == STARTED:
            return held, None
        for one in world.executions(after, object=obj, program="receive"):
            told = one.arguments.get("content")
            if isinstance(told, dict) and told.get("number") == number and one.arguments.get("kind") in (ENDED, FAILED):
                self._commands[path, number] = known = held or told | {"state": one.arguments["kind"]}, one.time
                return known
        return None if held is None else (held, None)


class _Places:
    """What a work has to be about to be of a conversation, or of the window of an object there."""

    def __init__(self, name: Any, parts: list[tuple[str, dict[str, Any], int]], about: str | None, linked: Mapping[str, set[int]] | None) -> None:
        self.name, self._parts, self._about, self._linked = name, {part: (own, count) for part, own, count in parts}, about, linked
        self.scope = [*self._parts, TERMINAL]  # what follows from it is about the commands

    def is_message(self, path: Any) -> bool:
        """Whether this is the path of a message that is shown there."""
        part, _, number = path.rpartition("/") if isinstance(path, str) else ("", "", "")
        if part not in self._parts or not number.isdecimal():
            return False
        own, count = self._parts[part]
        return place_of(own, int(number)) <= count and (self._linked is None or int(number) in self._linked[part])

    def has(self, record: Mapping[str, Any], wake: GoingOn | None) -> bool:
        caused = _objects(record)
        changed = [(how, path) for one in (wake.changed_by if wake is not None else (record["result"] or {}).get("changed_by") or ()) for how in CHANGES for path in one.get(how, ())]
        if self._about is not None and any(f"{path}/".startswith(f"{self._about}/") for _, path in changed):
            return True
        return any(map(self.is_message, caused)) or any(how == "created" and self.is_message(path) for how, path in changed)


class _Reader:
    """The steps of one record, in `Life.seeing_world`. `made` are its calls as they are recorded."""

    def __init__(self, of: LifeSteps, record: Mapping[str, Any], begun: Any, made: list[Any], whole: bool) -> None:
        self._of, self._world, self._record, self._begun, self._whole = of, of._life.world_seen, record, begun, whole
        self.missing, self.until, self._number = 0, 0.0, 0
        cut = MORE.match(made[-1]) if made and isinstance(made[-1], str) else None
        self._made, self._left = (made[:-1], int(cut[1])) if cut else (made, 0)
        self._work = of._life.identity.world_directory
        self._files = _Files(self._work, self._world)
        self._own_changes: dict[str, str] = {}  # by the path of a file, what tools of the model did to it

    def steps(self, changed_by: list[dict[str, Any]], live: bool) -> list[dict[str, Any]]:
        notes, called = self._executed()
        steps, asked, by_calls = [], self._asked(), {(one.path, one.program) for one in called}
        for one in changed_by:  # but those of the calls
            if (one.get("path"), one.get("program")) not in by_calls and _is_file(one.get("path")):
                self._own_changes[self._real(one["path"])] = "removed" if "removed" in one else "changed"
        for entry in self._made:
            entry = entry if isinstance(entry, dict) else {"path": None, "program": None, "arguments": str(entry)}
            if entry.get("path") == nodes.AGENT and entry.get("program") in NO_STEPS:
                continue
            steps.append(self._own(entry, _taken(notes, entry), asked) if "own_tool" in entry else self._call(entry, self._matching(called, entry)))
        if self._left and self._begun is not None and self._begun.program == WAKE:
            rest = [(one.time, self._own(_noted(one), [one], asked)) for one in notes] + [(one.time, self._call(_recorded(one), one)) for one in called if one.ended is not None]
            rest = [one for _, one in sorted(rest, key=lambda one: one[0])]
            shown = {file["path"] for one in (*steps, *rest) for file in one.get("files", ())}
            rest += [
                self._own({"own_tool": "delete" if how == "removed" else "edit", "paths": [path]}, [], asked) for path, how in self._own_changes.items() if path not in shown]
            steps += rest[:self._left]
            self.missing = max(0, self._left - len(rest))
        return steps + (self._going_on(called, asked) if live else [])

    def present(self) -> list[dict[str, Any]]:
        """Those of its steps that are not over."""
        asked, self._number = self._asked(), len(self._made)
        for entry in self._made if asked else ():
            self._request_of(entry, asked)
        return self._going_on(self._executed()[1], asked)

    def _executed(self) -> tuple[list[Any], list[Any]]:
        """What tools of the model did, as it was written down, and the programs that were called."""
        called = [] if self._begun is None else self._of.called_by(self._begun)
        return [one for one in called if one.program == NOTE], [one for one in called if one.program not in OF_A_WAKE and not (one.path == nodes.AGENT and one.program in NO_STEPS)]

    def _going_on(self, called: list[Any], asked: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The programs that are not over, and what the model was allowed to do and has not said to be done yet."""
        return [self._call(_recorded(one), one) for one in called if one.ended is None] + [
            self._step({"own_tool": one["arguments"]["kind"], "title": one["arguments"]["command"], "paths": dict.fromkeys(one["arguments"]["paths"])}, state=IN_PROGRESS, time=one["answered"])
            for one in asked if one["state"] == ALLOWED and not one.get("taken")]

    @staticmethod
    def _request_of(entry: Mapping[str, Any], asked: list[dict[str, Any]]) -> dict[str, Any] | None:
        """What was asked for a tool before it was used, which is of no other then."""
        if "own_tool" not in entry:
            return None
        found = next((one for one in asked if not one.get("taken") and one["arguments"]["command"] in (_command_of(entry), entry.get("title"))), None)
        if found is not None:
            found["taken"] = True
        return found

    @staticmethod
    def _matching(called: list[Any], entry: Mapping[str, Any]) -> Any:
        """The execution of a call, which is no more among the others then. One that failed where there is no such object has none."""
        at = next((at for at, one in enumerate(called) if (one.path, one.program, bool(one.failure or one.failed_later)) == (entry.get("path"), entry.get("program"), "failed" in entry)), None)
        return None if at is None else called.pop(at)

    def _asked(self) -> list[dict[str, Any]]:
        """What the model asked for before it used a tool of its own, as far as it is known still."""
        if self._begun is None:
            return []
        terminal = self._world.resolve(TERMINAL)
        return [one | {"object": self._world.path(obj)} for obj in (terminal, *(obj for _, obj in self._world.components(terminal)))
                for one in self._world.content(obj).get("requests", []) if one.get("wake") == self._begun.number]

    def _became(self, path: str) -> str | None:
        """What became of a file by a tool of the model, if it is one of the work directory: that it is new is not known then."""
        return self._own_changes.get(self._file(path)["path"])

    # One step.

    def _step(self, about: dict[str, Any], *, state: str, time: float | None = None, seconds: float | None = None, **more: Any) -> dict[str, Any]:
        self._number += 1
        self.until = max(self.until, (time or 0) + (seconds or 0))
        about = {name: _readable(value) if self._whole else _brief(value) for name, value in about.items()}
        paths = about.pop("paths", {})
        files = [self._file(path) | ({"change": change} if change else {}) for path, change in paths.items()]
        return {"step": f"{_number(self._record['record'])}.{self._number - 1}"} | about | ({"files": files} if files else {}) | {"state": state} | {
            name: value for name, value in {"time": time, "seconds": seconds, **more}.items() if value is not None}

    def _own(self, entry: Mapping[str, Any], notes: list[Any], asked: list[dict[str, Any]]) -> dict[str, Any]:
        """One by a tool of the model itself; `notes` are where it was written down."""
        kind, paths = str(entry["own_tool"]), {path: self._became(path) for path in entry.get("paths") or () if isinstance(path, str)}
        note = notes[0].arguments if notes else {}
        output, failed = note.get("output") if entry.get("result") is None else entry["result"], entry.get("failed")
        request = self._request_of(entry, asked)
        code, refused = note.get("exit_code"), None if request is None or request["state"] in (ALLOWED, WAITING) else request["state"]
        given = entry.get("input")
        part = entry.get("file_changes")
        return self._as_recorded(entry, notes) | self._step({"own_tool": kind, "title": str(entry.get("title") or "")} | ({} if given is None else {"input": given}) | {"paths": paths},
                          state=refused or (FAILED if failed is not None or code else DONE), time=notes[0].time if notes else None, exit_code=code,
                          reason=_end_of(failed or output) if code else None if failed is None else str(failed), asked=None if request is None else f"{request['object']}#{request['number']}",
                          file_changes=None if part is None or self._begun is None else {"execution": self._begun.number, "part": part},
                          **self._outcome(output))

    def _as_recorded(self, entry: Mapping[str, Any], executions: list[Any]) -> dict[str, Any]:
        """With `whole`, what a step is made of, as the world has it."""
        return {"record": _readable({"call": entry, "executions": [
            {"number": one.number} | _recorded(one) | {"changed": [{"path": change.path, "how": change.how} for change in one.changed], "time": one.time, "ended": one.ended} for one in executions]})} if self._whole else {}

    def _call(self, entry: Mapping[str, Any], execution: Any) -> dict[str, Any]:
        """One call of a program; `execution` is the record of that, if there is one."""
        return self._as_recorded(entry, [] if execution is None else [execution]) | self._called(entry, execution)

    def _called(self, entry: Mapping[str, Any], execution: Any) -> dict[str, Any]:
        path, program, failed = entry.get("path"), entry.get("program"), entry.get("failed")
        about = {"path": path, "program": program, "arguments": entry.get("arguments")}
        changed = {} if execution is None else {self._real(one.path): one.how for one in execution.changed if _is_file(one.path)}
        if program == "create":  # the directory it is in changed too
            changed = {there: how for there, how in changed.items() if how != "changed"}
        about["paths"] = changed or ({self._real(path): None} if _is_file(path) else {})
        times = {} if execution is None else {"time": execution.time, "seconds": None if execution.ended is None else execution.ended - execution.time}
        if execution is not None and execution.ended is None:
            return self._step(about, state=IN_PROGRESS, **times)
        if failed is not None:
            return self._step(about, state=FAILED, reason=str(failed), why=_why(str(failed), path, program), **times)
        result = entry.get("result") if execution is None or "result" in entry else execution.result
        if program == EXECUTE and type(result) is int:
            begun = (self._record["tick"], self._record["time"]) if execution is None else (execution.number, execution.time)
            return self._step(about, **self._command(path, result, *begun))
        if program == REQUEST and type(result) is int:
            return self._step(about, asked=f"{path}#{result}", **self._requested(path, result, times.get("time")))
        kept = {"execution": execution.number} if changed and self._world.changed_files(execution.number) else None
        return self._step(about, state=DONE, result=result if isinstance(result, str) and len(result) < BRIEF else None, **times, file_changes=kept,
                          **self._outcome(entry.get("content") if result is None else result))

    def _command(self, path: str, number: int, after: int, time: float) -> dict[str, Any]:
        if (known := self._of.command(path, number, after)) is None:
            return {"state": DONE, "time": time}
        found, until = known
        code, output = found.get("exit_code"), found.get("output") or ""
        return {"state": IN_PROGRESS if found["state"] == STARTED else FAILED if found["state"] == FAILED or code else DONE, "command": number, "exit_code": code,
                "reason": found.get("reason") or (_end_of(output) if code else None), "why": INTERRUPTED if found.get("reason") == COMMAND_INTERRUPTED else None, "time": time, "seconds": None if until is None else until - time} | (
                    {} if found["state"] == STARTED else self._outcome(output)) | ({"left_out": found["left_out"]} if found.get("left_out") else {})

    def _requested(self, path: str, number: int, time: float | None) -> dict[str, Any]:
        try:
            obj = self._world.resolve(path)
        except WorldError:
            return {"state": DONE, "time": time}
        found = next((one for one in self._world.content(obj).get("requests", ()) if one["number"] == number), None)
        if found is None or found["state"] != ALLOWED:
            return {"state": DONE if found is None else found["state"], "time": time}
        if found["program"] != EXECUTE or type(found.get("result")) is not int:
            return {"state": DONE, "time": time} | self._outcome(found.get("result"))
        begun = next((one for one in self._world.executions(object=obj, program=EXECUTE, latest_first=True, failed=False) if one.result == found["result"]), None)
        return {"state": DONE, "time": time} if begun is None else self._command(path, found["result"], begun.number, begun.time)

    def _outcome(self, output: Any) -> dict[str, Any]:
        """Of a text that a step gave: how many lines, if the record has all of it. With `whole` also that itself."""
        text, whole = _text(output)
        if not text or isinstance(output, str) and re.fullmatch(r"/(App|Agent)/\S+", output):  # which object it made or said something in
            return {}
        return ({"lines": len(text.splitlines())} if whole else {}) | ({"output": text} if self._whole else {})

    def _real(self, path: str) -> str:
        return self._files.real(path)

    def _file(self, path: str) -> dict[str, str]:
        return self._files.named(path)


class _Files:
    """Files as a step has them. Used in `Life.seeing_world`."""

    def __init__(self, work: Path, world: Any) -> None:
        self._work, self._world = work, world
        self._known: dict[str, dict[str, str]] = {}  # by the path that was given
        self._folders: list[Path] | None = None

    def real(self, path: str) -> str:
        """Where the file is that is this object of the work directory."""
        return str(self._work / path.lstrip("/"))

    def named(self, path: str) -> dict[str, str]:
        """The `path` of a file on this computer, and its `name` from the folder it is worked in."""
        if (known := self._known.get(path)) is not None:
            return known
        if self._folders is None:
            places = (self._world.content(obj)["place"] for _, obj in self._world.components(self._world.resolve(TERMINAL)))
            self._folders = [self._work, *(Path(place["folder"]) for place in places if "folder" in place)]
        file = self._work / path
        folder = next((folder for folder in sorted(self._folders, key=lambda one: -len(one.parts)) if file.is_relative_to(folder)), None)
        self._known[path] = found = {"path": str(file), "name": file.as_posix() if folder is None or file == folder else file.relative_to(folder).as_posix()}
        return found


def _side(held: Any) -> dict[str, Any] | None:
    """What a file held, as it is given to a frontend: as `text`, or if it is none as `data` in base64."""
    if held is None or held.data is None:
        return None if held is None else {"size": held.size}
    try:
        text = held.data.decode("utf-8")
    except UnicodeDecodeError:
        text = "\0"
    return {"size": held.size} | ({"data": base64.b64encode(held.data).decode("ascii")} if "\0" in text else {"text": text})


def _number(record: str) -> int:
    return int(record.rpartition("/")[2])


def _objects(record: Mapping[str, Any]) -> list[str]:
    """The paths of the objects that what caused the tick of a record is about."""
    return [one["object"] for one in record["cause"].get("each") or [record["cause"]] if one["object"]]


def _is_file(path: Any) -> bool:
    """Whether an object is a file or a directory of the work directory: all else is in the App or in the Agent."""
    return isinstance(path, str) and path.startswith("/") and path.split("/")[1] not in ("", "App", "Agent")


def _outcome(result: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """How a trigger ended, and why."""
    if "ended" in result:
        return result["ended"], result.get("reason")
    return (FAILED if result.get("returned") == FAILURE else DONE if result else None), result.get("reason")


def _why(failed: str, path: Any, program: Any) -> str:
    """The name in `result` of `harness.words` of why a call was not carried out: that the world has no object at the path, that this has no such program, or
    that the program raised what Python raises for an argument that it cannot take. All else only failed."""
    if failed.startswith(NO_OBJECT.partition("{there")[0].format(path=path)):
        return "no file" if _is_file(path) else "no object"
    if failed == NO_PROGRAM.format(path=path, name=program):
        return "no program"
    return "arguments" if failed.startswith(tuple(RAISED.format(program=program, path=path, said=f"{error.__name__}: ") for error in (ValueError, TypeError, KeyError))) else FAILED


def _readable(value: Any) -> Any:
    """What was recorded as it is given to be read by a person: bytes as the text they are."""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, Mapping):
        return {str(name): _readable(inner) for name, inner in value.items()}
    return [_readable(inner) for inner in value] if isinstance(value, (list, tuple)) else value


def _recorded(one: Any) -> dict[str, Any]:
    """An execution as an entry of the record has it."""
    failed = one.failure or one.failed_later
    return {"path": one.path, "program": one.program, "arguments": one.arguments} | ({"result": one.result} if failed is None else {"failed": failed})


def _noted(one: Any) -> dict[str, Any]:
    """What a tool of the model did, from where it was written down."""
    told = one.arguments
    return {"own_tool": told["kind"], "title": told["command"], "paths": told["paths"], "result": told["output"]}


def _taken(notes: list[Any], entry: Mapping[str, Any]) -> list[Any]:
    """Those of the notes that are of this entry, which are not among the others then."""
    found = []
    while entry["own_tool"] not in CHANGING_NOTHING and notes and notes[0].arguments.get("kind") == entry["own_tool"] and notes[0].arguments.get("command") == _command_of(entry) and (
            not found or not set(notes[0].arguments["paths"]) & {path for one in found for path in one.arguments["paths"]} and notes[0].arguments["paths"]):
        found.append(notes.pop(0))
    return found


def _command_of(entry: Mapping[str, Any]) -> str:
    """What was written down as the command of an entry (`own_tools`)."""
    given = entry.get("input")
    command = given.get("command") if isinstance(given, dict) else None
    if isinstance(command, list):
        command = " ".join(map(str, command))
    return command if isinstance(command, str) and command.strip() else str(entry.get("title") or "")


def _brief(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= BRIEF else value[:BRIEF] + "…"
    if isinstance(value, dict):
        return {name: _brief(one) for name, one in value.items()}
    return [_brief(one) for one in value] if isinstance(value, list) else str(value) if isinstance(value, bytes) else value


def _end_of(output: Any) -> str | None:
    """The last line that a command put out before it failed, which is where it says why. None if the record does not have the end."""
    text, whole = _text(output)
    return next((line.strip()[:BRIEF] for line in reversed(text.splitlines()) if line.strip()), None) if whole else None


def _text(value: Any) -> tuple[str, bool]:
    """What a step gave, as text, and whether the record has all of it."""
    if isinstance(value, (str, bytes)):
        begun, size = begun_of(value)
        if isinstance(begun, str):
            return value, len(begun) == size
        try:
            return codecs.getincrementaldecoder("utf-8")().decode(begun), len(begun) == size  # it can be cut within a character
        except UnicodeDecodeError:
            return "", False
    blocks = value.get("blocks") if isinstance(value, dict) else value
    if isinstance(blocks, list) and blocks and all(isinstance(one, dict) and "type" in one for one in blocks):
        texts = [_text(said) for one in blocks if (said := said_in(one)) is not None]
        return "\n".join(text for text, _ in texts), len(texts) == len(blocks) and all(whole for _, whole in texts)
    return "", False  # a value with fields is no text: the `record` of the step has it

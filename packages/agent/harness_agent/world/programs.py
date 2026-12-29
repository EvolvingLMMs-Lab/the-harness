"""Programs of objects: who may call them, what one can do while it is executed, and what is recorded.

A program is what the content of an object holds that can be executed. An execution changes only the
content of the object the program belongs to; to change another object it calls a program of that object.

What a program does before it returns takes effect together with all it calls, or nothing of that does. A call that is refused or fails is
to the program that calls as an error of the system is to a process: it is raised in the program as an exception with the reason. The program
can catch it and go on, and what it did itself before and does after holds; if it does not, it fails too, with the same reason. All that
one startup or event causes is one change of the world. An execution can take longer
than that, with other programs executed meanwhile: a native program declares that its execution goes on
(`NativeOwn.go_on`), and what it does from then on it does through an `UnfinishedExecution`, each step a change of its
own. It is the same execution, with one record, until it is ended. It can end in failure too: what it did until then holds (`Execution.failed_later`).
"""

from __future__ import annotations

import base64
import functools
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple

from harness_agent.world.backends import ANY, ITSELF, NO_PROGRAM, NOT_GIVEN, RAISED, Failed, Held, NoSuchObject, NoSuchProgram, Refused, WorldError
from harness_agent.world.events import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Call, Cause, Event, Startup, waiting_for
from harness_agent.world.parameters import A_NUMBER, A_PATH, A_TEXT, A_TIME, ANY_TEXT, COUNTED, SOME_SECONDS, WHOLE, YES_OR_NO, one_of, takes
from harness_agent.world.sandbox import SandboxAbort, load_source

if TYPE_CHECKING:
    from harness_agent.world.objects import World, WorldObject

PARAMETERS = ("me", "arguments")  # of `run` in a program that is source
CALL_DEPTH = 32  # executions inside one another, the first included
STEPS = 200_000  # of source, in one change of the world
VALUE_SIZE = 200_000  # in one value handed from one program to another
RECORDS = 256  # of executions, given to a program at once
SIGNALS = 256  # given to a program at once
RECORDED_TEXT = 2_000  # characters of one text, or bytes, in the record of an execution
KEPT_BYTES = 1 << 20  # of the files that one change is about, before it and as many after it
KEPT_FILES = 100  # of a directory that is removed
RECORDED_SIZE = 20_000  # characters, bytes and values of the arguments, and as many of the result, in the record


def allows(written: Any, caller: WorldObject, called: WorldObject, program: str) -> bool:
    """Whether an object lets another call one of its programs. `written` are its permissions (`backends.Backend.permissions`): what they do not
    say is allowed is not, and neither is anything if they cannot be read."""
    who = written.get(program, written.get(ANY)) if isinstance(written, dict) else None
    if not isinstance(who, dict):
        return False
    return next((who[one] for one in (caller.id, *([ITSELF] if caller == called else []), ANY) if one in who), False) is True


def copied(value: Any) -> Any:
    """A value as it passes from one program to another: JSON or bytes, sharing nothing with the original."""
    left = VALUE_SIZE

    def copy(item: Any) -> Any:
        nonlocal left
        left -= 1
        if left < 0:
            raise Refused(f"a value holds more than {VALUE_SIZE} values")
        kind = type(item)
        if item is None or kind in (bool, int, str, bytes) or kind is float and math.isfinite(item):
            return item
        if kind is list:
            return [copy(inner) for inner in item]
        if kind is dict and all(type(name) is str for name in item):
            return {name: copy(inner) for name, inner in item.items()}
        raise Refused(f"a value is JSON or bytes, not {kind.__name__}")

    try:
        return copy(value)
    except RecursionError:
        raise Refused("a value is nested too deeply") from None


def size_of(value: Any) -> int:
    """How many values a value holds, itself included, as `VALUE_SIZE` limits it."""
    inside = value if isinstance(value, list) else value.values() if isinstance(value, dict) else ()
    return 1 + sum(map(size_of, inside))


def shortened(value: Any) -> Any:
    """What the record of an execution keeps of its arguments or its result. Of a text or of bytes that are too long it is the
    beginning and how long the whole is, also if it was cut like that before; a list or named fields that hold too much end with how many more there were."""
    left = RECORDED_SIZE

    def short(item: Any) -> Any:
        nonlocal left
        left -= 1
        if isinstance(item, (str, bytes)):
            most = min(RECORDED_TEXT, max(left, 0))
            left -= min(len(item), most)
            if len(item) <= most:
                return item
            begun, whole = begun_of(item)
            rest = f"... [{whole} {'bytes' if isinstance(item, bytes) else 'characters'}]"
            return begun[:most] + (rest.encode() if isinstance(item, bytes) else rest)
        if isinstance(item, list):
            kept: Any = []
            for number, inner in enumerate(item):
                if left <= 0:
                    return [*kept, f"... [{len(item) - number} more]"]
                kept.append(short(inner))
            return kept
        if isinstance(item, dict):
            kept = {}
            for number, (name, inner) in enumerate(item.items()):
                if left <= 0:
                    return kept | {"...": f"[{len(item) - number} more]"}
                name = short(name)  # before what it names
                kept[name] = short(inner)
            return kept
        if isinstance(item, int):
            left -= item.bit_length() // 4
        return item

    return short(value)


# What `shortened` ends a text and bytes with that are too long.
_REST = {str: re.compile(r"\.\.\. \[(\d+) characters\]\Z", re.ASCII), bytes: re.compile(rb"\.\.\. \[(\d+) bytes\]\Z")}


def begun_of(value: str | bytes) -> tuple[Any, int]:
    """A text or bytes without what `shortened` ended them with, if it did, and how long the whole is."""
    if (cut := _REST[bytes if isinstance(value, bytes) else str].search(value[-40:])) and int(cut[1]) > (kept := len(value) - len(cut[0])):
        return value[:kept], int(cut[1])
    return value, len(value)


def sizes_for_bytes(value: Any) -> Any:
    """A value, whole or as `shortened` kept it, as JSON for whoever is told of it and does not need the bytes in it: in the place of these there is how many
    they were."""
    if isinstance(value, bytes):
        return f"[{begun_of(value)[1]} bytes]"
    if isinstance(value, list):
        return [sizes_for_bytes(item) for item in value]
    if isinstance(value, dict):
        return {name: sizes_for_bytes(item) for name, item in value.items()}
    return value


# Records are JSON, which has no bytes: they are written as {"$bytes": base64}, and a name of a field that
# begins with "$" gets one more.


def _written(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"$bytes": base64.b64encode(value).decode("ascii")}
    if isinstance(value, list):
        return [_written(item) for item in value]
    if isinstance(value, dict):
        return {"$" + name if name.startswith("$") else name: _written(item) for name, item in value.items()}
    return value


def _read(value: Any) -> Any:
    if isinstance(value, list):
        return [_read(item) for item in value]
    if isinstance(value, dict):
        if set(value) == {"$bytes"}:
            return base64.b64decode(value["$bytes"])
        return {name[1:] if name.startswith("$") else name: _read(item) for name, item in value.items()}
    return value


def outgoing_text(value: Any) -> str:
    """A value to be sent out of the world, as it is kept until then."""
    try:
        return json.dumps(_written(copied(value)), allow_nan=False)
    except ValueError as err:
        raise err if isinstance(err, WorldError) else Refused(f"the value cannot be kept: {err}") from None


def outgoing_value(text: str) -> Any:
    return _read(json.loads(text))


def _cause_written(cause: Cause) -> list[Any]:
    if isinstance(cause, Call):
        return ["call", cause.number, cause.object.id, cause.path, cause.program]
    return ["event", cause.kind] if isinstance(cause, Event) else ["startup"]


def _cause_read(written: list[Any], named: Callable[[str], WorldObject]) -> Cause:
    what, *rest = written
    if what == "call":
        number, obj, path, program = rest
        return Call(number, named(obj), path, program)
    return Event(*rest) if what == "event" else Startup()


@dataclass(frozen=True)
class Changed:
    """One object an execution changed. `how`: "created", "changed", or "removed" with all it contained."""

    how: str
    object: WorldObject
    path: str


@dataclass(frozen=True)
class FileChange:
    """What a file held before an execution changed it, and after; None if there was no such file. It is kept with the execution and not in its record, which is given to programs, and has
    effect as all else that the execution did, or none. `path` is that of the object.

    Of what is done outside of the world meanwhile, as by a tool of a model that is an external agent, only whoever did it can say this (`NativeOwn.changed_outside`). Each time
    that it is said is one `part` of the execution, counted from 1; 0 is what the execution changed itself. In such a part the path is as it was said, and what is given can be only
    the piece of the file that is different.

    CHOICE, REPLACEABLE: how much is kept of one change (`KEPT_BYTES`, `KEPT_FILES`), and that it is kept as long as the record of the execution."""

    path: str
    before: Held | None
    after: Held | None


@dataclass
class Execution:
    """One execution of a program. Paths are those of the time. One that was read from its record has the arguments,
    the result, the failure and the failed calls as `shortened` kept them.

    With a `failure` nothing that the program did took effect. That is so for one that failed, for one that was undone since the one that
    called it failed, and for a call that the object did not allow or that asked for no program: the object has the record of that, too. Such
    records are there only if the caller, or what called that, went on; else the whole change of the world was undone, with its records. But one
    executed for a startup or an event has a record also if it failed, or was undone since another that was executed for the same event failed, without
    those of what it called.

    A clock event ends the wait of the object for that time, but for one with an interval. That is a change by the execution, the first in `changed`, whatever the program does;
    with a `failure` it is the only one, and for any other cause `changed` is empty then.

    `failed_calls` are the calls the program made that were refused or failed, `{"path", "program", "reason", "number"}`, the number of the
    record or None if there was no object to have one. If the execution has no failure, it went on after each of them.

    `failed_later` is said of one that went on after its program returned and did not do what it went on for. It is no `failure`: what it did until then took effect."""

    number: int
    cause: Cause
    object: WorldObject
    path: str
    program: str
    arguments: dict[str, Any]
    result: Any = None
    changed: list[Changed] = field(default_factory=list)
    time: float = 0  # the clock of the world showed when it began
    ended: float | None = None  # and when it ended; None while it goes on
    failure: str | None = None  # why nothing the program did took effect; None if it did
    failed_calls: list[Any] = field(default_factory=list)
    failed_later: str | None = None  # why it ended in failure after its program had returned

    @property
    def caller(self) -> WorldObject | None:
        """The object whose program called this one; None for a startup or an event."""
        return self.cause.object if isinstance(self.cause, Call) else None

    def recorded(self) -> str:
        """The record of an execution that just took place."""
        try:
            return replace(self, arguments=shortened(self.arguments), result=shortened(self.result), failure=shortened(self.failure),
                           failed_calls=shortened(self.failed_calls)).text()
        except RecursionError as err:
            raise Refused(f"the execution cannot be recorded: {err}") from None

    def text(self) -> str:
        """What is written of it on the disk."""
        try:
            return json.dumps({
                "cause": _cause_written(self.cause),
                "object": self.object.id,
                "path": self.path,
                "program": self.program,
                "arguments": _written(self.arguments),
                "result": _written(self.result),
                "changed": [[change.how, change.object.id, change.path] for change in self.changed],
                "time": self.time,
                "ended": self.ended,
            } | ({} if self.failure is None else {"failure": self.failure})
              | ({"failed_calls": _written(self.failed_calls)} if self.failed_calls else {})
              | ({} if self.failed_later is None else {"failed_later": self.failed_later}), allow_nan=False)
        except (ValueError, RecursionError) as err:
            raise Refused(f"the execution cannot be recorded: {err}") from None

    @classmethod
    def from_text(cls, number: int, text: str, named: Callable[[str], WorldObject]) -> Execution:
        """`named` gives the object with an id."""
        row = json.loads(text)
        return cls(
            number, _cause_read(row["cause"], named),
            named(row["object"]), row["path"], row["program"], _read(row["arguments"]), _read(row["result"]),
            [Changed(how, named(obj), path) for how, obj, path in row["changed"]], row["time"], row["ended"],
            row.get("failure"), _read(row.get("failed_calls", [])), row.get("failed_later"),
        )

    def told(self) -> dict[str, Any]:
        """What a program that asks for it is told of this execution."""
        cause = self.cause
        if isinstance(cause, Call):
            why = {"kind": "call", "number": cause.number, "object": cause.object.id, "path": cause.path,
                   "program": cause.program}
        else:
            why = {"kind": cause.kind if isinstance(cause, Event) else "startup"}
        return {"number": self.number, "cause": why, "object": self.object.id, "path": self.path,
                "program": self.program, "arguments": self.arguments, "result": self.result, "time": self.time,
                "ended": self.ended, "failure": self.failure, "failed_calls": self.failed_calls, "failed_later": self.failed_later}


class Stopped(BaseException):
    """Ends one execution, or with `ExecutionTree.failure` every one up to the first. Not an `Exception`: a program that goes on
    after something in it has failed for good would do so with half of what it meant to do."""


def _said(err: BaseException) -> str:
    try:
        text = str(err)
    except Exception:
        text = ""
    return text if isinstance(err, (WorldError, SandboxAbort)) else f"{type(err).__name__}: {text}"


def _as_error(err: Exception) -> WorldError:
    return err if isinstance(err, WorldError) else Failed(_said(err))


class ExecutionTree:
    """The executions of one change: for a startup, an event or a step of one that goes on, with every execution it causes
    by calls. `inside` is how many executions the first is called by.

    An execution takes effect with all that it causes, or nothing of it does. If one fails that was called, what it changed itself, what was
    changed by all it called, whether or not that had come to its end, what these registered to be sent, and that any of them goes on is taken
    back, and its caller has the reason."""

    def __init__(self, world: World, first: int, inside: int = 0, *, reading: bool = False) -> None:
        self._world = world
        self._reading = reading  # nothing of it may change the world
        self.refused = False  # whether a program that was only to read was to change anything, and was not asked just for what it gives (`read`)
        self._first = first
        self._depth = inside
        self._steps = 0
        self.executions: list[Execution] = []
        self.unfinished: dict[int, str] = {}  # those that go on after this change, and what is handed over with each
        self.outgoing: list[str] = []  # registered to be sent out of the world, in order
        self.failure: WorldError | None = None

    def stop(self, error: BaseException) -> Stopped:
        """Nothing of this tree takes effect any more, whatever a program does with the exception."""
        if self.failure is None:
            self.failure = error if isinstance(error, WorldError) else Failed(_said(error))
        return Stopped()

    def _tick(self, me: Own) -> None:
        self._steps += 1
        if self._steps > STEPS:
            raise me._fail(Failed(f"more than {STEPS} steps"))

    def call(self, caller: Execution, path: Any, called: Callable[[], WorldObject], name: str, arguments: Mapping[str, Any], origin: Origin) -> Any:
        """Execute a program because another one calls it, if the called object allows that. `origin` is where the paths in the arguments go from. Raises a `WorldError`
        that says why if that is refused or fails, and then nothing is left of it but the record; the caller can go on."""
        before, outgoing = len(self.executions), len(self.outgoing)
        try:
            savepoint = None if self._reading else self._world._savepoint()
        except Exception as err:
            raise self.stop(err) from err
        try:
            result = self.execute(Call(caller.number, caller.object, caller.path, caller.program), called(), name, arguments, origin)
        except Exception as err:
            error = _as_error(err)
            try:
                if savepoint is not None:
                    self._world._rollback_to(savepoint)
                del self.outgoing[outgoing:]
                self._undone(before, error)
            except Exception as worse:  # half of it can be there
                raise self.stop(worse) from worse
            failed = self.executions[before] if len(self.executions) > before else None
            path, name = (one if isinstance(one, str) else f"<{type(one).__name__}>" for one in (path, name))
            caller.failed_calls.append({"path": path if failed is None else failed.path, "program": name, "reason": str(error),
                                        "number": None if failed is None else failed.number})
            raise error
        except BaseException as err:  # what is there of it is not taken back here, so nothing may go on
            self.stop(err)
            raise
        try:
            if savepoint is not None:
                self._world._release(savepoint)
        except Exception as err:
            raise self.stop(err) from err
        return result

    def _undone(self, before: int, error: WorldError) -> None:
        """The executions after the first so many did not take effect: the first of them failed, and caused the others."""
        for execution in self.executions[before:]:
            execution.changed.clear()
            self.unfinished.pop(execution.number, None)
            if execution.ended is None:
                execution.ended = self._world.time()
            if execution.failure is None:
                execution.failure = f"undone, as what called it failed: {error}"

    def read(self, caller: Execution, path: Any, called: Callable[[], WorldObject], name: str, arguments: Mapping[str, Any], origin: Origin) -> Any:
        """The same for a program that may not change anything. None if it does not come to an end; it is not recorded then."""
        executed, failed, reading, refused = len(self.executions), len(caller.failed_calls), self._reading, self.refused
        self._reading = True
        try:
            return self.call(caller, path, called, name, arguments, origin)
        except WorldError:
            del self.executions[executed:]
            del caller.failed_calls[failed:]
            return None
        finally:
            self._reading, self.refused = reading, refused

    def failed(self, cause: Cause, obj: WorldObject, name: str, arguments: Mapping[str, Any], failure: str, began: float, *,
               changed: bool | None = False) -> None:
        """Have a record of an execution that `began` before this change and failed, with all it did taken back. `changed` as for `execute`."""
        execution = self._begun(cause, obj, name, arguments, changed)
        execution.time, execution.ended, execution.failure = began, execution.time, failure

    def execute(self, cause: Cause, obj: WorldObject, name: str, arguments: Mapping[str, Any], origin: Origin = None, *, changed: bool | None = False) -> Any:
        """Execute a program and give its result. `origin` is where the paths in the arguments go from. Raises a `WorldError` that says why if that is refused or fails;
        what was changed until then is still to be taken back. `changed` says that the content of the object was changed by what the program is executed for."""
        execution = self._begun(cause, obj, name, arguments, changed)
        try:
            return self._executed(execution, origin)
        except WorldError as err:
            execution.failure, execution.result = str(err), None
            raise

    def _begun(self, cause: Cause, obj: WorldObject, name: str, arguments: Mapping[str, Any], changed: bool | None) -> Execution:
        world = self._world
        path = world.path(obj)
        if not isinstance(name, str):
            raise NoSuchProgram(NO_PROGRAM.format(path=path, name=name))
        execution = Execution(
            self._first + len(self.executions), cause, obj, path, name, copied(dict(arguments)),
            changed=[Changed("changed", obj, path)] if changed else [], time=world.time(),
        )
        self.executions.append(execution)
        return execution

    def _executed(self, execution: Execution, origin: Origin) -> Any:
        world, cause, obj, name = self._world, execution.cause, execution.object, execution.program
        program = world._program(obj, name)  # one that is not there is refused as such, whoever asks for it
        if isinstance(cause, Call) and not allows(world._permissions(obj), cause.object, obj, name):
            raise Refused(f"{execution.path!r} does not let {cause.path!r} call {name!r}")
        if self._depth >= CALL_DEPTH:
            raise Refused(f"more than {CALL_DEPTH} executions inside one another")
        given = ReadingOwn if self._reading else Own if isinstance(program, str) else native_own(world, obj)
        me = given(self, execution, origin)
        self._depth += 1
        try:
            if isinstance(program, str):
                program = load_source(program, PARAMETERS, functools.partial(self._tick, me))
            execution.result = copied(program(me, copied(execution.arguments)))
            me._go()
            if execution.number not in self.unfinished:
                execution.ended = world.time()
            return copied(execution.result)
        except Stopped as stopped:
            if self.failure is not None:
                raise
            raise me._failure from stopped.__cause__
        except (Exception, SandboxAbort) as err:
            if self.failure is not None:
                raise Stopped from err
            if me._failure is not None:
                raise me._failure from err
            if err is me._failed_call:  # it did nothing about it: the reason is the same for its own caller
                raise
            raise Failed(RAISED.format(program=name, path=execution.path, said=_said(err))) from err
        finally:
            self._depth -= 1
            me._fail(Refused("the execution is over"))


class From(NamedTuple):
    """Where the paths in the arguments of a call go from that do not begin with `/`: a location, None for the top level."""

    location: WorldObject | None


Origin = From | None  # None: they were written by nobody who is at a location in the world, so there is none


def _operation(what: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(what)
    def asked(self: Own, *values: Any, **named: Any) -> Any:
        self._go()
        try:
            return what(self, *values, **named)
        except Exception as err:
            raise self._fail(err) from err

    return asked


_WAITED_FOR = (  # what `Own.wait` takes, and what it can take
    {"event": ('"external event", "clock event" or "signal"', one_of(EXTERNAL_EVENT, CLOCK_EVENT, SIGNAL)), "program": ("the name of the program of this object to execute", A_TEXT)},
    {"time": ("of a clock event, and required for it: seconds since the epoch", A_TIME),
     "object": ("of a signal: the path of the only object whose signal is waited for; without it, any", A_PATH),
     "strength": ("of a signal: the least that it has to be received with", A_NUMBER),
     "without": ("of a signal: the path of an object; its signal and those of all it contains are not waited for", A_PATH),
     "together": ("true to have the program executed once for all that one change of the world has occur", YES_OR_NO),
     "every": ("of a clock event: the seconds from that time to the next one that is waited for, and so on; without it, there is no next one. An execution for it that changes nothing is not recorded", SOME_SECONDS)})


class Own:
    """What a program is given as `me`: the object it belongs to, and calls to other objects.

    A path that begins with `/` goes from the top level, any other from the current location of this object as it is then: `.` is that location, and `..` what contains it.
    So the path of this object itself is `path()`, and that of what it contains begins with it. A path in the arguments was written by whoever called, and goes from where that one was
    (`given_path`). A `call` that is refused or fails raises an exception with the reason, which the program can catch.
    Whatever else fails here ends this execution, whatever the program does about it.
    """

    __slots__ = ("_tree", "_execution", "_origin", "_failure", "_failed_call")

    def __init__(self, tree: ExecutionTree, execution: Execution, origin: Origin = None) -> None:
        self._tree = tree
        self._execution = execution
        self._origin = origin  # of the paths in the arguments
        self._failure: WorldError | None = None  # why this execution does nothing more
        self._failed_call: WorldError | None = None  # what the last call that failed has raised

    def _go(self) -> None:
        if self._failure is not None or self._tree.failure is not None:
            raise Stopped

    def _fail(self, error: Exception) -> Stopped:
        """The execution fails, unless it is over."""
        if self._failure is None:
            self._failure = _as_error(error)
        return Stopped()

    @property
    def _world(self) -> World:
        return self._tree._world

    def _did(self, how: str, obj: WorldObject, path: str) -> None:
        self._execution.changed.append(Changed(how, obj, path))

    def _keep(self, before: Mapping[str, Held], after: Mapping[str, Held]) -> None:
        """Keep what files held, by their paths, and hold now (`FileChange`)."""
        self._world._keep_file_changes(self._execution.number, 0, [FileChange(path, before.get(path), after.get(path)) for path in {**before, **after}])

    def _create(self, container: WorldObject | None, name: str, content: Any, creator: WorldObject | None, stored_in: str | None = None) -> str:
        made = self._world._create(container, name, copied({} if content is None else content), stored_in, creator)
        self._did("created", made, self._world.path(made))
        self._keep({}, self._world._in_files(made))
        return made.id

    def _resolve(self, path: str) -> WorldObject | None:
        """What a path names that this object writes; None for the top level."""
        from_here = isinstance(path, str) and not path.startswith("/")
        return self._world.resolve(path, self._world.location(self._execution.object) if from_here else None)

    def _at(self, path: str) -> WorldObject:
        """The object at a path, this one if none is given."""
        if path is NOT_GIVEN:
            self._world.path(self._execution.object)  # it is still there
            return self._execution.object
        found = self._resolve(path)
        if found is None:
            raise Refused("the top level is not an object")
        return found

    @_operation
    def content(self) -> dict[str, Any]:
        """The content of this object."""
        return self._world.content(self._execution.object)

    @_operation
    def change(self, content: dict[str, Any]) -> None:
        """Replace the content of this object. If the new one is the same, nothing has changed, and the record does not say so."""
        obj = self._execution.object
        before = self._world.content(obj)
        held = self._world._in_files(obj) if content.get("data") != before.get("data") else None
        self._world._change(obj, copied(content))
        if content != before:
            self._did("changed", obj, self._execution.path)
        if held is not None:
            self._keep(held, self._world._in_files(obj))

    @_operation
    def create(self, name: str, content: dict[str, Any] | None = None) -> str:
        """Create an object in this one and return its id. Without `permissions` in the content it is given those by which every object may call
        every program of it, `{"*": {"*": true}}`: by the name of a program, and of a program that is not named, whether each object may call it, by
        its id, the new object itself, by `"."`, and one that is not named. What they do not allow is refused, and only programs of the new object change them."""
        return self._create(self._execution.object, name, content, self._execution.object)

    @_operation
    def create_at_top_level(self, name: str, content: dict[str, Any] | None = None, *, directory: bool = False) -> str:
        """Create an object at the top level and return its id. With bytes in the field `data` of the content it is a file, and else with `directory`
        a directory for files. Of these only this object may call `change_permissions`, unless the permissions that are given name that program."""
        return self._create(None, name, content, self._execution.object, self._world._files() if directory else None)

    @_operation
    def remove(self, name: str | None = None) -> None:
        """Remove the object with this name in this one; without a name, this object itself."""
        obj = self._execution.object
        if name is not None:
            container, obj = obj, self._world._component(obj, name)
            if obj is None:
                raise NoSuchObject(f"{self._world.path(container)!r} contains no {name!r}")
        path, held = self._world.path(obj), self._world._in_files(obj)
        self._world._remove(obj)
        self._did("removed", obj, path)
        self._keep(held, {})

    def call(self, path: str, program: str, arguments: dict[str, Any] | None = None, *, given_from: str | None = NOT_GIVEN) -> Any:
        """Execute a program of the object at a path and return its result. The paths in the arguments go from the current location of this object as it is now; or, if
        what is called is what somebody else asked for before, from `given_from`, what `given_from()` gave then. Who calls is this object all the same. If that is refused or fails, nothing it did is left, and an exception
        with the reason is raised here. A program that catches it goes on, and one that does not fails for the same reason."""
        self._go()
        try:
            return self._tree.call(self._execution, path, lambda: self._at(path), program, {} if arguments is None else arguments, self._origin_of(given_from))
        except WorldError as err:
            self._failed_call = err
            raise

    def _origin_of(self, given_from: str | None) -> Origin:
        if given_from is None:
            return None
        try:
            return From(self._world.location(self._execution.object) if given_from is NOT_GIVEN else self._resolve(given_from))
        except NoSuchObject:  # this object has removed itself, or the location is gone since
            return None

    @_operation
    def given_path(self, path: str) -> str | None:
        """The path from the top level of what a path in the arguments names; None if there is nothing. One that does not begin with `/` goes from the current location that the object
        which called had when it called. A program that hands a path on, or keeps it, hands on or keeps what this gives. It is for a program until it returns."""
        if isinstance(path, str) and path and not path.startswith("/") and self._origin is None:
            raise Refused(f"the path {path!r} has to begin with '/': it was given by nobody who is at a location of the world")
        try:
            return self._world.path(self._world.resolve(path, None if self._origin is None else self._origin.location))
        except NoSuchObject:
            return None

    @_operation
    def given_from(self) -> str | None:
        """The path of the location that `given_path` goes from; None if there is none, as when no object called."""
        try:
            return None if self._origin is None else self._world.path(self._origin.location)
        except NoSuchObject:  # it is gone since
            return None

    @_operation
    def reads(self, path: str, program: str, arguments: dict[str, Any] | None = None) -> Any:
        """Like `call`, for a program that only reads: one that would change anything is refused. So if it fails, or is not allowed, or is not there,
        nothing was changed, and this execution goes on: then this gives None."""
        return self._tree.read(self._execution, path, lambda: self._at(path), program, {} if arguments is None else arguments, self._origin_of(NOT_GIVEN))

    @_operation
    @takes(*_WAITED_FOR)
    def wait(self, event: str, program: str, time: float | None = None, object: Any = None, strength: float | None = None,
             without: Any = None, together: bool = False, every: float | None = None) -> None:
        """From now on this object waits for an event, an "external event", a "clock event" or a "signal", and
        when it occurs this program of the object is executed with `{"event": event, "value": value}`. A clock
        event is waited for with a time. When that is reached the wait is over, or with `every` it is also for each time that is so many seconds after the one before, whether or not the
        program fails; several that are past at once are one event. Such a wait and the other events are waited for until `cancel_wait`. A signal
        occurs for this object when it arrives at its current location (`arrivals`), and the value is
        `{"object": {"id": id, "path": path}, "strength": what it is received with, "at": the path of the location where it arrived}`, with `"created": True` if it arrives because the object was created. What is
        received when the object begins to wait has not arrived. `object` and `without` can also be given as an object is in such a value. The field `waits` of the content shows
        what the object waits for. Waiting twice for the same is waiting once.

        One change of the world can have several things occur for an object: the signals of all that is received arrive by one step to
        another location, and what an external event had the App create arrives with that event. Without `together` the program is
        executed for each. With it, it is executed once, or if this object was at several locations in that change once for each of them, in that order, with `{"events": [{"event": event, "value": value}, ...]}`: the external event
        first if there is one, and then the signals in the order their objects were created, as far as that is known."""
        if self._world._wait(self._execution.object, waiting_for(event, program, time, self._meant(object), strength,
                                                                         self._meant(without), together, every)):
            self._did("changed", self._execution.object, self._execution.path)

    @_operation
    @takes(*({name: ("as for `wait`", schema) for name, (_, schema) in given.items()} for given in _WAITED_FOR))
    def cancel_wait(self, event: str, program: str, time: float | None = None, object: Any = None, strength: float | None = None,
                    without: Any = None, together: bool = False, every: float | None = None) -> None:
        """This object no longer waits for what it asked for with the same words."""
        self._world._cancel_wait(self._execution.object, waiting_for(event, program, time, self._meant(object), strength,
                                                                     self._meant(without), together, every))
        self._did("changed", self._execution.object, self._execution.path)

    @_operation
    def lets(self, path: str, program: str) -> bool:
        """Whether the object that called this one may itself call a program of the object at a path. So a program that does something for whoever calls it
        does not do for one what that one may not. An execution for a startup or an event has no caller, and is not held back by this."""
        obj, cause = self._at(path), self._execution.cause
        return not isinstance(cause, Call) or allows(self._world._permissions(obj), cause.object, obj, program)

    def _meant(self, object: Any) -> str | None:
        """The id of an object that is given by its path, or by its id as an object that can be gone."""
        if isinstance(object, dict):
            if not isinstance(object.get("id"), str):
                raise Refused('an object is given by its path, or as {"id": id}')
            return object["id"]
        return None if object is None else self._at(object).id

    @_operation
    @takes(optional={"path": ("of the object; without it, this one", A_PATH)})
    def strength(self, path: str = NOT_GIVEN) -> float:
        """The strength of the signal of the object at a path, or of this one. The world determined it when the object was created."""
        return self._world.strength(self._at(path))

    @_operation
    @takes({"path": ("of the object", A_PATH)}, {"location": ("the path of where; without it, the current location of this object", A_PATH)})
    def received(self, path: str, location: str | None = None) -> float:
        """The strength that the signal of the object at a path is received with at a location; 0 if it is not received."""
        return self._world.received(self._at(path), self._location(location))

    @_operation
    @takes(optional={"location": ("the path of where; without it, the current location of this object", A_PATH),
                     "limit": ("how many at most; never more than 256", WHOLE), "offset": ("how many of the strongest are left out", COUNTED)})
    def signals(self, location: str | None = None, limit: int = SIGNALS, offset: int = 0) -> list[dict[str, Any]]:
        """The signals that are received at a location, the strongest first, each as `{"object": {"id": id, "path": path},
        "strength": what it is received with}`. For those that follow, ask again with an offset."""
        if type(limit) is not int:
            raise Refused("a limit is a number of signals")
        found = self._world.signals(self._location(location), limit=min(limit, SIGNALS), offset=offset)
        return [{"object": {"id": obj.id, "path": self._world.path(obj)}, "strength": strength} for obj, strength in found]

    def _location(self, path: str | None) -> WorldObject | None:
        return self._world.location(self._execution.object) if path is None else self._resolve(path)

    @_operation
    def caller(self) -> dict[str, str] | None:
        """The object whose program called this one, as `{"id": id, "path": path}`; None if no object called and
        the program is executed for a startup or an event."""
        cause = self._execution.cause
        return {"id": cause.object.id, "path": cause.path} if isinstance(cause, Call) else None

    @_operation
    def execution(self) -> dict[str, Any]:
        """This execution as `executions` gives others once they are recorded. Its `cause` says why the program is executed, and
        of a call also which program of the caller called, and in which execution."""
        return copied(self._execution.told())

    @_operation
    def remaining(self) -> int | None:
        """What is left of the quota by which the world lets its model execute, 0 to 100; None if the world has no model."""
        return None if (quota := self._quota()) is None else quota["left"]

    @_operation
    def quota(self) -> dict[str, Any] | None:
        """All that can be known of that quota, None if the world has no model: `left`, 0 to 100, how much of the most that is kept is there now, and
        with 0 the model does not execute; `executions`, 0 to 999, about how many usual executions that is; and `per_hour`, 0 to 999, about how
        many usual executions come back in an hour. Without a limit these are 100, 999 and 999."""
        return self._quota()

    def _quota(self) -> dict[str, Any] | None:
        model = self._world.model
        return None if model is None else model.remaining()._asdict()

    @_operation
    def time(self) -> float:
        """The time the clock of the world shows now, in seconds since the epoch."""
        return self._world.time()

    @_operation
    @takes({"name": ("any text", ANY_TEXT)})
    def drawn(self, name: str) -> float:
        """The number that the seed of the world gives for a name, at least 0 and below 1: for the same name the same again."""
        return self._world.drawn(name)

    @_operation
    def executions(self, path: str | None = None, program: str | None = None, since: float | None = None,
                   caller: str | None = NOT_GIVEN, after: int = 0, before: int | None = None, limit: int = RECORDS,
                   latest_first: bool = False, failed: bool | None = None) -> list[dict[str, Any]]:
        """The records of executions in the order they began, or the latest first: those of the object at a
        path, of programs with a name, at a time or later, called by the object at the path `caller` or, with
        None, by no object, and with `failed` true only those that failed, with false only the others.
        What is left out leaves nothing out. There are at most `limit` and never more than 256;
        for those that follow, ask again with `after`, or with `before` if the latest are first, the number of the last.
        Each has the fields `number`, `cause`, `object`, `path`, `program`, `arguments`, `result`, `time` and `ended`, the
        time it ended, None while it goes on; of a long argument or result only the beginning is recorded. `failure` says why nothing the program did took
        effect, None if it did, and `failed_calls` which calls it made that failed: `{"path", "program", "reason", "number"}`. `failed_later` says why one that
        went on after it returned ended in failure, None if it did not; what it did until then took effect, and `failed` does not ask for that. What is
        part of the present change has no record yet."""
        asked: dict[str, Any] = {}
        if path is not None:
            asked["object"] = self._at(path)
        if caller is not NOT_GIVEN:
            asked["caller"] = None if caller is None else self._at(caller)
        if limit is None:
            raise Refused("a limit is a number of records")
        found = self._world._records(after, before=before, program=program, since=since, latest_first=latest_first, failed=failed,
                                     limit=min(limit, RECORDS), **({"object": None, "caller": NOT_GIVEN} | asked))
        return [execution.told() for execution in found]

    @_operation
    def path(self, path: str = NOT_GIVEN) -> str | None:
        """The path from the top level of what a path names, or of this object; None if there is nothing."""
        try:
            return self._world.path(self._execution.object if path is NOT_GIVEN else self._resolve(path))
        except NoSuchObject:
            return None

    @_operation
    def id(self, path: str = NOT_GIVEN) -> str | None:
        """The id of the object at a path, or of this one, by which `permissions` names it; None if there is none."""
        try:
            return self._at(path).id
        except NoSuchObject:
            return None

    @_operation
    def components(self, path: str = NOT_GIVEN) -> list[str]:
        """The names of the objects in the object at a path, or at the top level; without a path, in this one."""
        return [name for name, _ in self._world.components(self._execution.object if path is NOT_GIVEN else self._resolve(path))]

    @_operation
    def links(self, path: str = NOT_GIVEN) -> dict[str, str]:
        """The links that the object at a path, or this one, contains, by their names: the path of what each leads to. One that leads nowhere is left out."""
        return {name: self._world.path(leads_to) for name, leads_to in self._world.links(self._at(path))}

    @_operation
    def location(self) -> str:
        """The path from the top level of the current location of this object."""
        return self._world.path(self._world.location(self._execution.object))

    @_operation
    def adjacent_objects(self) -> list[str]:
        """The names of the objects that the current location of this object contains."""
        return [name for name, _ in self._world.adjacent_objects(self._execution.object)]

    @_operation
    def move(self, step: str) -> str:
        """Move this object by one step and return its current location. The step is the name of an adjacent
        object, where a link leads to what it points to, or `..` for the container of the current location;
        at the top level `..` stays there."""
        if self._world._move(self._execution.object, step):
            self._did("changed", self._execution.object, self._execution.path)
        return self._world.path(self._world.location(self._execution.object))

    @_operation
    def programs(self, path: str = NOT_GIVEN, *, parameters: bool = False) -> list[str] | dict[str, dict[str, Any] | None]:
        """The names of the programs of the object at a path, or of this one. With `parameters`, for each name what the program takes
        (`harness_agent.world.parameters`), or None if nothing says it."""
        return self._world.programs(self._at(path), parameters=parameters)


class NativeOwn(Own):
    """What a program is given that comes with the storage of its object: its execution can also go on after it returned."""

    __slots__ = ()

    @property
    def world(self) -> World:
        """The world as this execution finds it, to read there."""
        return self._world

    @_operation
    def go_on(self, value: Any = None) -> None:
        """This execution does not end when the program returns. After all that this change consists of has taken
        effect, and not at all if it takes none, the code outside is handed an `UnfinishedExecution` with this value,
        and by it does what is still to be done. A caller gets what the program returns, and does not wait for the end."""
        if self._execution.number in self._tree.unfinished:
            raise Refused("this execution goes on already")
        self._tree.unfinished[self._execution.number] = outgoing_text(value)


    @_operation
    def create_for_caller(self, name: str, content: dict[str, Any] | None = None) -> str:
        """Like `create`, for the object whose program called this one: that one has created the new object, and not this one."""
        return self._create(self._execution.object, name, content, self._execution.caller)

    @_operation
    def changed_outside(self, files: Iterable[tuple[str, bytes | None, bytes | None]]) -> int:
        """Keep what was changed in files while this execution goes on, but by no program: of each the path, and what was there before and after. Gives the `part` that this is (`FileChange`)."""
        left = [KEPT_BYTES, KEPT_BYTES]

        def held(data: bytes | None, side: int) -> Held | None:
            if data is None:
                return None
            fits = len(data) <= left[side]
            left[side] -= len(data) if fits else 0
            return Held(len(data), data if fits else None)

        number = self._execution.number
        part = max(self._world._own.last_part_of(number), 0) + 1
        self._world._keep_file_changes(number, part, [FileChange(path, held(before, 0), held(after, 1)) for path, before, after in files])
        return part


class SendingOwn(NativeOwn):
    """What a program is given that comes with its storage and belongs to the object external events enter at, or
    to one contained there: it can also send out of the world."""

    __slots__ = ()

    @_operation
    def send(self, value: Any) -> None:
        """Have a value sent out of the world after all that the event or startup caused has taken effect, and
        not at all if it takes none. What becomes of it comes back as an external event."""
        self._tree.outgoing.append(outgoing_text(value))


def _refused(name: str) -> Callable[..., Any]:
    @_operation
    @functools.wraps(getattr(SendingOwn, name))
    def refused(self: ReadingOwn, *_values: Any, **_named: Any) -> Any:
        self._tree.refused = True
        raise Refused(f"{name!r} is not for a program that is only to read")

    return refused


class ReadingOwn(SendingOwn):
    """What a program is given of which only what it gives is asked for (`World.given_by`)."""

    __slots__ = ()

    change, create, create_at_top_level, create_for_caller, remove = map(_refused, ("change", "create", "create_at_top_level", "create_for_caller", "remove"))
    wait, cancel_wait, move, go_on, send, changed_outside = map(_refused, ("wait", "cancel_wait", "move", "go_on", "send", "changed_outside"))


def native_own(world: World, obj: WorldObject) -> type[Own]:
    """What the native programs of an object are given."""
    return SendingOwn if world._sends(obj) else NativeOwn


def _step(name: str, *, changes: bool = True) -> Callable[..., Any]:
    """An operation of `Own`, done as a step of an execution that goes on."""
    @functools.wraps(getattr(SendingOwn, name))
    def step(self: UnfinishedExecution, *values: Any, **named: Any) -> Any:
        def do(me: Own) -> Any:
            if not hasattr(me, name):
                raise Refused(f"a program of this object cannot {name}")
            return getattr(me, name)(*values, **named)

        return self._world._step(self.number, do, changes=changes)

    return step


class UnfinishedExecution:
    """An execution that goes on after its program returned (`NativeOwn.go_on`), until `end`.

    It does what the program could do while it was executed, under the same rules: it reads and changes the object the
    program belongs to, and calls programs of others as that object. Each step is a change of its own. It has taken
    effect when it returns; other programs are executed, and events occur, between one step and the next. So what
    was read in one step may not hold in the next: to change a content according to what it holds, call a program of
    the object that does both, or `revise`.

    A step that is refused or fails raises a `WorldError` that says why. The world is as it was before the step, and the
    execution goes on. After `end`, and after the object is gone, every step is refused; such an execution can still
    be ended.

    It is bound neither to a thread nor to an opening of the world: after the world was closed and opened again,
    `World.unfinished` gives it anew, to go on with.
    """

    def __init__(self, world: World, record: Execution, value: Any, handed_over: bool) -> None:
        self._world = world
        self.record = record  # as it was when this was made
        self.value = value  # given to `go_on`, whole
        self.handed_over = handed_over  # whether an earlier hand-over was taken

    @property
    def number(self) -> int:
        """The number of the execution in the records."""
        return self.record.number

    @property
    def object(self) -> WorldObject:
        """The object the program belongs to."""
        return self.record.object

    @property
    def world(self) -> World:
        """The world as the code outside has it that opened it, to read there."""
        return self._world

    def revise(self, function: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Replace the content of the object by what a function makes of it, in one step: nothing comes between reading and changing
        it. The function does nothing else."""
        self.in_one_step(lambda me: me.change(function(me.content())))

    def in_one_step(self, function: Callable[[Own], Any]) -> Any:
        """What a function does as one step, however many operations that are. It is given what the program was given as `me`, for as long as it
        is executed; what it returns is the result."""
        return self._world._step(self.number, function, changes=True)

    def call_to_its_end(self, path: str, program: str, arguments: dict[str, Any] | None = None, *, stopped: Callable[[], Any] = lambda: False) -> Any:
        """The same as `call`, but if the execution of that program goes on after it returned (`NativeOwn.go_on`), this waits until it has ended, and gives the
        result it ended with, whole. The world is not held meanwhile. If it ended in failure this raises with the reason. If `stopped` says so before that, it raises."""
        return self._world._call_to_its_end(self.number, path, program, {} if arguments is None else arguments, stopped)

    def end(self, result: Any = NOT_GIVEN, *, failed: str | None = None) -> None:
        """The execution ends. A result takes the place, in the record, of what the program returned. With `failed`, the reason, it ends in failure: it did not do what it
        went on for. What it did until then holds."""
        self._world._end(self.number, result, failed)

    change, create, create_at_top_level, remove = map(_step, ("change", "create", "create_at_top_level", "remove"))
    move, wait, cancel_wait, call, send = map(_step, ("move", "wait", "cancel_wait", "call", "send"))
    content, time, executions, caller, path, id, components, location, adjacent_objects, programs, strength, received, signals, quota = (
        _step(name, changes=False) for name in ("content", "time", "executions", "caller", "path", "id", "components",
                                                "location", "adjacent_objects", "programs", "strength", "received", "signals", "quota"))

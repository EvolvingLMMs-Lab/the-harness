"""The Terminal: it has commands executed in the agent's work directory, and contains nothing.

A command is executed outside the world, and several can be at the same time. What the Terminal knows of each is a value
in its own content, `commands`: the `number` of the command, counted from 1, the `command`, the `seconds` it is given, the
`time` it was started, its `state`, and once that is `ENDED` or `FAILED` the `exit_code`, the `output`, as `left_out` how many
characters were left out of the middle of the output, and the `reason` why it was not executed to its end. Only the last
`KEPT` are there.

The files of the work directory are themselves objects of the top level. A command that reads or writes one does at that
moment what the programs of that object do, by way of the file system, and a file it makes is an object as soon as it is
there.

The programs `execute` and `read` are for every object. The Terminal sends out `EXECUTE`, with the content
`{"number": number, "command": text, "seconds": number}`. External events for it: `ENDED`, the command was executed to its
end, with the content `{"number": number, "exit_code": number, "output": text}`; and `FAILED`, it was not executed or it was
stopped, as when its seconds were over, with `{"number": number, "reason": text}` and the `output` if there is some. In all of
them `object` is the Terminal. What `receive` gives also has the number, as `command`.
"""

from __future__ import annotations

from typing import Any

from harness_agent.app.component import ANYONE, Component, having, native, only, takes
from harness_agent.app.exchange import exchanged

NAME = "terminal"
EXECUTE = "execute"
ENDED = "ended"
FAILED = "failed"

# The state of a command, besides `ENDED` and `FAILED`.
STARTED = "started"

SECONDS = 120  # for a command, if the caller does not say
SECONDS_AT_MOST = 600
KEPT = 50  # commands
OUTPUT = 30_000  # characters of an output that are kept
COMMAND = 30_000  # characters of a command at most: it is kept whole
READ = 20  # commands at once, if the reader does not say


def _terminal(app: str) -> dict[str, Any]:
    return {"last": 0, "commands": []} | having(
        execute=(native("terminal.execute"), ANYONE), read=(native("terminal.read"), ANYONE),
        receive=(native("terminal.receive"), only(app)))


@takes({"command": "text"}, {"seconds": f"how long it may take, up to {SECONDS_AT_MOST}; {SECONDS} if not given"})
def _execute(me: Any, arguments: dict[str, Any]) -> int:
    """Execute a `command`, for at most so many `seconds`. Gives its number, by which `read` tells what became of it."""
    _check(arguments, "command", "seconds")
    command, seconds = arguments["command"], arguments.get("seconds", SECONDS)
    if not isinstance(command, str) or not command.strip() or len(command) > COMMAND:
        raise ValueError(f"the command is text, not empty, and of at most {COMMAND} characters")
    if type(seconds) not in (int, float) or not 0 < seconds <= SECONDS_AT_MOST:
        raise ValueError(f"the seconds are a number up to {SECONDS_AT_MOST}")
    own = me.content()
    number, commands = own["last"] + 1, own["commands"]
    if len(commands) >= KEPT:  # one that is not over is kept for what will become of it, unless there are no others
        oldest = next((one for one in commands if one["state"] != STARTED), commands[0])
        commands = [one for one in commands if one is not oldest]
    started = {"number": number, "command": command, "seconds": seconds, "time": me.time(), "state": STARTED}
    me.change(own | {"last": number, "commands": [*commands, started]})
    me.send(exchanged(NAME, EXECUTE, content={"number": number, "command": command, "seconds": seconds}, object=me.path()))
    return number


@takes(optional={
    "number": "of one command, to read all of it with its output; without it the last commands are listed",
    "before": "of the list: only commands with a lower number than this",
    "limit": f"of the list: how many at most, up to {KEPT}; {READ} if not given"})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Everything that is known of the command with a `number`. Without one the last `commands`, the earliest of them first
    and without their output: at most `limit`, and only those with a lower number than `before`. `before` in the result is
    what to give for those that precede, None if there are no more."""
    commands = me.content()["commands"]
    if "number" in arguments:
        _check(arguments, "number")
        return commands[_place(commands, arguments["number"])]
    _check(arguments, "before", "limit")
    before, limit = arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= KEPT:
        raise ValueError(f"the limit is a number from 1 to {KEPT}")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a command")
    asked = [one for one in commands if before is None or one["number"] < before]
    found = [{name: value for name, value in one.items() if name != "output"} for one in asked[-limit:]]
    return {"commands": found, "before": found[0]["number"] if len(asked) > limit else None}


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """Take what an external event brought: write down what became of a command."""
    kind, content = value["kind"], value["content"]
    if kind not in (ENDED, FAILED):
        raise ValueError(f"nothing of the kind {kind!r} happens to the Terminal")
    if me.path(value["object"]) != me.path():
        raise ValueError(f"{value['object']!r} is not the Terminal")
    own = me.content()
    commands = own["commands"]
    place = _place(commands, content["number"])
    if commands[place]["state"] != STARTED:
        raise ValueError(f"the command is not being executed: it is {commands[place]['state']}")
    code, output, reason = None, content.get("output", ""), None
    if kind == ENDED:
        code, output = content["exit_code"], content["output"]
        if type(code) is not int:
            raise ValueError("the exit code is a number")
    else:
        reason = content["reason"]
        if not isinstance(reason, str) or not reason:
            raise ValueError("the reason is text and not empty")
        reason, _ = _shortened(reason)
    if not isinstance(output, str):
        raise ValueError("the output is text")
    output, left_out = _shortened(output)
    commands[place] |= {"state": kind, "exit_code": code, "output": output, "left_out": left_out, "reason": reason}
    me.change(own | {"commands": commands})
    return {"kind": kind, "object": me.path(), "command": content["number"]}


def _place(commands: list[dict[str, Any]], number: Any) -> int:
    for place, one in enumerate(commands):
        if type(number) is int and one["number"] == number:
            return place
    raise ValueError(f"the Terminal has no command {number!r}, or no longer")


def _check(given: dict[str, Any], *known: str) -> None:
    if unknown := set(given) - set(known):
        raise ValueError(f"not among {', '.join(known)}: {', '.join(sorted(unknown))}")


def _shortened(output: str) -> tuple[str, int]:
    """The beginning and the end of an output that is too long, with a line between them that says so."""
    left_out = len(output) - OUTPUT
    if left_out <= 0:
        return output, 0
    half = OUTPUT // 2
    return f"{output[:half]}\n[{left_out} characters left out]\n{output[-half:]}", left_out


TERMINAL = Component(NAME, _terminal, "receive", {
    "terminal.execute": _execute,
    "terminal.read": _read,
    "terminal.receive": _receive,
})

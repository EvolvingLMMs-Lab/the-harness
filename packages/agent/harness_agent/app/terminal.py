"""The Terminal: it executes commands in the agent's work directory, and contains nothing.

The files of the work directory are themselves objects of the top level. A command that reads or writes one does what the
programs of that object do, by way of the file system, and a file it makes is an object as soon as it is there. The
record of an execution of `execute` has the command and what became of it.

The program is for every object. How a command is executed is given by the code that opens the world (`natives_with`);
this file has no way to do it. No external event is for the Terminal, and it sends out nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from harness_agent.app.component import ANYONE, Component, having, native
from harness_agent.world.backends import Native

NAME = "terminal"

SECONDS = 120  # for a command, if the caller does not say
SECONDS_AT_MOST = 600
OUTPUT = 30_000  # characters of the output that are given

Run = Callable[[str, str, float], tuple[int | None, str]]


def natives_with(run: Run | None = None, directory: Path | str | None = None) -> dict[str, Native]:
    """The native program of the Terminal, for `ObjectStore(file, natives() | natives_with(...))`.

    `run(command, directory, seconds)` executes a command in a directory and gives its exit code and its output; the
    code is None if it was not over after so many seconds and was ended. It raises what went wrong if the command could
    not be executed. `directory` is the work directory whose files are objects of this world. Without both the program
    fails. The world is held until the command is over.
    """
    return {"terminal.execute": partial(_execute, run, directory)}


def _terminal(_app: str) -> dict[str, Any]:
    return having(execute=(native("terminal.execute"), ANYONE))


def _execute(run: Run | None, directory: Path | str | None, me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute a `command`, for at most so many `seconds`. Gives the `exit_code`, the `output`, and as `left_out` how many
    characters were left out of its middle; if the command was not executed to its end, the code is None and `failed`
    says why, otherwise `failed` is None."""
    if unknown := set(arguments) - {"command", "seconds"}:
        raise ValueError(f"a command is not executed with {', '.join(sorted(unknown))}")
    command, seconds = arguments["command"], arguments.get("seconds", SECONDS)
    if not isinstance(command, str) or not command.strip():
        raise ValueError("the command is text and not empty")
    if type(seconds) not in (int, float) or not 0 < seconds <= SECONDS_AT_MOST:
        raise ValueError(f"the seconds are a number up to {SECONDS_AT_MOST}")
    if run is None or directory is None:
        raise ValueError("this Terminal was given nothing to execute commands with")
    try:
        code, output = run(command, str(directory), seconds)
        failed = f"timed out after {seconds} seconds" if code is None else None
    except Exception as err:  # it may have done something: that it was tried stays on record
        code, output, failed = None, "", str(err) or type(err).__name__
    output, left_out = _shortened(output)
    return {"exit_code": code, "output": output, "left_out": left_out, "failed": failed}


def _shortened(output: str) -> tuple[str, int]:
    """The beginning and the end of an output that is too long, with a line between them that says so."""
    left_out = len(output) - OUTPUT
    if left_out <= 0:
        return output, 0
    half = OUTPUT // 2
    return f"{output[:half]}\n[{left_out} characters left out]\n{output[-half:]}", left_out


# `receive` names no program it has, so every external event for the Terminal is refused.
TERMINAL = Component(NAME, _terminal, "receive", natives_with())

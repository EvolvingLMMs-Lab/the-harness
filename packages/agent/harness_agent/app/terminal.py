"""The Terminal: it has commands executed in the agent's work directory, and it contains the workspaces.

A workspace stands for a folder of this computer or of another machine that a participant connected. It is `/App/terminal/<place>`
(`workspace_name`), so there is one for each place, and its name says where it is. What is in the folder also changes otherwise, so it is
outside the world and no object; the workspace holds what is known of it: its `place`, `{"folder": path}` or `{"ssh": {"target": text,
"folder": path}}` with a `port` if one is given; its `title`; who connected it, `creator`, and the `time`; its `state`, `CONNECTED` or
`DISCONNECTED`, and `since` when; the `system` and the `shell` that commands are executed by there; and the `instructions` that the place has for
those who work in it, None if it has none, with the time they were read, `instructions_time`. One that is disconnected stays, and is the same one
when its place is connected again.

A command is executed outside the world, and several can be at the same time. What the Terminal, or a workspace, knows of each is a value
in its own content, `commands`: the `number` of the command, counted from 1, the `command`, the `seconds` it is given, the
`time` it was started, its `state`, and once that is `ENDED` or `FAILED` the `exit_code`, the `output`, as `left_out` how many
characters were left out of the middle of the output, and the `reason` why it was not executed to its end. Of those that are over
only as many are there as make `KEPT_COMMANDS` with the others. One that is not over stays, however many there are.

A model that executes in the world as an external agent has tools of its own. What it did with these outside the world, or is not known what it was, is written
down here among the `commands` by the program `NOTE`: with `by`, `BY_MODEL`, as no command that the Terminal had executed, with the `kind` and the `paths` that the
agent gave, and with the exit code if it said one, else None. No event is sent for it and nobody is told. It is written in the workspace of a folder if it was about what is there. Only
a wake of the Agent calls that program, and no model.

The files of the work directory are themselves objects of the top level. A command that reads or writes one does at that
moment what the programs of that object do, by way of the file system, and a file it makes is an object as soon as it is
there. What is in the folder of a workspace is not in the world.

The program `read` of the Terminal and of a workspace is for every object. `execute` is for the Agent, until a participant whose consent counts has it
ask first (`consent`): then it is for none, and `request`,
which every object may call with the same arguments, writes the command down, and when such a participant allows that one, the
Terminal or the workspace has it executed itself. CHOICE, REPLACEABLE: which of the two it is at first. The consent that counts is at first, for a workspace, that of who connected it. Where a command is
executed is `where` of its request, `{"here": whether that is this computer, "folder": path or None for the work directory}`, with the `machine` and
the `port` it is reached by, if it is.

`execute` of either sends out `EXECUTE`, with the content
`{"number": number, "command": text, "seconds": number}`, a workspace also with its `place`; `object` is whichever of them sends it.
External events for it: `ENDED`, the command was executed to its end, with the content `{"number": number, "exit_code": number, "output": text}`;
and `FAILED`, it was not executed or it was stopped, as when its seconds were over, with `{"number": number, "reason": text}` and the `output` if
there is some. What `receive` gives also has the number, as `command`, and what `read` takes to give this command.

Events about a workspace: `CONNECT`, a participant connected a place, with the content `{"place", "title", "system", "shell", "instructions"}`; and
`DISCONNECT`, a participant disconnected the workspace that is the `object`. No program does either for an object of the world.
`REVERT`, a participant took back what was changed in a file of the work directory, which is the `object`, with the content `{"files": [{"object": path, "data": bytes
or None}, ...]}`: what each file is to hold again, or None if it is not to be there. The Terminal calls the programs of these files and of the directories they are in; it
does so for a participant whose consent counts for it, and for all of the files or for none. CHOICE, REPLACEABLE: that it is the Terminal which takes this event.
`INSTRUCTIONS`, with `{"text": text or None}`: the instructions were read again. `KEPT` has a workspace of an earlier world, with its fields as they
were, or without a `place` the commands of the Terminal itself. These two and what became of a command no participant can bring about. What changes nothing, and `INSTRUCTIONS`, is told to nobody.
"""

from __future__ import annotations

import re
from typing import Any

from harness_agent.app.component import ANYONE, Component, having, mine, native, only, takes
from harness_agent.app.consent import (AGENT, ASK, ASK_NO_MORE, PERMIT, RENEWED, answer, ask_no_more, asking, by_a_wake, closed, consented, counts, for_the_agent,
                                       permitting, renew, requested, requesting)
from harness_agent.app.exchange import exchanged, participant_name

NAME = "terminal"
PATH = f"/App/{NAME}"
EXECUTE = "execute"
ENDED = "ended"
FAILED = "failed"
CONNECT = "connect"
DISCONNECT = "disconnect"
REVERT = "revert"
INSTRUCTIONS = "instructions"
KEPT = "kept"
NOTE = "model_did"  # the program that writes down what a model did by itself
BY_MODEL = "the model itself"
OF_A_WAKE = (NOTE, ASK, ASK_NO_MORE)  # programs that are called for a wake, and that its model does not ask for

# The state of a command, besides `ENDED` and `FAILED`.
STARTED = "started"
# The states of a workspace.
CONNECTED = "connected"
DISCONNECTED = "disconnected"

SECONDS = 120  # for a command, if the caller does not say
SECONDS_AT_MOST = 600
KEPT_COMMANDS = 50
OUTPUT = 30_000  # characters of an output that are kept
OPEN = ("execute", "read")  # participants decide who may call these of the Terminal
OPEN_THERE = (*OPEN, "describe")  # of a workspace
COMMAND = 30_000  # characters of a command at most: it is kept whole
READ = 20  # commands at once, if the reader does not say

KNOWN = ("place", "title", "creator", "time", "state", "since", "system", "shell")  # of a workspace, besides what is in it
HELD = (*KNOWN, "instructions", "instructions_time", "last", "commands")
WORKSPACE = f"{NAME}.workspace"


def workspace_name(place: Any) -> str:
    """The name of the workspace for a place: `C:/papers`, `/home/ada` or `ssh://ada@host:22/home/ada`, with `%` and `/` written as `%25`
    and `%2F`. Two places never have the same one."""
    machine = place.get("ssh") if isinstance(place, dict) else None
    where = place if machine is None else machine
    allowed = {"folder"} if machine is None else {"target", "port", "folder"}
    if not isinstance(where, dict) or len(place) != 1 or not {"folder"} <= set(where) <= allowed or machine is not None and "target" not in where \
            or not all(type(value) is (int if name == "port" else str) and value for name, value in where.items()):
        raise ValueError(f"a place is a folder, or a machine and a folder there, not {place!r}")
    name = where["folder"]
    if re.match(r"[A-Za-z]:[\\/]|\\\\", name):
        name = name.replace("\\", "/")
    elif not name.startswith("/"):
        raise ValueError(f"the folder of a workspace is named from the root, not {name!r}")
    if machine is not None:
        if "/" in machine["target"]:
            raise ValueError(f"{machine['target']!r} is no machine")
        port = f":{machine['port']}" if "port" in machine else ""
        name = f"ssh://{machine['target']}{port}{'' if name.startswith('/') else '/'}{name}"
    return name.replace("%", "%25").replace("/", "%2F")


def _terminal(app: str) -> dict[str, Any]:
    return requested({"last": 0, "commands": []} | having(
        execute=(native("terminal.execute"), closed(app)), **{NOTE: (native(f"terminal.{NOTE}"), ANYONE)}, read=(native("terminal.read"), ANYONE),
        receive=(native("terminal.receive"), only(app))), NAME, app)


def _workspace(fields: dict[str, Any], terminal: str, agent: str, consenting: list[dict[str, str]]) -> dict[str, Any]:
    return consented(requested(having(
        execute=(native("terminal.workspace.execute"), for_the_agent(terminal, agent)), **{NOTE: (native(f"{WORKSPACE}.{NOTE}"), ANYONE)}, read=(native("terminal.workspace.read"), ANYONE),
        describe=(native("terminal.workspace.describe"), ANYONE), receive=(native("terminal.workspace.receive"), only(terminal))),
        WORKSPACE, terminal), WORKSPACE, terminal, consenting) | fields


# Programs that the Terminal and a workspace have.


@takes({"command": "text"}, {"seconds": f"how long it may take, up to {SECONDS_AT_MOST}; {SECONDS} if not given"})
def _execute(me: Any, arguments: dict[str, Any]) -> int:
    """Execute a `command`, for at most so many `seconds`. Gives its number, by which `read` tells what became of it."""
    command, seconds = _asked(arguments)
    own = me.content()
    if own.get("state") == DISCONNECTED:
        raise ValueError(f"the workspace {me.path()!r} is disconnected")
    number = _written(me, own, {"command": command, "seconds": seconds, "state": STARTED})
    where = {"place": own["place"]} if "place" in own else {}
    me.send(exchanged(NAME, EXECUTE, content={"number": number, "command": command, "seconds": seconds} | where, object=me.path()))
    return number


def _written(me: Any, own: dict[str, Any], command: dict[str, Any]) -> int:
    """Write down one more command. Gives its number."""
    number, commands = own["last"] + 1, own["commands"]
    over = [one["number"] for one in commands if one["state"] != STARTED][:max(0, len(commands) + 1 - KEPT_COMMANDS)]
    me.change(own | {"last": number, "commands": [*(one for one in commands if one["number"] not in over), {"number": number, "time": me.time()} | command]})
    return number


@takes({"command": "what a model did by a tool of its own. A wake itself calls this, and its model cannot", "kind": "of tool", "paths": "a list of those it was about",
        "output": "what that gave, as text"}, {"exit_code": "with which a command ended, if that is known"})
def _note(me: Any, arguments: dict[str, Any]) -> int:
    """The program `NOTE`: the `command`, or what the agent calls what it did, with the `kind`, the `paths`, the `output` and the `exit_code`."""
    by_a_wake(me)
    _check(arguments, "command", "kind", "paths", "output", "exit_code")
    output, left_out = _shortened(arguments["output"])
    return _written(me, me.content(), {"command": arguments["command"][:COMMAND], "state": ENDED, "by": BY_MODEL, "kind": arguments["kind"], "paths": arguments["paths"],
                                       "exit_code": arguments.get("exit_code"), "output": output, "left_out": left_out, "reason": None})


def _asked(arguments: dict[str, Any]) -> tuple[str, float]:
    """The command and the seconds, if they are such."""
    _check(arguments, "command", "seconds")
    command, seconds = arguments["command"], arguments.get("seconds", SECONDS)
    if not isinstance(command, str) or not command.strip() or len(command) > COMMAND:
        raise ValueError(f"the command is text, not empty, and of at most {COMMAND} characters")
    if type(seconds) not in (int, float) or not 0 < seconds <= SECONDS_AT_MOST:
        raise ValueError(f"the seconds are a number up to {SECONDS_AT_MOST}")
    return command, seconds


def where_of(own: dict[str, Any]) -> dict[str, Any]:
    """Where the commands of an object with this content are executed."""
    place = own.get("place", {"folder": None})
    if (machine := place.get("ssh")) is None:
        return {"here": True, "folder": place["folder"]}
    return {"here": own.get("here", False), "folder": machine["folder"], "machine": machine["target"]} | {
        name: machine[name] for name in ("port",) if name in machine}


_request = requesting("execute", _execute, _asked, where_of)
_ask = asking(where_of)

COMMANDS = {
    "number": "of one command, to read all of it with its output; without it the last commands are listed",
    "before": "of the list: only commands with a lower number than this",
    "limit": f"of the list: how many at most, up to {KEPT_COMMANDS}; {READ} if not given",
    "request": "the number of a request, to read what became of it"}


def _commands(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Everything that is known of the command with a `number`. Without one the last `commands`, the earliest of them first
    and without their output: at most `limit`, and only those with a lower number than `before`. `before` in the result is
    what to give for those that precede, None if there are no more. If there were requests, the last of them are listed too, at most as many, and
    with the number of one as `request` it is everything that is known of that."""
    own = me.content()
    commands, requests = own["commands"], own.get("requests", [])
    if "request" in arguments:
        _check(arguments, "request")
        return next((one for one in requests if one["number"] == arguments["request"]), None) or _no(me, "request", arguments["request"])
    if "number" in arguments:
        _check(arguments, "number")
        return commands[_place_of(me, commands, arguments["number"])]
    _check(arguments, "before", "limit")
    before, limit = arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= KEPT_COMMANDS:
        raise ValueError(f"the limit is a number from 1 to {KEPT_COMMANDS}")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a command")
    asked = [one for one in commands if before is None or one["number"] < before]
    found = [{name: value for name, value in one.items() if name != "output"} for one in asked[-limit:]]
    return {"commands": found, "before": found[0]["number"] if len(asked) > limit else None} | (
        {"requests": requests[-limit:]} if requests and before is None else {})


def _became(me: Any, kind: str, content: dict[str, Any]) -> dict[str, Any]:
    """Write down what became of a command."""
    own = me.content()
    commands = own["commands"]
    place = _place_of(me, commands, content["number"])
    if commands[place]["state"] != STARTED:
        raise ValueError(f"the command is not being executed: it is {commands[place]['state']}")
    code, output, reason = None, content.get("output", ""), None
    if kind == ENDED:
        code, output = content["exit_code"], content["output"]
        if type(code) is not int:
            raise ValueError("the exit code is a number")
    else:
        reason, _ = _shortened(_text(content, "reason"))
    if not isinstance(output, str):
        raise ValueError("the output is text")
    output, left_out = _shortened(output)
    commands[place] |= {"state": kind, "exit_code": code, "output": output, "left_out": left_out, "reason": reason}
    me.change(own | {"commands": commands})
    return {"kind": kind, "object": me.path(), "command": content["number"], "read": {"number": content["number"]}}


# Programs of the Terminal.


@takes(optional=COMMANDS)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """As `_commands`, of the commands in the work directory. A list also has the `workspaces`, each as its program `describe` gives it, with its
    path as `workspace`."""
    found = _commands(me, arguments)
    if "commands" not in found:
        return found
    return found | {"workspaces": [{"workspace": mine(me, name)} | me.call(mine(me, name), "describe") for name in me.components()]}


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Take what an external event brought. Gives its kind and the Terminal or the workspace; None if nothing changed that others are told."""
    kind, content = value["kind"], value["content"]
    if kind == CONNECT:
        return _connect(me, value["participant"], content)
    if kind == REVERT:
        return _revert(me, value)
    if kind not in (ENDED, FAILED, DISCONNECT, INSTRUCTIONS, KEPT):
        raise ValueError(f"nothing of the kind {kind!r} happens to the Terminal")
    if kind == DISCONNECT:
        participant_name(value["participant"])  # it is one
    elif value["participant"] is not None:
        raise ValueError(f"no participant brings about what is {kind!r}")
    if kind == KEPT and "place" not in content:
        me.change(me.content() | {name: content[name] for name in ("last", "commands")})
        return None
    if kind == KEPT:
        name = workspace_name(content["place"])
        me.create(name, _workspace({field: content[field] for field in (*HELD, "here") if field in content}, me.id(), me.id(AGENT), [content["creator"]]))
        return {"kind": kind, "object": mine(me, name)}
    path = me.given_path(value["object"])
    if path == me.path() and kind in (ENDED, FAILED):
        return _became(me, kind, content)
    if path is None or not path.startswith(me.path() + "/"):
        raise ValueError(f"the Terminal contains no {value['object']!r}")
    return me.call(path, "receive", {"kind": kind, "content": content})


def _revert(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    counts(me, me.content(), value["participant"])
    files = value["content"]["files"]
    for one in files:
        _hold(me, one["object"], one["data"])
    return {"kind": REVERT, "object": me.given_path(value["object"]), "files": [one["object"] for one in files]}


def _hold(me: Any, path: str, data: bytes | None) -> None:
    """Have the file at a path hold this, or have it removed: by its own program, or if it is not there by that of the directory it is to be in."""
    there = (found := me.given_path(path)) is not None
    path = found or path
    first, *steps = path.removeprefix("/").split("/")
    if f"/{first}" in (AGENT, me.path(mine(me, ".."))):
        raise ValueError(f"{path!r} is no file of the work directory")
    if data is None:
        if there:
            me.call(path, "remove")
    elif there:
        me.call(path, "write", {"data": data})
    else:
        directory = ""
        for name in (first, *steps):
            made = f"{directory}/{name}"
            if me.path(made) is None:
                content = {"data": data} if made == path else {}
                if directory:
                    me.call(directory, "create", {"name": name} | content)
                else:
                    me.create_at_top_level(name, content, directory=not content)
            directory = made


def _connect(me: Any, participant: Any, content: dict[str, Any]) -> dict[str, Any] | None:
    participant_name(participant)  # it is one
    name = workspace_name(content["place"])
    if me.path(mine(me, name)) is not None:
        return me.call(mine(me, name), "receive", {"kind": CONNECT, "content": content})
    now = me.time()
    me.create(name, _workspace({"place": content["place"], "creator": participant, "time": now, "since": now, "last": 0, "commands": []}
                               | _of_place(content, now), me.id(), me.id(AGENT), [participant]))
    return {"kind": CONNECT, "object": mine(me, name)}


def _of_place(content: dict[str, Any], now: float) -> dict[str, Any]:
    """What is known of a place that is connected now."""
    here = content.get("here", "folder" in content["place"])
    if type(here) is not bool:
        raise ValueError("a place is on this computer or is not")
    return {name: _text(content, name) for name in ("title", "system", "shell")} | {"state": CONNECTED, "here": here} | _instructions(
        content["instructions"], now)


def _instructions(text: Any, now: float) -> dict[str, Any]:
    if text is not None and (not isinstance(text, str) or not text):
        raise ValueError("the instructions are text and not empty, or None")
    return {"instructions": text, "instructions_time": now}


# Programs of a workspace.


@takes()
def _describe(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """Which place it is, its title, who connected it and when, its state and since when, the system and the shell there."""
    own = me.content()
    return {name: own[name] for name in KNOWN}


@takes(optional=COMMANDS)
def _read_workspace(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """As `_commands`, of the commands that were executed in this workspace. A list also has what `_describe` gives and, if the place has any, its
    `instructions` and the time they were read."""
    found = _commands(me, arguments)
    if "commands" not in found:
        return found
    own = me.content()
    told = {} if own["instructions"] is None else {name: own[name] for name in ("instructions", "instructions_time")}
    return _describe(me, {}) | told | found


def _receive_from_terminal(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """Write down what the Terminal hands on. Gives what others are told, None if that is nothing."""
    kind, content, own, now = arguments["kind"], arguments["content"], me.content(), me.time()
    if kind in (ENDED, FAILED):
        return _became(me, kind, content)
    if kind == RENEWED:
        renew(me, _workspace({}, me.id(mine(me, "..")), me.id(AGENT), [own["creator"]]), OPEN_THERE)
        me.change({"here": content["here"]} | me.content())
        return None
    if kind == INSTRUCTIONS:
        me.change(own | _instructions(content["text"], now))
        return None
    if kind == CONNECT:
        new = own | _of_place(content, now)
    else:
        new = own | {"state": DISCONNECTED}
    changed = new["state"] != own["state"]
    me.change(new | ({"since": now} if changed else {}))
    return {"kind": kind, "object": me.path()} if changed else None


def _renewed(me: Any, content: dict[str, Any]) -> None:
    """The workspaces of a Terminal of an earlier version, too, get what one has now."""
    for name in me.components():
        me.call(mine(me, name), "receive", {"kind": RENEWED, "content": {"here": name in content.get("here", ())}})


# What was given.


def _place_of(me: Any, commands: list[dict[str, Any]], number: Any) -> int:
    for place, one in enumerate(commands):
        if type(number) is int and one["number"] == number:
            return place
    _no(me, "command", number)


def _no(me: Any, what: str, number: Any) -> None:
    raise ValueError(f"{me.path()!r} has no {what} {number!r}, or no longer")


def _text(given: dict[str, Any], name: str) -> str:
    if not isinstance(given[name], str) or not given[name]:
        raise ValueError(f"the {name} is text and not empty")
    return given[name]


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
    "terminal.request": _request,
    "terminal.consent": answer,
    f"terminal.{NOTE}": _note,
    f"terminal.{ASK}": _ask,
    f"terminal.{ASK_NO_MORE}": ask_no_more,
    "terminal.read": _read,
    "terminal.receive": _receive,
    "terminal.workspace.execute": _execute,
    "terminal.workspace.request": _request,
    "terminal.workspace.consent": answer,
    f"{WORKSPACE}.{NOTE}": _note,
    f"{WORKSPACE}.{ASK}": _ask,
    f"{WORKSPACE}.{ASK_NO_MORE}": ask_no_more,
    f"{WORKSPACE}.{PERMIT}": permitting(OPEN_THERE),
    "terminal.workspace.read": _read_workspace,
    "terminal.workspace.describe": _describe,
    "terminal.workspace.receive": _receive_from_terminal,
}, open=OPEN, renewed=_renewed, brought_in=("terminal.workspace.read",), at_first=("execute",))

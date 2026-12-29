"""What an external agent does in a wake by tools of its own, and the permissions it asks for.

It is the model of the world, and its tools are inside of what executes: nothing keeps it from using them. It works in the work directory, whose files are
objects of the world, so a file that it writes there is an object that changed. What it does elsewhere, or is not known where, is no part of the world,
and is written down by the Terminal, or by the workspace of the folder it is in (`terminal.NOTE`). What it did is taken as the agent says that it is over
(`session/update` of the Agent Client Protocol); what it does not say, or says that it failed, is not looked for. But a command that ended with an exit code was
executed, whether the agent calls that failed or not.

A permission that it asks for is answered as commands are in the place it is about: where the Agent may have commands executed, by the option that allows it this
once; else by a participant whose consent counts there, who chooses one of the options that the agent gave.

CHOICE, REPLACEABLE: which kinds of tools change something, and that a file of the work directory counts as changed if it was written after the wake began, or
if what is gone or moved left the directory it was in changed since."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from harness_agent.agent.executions import Calling
from harness_agent.app.consent import ALLOWED, ASK, ASK_NO_MORE, CANCELLED, REFUSED, UNANSWERED, WAITING
from harness_agent.app.terminal import CONNECTED, EXECUTE, PATH as TERMINAL
from harness_agent.world import Refused, WorldError
from harness_agent.world.programs import allows

# The kinds of tools as the protocol names them (agentclientprotocol.com/protocol/tool-calls); any other is `execute` or `other`.
CHANGING_NOTHING = ("read", "search", "fetch", "think", "switch_mode")
CHANGING_FILES = ("edit", "delete", "move")
LOOK = 0.1  # seconds from one look to the next whether a request was answered


class OwnTools:
    """Those of one wake. `call` is what the `Ask` was given, `folder` the work directory. Made before the agent is started."""

    def __init__(self, call: Calling, folder: Path) -> None:
        self._call, self._folder, self._began = call, Path(os.path.realpath(folder)), time.time_ns()
        self._not_permitted: set[Any] = set()  # the ids of the tool calls that are recorded as failed already

    def did(self, told: Mapping[str, Any]) -> None:
        """One is over."""
        if told["id"] in self._not_permitted and "failed" in told:
            return
        outcome = {"failed": told["failed"]} if "failed" in told else {"result": told["output"]}
        if "failed" in told and "exit_code" not in told:
            self._call.did(_entry(told, **outcome))
            return
        changed_by, notes = [], []
        if told["kind"] not in CHANGING_NOTHING:
            left = []
            for path in told["paths"]:
                found = self._changed(path, told["kind"]) if told["kind"] in CHANGING_FILES else None
                (left if found is None else changed_by).append(path if found is None else found)
            note = {"command": _command(told), "kind": told["kind"], "output": told["output"]} | ({"exit_code": told["exit_code"]} if "exit_code" in told else {})
            places: dict[str, list[str]] = {}
            for path in left:
                places.setdefault(self._place(path), []).append(path)
            notes = [(place, note | {"paths": paths}) for place, paths in places.items()] or ([] if changed_by else [(TERMINAL, note | {"paths": []})])
        self._call.did(_entry(told, **outcome), changed_by=changed_by, notes=notes, files=[_file_change(one) for one in told.get("changes", ())])

    def permit(self, told: Mapping[str, Any], options: Sequence[Mapping[str, str]], seconds: float) -> str | None:
        """Which of the `options` is chosen for one that it asks for, None if nobody has answered in so many `seconds`. Raises if the wake is to stop before."""
        call, world = self._call, self._call.world
        place = next((found for path in told["paths"] if (found := self._place(path)) != TERMINAL), TERMINAL)
        obj = world.resolve(place)
        once = next((one["optionId"] for one in options if one["kind"] == "allow_once"), None)
        if once is not None and allows(world.content(obj)["permissions"], world.resolve("/Agent"), obj, EXECUTE):
            return once
        number = call.step(place, ASK, {"command": _command(told), "kind": told["kind"], "paths": told["paths"], "options": [dict(one) for one in options]})
        until = time.monotonic() + seconds
        while (asked := self._request(place, number))["state"] == WAITING:
            if why := call.to_stop():
                call.step(place, ASK_NO_MORE, {"request": number, "state": CANCELLED})
                raise Refused(f"the wake is to stop: {why}")
            if time.monotonic() >= until:
                call.step(place, ASK_NO_MORE, {"request": number, "state": UNANSWERED})
            else:
                time.sleep(LOOK)
        if asked["state"] == CANCELLED:
            raise Refused("the request is cancelled")
        if asked["state"] != ALLOWED:
            self._not_permitted.add(told["id"])
            why = "a participant refused the permission" if asked["state"] == REFUSED else f"nobody answered in {seconds:g} seconds whether it is permitted; nobody refused it"
            call.did(_entry(told, failed=why))
        return asked.get("option")

    def _request(self, place: str, number: int) -> dict[str, Any]:
        world = self._call.world
        return next(one for one in world.content(world.resolve(place))["requests"] if one["number"] == number)

    def _changed(self, path: str, kind: str) -> dict[str, Any] | None:
        """What changed if a file of the work directory was changed, as a call of the program of that file has it in the record. None if it is no such file, or did not
        change."""
        file = self._real(path)
        if file == self._folder or not file.is_relative_to(self._folder):
            return None
        name = f"/{file.relative_to(self._folder).as_posix()}"
        try:
            there = file.stat()
        except OSError:
            return {"path": name, "program": "remove", "removed": [name]} if self._changed_in(file.parent) else None
        try:
            if self._call.world.resolve(name).backend != "workspace":
                return None
        except WorldError:
            return None
        if there.st_mtime_ns < self._began and not (kind == "move" and self._changed_in(file.parent)):  # what is moved keeps the time it was written
            return None
        return {"path": name, "program": "write", "changed": [name]}

    def _changed_in(self, directory: Path) -> bool:
        """Whether something came into a directory or left it since the wake began. One that is gone itself left another."""
        while not directory.exists() and directory != self._folder:
            directory = directory.parent
        return directory.stat().st_mtime_ns >= self._began

    def _place(self, path: str) -> str:
        """Which object stands for where a path is: the workspace of the folder it is in, the innermost if there are several, or the Terminal."""
        world, file, found = self._call.world, self._real(path), []
        for name, workspace in world.components(world.resolve(TERMINAL)):
            own = world.content(workspace)
            if "folder" in own["place"] and own["state"] == CONNECTED and file.is_relative_to(folder := Path(os.path.realpath(own["place"]["folder"]))):
                found.append((len(folder.parts), f"{TERMINAL}/{name}"))
        return max(found)[1] if found else TERMINAL

    def _real(self, path: str) -> Path:
        return Path(os.path.realpath(self._folder / path))


def _entry(told: Mapping[str, Any], **outcome: str) -> dict[str, Any]:
    """What is recorded of it, the longest at the end."""
    return {"own_tool": told["kind"], "title": told["title"], "paths": told["paths"]} | outcome | (
        {} if told["input"] is None else {"input": _plain(told["input"])})


def _file_change(said: Mapping[str, Any]) -> tuple[str, bytes | None, bytes | None]:
    before, after = (None if text is None else text.encode("utf-8", "replace") for text in (said["before"], said["after"]))
    return said["path"], before, after


def _command(told: Mapping[str, Any]) -> str:
    """What it had executed, if it says so, or else what it calls that."""
    command = told["input"].get("command") if isinstance(told["input"], dict) else None
    if isinstance(command, list):
        command = " ".join(map(str, command))
    return command if isinstance(command, str) and command.strip() else told["title"]


def _plain(value: Any) -> Any:
    """JSON as the agent sent it, which can have a number that no value of the world has."""
    return json.loads(json.dumps(value), parse_constant=str)

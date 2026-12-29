"""The workspaces of the Terminal in an agent's world, and the folders and machines they stand for.

A participant connects a folder or a machine, whoever it is: `connect` has it occur in the world, and the Terminal creates the workspace. Before
that enters it is checked here (`checked`): that the folder is there, and that no agent has it, or a part of it, as its work directory, for the
files there are objects of its world. So it is for a machine that is this computer. `connected_folders` is for the same check the other way round.

The instructions of a place are read here, by the rules of `harness.instructions`, and the workspace writes down what they say. They are read when
the place is connected, and again before a message about the workspace enters (`look`).

CHOICE, REPLACEABLE: when they are read again, and how long a message waits for it (`LOOK`).
"""

from __future__ import annotations

import json
import logging
import os
import platform
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem, Settings, data, instructions, ssh
from harness_agent.app import APP, ObjectStore, exchanged, natives
from harness_agent.app.terminal import (CONNECT, CONNECTED, DISCONNECT, FAILED, HELD, INSTRUCTIONS, KEPT, KNOWN, NAME, STARTED, workspace_name)
from harness_agent.memory.state import Identity, read, save, started_life, work_directory_over
from harness_agent.places import places
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.world_outside import INTERRUPTED, Held
from harness_agent.world import NoSuchObject, Occurred, WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

_LOG = logging.getLogger(__name__)
TERMINAL = f"/{APP}/{NAME}"
ANSWER = 60.0  # seconds a world has to take an event
PROBE = 18.0  # seconds a machine has to answer when it is connected, the time to connect to it included
WERE_PLACES = ("folder", "ssh")  # the kinds of the rows of `places.json` that are workspaces now
LOOK = 3.0  # seconds a message waits for the instructions; if they come later they are there for the next one. Not measured.


class LifeTerminal:
    def __init__(self, life: Life) -> None:
        self._life, self._lock = life, threading.Lock()
        self._file: Path | None = None  # which places of `places.json` were connected in this world
        self._rows: list[dict[str, Any]] | None = None
        self._looks: dict[str, threading.Thread] = {}  # by the path of a workspace
        self._held: dict[str, str | None] = {}  # the instructions that enter when the world goes on
        self._bringing: threading.Thread | None = None

    def open(self, folder: Path) -> None:
        """A world was opened, in this folder."""
        self._file = folder / "places-connected.json"
        self._rows = None
        self._held.clear()

    def world_changed(self) -> None:
        self._rows = None

    def world_goes_on(self) -> None:
        self._held.clear()
        self.bring_over()

    # Reading. Nothing is executed for it.

    def rows(self) -> list[dict[str, Any]]:
        """All workspaces in the order they were created: what is known of each, with its path as `workspace`, how many commands are being
        executed, `running`, and the time of the last one, `last_command`. None if no world is open or nothing is connected."""
        rows = self._rows
        if rows is None:
            with self._life._world_lock:
                world = self._life.world
                if world is None:
                    return []
                rows = self._rows = [self._row(f"{TERMINAL}/{name}", world.content(held))
                                     for name, held in world.components(world.resolve(TERMINAL))]
        return rows

    @staticmethod
    def _row(path: str, own: dict[str, Any]) -> dict[str, Any]:
        commands = own["commands"]
        return {"workspace": path} | {name: own[name] for name in KNOWN} | {
            "here": own["here"], "running": sum(one["state"] == STARTED for one in commands), "last_command": commands[-1]["time"] if commands else None}

    def row(self, workspace: Any) -> dict[str, Any]:
        """The workspace at a path. A Problem if there is none."""
        if (found := next((row for row in self.rows() if row["workspace"] == workspace), None)) is None:
            raise Problem(f"no workspace {workspace!r}", "pick one that is connected", code="no_workspace")
        return found

    # Connecting and disconnecting. `event(kind, content=, object=)` has it occur as what a participant did (`Exchange.event`).

    def connect(self, event: Callable[..., Occurred], place: Any, title: Any = None) -> dict[str, Any] | None:
        """Connect a place, `{"folder": path}` or `{"ssh": {"host", "user"?, "port"?, "folder"?}}`. Gives its workspace, or None if the world is
        stopped: then it is connected when that goes on. A Problem if it cannot be."""
        occurred = self._entered(event(CONNECT, content={"place": place, "title": title}))
        if occurred is None:
            return None
        life = self._life
        with life._world_lock:
            first = occurred.executions[0]
            value = next(life.world.executions(first - 1, before=first + 1)).arguments["value"]
        self._rows = None
        return self.row(f"{TERMINAL}/{workspace_name(value['content']['place'])}")

    def disconnect(self, event: Callable[..., Occurred], workspace: Any) -> dict[str, Any] | None:
        path = self.row(workspace)["workspace"]
        if self._entered(event(DISCONNECT, object=path)) is None:
            return None
        self._rows = None
        return self.row(path)

    @staticmethod
    def _entered(occurred: Occurred) -> Occurred | None:
        if isinstance(occurred, Held):
            return None
        if not occurred.entered:
            raise Problem(f"the world did not take it: {occurred.reason}", code="not_entered")
        return occurred

    def checked(self, content: Any) -> dict[str, Any]:
        """The content of `CONNECT` for a place that a participant names: how it is called from the root, and what is known of it. A Problem if it is
        not there or is not to be a workspace."""
        given = content if isinstance(content, dict) else {}
        place, title = given.get("place"), " ".join(str(given.get("title") or "").split())
        if isinstance(place, dict) and set(place) == {"folder"}:
            found = self._folder(place["folder"])
        elif isinstance(place, dict) and set(place) == {"ssh"} and isinstance(place["ssh"], dict):
            found = self._machine(place["ssh"])
        else:
            raise Problem("a workspace is a folder, or a machine and a folder there", "give the path of a folder", code="no_place", zh="工作区是一个文件夹", fix_zh="填文件夹的路径")
        try:
            text = _instructions(found["place"], found["system"])
        except (OSError, ValueError, ssh.SshError) as error:
            self._life._world_warning(f"the instructions in {found['title']} were not read: {error}")
            text = None
        return found | ({"title": title} if title else {}) | {"instructions": text}

    def _folder(self, given: Any) -> dict[str, Any]:
        path = Path(str(given or "")).expanduser()
        if not str(given or "").strip() or not path.is_absolute() or not path.is_dir():
            raise Problem(f"there is no folder {given or ''}".rstrip(), "give the path of a folder that exists", code="no_folder",
                          zh=f"没有这个文件夹：{given}" if given else "没有填文件夹", fix_zh="换一个存在的文件夹")
        path = path.resolve()
        self._no_work_directory(path)
        return {"place": {"folder": str(path)}, "here": True, "title": path.name or str(path), "system": platform.system(), "shell": _shell(platform.system())}

    def _no_work_directory(self, path: Path) -> None:
        if (over := work_directory_over(path, self._life.identity.root)) is not None:
            raise Problem(f"{path} is the work directory of {over[0]}" if path == over[1] else f"{path} overlaps {over[1]}, the work directory of {over[0]}",
                          "choose another folder", code="work_directory", zh=f"{path} 和 {over[0]} 的个人空间重叠", fix_zh="换一个文件夹")

    def _machine(self, given: dict[str, Any]) -> dict[str, Any]:
        try:
            spec = ssh.normalize_spec(given.get("host") or given.get("target") or "", user=given.get("user"), port=given.get("port"),
                                      folder=given.get("folder"))
        except (ValueError, TypeError) as error:
            raise Problem(str(error), "enter a host name to connect over SSH", code="no_ssh_host") from None
        try:
            found = ssh.POOL.get(spec).call("probe", {"path": spec["folder"]}, timeout=PROBE)
        except ssh.SshError as error:
            raise Problem(str(error), error.fix, code=error.code) from None
        if not found.get("path_is_dir"):
            raise Problem(f"there is no folder {spec['folder']} on {spec['target']}", "give the path of a folder that exists", code="no_folder",
                          zh=f"{spec['target']} 上没有这个文件夹：{spec['folder']}", fix_zh="换一个存在的文件夹")
        folder, target = str(found["path"]), spec["target"]
        leaf = folder.replace("\\", "/").rstrip("/").rpartition("/")[2] or folder
        machine = {"target": target, "folder": folder} | ({"port": spec["port"]} if "port" in spec else {})
        here = is_here(machine) or found.get("hostname") == platform.node() not in ("", "localhost", "localhost.localdomain")
        if here and (path := Path(folder)).is_absolute():
            self._no_work_directory(path.resolve())
        return {"place": {"ssh": machine}, "here": here, "title": f"{leaf} @ {target}", "system": found["os"], "shell": _shell(found["os"])}

    # The instructions.

    def look(self, path: str, wait: float = LOOK) -> None:
        """If there is a workspace at a path, have its instructions read again, and what changed occur in the world. Returns when that is done, or
        after so many seconds."""
        if not path.startswith(TERMINAL + "/"):
            return
        until = time.monotonic() + wait
        with self._lock:
            before = self._looks.get(path)
        if before is not None:  # it can have begun before the files were as they are now
            before.join(wait)
            if before.is_alive():
                return
        looking = threading.Thread(target=self._look, args=(path,), name=f"instructions-{self._life.identity.id}", daemon=True)
        with self._lock:
            self._looks[path] = looking
        looking.start()
        looking.join(max(0.0, until - time.monotonic()))

    def _look(self, path: str) -> None:
        life = self._life
        try:
            with life._world_lock:
                own = None if life.world is None else life.world.content(life.world.resolve(path))
            if own is None or own.get("state") != CONNECTED:
                return
            text = _instructions(own["place"], own["system"])
            if text == self._held.get(path, own["instructions"]):
                return
            occurred = life.world_event(exchanged(NAME, INSTRUCTIONS, object=path, content={"text": text}), wait=ANSWER)
            if isinstance(occurred, Held):
                self._held[path] = text
        except NoSuchObject:
            return
        except (OSError, ValueError, WorldError, ssh.SshError) as error:  # what was read before stays
            life._world_warning(f"the instructions of {path} were not read again: {error}")

    # What was kept elsewhere.

    def bring_over(self) -> None:
        """Connect the folders and the machines that `places.json` has, as the person did who connected them, each once in this world. The file stays as
        it is. One that is not there now is tried again when the world goes on the next time. A thread does it: a machine can take long to answer."""
        left = [row for row in places.load(self._life.identity) if row.get("kind") in WERE_PLACES and _key(row) not in read(self._file, [], recover=True)]
        if not left or self._bringing is not None and self._bringing.is_alive():
            return
        self._bringing = threading.Thread(target=self._bring, args=(left, self._file), name=f"places-{self._life.identity.id}", daemon=True)
        self._bringing.start()

    def _bring(self, rows: list[dict[str, Any]], file: Path) -> None:
        for row in rows:
            if self._life.closing.is_set():
                return
            place = {"folder": row.get("folder")} if row["kind"] == "folder" else {
                "ssh": {name: row.get(name) for name in ("host", "user", "port", "folder", "target")}}
            title = str(row.get("title") or "").removeprefix("folder · ")
            try:
                content = self.checked({"place": place, "title": title})
                occurred = self._life.world_event(exchanged(NAME, CONNECT, participant=PERSON, content=content), wait=ANSWER, hold=False)
                if occurred is None or not occurred.entered:
                    raise WorldError("the world did not answer" if occurred is None else occurred.reason)
            except (Problem, WorldError) as error:
                if not self._life.closing.is_set():
                    self._life._world_warning(f"{title or row['id']} is not connected in the world yet: {error}")
                continue
            save(file, [*read(file, [], recover=True), _key(row)])

    def bring_from(self, aside: Path) -> None:
        """Create the workspaces of a world that was put aside, as they were, but for those that are here already since this was cut short; the Terminal
        has its commands again. A command that was being executed then was interrupted. What participants decided is not brought here (`LifeConsent`)."""
        if (connected := read(aside / self._file.name, None, recover=True)) is not None:
            save(self._file, connected)
        if not (aside / "app.db").is_file():
            return
        here = {row["workspace"] for row in self.rows()}
        store = ObjectStore(aside / "app.db", natives())
        try:
            terminal = store.component(store.top, NAME)
            if terminal is not None:
                own = store.content(terminal)
                self._bring_event(KEPT, {"last": own["last"], "commands": _interrupted(own["commands"])})
            for _, held in [] if terminal is None else list(store.components(terminal)):
                own = store.content(held)
                if f"{TERMINAL}/{workspace_name(own['place'])}" in here:
                    continue
                own["here"] = _on_this_computer(own)
                own["commands"] = _interrupted(own["commands"])
                self._bring_event(KEPT, {name: own[name] for name in (*HELD, "here")})
        finally:
            store.close()

    def _bring_event(self, kind: str, content: dict[str, Any]) -> None:
        became = self._life._world_event(exchanged(NAME, kind, content=content))
        if not became.entered:
            raise WorldError(became.reason)


def _interrupted(commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [one | {"state": FAILED, "exit_code": None, "output": "", "left_out": 0, "reason": INTERRUPTED} if one["state"] == STARTED else one
            for one in commands]


def is_here(machine: dict[str, Any] | None) -> bool:
    """Whether a machine is this computer, as far as its name says it; None is this computer. Whoever connects it also learns what it calls itself."""
    host = "" if machine is None else machine["target"].rpartition("@")[2].strip("[]").lower()
    return machine is None or host in ("localhost", "::1", platform.node().lower()) or host.startswith("127.")


def _on_this_computer(own: dict[str, Any]) -> bool:
    """Whether the folder of a workspace is on this computer. In the files of an earlier version it can be that it is not said."""
    return own["here"] if "here" in own else is_here(own["place"].get("ssh"))


def connected_folders(identity: Identity) -> list[Path]:
    """The folders of this computer that are connected in the world of an identity, whether or not it is open."""
    life = started_life(identity.directory)
    if life is not None and life.world is not None:
        found = life.world_terminal.rows()
    elif (file := identity.world_storage / "app.db").is_file():
        try:
            store = ObjectStore(file, natives())
            try:
                terminal = store.component(store.top, NAME)
                found = [] if terminal is None else [store.content(held) for _, held in store.components(terminal)]
            finally:
                store.close()
        except (OSError, ValueError, sqlite3.Error) as error:
            _LOG.warning("what is connected in %s cannot be read: %s", file, error)
            return []
    else:
        return []
    paths = [Path(place["folder"] if "folder" in place else place["ssh"]["folder"])
             for place in (own["place"] for own in found if own["state"] == CONNECTED and _on_this_computer(own))]
    return [path.resolve() for path in paths if path.is_absolute()]  # else it is of another system on this computer


def _key(row: dict[str, Any]) -> str:
    return json.dumps([row.get(name) for name in ("kind", "target", "port", "folder")])


def _shell(system: str) -> str:
    """What executes a command there (`harness_workspace.worker`, `harness.core.ssh`)."""
    return "powershell" if system == "Windows" else "/bin/sh"


def _instructions(place: dict[str, Any], system: str) -> str | None:
    """What the instruction files of a place say to those who work there, None if there are none."""
    chosen = instructions.options(Settings(data()).get().get("instructions"))
    if "folder" in place:
        folder = Path(place["folder"])
        if not os.path.isdir(folder):
            raise FileNotFoundError(f"there is no folder {str(folder)!r}")
    else:
        folder = ssh.remote_path(ssh.POOL.get(place["ssh"]), place["ssh"]["folder"], system)
        if chosen["load"] == "all":  # all that will be asked for, in one request
            names = [*chosen["root_markers"], *chosen["files"], instructions.LOCAL_FILE]
            folder.look([folder, *(directory / name for directory in (folder, *folder.parents) for name in names)])
    return instructions.block(instructions.load(folder, chosen, user=False)).strip() or None

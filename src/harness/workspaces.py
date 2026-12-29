"""The workspaces of an agent's Terminal as the terminal chat and the command line name them: what somebody types is a place or one of
those that are connected. The rows are those that `/api/agent/workspaces` gives."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

from .problems import Problem
from .words import word

# ssh://ada@host:22/home/ada, or ada@host:~/papers as scp takes it. A drive of Windows has one letter, so C:\papers is a folder.
SSH = re.compile(r"ssh://(?P<host>[^/:]+)(?::(?P<port>\d+))?(?P<folder>/.*)?|(?P<scp_host>[^/\\:]{2,}):(?P<scp_folder>.*)")


def place_of(text: str) -> dict:
    """The place that is typed, as `connect` takes it: a folder here, or a machine and a folder there."""
    typed = text.strip()
    if not typed:
        raise Problem("no folder was given", "give the path of a folder, or HOST:FOLDER", code="no_folder", zh="没有写文件夹", fix_zh="写一个文件夹的路径，或 HOST:FOLDER")
    if (found := SSH.fullmatch(typed)) is None:
        return {"folder": str(Path(typed).expanduser().resolve())}
    port = found["port"]
    return {"ssh": {"host": found["host"] or found["scp_host"], "folder": found["folder"] or found["scp_folder"] or "~", **({"port": int(port)} if port else {})}}


def there(machine: str, port, folder: str) -> str:
    """A place on another machine, as every frontend writes it."""
    return f"SSH · {machine}{f':{port}' if port else ''} · {folder}"


def where(row: dict) -> str:
    """Where a workspace is: a folder here, or a machine and a folder there."""
    machine = row["place"].get("ssh")
    return row["place"].get("folder") or "" if machine is None else there(machine["target"], machine.get("port"), machine["folder"])


def address(row: dict) -> str:
    """Where a workspace is, as it can be typed (`place_of`)."""
    machine = row["place"].get("ssh")
    if machine is None:
        return row["place"]["folder"]
    port = f":{machine['port']}" if "port" in machine else ""
    return f"ssh://{machine['target']}{port}{'' if machine['folder'].startswith('/') else '/'}{machine['folder']}"


def name_of(path: str) -> str:
    """The name in the path of a workspace, if nothing else is known of it."""
    place = unquote(path.rpartition("/")[2])
    return place.rstrip("/").rpartition("/")[2] or place


def state_of(row: dict) -> str:
    """How a workspace is, in a word: a command is running there, or it is connected or not."""
    return word("workspace", "running" if row.get("running") else row["state"])


def became(command: dict) -> str:
    """What became of a command, in a word."""
    state = command["state"]
    return word("command", "by itself") if command.get("by") else word("command", state, code=command.get("exit_code"))


def find(rows: list, name: str) -> dict:
    """The one workspace that is called this: by its path, where it is, or its title. A Problem if there is none, or more than one."""
    wanted = name.strip()
    folder = str(Path(wanted).expanduser().resolve()) if wanted else ""
    found = [row for row in rows if wanted in (row["workspace"], where(row), address(row)) or row["place"].get("folder") == folder] \
        or [row for row in rows if row["title"].casefold() == wanted.casefold()] \
        or [row for row in rows if wanted and wanted.casefold() in row["title"].casefold()]
    if len(found) == 1:
        return found[0]
    if found:
        places = ", ".join(address(row) for row in found)
        raise Problem(f"{len(found)} workspaces are called {wanted!r}", f"give the path: {places}", code="no_workspace",
                      zh=f"有 {len(found)} 个工作区叫“{wanted}”", fix_zh=f"写路径：{places}")
    names = ", ".join(row["title"] for row in rows)
    raise Problem(f"no workspace {wanted!r}", f"there are {names}" if rows else "none is connected", code="no_workspace",
                  zh=f"没有叫“{wanted}”的工作区", fix_zh=f"现有：{names}" if rows else "还没有连接工作区")

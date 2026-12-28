"""The workspaces of an agent's Terminal as the terminal chat and the command line name them: what somebody types is a place or one of
those that are connected. The rows are those that `/api/agent/workspaces` gives."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

from .problems import Problem

# ssh://ada@host:22/home/ada, or ada@host:~/papers as scp takes it. A drive of Windows has one letter, so C:\papers is a folder.
SSH = re.compile(r"ssh://(?P<host>[^/:]+)(?::(?P<port>\d+))?(?P<folder>/.*)?|(?P<scp_host>[^/\\:]{2,}):(?P<scp_folder>.*)")


def _typed(text: str) -> str:
    """What was typed without the blanks around it, unless a folder here has them in its name."""
    try:
        named = bool(text.strip()) and Path(text).expanduser().is_dir()
    except (OSError, ValueError, RuntimeError):
        named = False
    return text if named else text.strip()


def place_of(text: str) -> dict:
    """The place that is typed, as `connect` takes it: a folder here, or a machine and a folder there."""
    typed = _typed(text)
    if not typed:
        raise Problem("no folder was given", "give the path of a folder, or HOST:FOLDER", code="no_folder")
    if (found := SSH.fullmatch(typed)) is None:
        return {"folder": str(Path(typed).expanduser().resolve())}
    port = found["port"]
    return {"ssh": {"host": found["host"] or found["scp_host"], "folder": found["folder"] or found["scp_folder"] or "~", **({"port": int(port)} if port else {})}}


def where(row: dict) -> str:
    """Where a workspace is."""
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
    return "running" if row.get("running") else "" if row["state"] == "connected" else row["state"]


def find(rows: list, name: str) -> dict:
    """The one workspace that is called this: by its path, where it is, or its title. A Problem if there is none, or more than one."""
    wanted = _typed(name)
    folder = str(Path(wanted).expanduser().resolve()) if wanted else ""
    found = [row for row in rows if wanted in (row["workspace"], where(row)) or row["place"].get("folder") == folder] \
        or [row for row in rows if row["title"].casefold() == wanted.casefold()] \
        or [row for row in rows if wanted and wanted.casefold() in row["title"].casefold()]
    if len(found) == 1:
        return found[0]
    if found:
        raise Problem(f"{len(found)} workspaces are called {wanted!r}", "give the path: " + ", ".join(where(row) for row in found), code="no_workspace")
    raise Problem(f"no workspace {wanted!r}", ("there are " + ", ".join(row["title"] for row in rows)) if rows else "none is connected", code="no_workspace")

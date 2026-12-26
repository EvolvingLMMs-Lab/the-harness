"""What an external agent is given of the contents of a context: content blocks of ACP v1, and what a tool returns as those of MCP.

What it takes is known before anything is sent to it (`Takes`): what it declares when it starts (`promptCapabilities`), and what was looked up of its adapter (`KNOWN`).
Whoever has the contents makes all that it does not take into something it does (`harness_agent.agent.fitting`), so what comes to `for_prompt` can be sent as it is.
A content that it does not take can be put into a file that it can open itself (`Takes.file`), in a folder that one execution has for that (`folder_of_one`).

Standard library only."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import Any

from harness.sdk import pid_alive

from .acp import MAX_FRAME
from .tool_bridge import MAX_IMAGE_B64_CHARS, PICTURES, kinds_of

LOG = logging.getLogger(__name__)
PREFIX = "harness-contents-"  # of the folder of one execution; then comes the process of the product whose it is
EARLIER = "harness-one-tool-"  # the same of an earlier version, which had the sign-in of the user in it, as a copy or as another name of the same file
REMOVING = 1.0  # seconds to go on trying: what a process that has just ended had open Windows does not remove at once
OVERHEAD = 64 * 1024  # characters of a frame besides the blocks


@dataclass(frozen=True)
class Known:
    """Which types of a `resource` with a `blob` an adapter gives to its model as what they are, and the `version` of the adapter of which that is so. Of another version it is
    not known, and then none counts as given."""

    version: str
    blobs: frozenset[str]


# By the id in the ACP Registry. Read in the source of that version, and not seen with a real model yet.
KNOWN = {
    # src/prompt-to-claude.ts: a PDF becomes a document of the model, a type such as zip is left out.
    "claude-acp": Known("0.115.1", frozenset({"application/pdf"})),
    # src/CodexAcpClient.ts: only pictures become an input; the base64 of any other type is put into the prompt as text.
    "codex-acp": Known("2.18.0", frozenset()),
}


@dataclass
class Takes:
    """What `harness_agent.agent.fitting.Takes` is, for one execution; `results` is the same for what a tool returns."""

    block: Callable[[dict[str, Any]], bool]
    room: int | None
    file: Callable[[bytes, str], str]
    results: "Takes | None" = None


def takes(agent: str, capabilities: dict[str, Any], version: str | None, folder: Path, protocol: Callable[[], str | None]) -> Takes:
    """What an agent takes that declared these `capabilities` (`agentCapabilities` of `initialize`) and says that it is of this `version`. `protocol()` is the version of
    MCP that it asked the server of the tool for, once it has."""
    declared, known = capabilities.get("promptCapabilities") or {}, KNOWN.get(str(agent).removeprefix("acp:"))
    blobs = known.blobs if known is not None and version == known.version else frozenset()

    def in_prompt(block: dict[str, Any]) -> bool:
        kind = block["type"]
        if kind in ("text", "resource_link"):  # every agent has to
            return True
        if kind == "resource":
            return bool(declared.get("embeddedContext")) and ("blob" not in block["resource"] or block["resource"].get("mimeType") in blobs)
        return bool(declared.get(kind)) and (kind != "image" or block["mimeType"] in PICTURES) and len(block["data"]) <= MAX_IMAGE_B64_CHARS

    def in_result(block: dict[str, Any]) -> bool:
        kind = block["type"]
        if kind not in kinds_of(protocol()):
            return False
        return kind in ("text", "resource_link") or kind == "image" and block["mimeType"] in PICTURES and len(block["data"]) <= MAX_IMAGE_B64_CHARS

    put = _files(folder)
    return Takes(in_prompt, MAX_FRAME - OVERHEAD, put, Takes(in_result, None, put))


def _files(folder: Path) -> Callable[[bytes, str], str]:
    count = 0

    def put(data: bytes, name: str) -> str:
        """The name of the file is made here. Of the one it had, which somebody outside gave it, only the ending stays."""
        nonlocal count
        count += 1
        end = re.search(r"\.[A-Za-z0-9]{1,10}$", name)
        file = folder / f"content-{count}{end[0].lower() if end else ''}"
        file.write_bytes(data)
        return file.as_uri()

    return put


def for_prompt(prompt: Sequence[Any] | Callable[[Takes], Sequence[dict[str, Any]]], given: Takes) -> list[dict[str, Any]]:
    """The content of `session/prompt`: a function that gives blocks for what the agent takes, or texts."""
    return list(prompt(given)) if callable(prompt) else [{"type": "text", "text": one} if isinstance(one, str) else one for one in prompt]


def only_reads(tool_call: dict[str, Any], folder: Path) -> bool:
    """Whether a tool call for which the agent asks for permission only reads files in this folder, as far as it says."""
    places = [one.get("path") for one in tool_call.get("locations") or () if isinstance(one, dict)]
    return tool_call.get("kind") == "read" and bool(places) and all(isinstance(one, str) and _is_in(one, folder) for one in places)


def _is_in(path: str, folder: Path) -> bool:
    try:
        return Path(path).is_absolute() and Path(path).resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return False


@contextmanager
def folder_of_one() -> Iterator[Path]:
    """A folder for the contents that one execution can open as files. It is removed after that. What cannot be removed then is by `Leftovers`."""
    folder = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-"))
    try:
        yield folder
    finally:
        until = time.monotonic() + REMOVING
        while shutil.rmtree(folder, ignore_errors=True) or folder.exists():
            if time.monotonic() >= until:
                LOG.warning("%s is not removed yet", folder)
                break
            time.sleep(0.01)


def clear_left() -> None:
    """Remove the folders of processes that are over. Of a file that has another name elsewhere only the name in the folder goes."""
    for prefix in (PREFIX, EARLIER):
        for folder in Path(tempfile.gettempdir()).glob(prefix + "*"):
            whose = folder.name.removeprefix(prefix).partition("-")[0]
            if whose.isdigit() and not pid_alive(int(whose)):
                shutil.rmtree(folder, ignore_errors=True)


class Leftovers:
    """The background service of the package (`harness.extensions`)."""

    def start(self) -> None:
        threading.Thread(target=clear_left, name="remove-contents-left", daemon=True).start()

    def keep_alive(self) -> bool:
        return False

    def close(self) -> None:
        pass

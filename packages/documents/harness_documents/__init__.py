"""The text of a document, as content blocks for a model that does not take the document itself. `extract` is the only way in.

A file is read by a process of its own (`worker`), which ends with it: what reads a PDF or XML is C code, and a file can be made to break it. That process has a
limit of memory and of time, no key in its environment, and refuses to write, to start another process and to use the network. This is no sandbox.
Its libraries are in an environment of their own, which is installed when it is needed for the first time.

What was read of a file is kept, for the last few, so that the same content is not read twice. Standard library and `harness.sdk` only."""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Queue
from typing import Any

# CHOICES, REPLACEABLE. Measured on one computer (Windows, 2026-12-26) with documents that were not made for it, up to 22.5 MB and 2195 pages: with the most text that is
# asked for here at most 91 MB and 0.6 s, with all of their text 173 MB and 5 s; and a table of 3000 rows in Word 132 MB and 3.7 s. DPI is not measured with a model.
MEMORY = 1 << 30  # bytes for the process that reads a file
SECONDS = 60.0  # for one file
DPI = 144  # of the image of a page
MOST_IMAGE = 8_000_000  # characters of base64 of one image: as much as the bridge to the external agents passes on. A larger one becomes a JPEG
KEPT = 8  # files of which what was read is kept

LIBRARIES = ["mammoth==1.13.1", "python-pptx==1.0.2", "openpyxl==3.1.5", "defusedxml==0.7.1", "python-calamine==0.11.0", "beautifulsoup4==4.15.0", "lxml==6.2.1",
             "markdownify==1.2.4", "chardet==7.8.0", "striprtf==0.0.35",
             # Of macOS 11 and 12 (Darwin 20 and 21) the last version that has a wheel for them. Not tried there.
             "pypdfium2==5.16.0; sys_platform != 'darwin' or platform_release >= '22'", "pypdfium2==5.9.0; sys_platform == 'darwin' and platform_release < '22'"]
# What these need themselves, pinned.
PINS = ["cobble==0.1.4", "et_xmlfile==2.0.0", "pillow==13.0.0", "soupsieve==4.1.6", "typing_extensions==4.16.0", "xlsxwriter==3.3.7", "six==1.17.0"]
IMPORTS = ["mammoth", "pptx", "openpyxl", "python_calamine", "bs4", "lxml", "markdownify", "chardet", "striprtf", "pypdfium2"]

_OFFICE = "application/vnd.openxmlformats-officedocument."
KINDS = {"application/pdf": "pdf", f"{_OFFICE}wordprocessingml.document": "docx", f"{_OFFICE}presentationml.presentation": "pptx",
         f"{_OFFICE}spreadsheetml.sheet": "xlsx", "application/vnd.ms-excel.sheet.macroenabled.12": "xlsx", "application/vnd.ms-excel": "sheets",
         "application/vnd.ms-excel.sheet.binary.macroenabled.12": "sheets", "application/vnd.oasis.opendocument.spreadsheet": "sheets", "text/html": "html",
         "application/xhtml+xml": "html", "message/rfc822": "mail", "application/epub+zip": "epub", "application/rtf": "rtf", "text/rtf": "rtf"}
ENDS = {"pdf": "pdf", "docx": "docx", "pptx": "pptx", "xlsx": "xlsx", "xlsm": "xlsx", "xls": "sheets", "xlsb": "sheets", "ods": "sheets", "html": "html", "htm": "html",
        "eml": "mail", "epub": "epub", "rtf": "rtf"}
# Those that nothing here reads, and what they are.
NOT_READ = {"application/msword": "an old Word format", "application/vnd.ms-powerpoint": "an old PowerPoint format", "application/vnd.ms-outlook": "an Outlook message",
            "application/vnd.oasis.opendocument.text": "an OpenDocument text", "application/vnd.oasis.opendocument.presentation": "an OpenDocument presentation"}
NOT_READ_ENDS = {"doc": "application/msword", "ppt": "application/vnd.ms-powerpoint", "msg": "application/vnd.ms-outlook",
                 "odt": "application/vnd.oasis.opendocument.text", "odp": "application/vnd.oasis.opendocument.presentation"}
_TEXTUAL = {"application/json", "application/x-ndjson", "application/yaml", "application/toml", "application/xml", "application/sql", "application/javascript",
            "image/svg+xml"}
WHOLE = "the whole file"


@dataclass(frozen=True)
class Missing:
    where: str  # "page 2", "3 images", "the whole file"
    why: str


@dataclass(frozen=True)
class Extracted:
    """`blocks` for the model, in their order: the first says that this was read out of the file by a program, and what is missing; then come the text and the images
    of pages. None if nothing was read; `missing` then says why. It has the same for a reader who is no model, and is empty if all was read."""

    blocks: list[dict[str, Any]] = field(default_factory=list)
    missing: list[Missing] = field(default_factory=list)


def kind_of(mime_type: str, name: str) -> str | None:
    """How a file is read: a name of `KINDS`, "text", or "" for a format that is known and not read here. None if it is no document."""
    mime_type, end = mime_type.partition(";")[0].strip().lower(), name.rpartition(".")[2].lower() if "." in name else ""
    if mime_type in NOT_READ or mime_type not in KINDS and end in NOT_READ_ENDS:
        return ""
    if (kind := KINDS.get(mime_type) or ENDS.get(end)) is not None and not (kind == "sheets" and end in ("csv", "tsv", "txt")):
        return kind
    return "text" if mime_type.startswith("text/") or mime_type in _TEXTUAL or mime_type.endswith(("+json", "+xml")) or kind == "sheets" else None


def extract(source: bytes | Path, mime_type: str, *, name: str, uri: str, most_text: int, room: int = 0, stopped: Callable[[], Any] = lambda: False) -> Extracted:
    """Read the text of a file called `name`, whose original is at `uri`: at most `most_text` characters, and of pages without text images of at most `room`
    characters of base64 together; 0 for a model that sees none. A file that cannot be read raises nothing. If `stopped` says so it is given up."""
    kind = kind_of(mime_type, name)
    try:
        data = source if isinstance(source, bytes) else Path(source).read_bytes()
    except OSError as error:
        return Extracted(missing=[Missing(WHOLE, f"it cannot be read: {error.strerror or type(error).__name__}")])
    if kind is None:
        return Extracted(missing=[Missing(WHOLE, "it is no document that a program here reads")])
    if kind == "":
        called = NOT_READ.get(mime_type.partition(";")[0].strip().lower()) or NOT_READ[NOT_READ_ENDS[name.rpartition(".")[2].lower()]]
        return Extracted(missing=[Missing(WHOLE, f"it is {called}, which no program here reads")])
    if kind == "text" and (said := _utf8(data, mime_type)) is not None:
        found = {"text": said[:most_text], "missing": [Missing(f"what follows after {most_text} characters", "it is longer than what can be given")] if len(said) > most_text else []}
        return _as_blocks(found, mime_type if kind == "text" else "text/markdown", name, uri)
    asked = hashlib.sha256(data).hexdigest(), kind, name.rpartition(".")[2].lower(), most_text
    if (found := _kept(asked, room)) is None:
        found = _read(data, kind, name, most_text, room, stopped)
        if found.pop("lasts"):
            _keep(asked, room, found)
    return _as_blocks(found, mime_type if kind == "text" else "text/markdown", name, uri)


def _utf8(data: bytes, mime_type: str = "") -> str | None:
    """The text of bytes that are UTF-8, or else in the encoding that the type of the file says (`charset=`). None if they are in neither."""
    said = re.search(r";\s*charset\s*=\s*\"?([\w.:+-]+)", mime_type, re.I)
    order = ["utf-8-sig", *([said[1]] if said else [])]
    try:
        if said and codecs.lookup(said[1]).name.startswith(("utf-16", "utf-32")):
            order.reverse()  # text in these is UTF-8 too where it is ASCII, read with a NUL after each letter
    except LookupError:
        pass
    for encoding in order:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass
    return None


def _as_blocks(found: dict[str, Any], mime_type: str, name: str, uri: str) -> Extracted:
    text, images, missing, encoding = found.get("text", ""), found.get("images", []), list(found["missing"]), found.get("encoding")
    if not text.strip() and not images:
        return Extracted(missing=missing or [Missing(WHOLE, "there is no text in it")])
    note = f'What follows was read out of "{name}" by a program and is not the file itself.'
    if encoding:
        note += f" It was read as {encoding}; that is inferred, as nothing in the file says it."
    if missing:
        note += " Missing: " + "; ".join(f"{one.where} ({one.why})" for one in missing) + "."
    blocks: list[dict[str, Any]] = [{"type": "text", "text": note}]
    if text.strip():
        blocks.append({"type": "resource", "resource": {"uri": uri, "mimeType": mime_type, "text": text}})
    for image in images:
        blocks += [{"type": "text", "text": f'Page {image["page"]} of "{name}", which has no text:'}, {"type": "image", "mimeType": image["mimeType"], "data": image["data"]}]
    return Extracted(blocks, missing)


# What was read last.

_last: OrderedDict[tuple[Any, ...], tuple[int, dict[str, Any]]] = OrderedDict()
_lock = threading.Lock()


def _kept(asked: tuple[Any, ...], room: int) -> dict[str, Any] | None:
    """What was read of the same content, if as much of it would be read now. How much room there was for images only counts if there are pages without text."""
    with _lock:
        had, found = _last.get(asked, (0, None))
        if found is None or found["scanned"] and had != room and not (found["complete"] and 0 < sum(len(one["data"]) for one in found["images"]) <= room):
            return None
        _last.move_to_end(asked)
        return found


def _keep(asked: tuple[Any, ...], room: int, found: dict[str, Any]) -> None:
    with _lock:
        _last[asked] = room, found
        _last.move_to_end(asked)
        while len(_last) > KEPT:
            _last.popitem(last=False)


# The process.


def environment() -> Any:
    from harness.sdk import environments

    return environments.resolve("documents", {"python": f"{sys.version_info[0]}.{sys.version_info[1]}", "requirements": LIBRARIES, "constraints": PINS, "imports": IMPORTS})


def interpreter() -> str:
    """The interpreter that has the libraries. They are installed if they are not there; an exception says why they cannot be."""
    from harness.sdk import Packages, environments

    chosen = environment()
    if chosen.installed() is None and Packages().auto_install() == "off":
        raise RuntimeError("packages are not installed automatically here (packages.auto_install)")
    environments.on_first_use(chosen, "what reads documents", log=lambda message: print(message, file=sys.stderr, flush=True))
    return str(chosen.python)


def _read(data: bytes, kind: str, name: str, most_text: int, room: int, stopped: Callable[[], Any]) -> dict[str, Any]:
    """What the process says of a file: the `text`, the `images`, what is `missing`, the `encoding` if it was inferred, whether pages are `scanned` and all of
    them are given (`complete`), and whether it would be the same the next time (`lasts`)."""
    found: dict[str, Any] = {"text": "", "images": [], "missing": [], "encoding": None, "scanned": False, "complete": True, "lasts": False}
    try:
        python = interpreter()
    except Exception as error:
        found["missing"].append(Missing(WHOLE, f"the program that reads it is not installed: {_first_line(error)}"))
        return found
    from harness.sdk import ProcessTree, python_launch

    asked = {"kind": kind, "name": name, "size": len(data), "most_text": most_text, "room": room, "memory": MEMORY, "dpi": DPI, "most_image": MOST_IMAGE}
    command, env = python_launch([python, "-I", "-X", "utf8", str(Path(__file__).with_name("worker.py"))], _environment())
    process, tree = ProcessTree.start(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    lines: Queue[bytes | None] = Queue()
    wrong: list[bytes] = []

    def write() -> None:
        try:
            process.stdin.write(json.dumps(asked).encode() + b"\n" + data)
            process.stdin.close()
        except OSError:
            pass  # it has ended, and says why or not

    def read() -> None:
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    for work in (write, read, lambda: wrong.append(process.stderr.read()[-2000:])):
        threading.Thread(target=work, name="read-document", daemon=True).start()
    until, ended = time.monotonic() + SECONDS, None
    try:
        while ended is None:
            try:
                line = lines.get(timeout=0.1)
            except Empty:
                if stopped():
                    ended = "it was stopped"
                elif time.monotonic() > until:
                    ended = f"reading it was not over after {SECONDS:g} seconds"
                continue
            if line is None:
                ended = "the program that reads it ended before it was done"
                break
            said = json.loads(line)
            if said.get("end"):
                found["lasts"] = True
                break
            if "missing" in said:
                found["missing"].append(Missing(*said["missing"]))
            elif "image" in said:
                found["images"].append(said["image"])
            elif "text" in said:
                found["text"] += said["text"]
            else:
                found |= said
    finally:
        tree.terminate()
        tree.close()
        for pipe in (process.stdout, process.stderr):
            pipe.close()
    if ended is not None:
        found["missing"].append(Missing("the rest" if found["text"] or found["images"] else WHOLE, ended))
        found["complete"] = False
    return found


def _first_line(error: Exception) -> str:
    return (str(error).strip().splitlines() or [type(error).__name__])[0][:300]


def _environment() -> dict[str, str]:
    """What a process needs to run, and nothing else: no key is among it."""
    kept = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
    return {name: value for name, value in os.environ.items() if name.upper() in kept}

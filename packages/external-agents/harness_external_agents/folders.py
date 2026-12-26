"""The folder one execution of an external agent has for itself: its working directory, and for Codex its home with the sign-in in it.

It is gone when the execution is over. What another process still has open Windows does not remove, and the process of an agent leaves
such behind for a moment: then it is tried again, first at once, then in the background. What a process of the product could not remove
before it ended itself is removed by the next one (`clear_left`).

Standard library only."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

from harness.sdk import pid_alive

LOG = logging.getLogger(__name__)
PREFIX = "harness-one-tool-"
_NAME = re.compile(re.escape(PREFIX) + r"(\d+)-")  # and the process whose it is
# The home of the agent there, and what of it is removed before anything else.
HOME, SIGN_IN = "home", "auth.json"
WAIT_SECONDS = 1.0  # to go on trying before the execution is over without it
_used: set[Path] = set()  # of this process: in use, or tried again


@contextmanager
def folder_of_one() -> Iterator[Path]:
    folder = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-"))
    _used.add(folder)
    try:
        yield folder
    finally:
        remove(folder)


def remove(folder: Path) -> None:
    """Remove it, the sign-in first. When that is not possible now, say so and go on in the background."""
    until, pause = time.monotonic() + WAIT_SECONDS, 0.01
    while (why := _tried(folder)) and time.monotonic() < until:
        time.sleep(pause)
        pause = min(pause * 2, 0.1)
    if not why:
        _used.discard(folder)
        return
    LOG.warning("%s is not removed yet (%s)%s", folder, why,
                "; the sign-in is still in it" if (folder / HOME / SIGN_IN).exists() else "")
    threading.Thread(target=_go_on, args=(folder,), name="remove-folder", daemon=True).start()


def clear_left() -> None:
    """Remove what processes that are over have left."""
    for folder in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        whose = _NAME.match(folder.name)
        if whose and folder not in _used and (int(whose[1]) == os.getpid() or not pid_alive(int(whose[1]))):
            _used.add(folder)
            remove(folder)


def _go_on(folder: Path) -> None:
    pause = 1.0
    while _tried(folder):
        time.sleep(pause)
        pause = min(pause * 2, 60.0)
    _used.discard(folder)
    LOG.warning("%s is removed now", folder)


def _tried(folder: Path) -> str:
    """Remove what can be removed. Why something is left, or ""."""
    why = []
    try:
        # Only the name goes: it may be the same file as the one of the user (`restricted`), so nothing is ever written to it.
        (folder / HOME / SIGN_IN).unlink(missing_ok=True)
    except OSError as error:
        why.append(str(error))
    shutil.rmtree(folder, onerror=lambda _function, _path, raised: why.append(str(raised[1])))
    return (why[0] if why else "it is still there") if folder.exists() else ""


class Leftovers:
    """The background service of the package (harness.extensions)."""

    def start(self) -> None:
        threading.Thread(target=clear_left, name="remove-folders-left", daemon=True).start()

    def keep_alive(self) -> bool:
        return False

    def close(self) -> None:
        pass

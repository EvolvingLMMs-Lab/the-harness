"""How The Harness starts Python: through python_launch, never sys.executable on its own.

On Windows the python.exe of a virtual environment is a launcher that starts the base
interpreter by the path the environment was made with. uv makes its environments with a
directory link (cpython-3.12-... -> cpython-3.12.15-...), so every file of the standard
library is then opened through that link, for as long as the process lives. Some versions of
Windows keep kernel memory for each such open and never give it back.

python_launch starts the same environment from the interpreter's real folder: the base
interpreter, told by __PYVENV_LAUNCHER__ (what the launcher itself tells it, and
multiprocessing) which environment it is. Python reads that variable and removes it, so it
goes no further. What such a start cannot decide, a process of the harness settles when it
imports the harness (settle). Standard library only; elsewhere than on Windows nothing here
changes anything.
"""

import os
import re
import stat
import sys

_LAUNCHER = "__PYVENV_LAUNCHER__"
_HOME = "PYTHONHOME"
_GIVEN = "HARNESS_PYTHONHOME"  # PYTHONHOME is python_launch's, for settle to take out again
_JUNCTION = 0xA0000003  # stat.IO_REPARSE_TAG_MOUNT_POINT, which only Windows has
_NAME = re.compile(r"pythonw?[\d.]*?(\.exe)?", re.IGNORECASE)
# Options of Python's command line that take the next word.
_WITH_VALUE = ("-W", "-X")


def real_path(path) -> str:
    """`path` with every link on it (symbolic links, junctions) followed. Otherwise as it is:
    unlike os.path.realpath it leaves a mapped drive its letter, and it opens nothing
    behind a link through it."""
    path = os.path.abspath(path)
    for _ in range(40):  # links that lead to links (as many as Linux follows)
        followed = _follow_first(path)
        if followed is None:
            return path
        path = followed
    return path


def _follow_first(path: str) -> str | None:
    """`path` with the first link on it replaced by where it leads; None without a link."""
    drive, tail = os.path.splitdrive(path)
    at = drive + os.sep
    names = [name for name in tail.split(os.sep) if name]
    for index, name in enumerate(names):
        at = os.path.join(at, name)
        try:
            found = os.lstat(at)
        except OSError:
            return None
        if stat.S_ISLNK(found.st_mode) or getattr(found, "st_reparse_tag", 0) == _JUNCTION:
            try:
                target = os.readlink(at)
            except (OSError, ValueError):
                return None
            if target.startswith("\\\\?\\UNC\\"):
                target = "\\\\" + target[8:]
            elif target.startswith("\\\\?\\"):
                target = target[4:]
            if target.startswith("Volume{"):
                continue  # a disk mounted in a folder: it has no other name to go by
            return os.path.normpath(os.path.join(os.path.dirname(at), target, *names[index + 1:]))
    return None


# Where the interpreters' folders seen so far really are: to ask of a link is to open it.
_real_homes: dict[str, str] = {}


def _real_home(folder: str) -> str:
    key = os.path.normcase(folder)
    if key not in _real_homes or not os.path.isdir(_real_homes[key]):
        _real_homes[key] = real_path(folder)
    return _real_homes[key]


def _same(one: str, other: str) -> bool:
    return os.path.normcase(os.path.normpath(one)) == os.path.normcase(os.path.normpath(other))


def _environment_home(folder: str) -> str | None:
    """Where the base interpreter of the virtual environment lies whose python.exe is in
    `folder` (its pyvenv.cfg, found as Python finds it); None: `folder` is no environment's."""
    for place in (os.path.dirname(folder), folder):
        try:
            with open(os.path.join(place, "pyvenv.cfg"), encoding="utf-8", errors="replace") as file:
                lines = file.read().splitlines()
        except OSError:
            continue
        for line in lines:
            key, given, value = line.partition("=")
            if given and key.strip().lower() == "home":
                return value.strip()
        return None
    return None


def _direct(python: str) -> tuple[str, str | None] | None:
    """(the base interpreter in its real folder, the environment's python.exe or None) for an
    interpreter that is reached through a link; None when there is no link, or `python` is
    not the path of a Python."""
    if sys.platform != "win32" or not os.path.isabs(python) or not _NAME.fullmatch(os.path.basename(python)):
        return None
    folder, name = os.path.split(os.path.normpath(python))
    home = _environment_home(folder)
    if home is None:
        base = real_path(python)
        return None if _same(base, python) or not os.path.isfile(base) else (base, None)
    base_folder, own = _real_home(home), real_path(folder)
    if _same(base_folder, home) and _same(own, folder):
        return None
    windowless = name.lower().startswith("pythonw")
    for candidate in (name, "pythonw.exe" if windowless else "python.exe"):
        base = os.path.join(base_folder, candidate)
        if os.path.isfile(base):
            return base, os.path.join(own, name)
    return None


def reached_by_link(python) -> bool:
    """Whether the interpreter `python` lies behind a link (Windows), so that python_launch
    starts it in another way than its own path."""
    return _direct(os.fspath(python)) is not None


def _imports_the_harness(arguments) -> bool:
    """Whether these arguments run a module of the harness or of one of its packages, which
    imports the harness (and so runs settle) before anything else could start a process."""
    words = iter(arguments)
    for word in words:
        if word == "-m":
            top = str(next(words, "")).partition(".")[0]
            return top == "harness" or top.startswith("harness_") or top == "benches"
        if word in _WITH_VALUE:
            next(words, None)
        elif not re.fullmatch(r"-[uB]+|-[XW].+", word):
            return False  # a script, -c, or an option that has Python ignore its variables
    return False


def python_launch(command, env=None):
    """`command` (an interpreter's path and its arguments) and `env` (None: this process's
    own) as they are to be given to subprocess: the same environment and arguments, with no
    link on the way to the interpreter and its standard library. Both come back as they
    were when there is none, when `command` starts something else, and elsewhere than on
    Windows. With `env` {} what comes back is only what the start adds."""
    found = _direct(os.fspath(command[0])) if command else None
    if found is None:
        return command, env
    base, launcher = found
    arguments = list(command[1:])
    env = dict(os.environ if env is None else env)
    if launcher is not None:
        env[_LAUNCHER] = launcher
        # Python also puts the environment's `home` (pyvenv.cfg) on sys.path, as it is
        # written there: through the link. It does not when it is told its home. That
        # variable would reach the processes this one starts, so only those get it that
        # take it out again.
        if _imports_the_harness(arguments) and not any(name.upper() == _HOME for name in {**os.environ, **env}):
            env[_HOME], env[_GIVEN] = os.path.dirname(base), "1"
    return [base, *arguments], env


def script_python() -> str:
    """The interpreter for a script that needs the standard library alone, where a command
    can carry no variables: this one, or its base interpreter when this one is reached
    through a link. On Windows, prefer the sibling console interpreter (`python.exe`)
    when this process runs under `pythonw.exe`, so child stdout pipes and exit codes work
    when the host is started without a console."""
    found = _direct(sys.executable) if sys.executable else None
    python = found[0] if found else sys.executable
    if sys.platform == "win32" and python:
        folder, name = os.path.split(python)
        if name.lower().startswith("pythonw") and _NAME.fullmatch(name):
            candidate = os.path.join(folder, "python.exe")
            if os.path.isfile(candidate):
                return candidate
    return python


def settle() -> None:
    """Once the harness is imported: this process looks for the rest of the standard library
    in its real folder, however it was started, and what it starts itself (multiprocessing,
    venv) goes there too."""
    if sys.platform != "win32":
        return
    base = sys.base_prefix
    home = getattr(sys, "_home", None)  # an environment's `home`, as its pyvenv.cfg has it
    if os.environ.pop(_GIVEN, None):
        # Started by python_launch, which found the real folder and gave it as Python's home.
        os.environ.pop(_HOME, None)
        own = os.path.dirname(sys.executable)
        sys.path[:] = [base if _same(entry, own) else entry for entry in sys.path]
        if home:
            _real_homes[os.path.normcase(home)] = base
    real = _real_home(base)
    links = [folder for folder in dict.fromkeys((base, home)) if folder and not _same(folder, real)
             and _same(_real_home(folder), real)]
    if not links:
        return

    def moved(path):
        for link in links:
            if isinstance(path, str) and os.path.normcase(path + os.sep).startswith(os.path.normcase(link + os.sep)):
                return real + path[len(link):]
        return path

    for name in ("prefix", "exec_prefix", "base_prefix", "base_exec_prefix", "_base_executable", "_home",
                 "_stdlib_dir"):
        if hasattr(sys, name):
            setattr(sys, name, moved(getattr(sys, name)))
    sys.path[:] = [moved(entry) for entry in sys.path]
    for module in list(sys.modules.values()):
        folders = getattr(module, "__path__", None)
        if type(folders) is list:
            folders[:] = [moved(folder) for folder in folders]

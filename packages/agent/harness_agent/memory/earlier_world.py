"""The world of an identity as versions before had it on the disk, in two directories, and how it gets into the one that it has now.

What the world kept of its objects was in `world/`, and the files of the Agent were in `workspace/`, or in a folder that the setting `agent.workspace_path`
named; `world/work-directory.json` said which one once the world had begun. Now all of it is in `world/` (`Identity.world_directory`).

`upgrade` does that once, before the world is opened. The objects are the same after it. A folder that was named is copied and stays as it is: it can have been a folder
of the owner, whose files are no objects of any world. The world is put together in `NEXT` and gets its place in one step, so an upgrade
that was cut short goes on where it was:

1. `NEXT` is there once all files are in it.
2. The storage of the world is moved into it.
3. It becomes `world/`.

If the world has not begun, nothing in a folder that was named is an object of it. Then the world begins in that folder, if one that is chosen now
could be it (`usable_work_directory`), and else in `world/`."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import time
from pathlib import Path

from harness_agent.memory import state
from harness_agent.memory.state import STORAGE, has_storage, is_storage, read, rmtree_force, save

_LOG = logging.getLogger("harness_agent.memory.state")
NEXT = ".world-next"
COPY = ".world-next-copy"  # what is not whole yet
CHOSEN = ".world-chosen.json"  # the folder in which the world is to begin, until it can
WORK_DIRECTORY = "work-directory.json"
SETTING = "workspace_path"
HELD = "close the programs that are in that folder or have a file of it open, such as a terminal, then: the-harness host restart"


def places(identity: state.Identity) -> tuple[Path, Path] | None:
    """Where the files and the storage of the world are, if it is not upgraded yet; else None."""
    directory = identity.directory.resolve()
    if identity.chosen_world() is not None:
        return None
    world, ahead = directory / "world", directory / NEXT
    if ahead.is_dir():
        return ahead, ahead / STORAGE if (ahead / STORAGE).is_dir() else world
    if has_storage(world):
        return None
    if not (directory / "workspace").is_dir() and not (world / "world.db").is_file() and not (world / "model.json").is_file() and _named(identity) is None:
        return None
    return _files(identity, directory), world


def _named(identity: state.Identity) -> str | None:
    return (identity._own_settings().get("agent") or {}).get(SETTING)


def _files(identity: state.Identity, directory: Path) -> Path:
    kept = read(directory / "world" / WORK_DIRECTORY, None, recover=True)
    named = Path(str((kept.get("path") if isinstance(kept, dict) else _named(identity)) or "").strip()).expanduser()
    return named.resolve() if named.is_absolute() else directory / "workspace"


def upgrade(identity: state.Identity) -> bool:
    """Bring the world of an identity, which is not open, into its one directory. Whether anything was to be done. A WorkspaceError says what is
    missing for it; then all is as it was. One says too which folder cannot be moved, as another program holds it; then the upgrade goes on from there
    the next time."""
    if (found := places(identity)) is None:
        _forget(identity)
        return False
    directory = identity.directory.resolve()
    world, ahead = directory / "world", directory / NEXT
    if not ahead.is_dir() and not _gather(identity, directory, found[0]):
        _forget(identity)
        return True
    if not (ahead / STORAGE).is_dir():
        if world.is_dir():
            (world / WORK_DIRECTORY).unlink(missing_ok=True)
            _rename(world, ahead / STORAGE)
        else:
            (ahead / STORAGE).mkdir()
    _rename(ahead, world)
    _forget(identity)
    identity.invalidate_workspace_usage()
    return True


def _gather(identity: state.Identity, directory: Path, files: Path) -> bool:
    """Have the files of the world in `NEXT`. False if the world has not begun and begins in the folder that was named."""
    default, ahead = files == directory / "workspace", directory / NEXT
    begun = (directory / "world" / "world.db").is_file()
    if not default and not begun and _begins_there(identity, directory, files):
        return False
    if default:
        files.mkdir(exist_ok=True)
    elif not begun or (over := _over(identity, files)) is not None:
        if begun:
            _LOG.warning("the files in %s are not brought into the world of %s: it overlaps %s, %s of %s", files, identity.id, *over)
        ahead.mkdir()
        return True
    elif not files.is_dir():
        raise state.WorkspaceError(f"the work directory {files} is not there", "put it back or connect its disk, then: the-harness host restart")
    if kept_back := next((entry for entry in os.listdir(files) if is_storage(entry)), None):
        raise state.WorkspaceError(f"{files / kept_back} has a name that is kept for the world", "rename it, then: the-harness host restart")
    if begun:
        _keep_strengths(identity)
    if default:
        _rename(files, ahead)
        return True
    copy = directory / COPY
    rmtree_force(copy)
    try:
        _copy(files, copy)
        _rename(copy, ahead)
    except BaseException:
        rmtree_force(copy, ignore_errors=True)
        raise
    return True


def _over(identity: state.Identity, files: Path) -> tuple[Path, str, str] | None:
    """What a folder overlaps in which the files of this world cannot be: that is so of one that is named in a backup from elsewhere."""
    if (found := state.work_directory_over(files, identity.root, besides=identity.id)) is not None:
        return found[1], "the work directory", found[0]
    if (found := state.connected_folder_over(files, identity.root)) is not None:
        return found[1], "connected in the Terminal", found[0]
    return None


def _keep_strengths(identity: state.Identity) -> None:
    """What was cut short in the world is undone, and the strengths of all files are determined: their copies appear at another time."""
    from harness_agent.runtime import life_world

    try:
        life_world.keep_strengths(identity)
    except Exception as error:
        if not life_world.unreadable(error):
            raise
        # Its storage is damaged. It is put aside when the world is opened, and the files stay.


def _begins_there(identity: state.Identity, directory: Path, place: Path) -> bool:
    note, world = directory / CHOSEN, directory / "world"
    if read(note, None, recover=True) == str(place):  # it was cut short
        rmtree_force(place / STORAGE)
    try:
        place = state.usable_work_directory(place, identity.root, besides=identity.id)
        save(note, str(place))
        (place / STORAGE).mkdir(parents=True)
    except (OSError, ValueError) as error:
        note.unlink(missing_ok=True)
        _LOG.warning("the work directory of %s is the default one: %s", identity.id, error)
        return False
    if world.is_dir():
        shutil.copytree(world, place / STORAGE, ignore=lambda _folder, _names: (WORK_DIRECTORY,), dirs_exist_ok=True)
    identity.choose_world(place)
    return True


def _forget(identity: state.Identity) -> None:
    """Nothing says any more where the files were."""
    if _named(identity) is not None:
        identity._write_setting(SETTING, None)
    if (note := identity.directory / CHOSEN).is_file() and identity.chosen_world() is not None:
        rmtree_force(identity.directory / "world")
        note.unlink()
    try:
        (identity.directory / "workspace").rmdir()
    except OSError:
        pass  # it is not there, or has files that were never objects of this world


def _rename(old: Path, new: Path) -> None:
    for attempt in range(6):
        try:
            os.rename(old, new)
            return
        except PermissionError as error:  # on Windows another program can be looking at it
            if attempt == 5:
                # It stays so as long as a program is in that folder, a terminal for one, or has a file of it open.
                raise state.WorkspaceError(f"{old} cannot be moved: {error.strerror or error}", HELD) from error
            time.sleep(0.15 * (attempt + 1))


def _copy(old: Path, new: Path) -> None:
    """Copy a folder with all files and folders in it. A link is no object: one that cannot be made anew is left out."""
    from harness_agent.world.backends import is_link, literal

    ahead = [(literal(old), literal(new))]
    while ahead:
        source, target = ahead.pop()
        os.mkdir(target)
        with os.scandir(source) as entries:
            for entry in entries:
                found, there = os.lstat(entry.path), os.path.join(target, entry.name)
                if is_link(found):
                    try:
                        os.symlink(os.readlink(entry.path), there, target_is_directory=os.path.isdir(entry.path))
                    except OSError as error:
                        _LOG.warning("the link %s is not copied: %s", entry.path, error)
                elif stat.S_ISDIR(found.st_mode):
                    ahead.append((entry.path, there))
                elif stat.S_ISREG(found.st_mode):
                    shutil.copy2(entry.path, there)
    if _listed(old) != _listed(new):
        raise OSError(f"not all that is in {old} was copied")


def _listed(folder: Path) -> dict[str, int | None]:
    """The files and folders in a folder, by their paths there, with how large each file is."""
    from harness_agent.world.backends import is_link, literal

    found, base = {}, literal(folder)
    ahead = [base]
    while ahead:
        with os.scandir(ahead.pop()) as entries:
            for entry in entries:
                one = os.lstat(entry.path)
                if is_link(one):
                    continue
                if stat.S_ISDIR(one.st_mode):
                    ahead.append(entry.path)
                if stat.S_ISDIR(one.st_mode) or stat.S_ISREG(one.st_mode):
                    found[os.path.relpath(entry.path, base)] = one.st_size if stat.S_ISREG(one.st_mode) else None
    return found

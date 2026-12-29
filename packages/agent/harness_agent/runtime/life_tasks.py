"""The tasks of an agent's world as a frontend shows them, and what is kept of them beside the world. They are read without a program
being executed.

What a person at a frontend does with them, creating and claiming, goes the way of every other participant (`Exchange.event`).

The tasks of one world concern the agents of others, which are told of them (`world_tasks`): `told_to` and `told_before` are what that reads here, and `changed` is
called whenever something was done with the tasks.

That a task was completed by a call follows from the records of the world, which are gone with a world that cannot be read. So
the call is noted in a file beside the world as soon as it completed the task (`LifeTasks.world_changed`), for the world that comes after it. For the introduction it is also noted by the
component, since a task of it can be done before it appears.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from harness_agent.app import AGENT, APP, NOT_SENT, ObjectStore, exchanged, natives, participant_name
from harness_agent.app.component import mine
from harness_agent.app.group_chat import NAME as GROUP_CHAT
from harness_agent.app.showcase import NAME as SHOWCASE
from harness_agent.app.tasks import KEPT, NAME, RECEIVE, component_of, done_by_call, introduction, shown, told_before, told_of, told_to
from harness_agent.app.conversations import SENDING
from harness_agent.memory.state import read, save
from harness_agent.runtime.group_platforms import platform_of
from harness_agent.runtime.life_calendar import CALENDAR, PERSON
from harness_agent.runtime.world_outside import INTERRUPTED
from harness_agent.world import NoSuchObject, World, WorldError
from harness_agent.world.programs import RECORDS, outgoing_text

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

TASKS = f"/{APP}/{NAME}"
AT_ONCE = 50_000  # characters of tasks of a world that was put aside, in one event, unless one task has more

# How the frontends call who created or claimed a task; everybody else by the name of the participant or the path of the object.
_BY = {participant_name(PERSON): "owner", f"/{AGENT}": "agent", f"/{APP}": "app"}


class _Reader:
    """What a program of the tasks is given as `me`, as far as that only reads."""

    def __init__(self, world: World) -> None:
        self._world, self._tasks = world, world.resolve(TASKS)

    def _at(self, path: str) -> Any:
        return self._world.resolve(path, self._world.location(self._tasks))

    def time(self) -> float:
        return self._world.time()

    def id(self, path: str) -> str | None:
        try:
            return self._at(path).id
        except NoSuchObject:
            return None

    def path(self, path: str | None = None) -> str | None:
        try:
            return self._world.path(self._tasks if path is None else self._at(path))
        except NoSuchObject:
            return None

    def content(self, path: str | None = None) -> dict[str, Any]:
        return self._world.content(self._tasks if path is None else self._at(path))

    def components(self) -> list[str]:
        return [name for name, _ in self._world.components(self._tasks)]

    def reads(self, path: str, program: str, arguments: dict[str, Any] | None = None) -> Any:
        try:
            return self._world.given_by(self.path(path) or path, program, arguments)
        except WorldError:
            return None

    def executions(self, *, path: str, program: str, after: int, failed: bool, since: float | None = None, caller: str | None = None) -> list[dict[str, Any]]:
        by = {} if caller is None else {"caller": self._at(caller)}
        found = self._world.executions(after, object=self._at(path), program=program, since=since, limit=RECORDS, failed=failed, **by)
        return [one.told() for one in found]


class LifeTasks:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._file: Path | None = None
        self._done: dict[str, dict[str, Any]] = {}  # by the number of a task, or the component that one of the introduction is about: the call that completed it
        self._after: int | None = None  # the last execution that was looked at; None: none of this world was
        self._last_of_tasks: int | None = None  # the last one of a program of the tasks by then
        self.changed: Callable[[], None] = lambda: None

    def open(self, folder: Path) -> None:
        """A world was opened, in this folder."""
        self._file, self._after, self._last_of_tasks = folder / "tasks-done.json", None, None
        self._done = read(self._file, {}, recover=True)

    def world_changed(self) -> None:
        """Note which tasks were completed since the last time: by a call, or as it became known that what a call asked for was done."""
        life = self._life
        with life._world_lock:
            world = life.world
            if world is None:
                return
            last, before = life._last_execution(), self._after
            if last == before:
                return
            me, calls = _Reader(world), None
            if before is None:
                numbers = me.components()
            else:
                calls = {(one.path, one.program) for one in world.executions(before) if one.caller is not None}
                numbers = {number for name, entries in me.content()["lists"].items() if calls and name.startswith("claimed /") for number in entries}
            tasks = {number: me.content(mine(me, number)) for number in numbers if number not in self._done and me.id(mine(me, number)) is not None}  # while they are brought here, not all are there
            found = {}
            for name, task in (tasks | {name: task for name, task in introduction(me).items() if name not in self._done}).items():
                when = task["done_when"]
                if when and (calls is None or any((when["object"], program) in calls for program in when["programs"]) or (component_of(when["object"]), RECEIVE) in calls) \
                        and (done := done_by_call(me, task)):
                    found[name] = done
            if found:
                self._done |= found
                save(self._file, self._done)
            self._after = last
            of_tasks = next((one.number for one in world.executions(object=world.resolve(TASKS), limit=1, latest_first=True)), 0)
            changed, self._last_of_tasks = bool(found) or of_tasks != self._last_of_tasks, of_tasks
        if changed:
            self.changed()

    def told_to(self, participant: dict[str, str], known: Iterable[str]) -> list[dict[str, Any]]:
        """What is to be told of the tasks of this world to a participant: of those that concern it, and of those it knows, by their paths. As this world has it."""
        with self._life._world_lock:
            if self._life.world is None:
                return []
            me = _Reader(self._life.world)
            found = {one["task"]: one for one in told_to(me, participant)}
            for path in known:
                if path not in found and (one := told_of(me, path.rpartition("/")[2])) is not None:
                    found[path] = one
        return sorted(found.values(), key=lambda one: int(one["task"].rpartition("/")[2]))

    def told_before(self, participant: dict[str, str]) -> dict[str, str] | None:
        """What this world was told of the board of a participant (`harness_agent.app.tasks.told_before`); None if it cannot be told more now."""
        with self._life._world_lock:
            return None if self._life.world is None else told_before(_Reader(self._life.world), participant)

    def bring_from(self, aside: Path, moved: dict[str, str]) -> None:
        """Have the tasks of a world that was put aside in this one, each with its number, in place of those this world began with, and
        what they wait for. `moved` has the new paths of the entries and the works that are here again. A link to what is not here,
        or cannot be told to be the same, leads nowhere."""
        life = self._life
        if not (aside / "app.db").is_file():
            return
        store = ObjectStore(aside / "app.db", natives())
        try:
            tasks = store.component(store.top, NAME)
            if tasks is None:
                return
            whole = store.content(tasks)
            if not whole["introduction"]:  # that world did not begin
                return
            found = {number: store.content(key) for number, key in store.components(tasks)} | {number: one["task"] for number, one in whole.get("coming", {}).items()}
            found = {number: found[number] for number in sorted(found, key=int)}
        finally:
            store.close()
        done = {number: call | {"number": None} for number, call in read(aside / "tasks-done.json", {}, recover=True).items()}  # of a record there
        after = life._last_execution()
        kept = {number: self._as_it_was(own, done.get(number), after, moved) for number, own in found.items()}
        own = _without(whole, "startup", "waits", "coming")
        for board in own.get("boards", {}).values():
            board["sending"] = []
        introduced = {task["done_when"]["object"].rpartition("/")[2]: done[number] for number, task in found.items() if task["group"] and number in done}
        first = {"own": own, "waits": whole.get("waits") or [], "introduction": {"after": after, "done": introduced | {name: call for name, call in done.items() if not name.isdigit()}}}
        part: dict[str, Any] = {}
        size = 0
        for number, task in kept.items():
            length = len(outgoing_text(task))
            if part and size + length > AT_ONCE:
                self._kept(**first, tasks=part)
                first, part, size = {}, {}, 0
            part[number], size = task, size + length
        self._kept(**first, tasks=part)
        self._done, self._after = done, None
        save(self._file, done)

    def _kept(self, **content: Any) -> None:
        occurred = self._life._world_event(exchanged(NAME, KEPT, content=content))
        if not occurred.entered:
            raise WorldError(occurred.reason)

    @staticmethod
    def _as_it_was(own: dict[str, Any], done: dict[str, Any] | None, after: int, moved: dict[str, str]) -> dict[str, Any]:
        task = _without(own)
        if (task.get("sent") or {}).get("state") == SENDING:
            task["sent"] |= {"state": NOT_SENT, "reason": INTERRUPTED}
        links, nowhere = {}, {}
        for name in ("delivers", "target"):
            if (path := task[name]) is None:
                continue
            if (new := _path_now(path, moved)) is None:
                nowhere[name] = path
            else:
                links[name] = task[name] = new
        if task["done_when"]:
            task["done_when"] |= {"object": _path_now(task["done_when"]["object"], moved) or task["done_when"]["object"]}
            if task["claim"]:
                task["claim"] |= {"after": after} | ({"done": done} if done else {})
        return {"content": task, "links": links, "nowhere": nowhere}


def _without(own: dict[str, Any], *names: str) -> dict[str, Any]:
    """The content of an object without its programs, which it gets where it is created."""
    return {name: value for name, value in own.items() if name not in ("programs", "permissions", *names)}


def _path_now(path: str, moved: dict[str, str]) -> str | None:
    """Where what was at a path in a world that was put aside is now; None if that is not known. The entries of the calendar and the
    works have other numbers, and so have the messages of a group that its platform gave again."""
    steps = path.split("/")
    if path.startswith((f"{CALENDAR}/", f"/{APP}/{SHOWCASE}/")):
        return moved.get(path)
    if path.startswith(f"/{APP}/{GROUP_CHAT}/") and len(steps) > 4 and platform_of({"platform": unquote(steps[3].partition(":")[0])}).has_messages:
        return None
    return path


def _by(participant: dict[str, str] | None) -> str | None:
    if participant is None:
        return None
    name = participant["object"] if "object" in participant else participant_name(participant)
    return _BY.get(name, name)


def rows(life: Life) -> list[dict[str, Any]] | None:
    """The tasks that have appeared, the latest first; None if no world is open. `claimable`: whether the person at a frontend can
    claim it."""
    with life._world_lock:
        if life.world is None:
            return None
        found = shown(_Reader(life.world), PERSON)
    return [{"id": one["task"], "text": one["text"], "state": one["state"], "by": _by(one["creator"]), "claimed_by": _by(one["claimed_by"]),
             "assigned_to": _by(one["assigned_to"]), "appeared": one["appeared"], "delivers": one["delivers"], "claimable": one["claimable"]}
            for one in reversed(found)]

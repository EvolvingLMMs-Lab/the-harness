"""What happens in the world, handed on to the behaviour tree, and what the turns of the model do with the objects of the App.

The behaviour tree and the turns are outside the world, and the tree works on events of its own, such as `calendar.due`. This
hands on to it what happens in the world meanwhile. Once the nodes of the tree wait for the events of the world themselves, there
is nothing to hand on, and this module goes.

A component of the App has its lines in three tables, and nothing else here knows a component:

- `HAPPENED`, by the component and what happened: `tell(life, happened)`. What happened is either what the App made of an external
  event, `{"component", "kind", "object", ...}` as the Agent takes it, or that a program of an object was executed for a clock
  event: then `kind` is the name of the program and `object` the path of its object. `tell` reads in the world what it needs, changes
  nothing there, and gives the tree the event it knows (`Life.world_event_for_tree`). False says that the tree does not
  take it now: it is told again with every tick, over a restart too, until `tell` returns anything else.
- `BEFORE`, by the component and the name of a program of it: `check(life, chat, path, arguments)`, before a turn in `chat` calls the
  program. It raises `WorldError` if that turn may not.
- `AFTER`, the same: `note(life, chat, execution)`, once a turn has called it and that took effect.

`AT_REST` names those of `HAPPENED` that are told also while the tree is at rest: what they are given to keeps them until then itself.

What has no line in a table is done without anything of the kind.
"""

from __future__ import annotations

import threading
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.app import APP
from harness_agent.app.browser import NAME as BROWSER, NEW_ITEM
from harness_agent.app.calendar import CHANGE, CREATE, NAME as CALENDAR, REMOVE
from harness_agent.app.chat import MESSAGE, NAME as CHAT
from harness_agent.app.group_chat import JOIN, LEAVE, NAME as GROUP_CHAT
from harness_agent.app.showcase import COMMENT, NAME as SHOWCASE, REMOVE as REMOVE_WORK
from harness_agent.memory.state import read, save
from harness_agent.runtime import group_platforms, life_calendar, life_chat, life_feeds, life_showcase
from harness_agent.world import CLOCK_EVENT, Event, Execution

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

HAPPENED: dict[tuple[str, str], Callable[[Life, dict[str, Any]], Any]] = {
    (CALENDAR, life_calendar.COME_DUE): life_calendar.came_due,
    (BROWSER, NEW_ITEM): life_feeds.new_item,
    (CHAT, MESSAGE): life_chat.message_came,
    (GROUP_CHAT, MESSAGE): group_platforms.message_came,
}
AT_REST = {(CHAT, MESSAGE), (GROUP_CHAT, MESSAGE)}
BEFORE: dict[tuple[str, str], Callable[[Life, str, str, dict[str, Any]], None]] = {
    (CALENDAR, CHANGE): life_calendar.may_change,
    (CALENDAR, REMOVE): life_calendar.may_change,
    (CHAT, "send"): life_chat.may_send,
    (GROUP_CHAT, "send"): group_platforms.may("send"),
    (GROUP_CHAT, JOIN): group_platforms.may(JOIN),
    (GROUP_CHAT, LEAVE): group_platforms.may(LEAVE),
}
AFTER: dict[tuple[str, str], Callable[[Life, str, Execution], None]] = {
    (CALENDAR, CREATE): life_calendar.turn_created,
    (CALENDAR, CHANGE): life_calendar.turn_changed,
    (CALENDAR, REMOVE): life_calendar.turn_removed,
    (SHOWCASE, life_showcase.PUBLISH): life_showcase.turn_published,
    (SHOWCASE, COMMENT): life_showcase.turn_commented,
    (SHOWCASE, REMOVE_WORK): life_showcase.turn_removed,
}


def component_of(path: str) -> str | None:
    """The name of the component of the App that a path leads to or into."""
    steps = path.split("/")
    return steps[2] if len(steps) > 2 and steps[1] == APP else None


def _by_clock(execution: Execution) -> dict[str, Any] | None:
    if execution.cause != Event(CLOCK_EVENT):
        return None
    return {"component": component_of(execution.path), "kind": execution.program, "object": execution.path}


class Onward:
    """What happened in the world of a life and its tree was not told yet. `file` keeps it, and is beside the world whose paths it holds."""

    def __init__(self, life: Life, file: Path) -> None:
        self._life, self._file = life, file
        self._left: list[dict[str, Any]] = read(file, [], recover=True)
        self._telling = threading.RLock()  # so that nothing is told twice

    def happened(self, happened: dict[str, Any] | None) -> None:
        """Something happened; the tree is told by the next `tell`."""
        if happened is None or (happened["component"], happened["kind"]) not in HAPPENED or happened in self._left:
            return
        self._left.append(happened)
        save(self._file, self._left)

    def clock_event(self, executions: list[Execution]) -> None:
        """A clock event had these executed."""
        for execution in executions:
            self.happened(_by_clock(execution))

    def waits(self, component: str, kind: str, object: str) -> bool:
        """Whether the tree is still to be told that this happened."""
        return {"component": component, "kind": kind, "object": object} in self._left

    def tell(self, component: str | None = None, *, at_rest: bool = False) -> None:
        """Tell the tree what is left, or of that only what happened in one component. `at_rest`: it takes no events now, except for
        those that are kept for it elsewhere."""
        with self._telling:
            for happened in list(self._left):
                if component not in (None, happened["component"]) or at_rest and (happened["component"], happened["kind"]) not in AT_REST:
                    continue
                try:
                    told = HAPPENED[happened["component"], happened["kind"]](self._life, happened) is not False
                except Exception:  # it fails again the next time too
                    traceback.print_exc()
                    told = True
                if told:
                    self._left.remove(happened)
                    save(self._file, self._left)

"""How the boards of tasks in the worlds of the agents of this host meet (`harness_agent.app.tasks`). `Exchange` has one of these.

Out: what a world sends out for the board of another agent occurs there as an external event from the account of the sender, the same one as from every other participant: `CREATE` and `CLAIM`.
What that board says is the answer. The person at the frontends has no world, and no board.

In: whenever something is done with the tasks of a world, every other agent that runs here is told of those on that board that concern it and are another than it knows, one external event `TOLD`
for each. What it knows is in its own world, so one that was away, or whose world is another, is told in the same way when its world goes on. CHOICES, REPLACEABLE: that they are told, and
that it is every agent of this host.

A participant has another name in another world: what the one calls `/Agent` is its account for the others, and the account of this one is `/Agent` here. All other objects of a world are of
the account of its agent, too. A path of another world is only a text (`harness_agent.app.tasks.programs`).
"""

from __future__ import annotations

import logging
import threading
import weakref
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from harness_agent.app import AGENT, SENT
from harness_agent.app.exchange import event_key
from harness_agent.app.tasks import CLAIM, CREATE, NAME, TOLD, is_new
from harness_agent.runtime.world_outside import Held, NotDone, Request
from harness_agent.world import Occurred

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

_LOG = logging.getLogger(__name__)
ITSELF = {"object": f"/{AGENT}"}


class TaskBoards:
    """`event(account, agent, component, kind, ...)` has what a participant does occur in the world of an agent, as `Exchange.event`; `occur(life, account, component, kind, ...)` has it
    occur in the world of a life that goes on, and gives what became of it, None if that is not known."""

    def __init__(self, platform: str, event: Callable[..., Occurred], occur: Callable[..., Occurred | None]) -> None:
        self._platform, self._event, self._occur = platform, event, occur
        self._lives: weakref.WeakSet[Life] = weakref.WeakSet()
        self._lock = threading.Lock()  # nothing is done in a world while it is held
        self._ahead: weakref.WeakKeyDictionary[Life, list[Life]] = weakref.WeakKeyDictionary()  # of whose boards each is to be told, for those that a thread tells now
        self._later: weakref.WeakKeyDictionary[Life, weakref.WeakSet[Life]] = weakref.WeakKeyDictionary()  # and once it knows what became of what it sent there

    def connect(self, life: Life) -> None:
        with self._lock:
            self._lives.add(life)
        life.world_tasks.changed = lambda: self._changed(life)
        life.when_world_goes_on(lambda: self._goes_on(life))

    # Performers: what the world of an agent sends out.

    def send_created(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        account, content = self._to(request), dict(request.content)
        if (assigned := content.get("assigned_to")) is not None:
            content["assigned_to"] = self._called(assigned, sender.identity.id, account)
        self._send(sender, account, CREATE, content=content, id=request.id)
        return SENT, {"event": event_key({"kind": CREATE, "participant": self._participant(sender.identity.id), "id": request.id})}

    def send_claimed(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        self._send(sender, self._to(request), CLAIM, object=request.content["task"])
        return SENT, {}

    def _to(self, request: Request) -> str:
        participant = request.value["participant"]
        if participant["platform"] != self._platform:
            raise NotDone(f"nothing here sends to the platform {participant['platform']!r}")
        return participant["account"]

    def _send(self, sender: Life, account: str, kind: str, **value: Any) -> None:
        occurred = self._event(sender.identity.id, account, NAME, kind, **value)
        if not occurred.entered and not isinstance(occurred, Held):
            raise NotDone(occurred.reason or "it did not enter")

    # Who is who.

    def _participant(self, account: str) -> dict[str, str]:
        return {"platform": self._platform, "account": account}

    def _called(self, participant: Any, here: str, there: str) -> Any:
        """What a participant that the world of the agent `here` names is called in that of the agent `there`."""
        if participant == self._participant(there):
            return ITSELF
        return self._participant(here) if participant == ITSELF else participant

    def _told(self, one: dict[str, Any], here: str, there: str) -> dict[str, Any]:
        """A task of the board of `here` as `there` is told of it."""
        def called(participant: dict[str, str] | None) -> dict[str, str] | None:
            return participant and self._called(ITSELF if "object" in participant else participant, here, there)

        return one | {name: called(one[name]) for name in ("creator", "assigned_to")} | {"claim": one["claim"] and one["claim"] | {"participant": called(one["claim"]["participant"])}}

    # Telling the agents.

    def _goes_on(self, life: Life) -> None:
        """What the others were told while the world of this life was stopped, or before it was opened, it did not get."""
        with self._lock:
            others = [other for other in self._lives if other is not life]
        self._tell(life, others)
        self._changed(life)

    def _changed(self, life: Life) -> None:
        """Something was done with the tasks of the world of this life."""
        with self._lock:
            others, later = [other for other in self._lives if other is not life and other.alive], list(self._later.pop(life, ()))
        for other in others:
            self._tell(other, [life])
        self._tell(life, later)

    def _tell(self, life: Life, boards: list[Life]) -> None:
        with self._lock:
            if not boards or life.closing.is_set():
                return
            begun = life in self._ahead
            ahead = self._ahead.setdefault(life, [])
            ahead += [board for board in boards if board not in ahead]
            if begun:
                return
        threading.Thread(target=self._deliver_all, args=(life,), name=f"tasks-{life.identity.id}", daemon=True).start()

    def _deliver_all(self, life: Life) -> None:
        while True:
            with self._lock:
                if not self._ahead.get(life) or life.closing.is_set():
                    self._ahead.pop(life, None)
                    return
                board = self._ahead[life].pop(0)
            try:
                self._deliver(life, board)
            except Exception:
                _LOG.warning("%s was not told of the tasks of %s", life.identity.id, board.identity.id, exc_info=True)

    def _deliver(self, life: Life, board: Life) -> None:
        """Have the world of a life know the tasks of the board of another that concern it, as they are now."""
        here, there = board.identity.id, life.identity.id
        if not board.alive or here == there:
            return
        with self._lock:  # before it is looked at: what became of what was sent can come at any moment
            self._later.setdefault(life, weakref.WeakSet()).add(board)
        if life._world_stopped or (before := life.world_tasks.told_before(self._participant(here))) is None:
            return  # it is told when its world goes on, or when it knows that
        with self._lock:
            self._later.get(life, weakref.WeakSet()).discard(board)
        for one in board.world_tasks.told_to(self._participant(there), before):
            told = self._told(one, here, there)
            if not is_new(told, before.get(told["task"])):
                continue
            occurred = self._occur(life, here, NAME, TOLD, content=told)
            if occurred is None or life._world_stopped or life.closing.is_set():
                return
            if not occurred.entered:
                _LOG.warning("%s does not take a task of %s: %s", there, here, occurred.reason)

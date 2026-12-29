"""How the boards of tasks in the worlds of the agents of this host meet (`harness_agent.app.tasks`). `Exchange` has one of these.

Out: what a world sends out for the board of another agent occurs there as an external event from the account of the sender, the same one as from every other participant: `CREATE` and `CLAIM`.
What that board says is the answer. The person at the frontends has no world, and no board.

In: whenever something is done with the tasks of a world, every other agent that runs here is told of those on that board that concern it and are another than it knows, one external event `TOLD`
for each. What it knows is in its own world, so one that was away, or whose world is another, is told in the same way when its world goes on (`Missed`). CHOICES, REPLACEABLE: that they are told, and
that it is every agent of this host.

A participant has another name in another world: what the one calls `/Agent` is its account for the others, and the account of this one is `/Agent` here. All other objects of a world are of
the account of its agent, too. A path of another world is only a text (`harness_agent.app.tasks.programs`).
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Callable, Iterator
from functools import partial
from typing import TYPE_CHECKING, Any

from harness_agent.app import SENT
from harness_agent.app.exchange import event_key, exchanged
from harness_agent.app.tasks import CLAIM, CREATE, NAME, TOLD, is_new
from harness_agent.runtime.life_component import Missed
from harness_agent.runtime.who import AGENT_ITSELF, PLATFORM
from harness_agent.runtime.world_outside import Held, NotDone, Request
from harness_agent.world import Occurred

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life


class TaskBoards:
    """`event(account, agent, component, kind, ...)` has what a participant does occur in the world of an agent, as `Exchange.event`."""

    def __init__(self, event: Callable[..., Occurred]) -> None:
        self._event = event
        self._lives: weakref.WeakSet[Life] = weakref.WeakSet()
        self._lock = threading.Lock()  # nothing is done in a world while it is held
        self._later: weakref.WeakKeyDictionary[Life, weakref.WeakSet[Life]] = weakref.WeakKeyDictionary()  # of whose boards each is told once it knows what became of what it sent there

    def connect(self, life: Life) -> None:
        with self._lock:
            self._lives.add(life)
        life.world_tasks.changed = lambda: self._changed(life)
        life.world_tasks.missed = Missed(life, "tasks of the others", partial(self._lacking, life))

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
        if participant["platform"] != PLATFORM:
            raise NotDone(f"nothing here sends to the platform {participant['platform']!r}")
        return participant["account"]

    def _send(self, sender: Life, account: str, kind: str, **value: Any) -> None:
        occurred = self._event(sender.identity.id, account, NAME, kind, **value)
        if not occurred.entered and not isinstance(occurred, Held):
            raise NotDone(occurred.reason or "it did not enter")

    # Who is who.

    def _participant(self, account: str) -> dict[str, str]:
        return {"platform": PLATFORM, "account": account}

    def _called(self, participant: Any, here: str, there: str) -> Any:
        """What a participant that the world of the agent `here` names is called in that of the agent `there`."""
        if participant == self._participant(there):
            return AGENT_ITSELF
        return self._participant(here) if participant == AGENT_ITSELF else participant

    def _told(self, one: dict[str, Any], here: str, there: str) -> dict[str, Any]:
        """A task of the board of `here` as `there` is told of it."""
        def called(participant: dict[str, str] | None) -> dict[str, str] | None:
            return participant and self._called(AGENT_ITSELF if "object" in participant else participant, here, there)

        return one | {name: called(one[name]) for name in ("by", "assigned_to")} | {"claim": one["claim"] and one["claim"] | {"participant": called(one["claim"]["participant"])}}

    # Telling the agents.

    def _changed(self, life: Life) -> None:
        """Something was done with the tasks of the world of this life."""
        for other in self._others(life):
            other.world_tasks.missed.look((life, None))
        with self._lock:
            later = list(self._later.pop(life, ()))
        for board in later:
            life.world_tasks.missed.look((board, None))

    def _others(self, life: Life) -> list[Life]:
        with self._lock:
            return [other for other in self._lives if other.alive and other.identity.id != life.identity.id]

    def _lacking(self, life: Life, of: tuple[Life, list[dict[str, Any]] | None] | None) -> Iterator[Callable[[], None]]:
        """What the world of a life does not know of the board of another, or of all: the tasks that concern it. `of` is whose board it is, and those tasks as that one says they are;
        without them it is asked to say so."""
        for board, tasks in [(other, None) for other in self._others(life)] if of is None else [of]:
            by = self._participant(board.identity.id)
            with self._lock:  # before it is looked at: what became of what was sent can come at any moment
                self._later.setdefault(life, weakref.WeakSet()).add(board)
            if (before := life.world_tasks.told_before(by)) is None:
                continue  # it is told when it knows that
            with self._lock:
                self._later.get(life, weakref.WeakSet()).discard(board)
            if tasks is None:
                board.in_turn(partial(self._say, board, life, list(before)))
                continue
            for one in tasks:
                told = self._told(one, board.identity.id, life.identity.id)
                if is_new(told, before.get(told["task"])):
                    yield partial(self._tell, life, by, told)

    def _say(self, board: Life, life: Life, known: list[str]) -> None:
        """In the thread of the loop of `board`: neither waits for the world of the other."""
        life.world_tasks.missed.look((board, board.world_tasks.told_to(self._participant(life.identity.id), known)))

    @staticmethod
    def _tell(life: Life, by: dict[str, str], told: dict[str, Any]) -> None:
        occurred = life._world_event(exchanged(NAME, TOLD, participant=by, content=told))
        if not occurred.entered:
            life._world_warning(f"a task of {by['account']} is not known here: {occurred.reason}")

"""The platform of this host: where what one participant does reaches the App of an agent.

It is outside every world, and all that goes from one participant on it to another goes through here. A participant is
`{"platform": PLATFORM, "account": account}` (`harness_agent.app.exchange`): each agent has the id of its identity as the
account, and the person at the desktop app, the terminal chat or the command line has `USER`, which no identity can have as
its id.

In: `Exchange.event` has what a participant does occur as an external event in the world of an agent. Who the participant
is follows from the connection it came by, the route of the frontends or the world of an agent, and never from what is said.

Out: `Exchange.connect` has a life give the performers here what its world sends out (`Life.register_outside`). For what
another component sends to a participant there is one more line in `Exchange.__init__`.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from harness_agent.app import SENT, exchanged
from harness_agent.app.chat import MESSAGE, NAME as CHAT
from harness_agent.runtime.world_outside import NotDone, Request
from harness_agent.world import Occurred

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

PLATFORM = "harness"
USER = "@user"
ANSWER = 60.0  # seconds a world has to take an event

# How something reaches a participant from the life whose world sends it. Raises `NotDone` if it does not.
Way = Callable[["Life", Request], None]


class Exchange:
    """`running(account)` gives the life of an agent, or None if there is none now."""

    def __init__(self, running: Callable[[str], Life | None]) -> None:
        self._running = running
        self._ways: dict[str, Way] = {USER: _shown_at_the_frontends}  # of the participants that have no world
        self._performers = {(CHAT, MESSAGE): self._to_participant}

    def connect(self, life: Life) -> None:
        """From now on what the world of this life sends to participants here is sent by this."""
        for (component, kind), performer in self._performers.items():
            life.register_outside(component, kind, partial(performer, life))

    def event(self, account: str, agent: str, component: str, kind: str, *, content: dict[str, Any] | None = None,
              object: str | None = None, id: str | None = None) -> Occurred:
        """The participant with this account did something in the App of an agent. Returns whether it entered the world of the
        agent, and if not the reason. `account` is given by the code that holds the connection the event came by."""
        life = self._running(agent)
        if life is None:
            return Occurred(False, f"no agent {agent!r} is running here")
        participant = {"platform": PLATFORM, "account": account}
        value = exchanged(component, kind, participant=participant, content=content, object=object, id=id)
        return life.world_event(value, wait=ANSWER) or Occurred(
            False, f"{agent!r} did not answer in {ANSWER:g} seconds; it can still arrive")

    # Performers.

    def _to_participant(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        """What is for one participant, which the value names."""
        participant = request.value["participant"]
        if participant["platform"] != PLATFORM:
            raise NotDone(f"nothing here sends to the platform {participant['platform']!r}")
        self._ways.get(participant["account"], self._into_the_world)(sender, request)
        return SENT, {}

    def _into_the_world(self, sender: Life, request: Request) -> None:
        value = request.value
        occurred = self.event(sender.identity.id, value["participant"]["account"], value["component"], value["kind"],
                              content=value["content"], id=request.id)
        if not occurred.entered:
            raise NotDone(occurred.reason or "it did not enter")


def _shown_at_the_frontends(sender: Life, _request: Request) -> None:
    """The frontends read it in the world it is sent from. They are told that there is something new."""
    sender.chats.notify()

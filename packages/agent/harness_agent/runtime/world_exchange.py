"""The platform of this host: where what one participant does reaches the App of an agent.

It is outside every world, and all that goes from one participant on it to another goes through here. A participant is
`{"platform": PLATFORM, "account": account}` (`harness_agent.app.exchange`): each agent has the id of its identity as the
account, and the person at the desktop app, the terminal chat or the command line has `USER`, which no identity can have as
its id.

In: `Exchange.event` has what a participant does occur as an external event in the world of an agent. Who the participant
is follows from the connection it came by, the route of the frontends or the world of an agent, and never from what is said.

What participants say on who may call the programs of the App, on the requests that wait and on who may come in has an entrance of its own,
`Exchange.consent`, and `event` takes none of it: so none is given by what was meant to have something else occur. In the world it is an external event
like the others, and the object that takes it only looks at who the participant is.

Out: `Exchange.connect` has a life give the performers here what its world sends out (`Life.register_outside`). What goes out by something that was connected is sent there
(`LifeConnected`). For what another component sends to a participant there is one more line in `Exchange.__init__`.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.app import APP, SENT, exchanged
from harness_agent.app.chat import MESSAGE, NAME as CHAT
from harness_agent.app.consent import CONSENTS
from harness_agent.app.moments import COMMENT, LIKE, NAME as MOMENTS, POST
from harness_agent.app.showcase import COMMENT as WORK_COMMENT, NAME as SHOWCASE, REMOVE, WORK
from harness_agent.app.tasks import CLAIM, CREATE, NAME as TASKS
from harness_agent.app.terminal import CONNECT, NAME as TERMINAL
from harness_agent.memory.state import RETIRED, Identity, agents_root, identities
from harness_agent.places.showcase import SharedShowcase
from harness_agent.runtime import contents
from harness_agent.runtime.world_chat import object_there
from harness_agent.runtime.world_moments import Moments
from harness_agent.runtime.world_outside import Held, NotDone, Request
from harness_agent.runtime.world_showcase import ShowcasePlatform
from harness_agent.runtime.world_tasks import TaskBoards
from harness_agent.world import Occurred

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

PLATFORM = "harness"
USER = "@user"
ANSWER = 60.0  # seconds a world has to take an event

# How something reaches a participant from the life whose world sends it. Raises `NotDone` if it does not.
Way = Callable[["Life", Request], None]


def others_here(identity: Identity) -> list[dict[str, str]]:
    """The participants on this host other than an agent: the person at a frontend, and every other agent, whether it is running or not. One that moved to another computer is not here."""
    here = {USER} | {id for id in identities(identity.root) if not (identity.root / id / RETIRED).exists()}
    return [{"platform": PLATFORM, "account": one} for one in sorted(here - {identity.id})]


class Exchange:
    """`running(account)` gives the life of an agent, or None if there is none now."""

    def __init__(self, running: Callable[[str], Life | None]) -> None:
        self._running = running
        self._ways: dict[str, Way] = {USER: _shown_at_the_frontends}  # of the participants that have no world
        self._performers = {(CHAT, MESSAGE): self._to_participant}
        # What is looked at outside the world before it enters: each gives the content that enters, and raises a `Problem` if it is not to.
        self._checks: dict[tuple[str, str], Callable[[Life, Any], Any]] = {
            (TERMINAL, CONNECT): lambda life, content: life.world_terminal.checked(content),
            (CHAT, MESSAGE): lambda life, content: life.world_chat.checked(content)}
        self.moments = Moments(PLATFORM, USER)
        self._performers |= {(MOMENTS, POST): self.moments.post, (MOMENTS, COMMENT): self.moments.comment, (MOMENTS, LIKE): self.moments.like}
        self.showcase = ShowcasePlatform(SharedShowcase(agents_root().parent / "showcase"), partial(self._occur, hold=False))
        self._performers |= {(SHOWCASE, WORK): self.showcase.send_work, (SHOWCASE, WORK_COMMENT): self.showcase.send_comment,
                             (SHOWCASE, REMOVE): self.showcase.send_removal}
        self.tasks = TaskBoards(PLATFORM, lambda *who, **value: self.event(*who, **value), partial(self._occur, hold=False))
        self._performers |= {(TASKS, CREATE): self.tasks.send_created, (TASKS, CLAIM): self.tasks.send_claimed}

    def connect(self, life: Life) -> None:
        """From now on what the world of this life sends to participants here is sent by this."""
        for (component, kind), performer in self._performers.items():
            life.register_outside(component, kind, partial(performer, life))
        self.moments.connect(life)
        self.showcase.connect(life)
        self.tasks.connect(life)

    def event(self, account: str, agent: str, component: str, kind: str, *, content: dict[str, Any] | None = None,
              object: str | None = None, id: str | None = None, hold: bool = True) -> Occurred:
        """The participant with this account did something in the App of an agent. Returns whether it entered the world of the
        agent, and if not the reason; it is `Held` if that world is stopped, or without `hold` does not enter then. `account` is given by the code that holds the connection the event came by.
        A `Problem` if it was found outside the world that it is not to enter."""
        if kind in CONSENTS:
            raise Problem(f"{kind!r} does not come in here", "answer the request in the app or the terminal chat", code="consent_elsewhere")
        return self._enter(account, agent, component, kind, content=content, object=object, id=id, hold=hold)

    def consent(self, account: str, agent: str, object: str, kind: str, content: dict[str, Any], *, id: str | None = None) -> Occurred:
        """The same for one of `CONSENTS`, about the object at a path in the App of an agent."""
        if kind not in CONSENTS:
            raise Problem(f"{kind!r} is no consent", f"it is one of {', '.join(CONSENTS)}", code="no_consent")
        root, app, component, *_ = [*str(object).split("/"), "", "", ""]
        if object == f"/{APP}":
            component = APP
        if (root, app) != ("", APP) or not component:
            raise Problem(f"{object!r} is no object of the App", f"give a path such as /{APP}/{TERMINAL}", code="no_object")
        return self._enter(account, agent, component, kind, content=content, object=object, id=id)

    def _enter(self, account: str, agent: str, component: str, kind: str, *, content: Any, object: str | None, id: str | None, hold: bool = True) -> Occurred:
        life = self._running(agent)
        if life is None:
            return Occurred(False, f"no agent {agent!r} is running here")
        for what, check in self._checks.items():
            if what == (component, kind):
                content = check(life, content)
        return self._occur(life, account, component, kind, hold=hold, content=content, object=object, id=id) or Occurred(
            False, f"{agent!r} did not answer in {ANSWER:g} seconds; it can still arrive")

    @staticmethod
    def _occur(life: Life, account: str, component: str, kind: str, *, hold: bool = True, **value: Any) -> Occurred | None:
        """None: the world did not answer."""
        return life.world_event(exchanged(component, kind, participant={"platform": PLATFORM, "account": account}, **value), wait=ANSWER, hold=hold)

    # Performers.

    def _to_participant(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        """What is for one participant, which the value names."""
        participant = request.value["participant"]
        if participant["platform"] != PLATFORM:
            raise NotDone(f"nothing here sends to the platform {participant['platform']!r}")
        self._ways.get(participant["account"], self._into_the_world)(sender, request)
        return SENT, {"id": request.id}

    def _into_the_world(self, sender: Life, request: Request) -> None:
        value = request.value
        account, content, object = value["participant"]["account"], value["content"], None
        receiver = self._running(account)
        if receiver is not None:
            content = contents.handed_on(sender, receiver, content)
            object = object_there(sender, receiver, value["object"], PLATFORM)
        occurred = self.event(sender.identity.id, account, value["component"], value["kind"], content=content, object=object, id=request.id)
        if not occurred.entered and not isinstance(occurred, Held):
            raise NotDone(occurred.reason or "it did not enter")


def _shown_at_the_frontends(sender: Life, _request: Request) -> None:
    """The frontends read it in the world it is sent from. They are told that there is something new."""
    sender.chats.notify()

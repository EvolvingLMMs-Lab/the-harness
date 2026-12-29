"""How the showcase that the participants of this host share (`harness_agent.places.showcase`) and the ones in the worlds of the agents
meet. `Exchange` has one of these.

What a participant publishes, comments or removes is kept there first. Then every agent that runs here is told, except the one it
is from: each has it occur as an external event in its world. Each gets what happened after what it knows, in order, so one that was away,
or whose world is another, gets what it missed in the same way (`Missed`): the last ones, the works these are on, and all that concerns what it has.
"""

from __future__ import annotations

import threading
import uuid
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from harness_agent.app import SENT
from harness_agent.app.showcase import COMMENT, PUBLISHED, REMOVE, WORK
from harness_agent.places.showcase import SharedShowcase
from harness_agent.runtime import life_component
from harness_agent.runtime.life_component import Missed
from harness_agent.runtime.who import PLATFORM
from harness_agent.runtime.world_outside import NotDone, Request
from harness_agent.world import WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life


class ShowcasePlatform:
    def __init__(self, shared: SharedShowcase) -> None:
        self._shared = shared
        self._lives: weakref.WeakSet[Life] = weakref.WeakSet()
        self._lock = threading.Lock()

    def connect(self, life: Life) -> None:
        with self._lock:
            self._lives.add(life)
        life.showcase.missed = Missed(life, "works of the showcase", partial(self._lacking, life))

    # What a participant does. `account` is given by the code that holds the connection it came by.

    def publish(self, account: str, content: dict[str, Any], id: str | None = None) -> str:
        """Publish a work, or with the `id` of one another content for it. Gives the id."""
        id = id or uuid.uuid4().hex
        self._shared.publish(account, id, content)
        self._tell_others(account)
        return id

    def comment(self, account: str, work: str, text: str, id: str | None = None) -> str:
        id = id or uuid.uuid4().hex
        self._shared.comment(account, id, work, text)
        self._tell_others(account)
        return id

    def remove(self, account: str, work: str) -> None:
        self._shared.remove(account, work)
        self._tell_others(account)

    # Performers: what the world of an agent sends out.

    def send_work(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        mine, path = sender.showcase, request.value["object"]
        content = mine.with_body(request.content)
        with mine.sending(path, request.id) as id, _refusing():
            self.publish(sender.identity.id, content, id)
        return SENT, {}

    def send_comment(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        mine, path = sender.showcase, request.value["object"]
        if (work := mine.id_of(path.rpartition("/")[0])) is None:
            raise NotDone("the work is not published")
        with mine.sending(path, request.id) as id, _refusing():
            self.comment(sender.identity.id, work, request.content["text"], id)
        return SENT, {}

    def send_removal(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        if (id := sender.showcase.id_of(request.value["object"])) is not None:  # else it was never published
            with _refusing():
                self.remove(sender.identity.id, id)
            sender.showcase.forget(id)
        return SENT, {}

    # Telling the agents.

    def _tell_others(self, account: str) -> None:
        with self._lock:
            lives = [life for life in self._lives if life.alive and life.identity.id != account]
        for life in lives:
            life.showcase.missed.look()

    def _lacking(self, life: Life, _of: None) -> Iterator[Callable[[], Any]]:
        known = life.showcase.known_of(self._shared.name())
        while happened := self._shared.after(known["seen"]):
            for place, (number, kind, id, account) in enumerate(happened):
                if len(happened) - place <= life_component.AT_MOST or kind == REMOVE or id in known["paths"]:
                    yield partial(self._enter, life, number, kind, id, account)
        yield life.showcase.bring_comments

    def _enter(self, life: Life, number: int, kind: str, id: str, account: str) -> None:
        try:
            self._have(life, kind, id, account)
        except WorldError as error:
            life._world_warning(f"the showcase does not have a {kind}: {error}")
        life.showcase.has_seen(number)

    def _have(self, life: Life, kind: str, id: str, account: str) -> None:
        """Have it be in the world as it is on the platform now."""
        mine, path, own = life.showcase, life.showcase.path(id), account == life.identity.id
        by = {"platform": PLATFORM, "account": account}
        if kind == REMOVE:
            if path is not None and not own:
                mine.changes(path, REMOVE, participant=by)
            mine.forget(id)
            return
        if path is not None and (own or kind == COMMENT) or (thing := self._shared.thing(id)) is None:
            return
        work = None
        if kind == COMMENT:
            if mine.path(thing["work"]) is None and (on := self._shared.thing(thing["work"])) is not None:
                self._have(life, WORK, thing["work"], on["account"])
            if (work := mine.path(thing["work"])) is None:
                return
        if own:  # its world was begun anew
            mine.keep(id, kind, thing["content"], PUBLISHED if kind == WORK else SENT, work)
        elif path is not None:
            if not mine.is_so(path, thing["content"]):
                mine.changes(path, kind, participant=by, content=thing["content"])
        else:
            mine.arrives(id, kind, participant=by, content=thing["content"], object=work)


@contextmanager
def _refusing() -> Iterator[None]:
    """What the shared showcase refuses was not done, for that reason."""
    try:
        yield
    except ValueError as error:
        raise NotDone(str(error)) from None

"""How the showcase that the participants of this host share (`harness_agent.places.showcase`) and the ones in the worlds of the agents
meet. `Exchange` has one of these.

What a participant publishes, comments or removes is kept there first. Then every agent that runs here is told, except the one it
is from: each has it occur as an external event in its world. Each is told in a thread of its own what happened after what it
knows, in order, so one that was away, or whose world is another, gets what it missed in the same way: the last `MISSED`,
the works these are on, and all that concerns what it has.
"""

from __future__ import annotations

import logging
import threading
import uuid
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from harness_agent.app import SENT
from harness_agent.app.showcase import COMMENT, NAME, REMOVE, WORK
from harness_agent.places.showcase import SharedShowcase
from harness_agent.runtime.world_outside import NotDone, Request
from harness_agent.world import Occurred, WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

_LOG = logging.getLogger(__name__)

MISSED = 100  # works and comments at most that an agent gets of those that happened while it was away


class _NotNow(Exception):
    """The world of an agent takes nothing now. It is told again when something happens, and when it starts."""


class ShowcasePlatform:
    """`occur(life, account, component, kind, ...)` has what a participant did occur in the world of a life, and gives what became of
    it, None if that is not known."""

    def __init__(self, shared: SharedShowcase, occur: Callable[..., Occurred | None]) -> None:
        self._shared, self._occur = shared, occur
        self._lives: weakref.WeakSet[Life] = weakref.WeakSet()
        self._lock = threading.Lock()

    def connect(self, life: Life) -> None:
        with self._lock:
            self._lives.add(life)
        life.showcase.catch_up = lambda: self._tell(life)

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
        if (was := mine.brought(path, request.id)) is not None:
            return _as_it_was(was)
        content = mine.with_body(request.content)
        with mine.sending(path, request.id) as id, _refusing():
            self.publish(sender.identity.id, content, id)
        return SENT, {}

    def send_comment(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        mine, path = sender.showcase, request.value["object"]
        if (was := mine.brought(path, request.id)) is not None:
            return _as_it_was(was)
        work = mine.shared_id(path.rpartition("/")[0])
        if work is None:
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
            self._tell(life)

    def _tell(self, life: Life) -> None:
        threading.Thread(target=self.deliver, args=(life,), name=f"showcase-{life.identity.id}", daemon=True).start()

    def deliver(self, life: Life) -> None:
        """Have the world of a life get what it does not have yet."""
        mine, shared = life.showcase, self._shared
        with mine.delivering:
            try:
                known = mine.known_of(shared.name())
                while happened := shared.after(known["seen"]):
                    for place, (number, kind, id, account) in enumerate(happened):
                        if len(happened) - place <= MISSED or kind == REMOVE or id in known["paths"]:
                            self._enter(life, known, shared, kind, id, account)
                        if not mine.has_seen(known, number):
                            raise _NotNow
                mine.bring_comments()
            except _NotNow:
                return
            except Exception:
                _LOG.warning("%s does not have all of the showcase", life.identity.id, exc_info=True)

    def _enter(self, life: Life, known: dict[str, Any], shared: SharedShowcase, kind: str, id: str, account: str) -> None:
        mine, path, own = life.showcase, known["paths"].get(id), account == life.identity.id
        if kind == REMOVE:
            if path is not None and not own:
                self._occurs(life, known, account, REMOVE, object=path)
            mine.forget(id)
            return
        if path is not None and (own or kind == COMMENT) or (thing := shared.thing(id)) is None:
            return
        work = None
        if kind == COMMENT:
            if thing["work"] not in known["paths"] and (on := shared.thing(thing["work"])) is not None:
                self._enter(life, known, shared, WORK, thing["work"], on["account"])
            if (work := known["paths"].get(thing["work"])) is None:
                return
        if own:  # its world was begun anew
            try:
                mine.create_as_agent(known, id, kind, thing["content"], work)
            except WorldError as error:
                _LOG.warning("%s does not have its %s any more: %s", life.identity.id, kind, error)
        elif path is not None:
            self._occurs(life, known, account, kind, content=thing["content"], object=path)
        else:
            self._occurs(life, known, account, kind, content=thing["content"], object=work, id=id)

    def _occurs(self, life: Life, known: dict[str, Any], account: str, kind: str, **value: Any) -> None:
        occurred = self._occur(life, account, NAME, kind, **value)
        if occurred is None or life.closing.is_set() or life.world is None:
            raise _NotNow
        if not occurred.entered:
            _LOG.warning("the showcase of %s does not take a %s: %s", life.identity.id, kind, occurred.reason)
        elif (id := value.get("id")) is not None:
            life.showcase.arrived(known, id, occurred)


def _as_it_was(was: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """What became of it before its world was begun anew."""
    if was["reason"] is not None:
        raise NotDone(was["reason"])
    return SENT, {}


@contextmanager
def _refusing() -> Iterator[None]:
    """What the shared showcase refuses was not done, for that reason."""
    try:
        yield
    except ValueError as error:
        raise NotDone(str(error)) from None

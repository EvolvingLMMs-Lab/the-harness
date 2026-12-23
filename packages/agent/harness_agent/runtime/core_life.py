"""An identity on the new core inside its `Life`: the setting, the driver it is handed to, the hand-over.

`agent.core` says which core an identity runs on: `classic` (the default: the Behavior Tree, wakes and
turns of `life.py`) or `v2`. `Service.make` gives a `v2` identity's `Life` a `CoreLife` as `life.core`; every
other `Life` has `core = None` and nothing here touches it.

A `Life` with a core keeps its shell (the claim on the identity, the loop thread, the limits, pausing, the
chat store) and none of its cognition: no tree is judged, nobody is woken, no turn runs, nothing dreams or
reviews, and its places and channels are not opened. The loop sleeps until a record arrives, a limit
changes, midnight passes or the driver's own next moment comes; then it hands the driver the new records
in order and, when its moment has come, calls `on_due`. Records and moments reach the driver on that one
thread, one after the other; what the driver itself causes in `on_due` reaches it after `on_due` returns.
"""

from __future__ import annotations

import importlib
import json
import threading
import traceback
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import date as Date
from types import SimpleNamespace
from typing import Any, Protocol

from harness.sdk import SpendingLimit, data
from harness_agent.memory.state import _strip_comments
from harness_agent.places.world_substrate import WorldEvent
from harness_agent.runtime.core_model import ClaudeCommand
from harness_agent.runtime.core_world import OWNER, SharedWorld
from harness_agent.runtime.session import Session, pop_pending_message_meta
from harness_agent.tree.dynamics import CognitiveDynamics
from harness_agent.tree.policy_compiler import classify_error

V2 = "v2"
# Where the driver comes from: "module:function" of its `make_driver`.
DRIVER_FACTORY = "harness_agent.runtime.core_driver:make_driver"
# Seconds a closing life waits for what its driver is in the middle of (a page being fetched).
CLOSE_WAIT_S = 30.0
# Every change of the identity's limits, a line each, beside what its driver keeps: what a use of the model is
# held against can be read next to the uses themselves.
LIMITS_FILENAME = "limits.jsonl"


class CoreDriverPort(Protocol):
    """What the wiring needs of a driver. It never sleeps, reads no clock by itself and starts no thread."""

    def on_record(self, event: WorldEvent) -> None: ...  # every new record of the world, in order

    def due(self) -> float | None: ...  # the next moment this agent wants to be evaluated, or None

    def on_due(self, now: float) -> None: ...  # evaluate now; may call the model and invoke objects

    def close(self) -> None: ...


# make_driver(*, agent_id, name, self_description, substrate, topology, field, objects, dynamics, model,
#             state_dir, clock) -> CoreDriverPort
DriverFactory = Callable[..., CoreDriverPort]
_factory: DriverFactory | None = None


def set_driver_factory(factory: DriverFactory | None) -> None:
    """Use `factory` in this process instead of `DRIVER_FACTORY` (None: that one again)."""
    global _factory
    _factory = factory


def driver_factory() -> DriverFactory:
    if _factory is not None:
        return _factory
    module, _, name = DRIVER_FACTORY.partition(":")
    return getattr(importlib.import_module(module), name)


def on_new_core(identity: Any) -> bool:
    return identity.settings().get("core") == V2


def self_description(identity: Any) -> str:
    """What whoever made the identity wrote about it (SOUL.md), without the file's own heading and comments."""
    path = identity.directory / "SOUL.md"
    text = _strip_comments(path.read_text(encoding="utf-8")) if path.exists() else ""
    return text.strip().removeprefix("# Soul").strip()


class CoreLife:
    """The hand-over of one `Life` to its driver (see the module)."""

    def __init__(self, life: Any, world: SharedWorld) -> None:
        self.life, self.world = life, world
        self.identity = life.identity
        self.driver: CoreDriverPort | None = None
        self.resident = world.join(self.identity, life.chats)
        state = self.resident.state_dir
        self.dynamics = CognitiveDynamics(path=state / "dynamics.json")
        self.model = ClaudeCommand(world.root / "model", agent_id=self.identity.id,
                                   model=str(self.identity.settings()["core_model"]),
                                   before=self._may_call, after=self._called, clock=life.clock)
        self._cursor = 0  # the last record handed to the driver
        self._served: float | None = None  # the moment `on_due` was last called for
        self._news = False  # something changed since then
        self._spoken_to = False  # the owner said something to it since then
        self._gate: tuple | None = None
        self._limits_noted: dict | None = None
        self._told = threading.Event()  # a look is queued already
        self._unlisten: Callable[[], None] | None = None

    # -- its span, called by `Life.start` and `Life.close` ---------------------------------

    def start(self) -> None:
        """Hand over: build the driver and start the life's loop. What the classic core left waiting in
        the life's state stays there for it."""
        life = self.life
        for row in life._interrupted_on_boot:
            life._queued[row["id"]] = row
        life._interrupted_on_boot.clear()
        # Taken before the driver is built: a record made meanwhile is handed over, not lost.
        self.world.catch_up()
        self._cursor = self.world.last_seq
        self._sync_capacity(life.clock())
        (self.resident.state_dir / "driver").mkdir(exist_ok=True)
        self.driver = driver_factory()(
            agent_id=self.identity.id, name=self.identity.name, self_description=self_description(self.identity),
            substrate=self.world.substrate, topology=self.world.topology, field=self.world.field,
            objects=self.resident.objects, dynamics=self.dynamics, model=self.model,
            state_dir=self.resident.state_dir / "driver", clock=life.clock)
        self._unlisten = self.world.listen(self._heard)
        life._loop_thread = threading.Thread(target=life._loop, name=f"life-{self.identity.id}", daemon=True)
        life._loop_thread.start()
        self._heard()
        life._prune()

    def stop(self) -> None:
        """End what the driver is in the middle of, so that the loop comes back."""
        if self._unlisten is not None:
            self._unlisten()
            self._unlisten = None
        self.model.close()
        self.resident.terminal.close()

    def close(self) -> None:
        """After the loop was asked to end: close the driver and leave the world."""
        loop = getattr(self.life, "_loop_thread", None)
        if loop is not None and loop is not threading.current_thread():
            loop.join(timeout=CLOSE_WAIT_S)
        try:
            if self.driver is not None:
                self.driver.close()
        finally:
            self.driver = None
            self.world.leave(self.identity.id)

    # -- the loop, called by `Life._loop` through `_loop_item`, `_loop_look`, `_next_loop_wake_time` ---

    def _heard(self) -> None:
        if not self._told.is_set():
            self._told.set()
            self.life.inbox.put(("tick",))

    def item(self, item: tuple) -> None:
        """An item of the life's inbox that is not a look. What a subscription brought arrives at the
        browser; the rest asks the classic core for something."""
        if item[0] == "feed_items":
            self.resident.browser.ingest_feed_updates(item[1])

    def next_wake(self, now: float) -> float | None:
        """When the loop has something to do although nothing arrives: the driver's moment, or midnight."""
        moments = [self.life._next_day_rollover(now)]
        due = self._due()
        if due is not None:
            moments.append(due)
        return min(moments)

    def look(self) -> None:
        """What changed since the last look, then the driver's moment when it has come."""
        self._told.clear()
        life = self.life
        now = life.clock()
        today = Date.fromtimestamp(now).isoformat()
        if today != life.day:
            life._reset(today)
        life._sleep_check()
        self._sync_capacity(now)
        gate = self._limits()
        if gate != self._gate:
            self._gate, self._news = gate, True
            self._note_limits(now)
        self._hand_over_records()
        due = self._due()
        if due is None or due > now or life.closing.is_set():
            return
        self._served, self._news, self._spoken_to = due, False, False
        self.world.refresh(now)
        self.driver.on_due(now)

    def _hand_over_records(self) -> None:
        self.world.catch_up()
        for event in self.world.records_since(self._cursor):
            self._cursor, self._news = event.seq, True
            said = event.payload
            if said.get("exogenous_kind") == "incoming_message" and said.get("sender_id") == OWNER \
                    and self.identity.id in event.vis:
                self._spoken_to = True
            try:
                self.driver.on_record(event)
            except Exception:  # one record it could not take keeps none of the later ones from it
                traceback.print_exc()

    def _due(self) -> float | None:
        """The driver's next moment, or None while there is none to serve: the owner paused the identity, or
        told it to do nothing of its own (then a moment is served only after the owner spoke to it), or
        it has no limit of calls to spend from, or today's is used up and it is asleep until there is quota
        again, or this very moment was served and nothing has changed since."""
        if self.driver is None or self.life.paused or not (self.life.proactive_allows() or self._spoken_to):
            return None
        if self.calls_a_day() is None or self.life.may_wake("own"):
            return None
        due = self.driver.due()
        return None if due is None or (due == self._served and not self._news) else float(due)

    # -- the limits ------------------------------------------------------------------------

    def calls_a_day(self) -> int | None:
        """The calls of the model it may make a day, or None when it was given no such number. What it does is
        paced by a real, finite quota: without one, which is what 0 is, it is not evaluated and makes no call."""
        return self.identity.account().limits()["daily_calls"] or None

    def _limits(self) -> tuple:
        limits = self.identity.account().limits()
        return (limits["daily_budget"], limits["daily_calls"], limits["reserve"], self.life.day,
                self.life.paused, self.life.proactive_allows())

    def _note_limits(self, now: float) -> None:
        limits = {k: self.identity.account().limits()[k] for k in ("daily_budget", "daily_calls", "reserve")}
        if limits != self._limits_noted:
            self._limits_noted = limits
            with (self.resident.state_dir / LIMITS_FILENAME).open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"ts": now, **limits}) + "\n")

    def spent_today(self) -> dict:
        """The account's day with its calls at what they cost. The Claude command line works under the
        owner's plan, whose calls the account counts and does not charge; the daily budget holds for them too."""
        account = self.identity.account()
        day = account.day()
        return {**day, "cost_usd": round(sum(_cost(row) for row in account.calls()), 6)}

    def _sync_capacity(self, now: float) -> None:
        spent = self.spent_today()
        calls = [{**row, "cost_usd": _cost(row), "priced": True} for row in self.identity.account().calls()]
        midnight = self.life._next_day_rollover(now)
        self.life._sync_dynamics_capacity(
            now, spent, calls, daily_budget=float(spent["daily_budget"]), daily_calls=int(spent["daily_calls"]),
            seconds_left_today=max(3600.0, midnight - now), dynamics=self.dynamics)

    def _may_call(self) -> None:
        if self.calls_a_day() is None:
            raise SpendingLimit("this identity has no daily limit of calls (agent.daily_calls); no model call")
        if self.life.may_wake("own"):
            raise SpendingLimit("today's limit of this identity is used up; no model call until 0:00")

    def _called(self, reported: Mapping[str, Any], seconds: float, error: BaseException | None) -> None:
        """Count a call that was made, answered or not, against the identity's limits."""
        if isinstance(error, OSError) and not reported:
            return  # the command did not start
        cost = reported.get("total_cost_usd")
        self.identity.account().charge(
            SimpleNamespace(model=self.model._model, plan=True), {"cost_usd": cost, "seconds": seconds},
            {"kind": "core", "id": self.identity.id, "title": self.identity.name, "whose": "own"})
        now = self.life.clock()
        if error is None:
            self.dynamics.record_turn_metrics(now, duration_seconds=seconds, cost_usd=cost)
        elif classify_error(error)[0] == "rate_limit":
            self.dynamics.record_congestion(now, retry_after=self.life._extract_retry_after_seconds(error))

    # -- the owner's words -------------------------------------------------------------------

    def said(self, chat: str, text: str, *, channel: str | None = None, files: Sequence[Mapping[str, Any]] = (),
             client_id: str | None = None) -> dict:
        """The owner said something in `chat`: one row in the store and one arrival in the world. `host.say`
        has done both already for what comes through it; its pending mark for the message says so."""
        life = self.life
        marked = pop_pending_message_meta(life.chats, chat, client_id) if client_id else {}
        message_id = marked.get("id")
        if message_id is None:
            message_id = f"msg-{uuid.uuid4().hex[:12]}"
            row = life.chats.record(chat, "user", text=text, from_owner=True, id=message_id, message_id=message_id,
                                    **({"channel": channel} if channel else {}),
                                    **({"client_id": client_id} if client_id else {}),
                                    **({"files": Session._serialize_user_files(files)} if files else {}))
            self.world.app.ingest_incoming_message(
                sender_id=OWNER, text=arrived_text(text, files), chat_id=chat,
                participants=[OWNER, self.identity.id], message_id=message_id, server_ts=row["time"],
                persist_chat=False)
        return {"queued": message_id, "chat": chat}


class CoreWorlds:
    """What `Service` has for the identities on the new core: their one world, made with the first of them."""

    _core_world: SharedWorld | None = None
    _core_world_lock = threading.Lock()

    def core_world(self) -> SharedWorld:
        commons = self.get_commons()
        with self._core_world_lock:
            if self._core_world is None:
                self._core_world = SharedWorld(data() / "core", commons=commons)
            return self._core_world

    @property
    def app_world_object(self):
        """The App of that world, or None: where the owner's messages and moments arrive (host.py)."""
        return self._core_world.app if self._core_world is not None else None

    @property
    def browser_world_object(self):
        """A browser of that world, or None: any of them previews what was shared with the owner."""
        found = self._core_world.residents() if self._core_world is not None else ()
        return found[0].browser if found else None

    def give_core(self, life: Any) -> None:
        """Put a life whose identity is on the new core on it, before it starts; leave any other as it is."""
        if not on_new_core(life.identity):
            return
        try:
            life.core = CoreLife(life, self.core_world())
        except BaseException:
            life.chats.close()
            raise
        life.app_world_object = life.core.world.app
        life.browser_world_object = life.core.resident.browser

    def close_core_world(self) -> None:
        with self._core_world_lock:
            world, self._core_world = self._core_world, None
        if world is not None:
            world.close()


def arrived_text(text: str, files: Sequence[Mapping[str, Any]]) -> str:
    """What a message says when it arrives: its words, or the names of the files it is made of."""
    return text if text.strip() else ", ".join(str(row.get("name") or "") for row in files)


def _cost(row: Mapping[str, Any]) -> float:
    return float(row.get("cost_usd") or 0.0) + float(row.get("plan_usd") or 0.0)

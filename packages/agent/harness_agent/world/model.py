"""The model of a world: the one place that has a model execute, and the quota that limits it.

The model is no object of the world. No path leads to it, it has no current location, and no program can change it
or its quota. The code that opens a world creates it, gives it the clock of the world, and hands it to the world
(`World.model`).

Every request to a model is one execution. It first has to `begin`, which gives a `ModelExecution`, or None when
the model must not execute now. What it uses is reported (`report`), while it goes on and when it ends, and each
report answers whether it may go on. For a model that is asked over HTTP `complete` does both around every request,
also around each that is sent again. An agent that executes its model itself is one execution for every prompt.

There is one quota, whatever an execution is for: neither `begin` nor `report` is told, so none can be treated
otherwise. Outside this module there is no more to it than four operations: `begin`, `report`, `remaining`, and
`change`, by which whoever runs the world sets the limit or fills the quota up. How it is computed is in here alone
and can be replaced: no other code may compute with the limit, assume how the quota comes back, or read the file.

Whoever runs the world can also stop one execution (`stop`), or all of them and let none begin until later
(`pause`, `resume`). None of this is an event, and it changes no object.

How it is computed now. The unit is the US dollar at list prices, for a model paid by the call and for one under a
plan alike; what is really paid is kept elsewhere (`harness.spending`). A limit L is for 24 hours: up to L/3 is
kept, and it comes back continuously, 2L/3 in 24 hours. So in any 24 hours no more than L can be used, but for
what the executions going on at the moment it runs out still use. That it comes back tells nobody: what is there
is computed from the time that has passed whenever it is asked for. By default there is no limit."""

from __future__ import annotations

import inspect
import json
import math
import threading
import weakref
from collections.abc import Callable, Iterable, Mapping
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple

from harness.sdk import Preempted, RequestCancellation, SpendingLimit, atomic_write, file_lock, spending
from harness_agent.world.backends import NOT_GIVEN

# What can be tuned, all of it here. Dollars are at list prices.
LIMITS = spending.QUOTA_DOLLARS   # the 24 hour limits that can be set; None: no limit, the default
KEPT_SHARE = 1 / 3                # of the limit, that is kept at most; the rest comes back in 24 hours
START_SHARE = 0.05                # of what is kept at most, that has to be there for an execution to begin
DEBT_SHARE = 0.25                 # of what is kept at most, that is still owed after using too much
RECENT = 20                       # the last executions by which the usual one is known
ENOUGH = 5                        # how many of them it takes
USUAL_EXECUTION = 0.10            # dollars, until then
MINUTE_PRICE = 0.05               # of an execution that tells no tokens
UNKNOWN_PRICES = (4.0, 5.0, 0.40, 20.0)  # per million tokens: new input, written to the cache, read from it, output
LOCAL_PRICES = (0.10, 0.10, 0.01, 0.50)  # of a model on this computer or this network
CACHE_SHARES = (1.25, 0.10)       # of the input price: writing the cache, reading it, where no price of it is known

DAY = 86400.0
MOST = 999

# Of a usage: how many tokens went in, all of them, of these how many were read from the cache of the provider and written to it, and how many came out.
TOKENS = ("input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens")
# How many tokens the context of the model had at last, and how many it can have.
CONTEXT = ("context_tokens", "context_window")


class Remaining(NamedTuple):
    """What is left of the quota now. 0 `left` and "nothing can execute" are the same."""

    left: int         # 0 to 100: per cent of the most that is kept
    executions: int   # 0 to 999: about how many usual executions that is
    per_hour: float   # 0 to 999: about how many usual executions come back in an hour


class ModelExecution:
    """One execution that `Model.begin` let begin. `stopped` is why it has to end, "" as long as it may go on:
    "quota", "paused" or "stopped". `usage` is all that was reported of it up to now."""

    __slots__ = ("chat", "started", "held", "used", "usage", "on_stop", "stopped", "finished")

    def __init__(self, chat: Any, started: float, held: float, on_stop: Callable[[], Any] | None) -> None:
        self.chat, self.started, self.held, self.on_stop = chat, started, held, on_stop
        self.used, self.stopped, self.finished = 0.0, "", False
        self.usage: dict[str, Any] = {}


class _Shared:
    """What the openings of one quota in this process share: the executions that go on."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.running: list[ModelExecution] = []


_SHARED: weakref.WeakValueDictionary[str, _Shared] = weakref.WeakValueDictionary()
_SHARED_LOCK = threading.RLock()


class Model:
    """The model of the world kept in `folder`, with the quota that is kept there. `clock()` reads the
    clock of the world. `limit` holds when no quota has been kept there yet.

    Openings of the same folder, in this process or another, use the same quota. A folder that is gone, or not `there` from the first, is not made:
    nothing is kept then, and the quota cannot be changed."""

    def __init__(self, folder: Path | str, *, clock: Callable[[], float], limit: float | None = None, there: bool = True) -> None:
        self._path = Path(folder).resolve() / "model.json"
        if there:
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        with _SHARED_LOCK:
            self._shared = _SHARED.get(str(self._path)) or _SHARED.setdefault(str(self._path), _Shared())
        self._last: dict[str, Any] = {}
        with self._changing() as (state, _now):
            if not self._path.is_file():
                self._limit(state, limit)

    # The four operations.

    def begin(self, chat: Any, *, on_stop: Callable[[], Any] | None = None) -> ModelExecution | None:
        """Let one execution of `chat` begin, or None when it must not. `chat` tells what it costs (a ChatModel, or
        anything with `base_url` and `prices`). `on_stop()` is called, in the thread
        of whoever stops it, once the execution has to end before it is finished, or `stop` is called after that."""
        with self._changing() as (state, now):
            if state["paused"]:
                return None
            held = 0.0
            if state["limit"] is not None:
                held = _start(state)
                if self._free(state) < held:
                    return None
            execution = ModelExecution(chat, now, held, on_stop)
            self._shared.running.append(execution)
            return execution

    def report(self, execution: ModelExecution, usage: Mapping[str, Any] | None = None, *, finished: bool = False) -> bool:
        """Take what an execution has used up to now, and answer whether it may go on. `usage` has what is known of
        `cost_usd` (what it cost, or would at list prices), `input_tokens` (all of them) with `cached_tokens` and
        `cache_write_tokens` among them, `output_tokens` and `seconds`; the whole execution's each time, not what is
        new. It also has the `context_tokens` that the model had before it at last, and its `context_window`. `finished` settles it, however it ended: when to ask again after a failure is for whoever asks."""
        return self._take(execution, usage, finished)

    def remaining(self) -> Remaining:
        """What is left now."""
        with self._shared.lock:
            state, _now = self._now()
            if state["limit"] is None:
                return Remaining(100, MOST, float(MOST))
            free, usual = self._free(state), _usual(state)
            back = round(min(MOST, _per_second(state) * 3600 / usual), 1)
            if free < _start(state):
                return Remaining(0, 0, back)
            return Remaining(_whole(100 * free / _most(state)), min(MOST, _whole(free / usual)), back)

    def change(self, *, limit: float | None = NOT_GIVEN, fill: bool = False) -> dict[str, Any]:
        """What whoever runs the world does to the quota: set the 24 hour `limit` (None: no limit), or `fill` it up.
        With neither nothing is changed. Gives what a settings page shows: {limit, left (0 to 100), next (when the
        model can execute again, None if it can now)}."""
        if limit is not NOT_GIVEN:
            limit = checked_limit(limit)
        if (fill or limit is not NOT_GIVEN) and not self._path.parent.is_dir():
            raise ValueError(f"the world is not there: {self._path.parent.parent}")
        if limit is not NOT_GIVEN:
            with self._changing() as (state, _now):
                self._limit(state, limit)
        if fill:
            with self._changing() as (state, _now):
                state["there"] = _most(state)
        with self._shared.lock:
            state, now = self._now()
            lacking = _start(state) - self._free(state)
            return {"limit": state["limit"], "left": self.remaining().left,
                    "next": now + lacking / _per_second(state) if state["limit"] is not None and lacking > 0 else None}

    # Whoever runs the world stops executions.

    def stop(self, execution: ModelExecution) -> None:
        """Stop one execution, and what has the model execute again and again from having it execute once more: one that is
        over is marked as well, and its `on_stop()` called."""
        with self._shared.lock:
            if execution.stopped:
                return
            execution.stopped = "stopped"
        if execution.on_stop is not None:
            execution.on_stop()

    def pause(self) -> None:
        """Stop all executions, and let none begin before `resume`."""
        with self._changing() as (state, _now):
            state["paused"] = True

    def resume(self) -> None:
        with self._changing() as (state, _now):
            state["paused"] = False

    # Models that are asked over HTTP.

    def complete(self, chat: Any, system: Any, messages: Any, *, on_begin: Callable[[ModelExecution], Any] | None = None,
                 on_asked: Callable[[], Any] = lambda: None, on_refused: Callable[[], Any] = lambda: None, **options: Any) -> Any:
        """The reply of `chat` to `messages`, its `complete(system, messages, **options)`: the only way to have it
        execute. SpendingLimit when an execution is not let begin or is stopped for the quota. `on_begin(execution)`
        is given each execution, one for every request that is sent. `messages` can be a function that gives them, which is called once the execution has begun.
        `on_asked()` is called just before each request is sent, and `on_refused()` after one with which the model did certainly not begin."""
        takes = _parameters(chat.complete)
        cancellation = options.get("cancellation")
        if cancellation is None and takes("cancellation"):
            cancellation = options["cancellation"] = RequestCancellation()

        def begin() -> ModelExecution:
            begun = self.begin(chat, on_stop=None if cancellation is None else cancellation.cancel)
            if begun is None:
                raise SpendingLimit()
            if on_begin is not None:
                on_begin(begun)
            return begun

        execution = begin()

        def sent(send: Callable[[], Any]) -> Any:
            on_asked()
            try:
                return send()
            except BaseException as error:
                if getattr(error, "refused", False):
                    on_refused()
                raise

        def request(send: Callable[[], Any], usage_of: Callable[[Any], Mapping[str, Any]]) -> Any:
            nonlocal execution
            if execution.finished:  # it is sent again
                if execution.stopped:
                    raise Preempted()
                execution = begin()
            try:
                body = sent(send)
            except BaseException as error:
                self._take(execution, _of_failure(error), True)
                raise
            self._take(execution, _of_request(chat, usage_of(body)), True)
            return body

        if takes("request"):
            options["request"] = request
        try:
            given = messages() if callable(messages) else messages
            ask = lambda: chat.complete(system, given, **options)
            reply = ask() if "request" in options else sent(ask)
        except BaseException as error:
            if not execution.finished:
                self._take(execution, _of_failure(error), True)
            if isinstance(error, Preempted) and execution.stopped in ("quota", "paused"):
                raise SpendingLimit() from None
            raise
        if not execution.finished:
            usage = dict(getattr(reply, "usage", None) or {})
            if getattr(reply, "seconds", None):
                usage.setdefault("seconds", reply.seconds)
            self._take(execution, _of_request(chat, usage), True)
        return reply

    # How it is computed.

    def _take(self, execution: ModelExecution, usage: Mapping[str, Any] | None, finished: bool) -> bool:
        with self._changing() as (state, now):
            if execution.finished:
                return False
            usage = dict(usage or {})
            execution.usage = execution.usage | usage
            seconds = float(usage.get("seconds") or max(0.0, now - execution.started))
            used = _worth(execution.chat, usage)
            if used is None:
                used = seconds * (_usual_second(state) if not finished else MINUTE_PRICE / 60)
            if state["limit"] is not None:
                there = state["there"] - (used - execution.used)
                state["there"] = min(_most(state), max(-DEBT_SHARE * _most(state), there))
            execution.used = used
            if finished:
                execution.finished = True
                if execution in self._shared.running:
                    self._shared.running.remove(execution)
                if used > 0:
                    state["recent"] = [*state["recent"], [round(used, 8), round(seconds, 2)]][-RECENT:]
        return not finished and not execution.stopped

    @staticmethod
    def _limit(state: dict[str, Any], limit: float | None) -> None:
        before = state["limit"]
        if limit == before:
            return
        most = _most(state)
        state["limit"] = limit
        if before is None:
            state["there"] = _most(state)
        elif limit is not None:
            state["there"] = min(_most(state), state["there"] + max(0.0, _most(state) - most))

    def _free(self, state: Mapping[str, Any]) -> float:
        """What is there and not held by an execution that goes on."""
        return state["there"] - sum(max(0.0, one.held - one.used) for one in self._shared.running)

    def _stop(self, executions: list[ModelExecution], why: str) -> None:
        with self._shared.lock:
            stopping = [one for one in executions if not one.finished and not one.stopped]
            for one in stopping:
                one.stopped = why
        for one in stopping:
            if one.on_stop is not None:
                one.on_stop()

    @contextmanager
    def _changing(self):
        """Change what is kept: (it as of now, now). Afterwards the executions that must not go on are stopped."""
        there = self._path.parent.is_dir()
        with self._shared.lock:
            with file_lock(self._path.with_suffix(".lock")) if there else nullcontext():
                kept = self._read()
                state, now = self._now(kept)
                before = deepcopy(state)
                yield state, now
                # That time passed is no change, unless the clock went back.
                if state != before or not kept or now < kept["at"]:
                    self._last = state
                    if there:
                        atomic_write(self._path, json.dumps(state))
            why = "paused" if state["paused"] else "quota" if state["limit"] is not None and state["there"] <= 0 else ""
            running = list(self._shared.running)
        if why:
            self._stop(running, why)

    def _now(self, kept: dict[str, Any] | None = None) -> tuple[dict[str, Any], float]:
        """What is kept, with what has come back up to now. A clock that went back counts as no time passed."""
        now = float(self._clock())
        kept = self._read() if kept is None else kept
        state = {"limit": None, "there": 0.0, "at": now, "recent": [], "paused": False, **kept}
        if state["limit"] is not None:
            passed = max(0.0, now - state["at"])
            state["there"] = min(_most(state), state["there"] + passed * _per_second(state))
        state["at"] = now
        return state, now

    def _read(self) -> dict[str, Any]:
        try:
            self._last = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass  # there is none yet, or another process is replacing it: what was read last
        return self._last


def _whole(number: float) -> int:
    return math.floor(number + 1e-9)  # what is whole but for how a float is kept is whole


def _most(state: Mapping[str, Any]) -> float:
    return (state["limit"] or 0.0) * KEPT_SHARE


def _start(state: Mapping[str, Any]) -> float:
    return _most(state) * START_SHARE


def _per_second(state: Mapping[str, Any]) -> float:
    return (state["limit"] or 0.0) * (1 - KEPT_SHARE) / DAY


def _usual(state: Mapping[str, Any]) -> float:
    """What a usual execution uses."""
    used = [row[0] for row in state["recent"]]
    return median(used) if len(used) >= ENOUGH else USUAL_EXECUTION


def _usual_second(state: Mapping[str, Any]) -> float:
    rates = [used / seconds for used, seconds in state["recent"] if seconds > 0]
    return median(rates) if len(rates) >= ENOUGH else MINUTE_PRICE / 60


def _worth(chat: Any, usage: Mapping[str, Any]) -> float | None:
    """What a usage is worth at list prices, None when it says neither a cost nor tokens."""
    if usage.get("cost_usd") is not None:
        return max(0.0, float(usage["cost_usd"]))
    read, written, output = (int(usage.get(key) or 0) for key in ("cached_tokens", "cache_write_tokens", "output_tokens"))
    new = max(0, int(usage.get("input_tokens") or 0) - read - written)
    if not (new or read or written or output):
        return None
    given = getattr(chat, "prices", None) or {}
    if given:
        price = float(given.get("input") or 0)
        prices = (price, price * CACHE_SHARES[0], price * CACHE_SHARES[1], float(given.get("output") or 0))
    else:
        prices = LOCAL_PRICES if spending.local(getattr(chat, "base_url", None) or getattr(chat, "url", None)) \
            else UNKNOWN_PRICES
    return sum(tokens * price for tokens, price in zip((new, written, read, output), prices)) / 1e6


def _of_request(chat: Any, usage: Mapping[str, Any]) -> dict[str, Any]:
    """The usage of one request that was answered. What went in and came out is all that the model had before it."""
    known = {"context_tokens": sum(int(usage.get(name) or 0) for name in ("input_tokens", "output_tokens")), "context_window": getattr(chat, "context_window", None)}
    return dict(usage) | {name: usage.get(name) or value for name, value in known.items() if usage.get(name) or value}


def tokens_of(usages: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """What several executions used together, in the order they were: of `TOKENS` the sums, and of `CONTEXT` what the last one had that says it, with `context_share`, which part of
    the window that is. What nobody said is not there, and a usage in which all tokens are 0 says none."""
    found: dict[str, Any] = {}
    context: dict[str, Any] = {}
    for usage in usages:
        if any(usage.get(name) for name in TOKENS):
            found |= {name: found.get(name, 0) + int(usage[name]) for name in TOKENS if usage.get(name) is not None}
        if usage.get("context_tokens"):
            context = {name: int(usage[name]) for name in CONTEXT if usage.get(name)}
    if "context_window" in context:
        context["context_share"] = round(context["context_tokens"] / context["context_window"], 4)
    return found | context


def _of_failure(error: BaseException) -> dict[str, Any]:
    """The usage of a request that gave no reply: nothing, unless it was cut off while the model may have been at
    it; then only the time is known."""
    return {} if isinstance(error, (Preempted, TimeoutError)) or "timed out" in str(error) else {"cost_usd": 0.0}


def _parameters(function: Callable[..., Any]) -> Callable[[str], bool]:
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return lambda _name: False
    every = any(one.kind == one.VAR_KEYWORD for one in parameters.values())
    return lambda name: every or name in parameters


def checked_limit(limit: Any) -> float | None:
    """A 24 hour limit that can be set, None if there is to be none; else a ValueError."""
    if limit is None:
        return None
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not LIMITS[0] <= limit <= LIMITS[1]:
        raise ValueError(f"the 24 hour limit is a number of dollars from {LIMITS[0]:g} to {LIMITS[1]:g}, or none")
    return float(limit)


def open_model(identity: Any, *, clock: Callable[[], float]) -> Model:
    """The model of one agent's world, its quota kept in that world's folder. The first time, the limit a day that
    earlier versions had in the settings becomes the limit for 24 hours."""
    folder = identity.world_storage
    if not (there := identity.world_is_there()) or (folder / "model.json").is_file():
        return Model(folder, clock=clock, there=there)
    return Model(folder, clock=clock, limit=identity.take_earlier_daily_limit() or None)

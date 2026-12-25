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
import re
import threading
import weakref
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple

from harness.sdk import Preempted, RequestCancellation, SpendingLimit, atomic_write, file_lock, spending
from harness_agent.world.backends import NOT_GIVEN

# What can be tuned, all of it here. Dollars are at list prices.
LIMITS = (1.0, 1000.0)            # the 24 hour limits that can be set; None: no limit, the default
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
REFUSED_MINUTES = (15, 30, 60)    # how long a provider at its limit is not asked, when it does not say
CROWDED_TIMES = 3                 # the failures in a row after which a provider is taken to be at its limit
LONG_WAIT = 600                   # seconds a provider asks to wait from which on it is a limit, not a crowd

DAY = 86400.0
MOST = 999


class Remaining(NamedTuple):
    """What is left of the quota now. 0 `left` and "nothing can execute" are the same."""

    left: int         # 0 to 100: per cent of the most that is kept
    executions: int   # 0 to 999: about how many usual executions that is
    per_hour: float   # 0 to 999: about how many usual executions come back in an hour


class ModelExecution:
    """One execution that `Model.begin` let begin. `stopped` is why it has to end, "" as long as it may go on:
    "quota", "paused" or "stopped"."""

    __slots__ = ("chat", "route", "started", "held", "used", "on_stop", "stopped", "finished")

    def __init__(self, chat: Any, route: str, started: float, held: float, on_stop: Callable[[], Any] | None) -> None:
        self.chat, self.route, self.started, self.held, self.on_stop = chat, route, started, held, on_stop
        self.used, self.stopped, self.finished = 0.0, "", False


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

    Openings of the same folder, in this process or another, use the same quota."""

    def __init__(self, folder: Path | str, *, clock: Callable[[], float], limit: float | None = None) -> None:
        self._path = Path(folder).resolve() / "model.json"
        self._clock = clock
        with _SHARED_LOCK:
            self._shared = _SHARED.get(str(self._path)) or _SHARED.setdefault(str(self._path), _Shared())
        self._last: dict[str, Any] = {}
        with self._changing() as (state, _now):
            if not self._path.is_file():
                self._limit(state, limit)

    # The four operations.

    def begin(self, chat: Any, *, on_stop: Callable[[], Any] | None = None) -> ModelExecution | None:
        """Let one execution of `chat` begin, or None when it must not. `chat` tells where it goes and what it costs
        (a ChatModel, or anything with `model`, `agent`, `base_url`, `prices`). `on_stop()` is called, in the thread
        of whoever stops it, once the execution has to end before it is finished."""
        route = _route(chat)
        with self._changing() as (state, now):
            if state["paused"] or _refused(state, route, now):
                return None
            held = 0.0
            if state["limit"] is not None:
                held = _start(state)
                if self._free(state) < held:
                    return None
            row = state["routes"].setdefault(route, {"used": now})
            if now - row["used"] > DAY / 24:
                row["used"] = now
            execution = ModelExecution(chat, route, now, held, on_stop)
            self._shared.running.append(execution)
            return execution

    def report(self, execution: ModelExecution, usage: Mapping[str, Any] | None = None, *, finished: bool = False,
               error: Any = None) -> bool:
        """Take what an execution has used up to now, and answer whether it may go on. `usage` has what is known of
        `cost_usd` (what it cost, or would at list prices), `input_tokens` (all of them) with `cached_tokens` and
        `cache_write_tokens` among them, `output_tokens` and `seconds`; the whole execution's each time, not what is
        new. `finished` settles it, however it ended. `error` is what ended it, if a failure did: a provider that is
        at its limit is not asked again before it is said to be over."""
        going = self._take(execution, usage, finished)
        if finished and (error is not None or not execution.stopped):
            self._heard(execution.route, error)
        return going

    def remaining(self) -> Remaining:
        """What is left now."""
        with self._shared.lock:
            state, now = self._now()
            if _all_refused(state, now):
                return Remaining(0, 0, 0.0)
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
        model can execute again, None if it can now), refused (whether the provider refuses), refused_until (None
        when it did not say)}."""
        if limit is not NOT_GIVEN:
            if limit is not None:
                if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not LIMITS[0] <= limit <= LIMITS[1]:
                    raise ValueError(f"the 24 hour limit is a number of dollars from {LIMITS[0]:g} to {LIMITS[1]:g}, "
                                     "or none")
                limit = float(limit)
            with self._changing() as (state, _now):
                self._limit(state, limit)
        if fill:
            with self._changing() as (state, _now):
                state["there"] = _most(state)
                for route in state["routes"].values():
                    _clear(route)
        with self._shared.lock:
            state, now = self._now()
            left, free = self.remaining().left, self._free(state)
            refused = _all_refused(state, now)
            until = [route["until"] for route in state["routes"].values() if refused and route.get("until", 0) > now
                     and route.get("told")]
            lacking = _start(state) - free
            return {"limit": state["limit"], "left": left,
                    "next": now + lacking / _per_second(state) if state["limit"] is not None and lacking > 0 else None,
                    "refused": refused, "refused_until": min(until) if until else None}

    # Whoever runs the world stops executions.

    def stop(self, execution: ModelExecution) -> None:
        """Stop one execution."""
        self._stop([execution], "stopped")

    def pause(self) -> None:
        """Stop all executions, and let none begin before `resume`."""
        with self._changing() as (state, _now):
            state["paused"] = True

    def resume(self) -> None:
        with self._changing() as (state, _now):
            state["paused"] = False

    # Models that are asked over HTTP.

    def complete(self, chat: Any, system: Any, messages: Any, *, on_begin: Callable[[ModelExecution], Any] | None = None,
                 **options: Any) -> Any:
        """The reply of `chat` to `messages`, its `complete(system, messages, **options)`: the only way to have it
        execute. SpendingLimit when an execution is not let begin or is stopped for the quota. `on_begin(execution)`
        is given each execution, one for every request that is sent."""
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

        def request(send: Callable[[], Any], usage_of: Callable[[Any], Mapping[str, Any]]) -> Any:
            nonlocal execution
            if execution.finished:
                execution = begin()  # it is sent again
            try:
                body = send()
            except BaseException as error:
                self._take(execution, _of_failure(error), True)
                raise
            self._take(execution, usage_of(body), True)
            return body

        if takes("request"):
            options["request"] = request
        try:
            reply = chat.complete(system, messages, **options)
        except BaseException as error:
            if not execution.finished:
                self._take(execution, _of_failure(error), True)
            if isinstance(error, SpendingLimit):
                raise
            if isinstance(error, Preempted) and execution.stopped in ("quota", "paused"):
                raise SpendingLimit() from None
            if isinstance(error, Exception):
                self._heard(execution.route, error)
            raise
        if not execution.finished:
            usage = dict(getattr(reply, "usage", None) or {})
            if getattr(reply, "seconds", None):
                usage.setdefault("seconds", reply.seconds)
            self._take(execution, usage, True)
        self._heard(execution.route, None)
        return reply

    # How it is computed.

    def _take(self, execution: ModelExecution, usage: Mapping[str, Any] | None, finished: bool) -> bool:
        with self._changing() as (state, now):
            if execution.finished:
                return False
            usage = dict(usage or {})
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

    def _heard(self, route: str, error: Any) -> None:
        """Learn from how a route answered whether its provider is at its limit."""
        limit, wait = (False, None) if error is None else _refusal(error)
        crowded = limit is None
        with self._changing() as (state, now):
            row = state["routes"].setdefault(route, {"used": now})
            if error is None:
                _clear(row)
                return
            if crowded:
                row["crowded"] = int(row.get("crowded") or 0) + 1
                limit = row["crowded"] >= CROWDED_TIMES
            if not limit:
                return
            times = int(row.get("refused") or 0)
            row.update(refused=times + 1, told=wait is not None, crowded=0,
                       until=now + (wait or 60 * REFUSED_MINUTES[min(times, len(REFUSED_MINUTES) - 1)]))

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
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._shared.lock:
            with file_lock(self._path.with_suffix(".lock")):
                kept = self._read()
                state, now = self._now(kept)
                before = deepcopy(state)
                yield state, now
                # That time passed is no change, unless the clock went back.
                if state != before or not kept or now < kept["at"]:
                    self._last = state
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
        state["routes"] = {route: dict(row) for route, row in (kept.get("routes") or {}).items()
                           if now - row.get("used", now) < DAY or row.get("until", 0) > now}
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


def _route(chat: Any) -> str:
    """Whom an execution goes to: the agent, or the provider at its address."""
    agent = getattr(chat, "agent", None)
    if agent:
        return str(agent)
    name = getattr(chat, "provider_id", None) or getattr(chat, "provider", None) or ""
    return f"{name} {getattr(chat, 'base_url', None) or ''}".strip() or "model"


def _refused(state: Mapping[str, Any], route: str, now: float) -> bool:
    return (state["routes"].get(route) or {}).get("until", 0) > now


def _all_refused(state: Mapping[str, Any], now: float) -> bool:
    return bool(state["routes"]) and all(_refused(state, route, now) for route in state["routes"])


def _clear(route: dict[str, Any]) -> None:
    for key in ("until", "told", "refused", "crowded"):
        route.pop(key, None)


_LIMIT = re.compile(
    r"\b(usage|session|weekly|monthly|daily|hourly|5[- ]hour|plan('s)?|spend(ing)?)\s+(\w+\s+)?limit\b|hit your (\w+\s+)*limit"
    r"|out of (usage|credits?)|insufficient[_ ](quota|credits?|funds|balance)|exceeded your (current )?quota"
    r"|\bHTTP 402\b|payment required|credit balance is too low", re.IGNORECASE)
_CROWD = re.compile(r"\bHTTP (429|529|503)\b|\b429\b|rate[-_ ]?limit|too many requests|overloaded|at capacity", re.IGNORECASE)
_WAIT = (re.compile(r"(?:try again|retry|wait|resets?)\s+(?:in|after)\s+(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)", re.IGNORECASE),
         re.compile(r"retry[-_ ]?after\s*[:=]?\s*(\d+(?:\.\d+)?)()", re.IGNORECASE))
_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": DAY}


def _refusal(error: Any) -> tuple[bool | None, float | None]:
    """Whether an error says that a provider is at its limit (None: that it is crowded for a moment), and in how many
    seconds it is over, if it says so."""
    text, wait = str(error), getattr(error, "retry_after", None)
    wait = float(wait) if isinstance(wait, (int, float)) and wait > 0 else None
    for pattern in _WAIT:
        if wait is None and (found := pattern.search(text)):
            wait = float(found[1]) * _SECONDS[(found[2] or "s").lower()] or None
    if _LIMIT.search(text):
        return True, wait
    if _CROWD.search(text):
        return (True, wait) if wait is not None and wait >= LONG_WAIT else (None, wait)
    return False, wait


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


def open_model(identity: Any, *, clock: Callable[[], float]) -> Model:
    """The model of one agent's world, its quota kept in that world's folder. The first time, the limit a day that
    earlier versions had in the settings becomes the limit for 24 hours."""
    folder = identity.directory / "world"
    if (folder / "model.json").is_file():
        return Model(folder, clock=clock)
    return Model(folder, clock=clock, limit=identity.take_earlier_daily_limit() or None)

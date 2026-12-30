"""World clock infrastructure (rule 3.4, 3.5).

WorldClock is part of the world runtime infrastructure, not a world object:
it is never stored in World._objects, cannot be addressed by a path, has no
current location, does not emit signals, and does not pass through App.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable

from harness_agent.world.errors import ClockError, WorldStoppedError
from harness_agent.world.world import DispatchResult, World


def _validate_finite_number(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClockError(f"{name} must be a finite number, got {type(value).__name__}")
    num = float(value)
    if not math.isfinite(num):
        raise ClockError(f"{name} must be finite, got {value!r}")
    return num


class WorldClock:
    """Monotonic world clock that emits 'clock' events directly into a World."""

    def __init__(
        self,
        world: World,
        *,
        initial_time: float | None = None,
        on_tick_guard: Callable[[], None] | None = None,
    ) -> None:
        self._world = world
        self._on_tick_guard = on_tick_guard
        self._lock = threading.RLock()
        if initial_time is None:
            self._now: float = float(time.time())
        else:
            self._now = _validate_finite_number(initial_time, "initial_time")
        self._tick_seq: int = 0
        self._realtime_stop: threading.Event | None = None
        self._realtime_worker: threading.Thread | None = None

    def now(self) -> float:
        """Return the current world clock timestamp."""
        with self._lock:
            return self._now

    def tick_seq(self) -> int:
        """Return the number of clock ticks emitted so far."""
        with self._lock:
            return self._tick_seq

    def advance(self, delta_seconds: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the clock by delta_seconds (> 0) and dispatch a 'clock' event."""
        dt = _validate_finite_number(delta_seconds, "delta_seconds")
        if dt <= 0.0:
            raise ClockError(f"delta_seconds must be > 0, got {dt!r}")
        if self._on_tick_guard is not None:
            self._on_tick_guard()
        with self._lock:
            self._now += dt
            self._tick_seq += 1
            ts = self._now
            seq = self._tick_seq
        return self._world.dispatch_event(
            "clock",
            {"now": ts, "delta": dt, "tick_seq": seq},
            raise_on_error=raise_on_error,
        )

    def advance_to(self, target_ts: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the clock monotonically to target_ts (> now()) and dispatch a 'clock' event."""
        target = _validate_finite_number(target_ts, "target_ts")
        if self._on_tick_guard is not None:
            self._on_tick_guard()
        with self._lock:
            if target <= self._now:
                raise ClockError(
                    f"target_ts ({target!r}) must be strictly greater than current time ({self._now!r})"
                )
            dt = target - self._now
            self._now = target
            self._tick_seq += 1
            seq = self._tick_seq
        return self._world.dispatch_event(
            "clock",
            {"now": target, "delta": dt, "tick_seq": seq},
            raise_on_error=raise_on_error,
        )

    def is_realtime_running(self) -> bool:
        """Return True when the optional background periodic ticker is active."""
        with self._lock:
            return (
                self._realtime_worker is not None
                and self._realtime_worker.is_alive()
                and self._realtime_stop is not None
                and not self._realtime_stop.is_set()
            )

    def start_realtime(self, interval_seconds: float) -> None:
        """Start an optional background periodic ticker advancing the clock every interval_seconds."""
        interval = _validate_finite_number(interval_seconds, "interval_seconds")
        if interval <= 0.0:
            raise ClockError(f"interval_seconds must be > 0, got {interval!r}")
        if self._on_tick_guard is not None:
            self._on_tick_guard()
        self.stop_realtime()

        stop_event = threading.Event()

        def _loop() -> None:
            while not stop_event.wait(interval):
                if stop_event.is_set():
                    break
                try:
                    self.advance(interval)
                except WorldStoppedError:
                    break
                except Exception:
                    if stop_event.is_set():
                        break

        worker = threading.Thread(
            target=_loop,
            name=f"world-clock-{self._world.world_id}",
            daemon=True,
        )
        with self._lock:
            self._realtime_stop = stop_event
            self._realtime_worker = worker
        worker.start()

    def stop_realtime(self) -> None:
        """Stop the optional background periodic ticker if running."""
        with self._lock:
            stop_event = self._realtime_stop
            worker = self._realtime_worker
            self._realtime_stop = None
            self._realtime_worker = None
        if stop_event is not None:
            stop_event.set()
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5.0)

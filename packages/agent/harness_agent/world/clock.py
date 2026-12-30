"""World clock infrastructure (rule 3.4, 3.5).

WorldClock is part of the world runtime infrastructure, not a world object:
it is never stored in World._objects, cannot be addressed by a path, has no
current location, does not emit signals, and does not pass through App.
"""

from __future__ import annotations

import copy
import math
import threading
import time
from typing import Any, Callable, Mapping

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
        self._timer_seq: int = 0
        self._timers: dict[str, tuple[float, int, dict[str, Any]]] = {}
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

    def schedule_timer(
        self,
        fire_at: float,
        *,
        timer_id: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> str:
        """Schedule (or idempotently overwrite by timer_id) an exact one-shot timer at fire_at (> now())."""
        target = _validate_finite_number(fire_at, "fire_at")
        with self._lock:
            if target <= self._now:
                raise ClockError(
                    f"fire_at ({target!r}) must be strictly greater than current time ({self._now!r})"
                )
            self._timer_seq += 1
            seq = self._timer_seq
            tid = str(timer_id).strip() if isinstance(timer_id, str) and timer_id.strip() else f"timer_{seq}"
            data = copy.deepcopy(dict(payload)) if isinstance(payload, Mapping) else {}
            self._timers[tid] = (target, seq, data)
            return tid

    def cancel_timer(self, timer_id: str) -> bool:
        """Cancel a pending one-shot timer by id. Returns True if a pending timer was removed."""
        if not isinstance(timer_id, str) or not timer_id.strip():
            return False
        with self._lock:
            return self._timers.pop(timer_id.strip(), None) is not None

    def next_timer_at(self) -> float | None:
        """Return the earliest pending one-shot timer timestamp, or None if none are scheduled."""
        with self._lock:
            if not self._timers:
                return None
            return min(item[0] for item in self._timers.values())

    def list_timers(self) -> tuple[dict[str, Any], ...]:
        """Return pending one-shot timers ordered chronologically by (fire_at, seq, timer_id)."""
        with self._lock:
            ordered = sorted(
                self._timers.items(),
                key=lambda kv: (kv[1][0], kv[1][1], kv[0]),
            )
            return tuple(
                {
                    "timer_id": tid,
                    "fire_at": fire_at,
                    "payload": copy.deepcopy(payload),
                }
                for tid, (fire_at, _seq, payload) in ordered
            )

    def _pop_next_due_batch_unlocked(self, ceiling_ts: float) -> tuple[float, list[dict[str, Any]]] | None:
        due = [
            (fire_at, seq, tid, payload)
            for tid, (fire_at, seq, payload) in self._timers.items()
            if fire_at <= ceiling_ts + 1e-12
        ]
        if not due:
            return None
        due.sort(key=lambda item: (item[0], item[1], item[2]))
        batch_ts = due[0][0]
        batch: list[dict[str, Any]] = []
        for fire_at, _seq, tid, payload in due:
            if abs(fire_at - batch_ts) <= 1e-12:
                self._timers.pop(tid, None)
                batch.append(
                    {
                        "timer_id": tid,
                        "fire_at": fire_at,
                        "payload": copy.deepcopy(payload),
                    }
                )
        return batch_ts, batch

    def _advance_to_target(self, target: float, *, raise_on_error: bool = False) -> DispatchResult:
        all_records = []
        last_result: DispatchResult | None = None
        max_steps = 10_000
        steps = 0

        while steps < max_steps:
            with self._lock:
                batch_info = self._pop_next_due_batch_unlocked(target)
                if batch_info is None:
                    break
                fire_ts, batch = batch_info
                step_ts = max(self._now, min(target, fire_ts))
                step_dt = step_ts - self._now
                self._now = step_ts
                self._tick_seq += 1
                seq = self._tick_seq
            steps += 1
            res = self._world.dispatch_event(
                "clock",
                {"now": step_ts, "delta": step_dt, "tick_seq": seq, "timers": batch},
                raise_on_error=raise_on_error,
            )
            last_result = res
            all_records.extend(res.records)

        need_final = False
        with self._lock:
            if last_result is None or self._now < target - 1e-12:
                step_dt = target - self._now
                self._now = target
                self._tick_seq += 1
                seq = self._tick_seq
                need_final = True
        if need_final:
            res = self._world.dispatch_event(
                "clock",
                {"now": target, "delta": step_dt, "tick_seq": seq},
                raise_on_error=raise_on_error,
            )
            last_result = res
            all_records.extend(res.records)

        assert last_result is not None
        if len(all_records) == len(last_result.records):
            return last_result
        return DispatchResult(
            event_id=last_result.event_id,
            category=last_result.category,
            payload=last_result.payload,
            records=tuple(all_records),
        )

    def advance(self, delta_seconds: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the clock by delta_seconds (> 0) and dispatch 'clock' event(s)."""
        dt = _validate_finite_number(delta_seconds, "delta_seconds")
        if dt <= 0.0:
            raise ClockError(f"delta_seconds must be > 0, got {dt!r}")
        if self._on_tick_guard is not None:
            self._on_tick_guard()
        with self._lock:
            target = self._now + dt
        return self._advance_to_target(target, raise_on_error=raise_on_error)

    def advance_to(self, target_ts: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the clock monotonically to target_ts (> now()) and dispatch 'clock' event(s)."""
        target = _validate_finite_number(target_ts, "target_ts")
        if self._on_tick_guard is not None:
            self._on_tick_guard()
        with self._lock:
            if target <= self._now:
                raise ClockError(
                    f"target_ts ({target!r}) must be strictly greater than current time ({self._now!r})"
                )
        return self._advance_to_target(target, raise_on_error=raise_on_error)

    def advance_to_next_timer(
        self,
        *,
        max_advance: float | None = None,
        raise_on_error: bool = False,
    ) -> DispatchResult | None:
        """Advance in a single exact jump to the earliest pending one-shot timer (zero polling).

        Returns None without mutating clock or world state if no timer is scheduled or if the
        earliest timer lies beyond `now() + max_advance`.
        """
        if max_advance is not None:
            cap = _validate_finite_number(max_advance, "max_advance")
            if cap <= 0.0:
                raise ClockError(f"max_advance must be > 0, got {cap!r}")
        else:
            cap = None
        if self._on_tick_guard is not None:
            self._on_tick_guard()
        with self._lock:
            next_at = self.next_timer_at()
            if next_at is None:
                return None
            if cap is not None and (next_at - self._now) > cap + 1e-12:
                return None
            target = next_at if next_at > self._now else self._now + 1e-9
        return self._advance_to_target(target, raise_on_error=raise_on_error)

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

"""World quota control for model execution (rule 3.8).

Quota is world-level runtime control, not an object. It does not distinguish
who triggered a model execution and carries no reserved slice for any caller.
Both the unit of accounting and the optional recovery window are explicitly
replaceable parameters.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time
from typing import Callable

from harness_agent.world.errors import QuotaExhaustedError, WorldError


def _validate_non_negative(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WorldError(f"{name} must be a finite number", code="invalid_quota")
    num = float(value)
    if not math.isfinite(num) or num < 0.0:
        raise WorldError(f"{name} must be finite and >= 0, got {value!r}", code="invalid_quota")
    return num


@dataclass(frozen=True)
class QuotaPolicy:
    """Replaceable quota configuration for a world's model executions.

    - ``unit``: accounting unit (e.g. ``"calls"``, ``"tokens"``, ``"usd"``).
    - ``limit``: maximum quota available within a window (>= 0).
    - ``window_seconds``: optional recovery period in world-clock seconds;
      ``None`` disables automatic periodic reset (operator manual replenish only).
    """

    unit: str = "calls"
    limit: float = 100.0
    window_seconds: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.unit, str) or not self.unit.strip():
            raise WorldError("QuotaPolicy.unit must be a non-empty string", code="invalid_quota")
        object.__setattr__(self, "unit", self.unit.strip())
        object.__setattr__(self, "limit", _validate_non_negative(self.limit, "limit"))
        if self.window_seconds is not None:
            win = _validate_non_negative(self.window_seconds, "window_seconds")
            if win <= 0.0:
                raise WorldError("QuotaPolicy.window_seconds must be > 0 when set", code="invalid_quota")
            object.__setattr__(self, "window_seconds", win)


@dataclass(frozen=True)
class QuotaSnapshot:
    """Immutable point-in-time view of quota usage."""

    unit: str
    limit: float
    used: float
    remaining: float
    window_seconds: float | None
    window_start: float | None


class QuotaController:
    """Thread-safe world quota controller enforcing rule 3.8 uniformly."""

    def __init__(
        self,
        policy: QuotaPolicy | None = None,
        *,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self._policy: QuotaPolicy = policy if policy is not None else QuotaPolicy()
        self._time_fn: Callable[[], float] = time_fn if time_fn is not None else time.time
        self._lock = threading.RLock()
        self._used: float = 0.0
        self._window_start: float | None = (
            float(self._time_fn()) if self._policy.window_seconds is not None else None
        )

    @property
    def policy(self) -> QuotaPolicy:
        with self._lock:
            return self._policy

    def _maybe_reset_window_unlocked(self) -> None:
        win = self._policy.window_seconds
        if win is None:
            return
        now = float(self._time_fn())
        if self._window_start is None:
            self._window_start = now
            return
        elapsed = now - self._window_start
        if elapsed >= win:
            periods = int(elapsed // win)
            self._window_start += periods * win
            self._used = 0.0

    def _snapshot_unlocked(self) -> QuotaSnapshot:
        remaining = max(0.0, self._policy.limit - self._used)
        return QuotaSnapshot(
            unit=self._policy.unit,
            limit=self._policy.limit,
            used=self._used,
            remaining=remaining,
            window_seconds=self._policy.window_seconds,
            window_start=self._window_start,
        )

    def snapshot(self) -> QuotaSnapshot:
        with self._lock:
            self._maybe_reset_window_unlocked()
            return self._snapshot_unlocked()

    def can_execute(self, estimated_cost: float = 0.0) -> bool:
        cost = _validate_non_negative(estimated_cost, "estimated_cost")
        with self._lock:
            self._maybe_reset_window_unlocked()
            if self._policy.limit <= 0.0:
                return False
            if cost > 0.0:
                return (self._used + cost) <= self._policy.limit + 1e-12
            return self._used < self._policy.limit - 1e-12

    def require_available(self, estimated_cost: float = 0.0) -> None:
        cost = _validate_non_negative(estimated_cost, "estimated_cost")
        with self._lock:
            self._maybe_reset_window_unlocked()
            snap = self._snapshot_unlocked()
            ok = (
                snap.limit > 0.0
                and ((snap.used + cost) <= snap.limit + 1e-12 if cost > 0.0 else snap.used < snap.limit - 1e-12)
            )
            if not ok:
                raise QuotaExhaustedError(
                    f"World model quota exhausted ({snap.used}/{snap.limit} {snap.unit})",
                    details={
                        "unit": snap.unit,
                        "limit": snap.limit,
                        "used": snap.used,
                        "remaining": snap.remaining,
                        "estimated_cost": cost,
                    },
                )

    def consume(self, amount: float) -> QuotaSnapshot:
        spent = _validate_non_negative(amount, "amount")
        with self._lock:
            self._maybe_reset_window_unlocked()
            self._used += spent
            return self._snapshot_unlocked()

    def set_limit(self, new_limit: float) -> QuotaSnapshot:
        limit = _validate_non_negative(new_limit, "new_limit")
        with self._lock:
            self._maybe_reset_window_unlocked()
            self._policy = QuotaPolicy(
                unit=self._policy.unit,
                limit=limit,
                window_seconds=self._policy.window_seconds,
            )
            return self._snapshot_unlocked()

    def set_policy(self, policy: QuotaPolicy) -> QuotaSnapshot:
        if not isinstance(policy, QuotaPolicy):
            raise WorldError("policy must be a QuotaPolicy instance", code="invalid_quota")
        with self._lock:
            self._policy = policy
            self._window_start = (
                float(self._time_fn()) if policy.window_seconds is not None else None
            )
            return self._snapshot_unlocked()

    def replenish(self, amount: float | None = None) -> QuotaSnapshot:
        with self._lock:
            self._maybe_reset_window_unlocked()
            if amount is None:
                self._used = 0.0
                if self._policy.window_seconds is not None:
                    self._window_start = float(self._time_fn())
            else:
                credit = _validate_non_negative(amount, "amount")
                self._used = max(0.0, self._used - credit)
            return self._snapshot_unlocked()

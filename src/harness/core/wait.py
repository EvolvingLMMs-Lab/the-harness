"""Waiting for a condition and bounding optional timeouts (`None`: unlimited)."""

import time


def cap_timeout(limit: float | None, remaining: float | None) -> float | None:
    """The tighter of two optional timeouts (`None`: unlimited, never negative)."""
    if limit is None and remaining is None:
        return None
    if limit is None:
        return max(0.0, float(remaining))
    if remaining is None:
        return max(0.0, float(limit))
    return max(0.0, min(float(limit), float(remaining)))


def time_expired(remaining: float | None) -> bool:
    """Whether an optional remaining-seconds budget (`None`: unlimited) has run out."""
    return remaining is not None and float(remaining) <= 0.0


def wait_until(predicate, timeout: float, interval: float = 0.1):
    """Call `predicate()` every `interval` seconds until it returns something true or
    `timeout` seconds have passed; what it returned last."""
    deadline = time.monotonic() + timeout
    while not (value := predicate()) and time.monotonic() < deadline:
        time.sleep(interval)
    return value

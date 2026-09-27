"""Bounded polling for asynchronous Graph offboarding verification."""

from __future__ import annotations

import time
from collections.abc import Callable

_MIN_RETRY_AFTER_S = 1.0
_MAX_RETRY_AFTER_S = 30.0
_DEFAULT_INTERVAL_S = 3.0


def clamp_retry_after_seconds(value: float | None, *, default: float = _DEFAULT_INTERVAL_S) -> float:
    if value is None:
        return default
    return max(_MIN_RETRY_AFTER_S, min(_MAX_RETRY_AFTER_S, value))


def poll_until(
    predicate: Callable[[], bool],
    *,
    timeout_s: float = 60.0,
    interval_s: float = _DEFAULT_INTERVAL_S,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    initial_delay_s: float = 0.0,
) -> bool:
    start = clock()
    deadline = start + timeout_s
    if initial_delay_s > 0:
        remaining = deadline - clock()
        if remaining <= 0:
            return predicate()
        sleep(min(initial_delay_s, remaining))
    while clock() < deadline:
        if predicate():
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            break
        sleep(min(interval_s, remaining))
    return predicate()

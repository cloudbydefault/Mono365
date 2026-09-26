"""Bounded polling for asynchronous Graph offboarding verification."""

from __future__ import annotations

import time
from collections.abc import Callable


def poll_until(
    predicate: Callable[[], bool],
    *,
    timeout_s: float = 60.0,
    interval_s: float = 3.0,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        sleep(interval_s)
    return predicate()

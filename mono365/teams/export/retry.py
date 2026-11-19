"""Bounded retry wait helpers."""

from __future__ import annotations

import time
from collections.abc import Callable


def sleep_with_cancel(
    seconds: float,
    *,
    budget_remaining: float,
    cancel_check: Callable[[], bool] | None,
    sleep: Callable[[float], None],
) -> float:
    """Sleep up to ``seconds`` without exceeding ``budget_remaining``. Returns seconds slept."""

    delay = min(max(0.0, seconds), max(0.0, budget_remaining))
    if delay <= 0:
        return 0.0
    if cancel_check and cancel_check():
        from mono365.teams.export.errors import TeamsExportCancelledError

        raise TeamsExportCancelledError()
    end = time.monotonic() + delay
    chunk = min(0.25, delay)
    slept = 0.0
    while time.monotonic() < end:
        if cancel_check and cancel_check():
            from mono365.teams.export.errors import TeamsExportCancelledError

            raise TeamsExportCancelledError()
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        step = min(chunk, remaining)
        sleep(step)
        slept += step
    return slept
"""Scheduling helpers for TAP cleanup wake times."""

from __future__ import annotations

from datetime import datetime, timezone

from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import record_matches_session
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord

_MAX_TIMER_DELAY_SECONDS = 86_400


def next_cleanup_wake_at(
    records: tuple[TapMessageCleanupRecord, ...],
    *,
    session: GraphSession,
    now: datetime,
) -> datetime | None:
    """Return the earliest UTC instant when an automated cleanup pass may run."""

    candidates: list[datetime] = []
    for record in records:
        if not record_matches_session(record, session):
            continue
        if record.status is TapCleanupStatus.COMPLETED:
            continue
        if record.status is TapCleanupStatus.SCHEDULED:
            if now >= record.cleanup_due_at:
                return now
            candidates.append(record.cleanup_due_at)
            continue
        if record.status is TapCleanupStatus.DUE:
            if record.retry_not_before is not None and now < record.retry_not_before:
                candidates.append(record.retry_not_before)
            else:
                return now
            continue
    if not candidates:
        return None
    return min(candidates)


def timer_delay_ms(*, wake_at: datetime, now: datetime) -> int:
    delta = (wake_at - now).total_seconds()
    if delta <= 0:
        return 0
    capped = min(delta, float(_MAX_TIMER_DELAY_SECONDS))
    return int(capped * 1000)

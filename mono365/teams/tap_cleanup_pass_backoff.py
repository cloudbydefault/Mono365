"""Scheduler pass backoff when automated cleanup makes no progress."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import cleanup_automation_eligible, record_matches_session
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore

logger = logging.getLogger(__name__)

_PASS_BACKOFF_BASE_SECONDS = 30.0
_PASS_BACKOFF_MAX_SECONDS = 900.0
_PASS_BACKOFF_ATTEMPT_CAP = 5


def scheduler_pass_backoff_seconds(*, attempt_count: int) -> float:
    """Bounded exponential backoff for repeated no-progress passes."""

    exponent = min(max(attempt_count, 0), _PASS_BACKOFF_ATTEMPT_CAP)
    delay = _PASS_BACKOFF_BASE_SECONDS * (2**exponent)
    return min(delay, _PASS_BACKOFF_MAX_SECONDS)


def has_immediate_automation_due_work(
    records: tuple[TapMessageCleanupRecord, ...],
    *,
    session: GraphSession,
    now: datetime,
) -> bool:
    for record in records:
        if not record_matches_session(record, session):
            continue
        if record.status is not TapCleanupStatus.DUE:
            continue
        if not cleanup_automation_eligible(record, now=now):
            continue
        if record.retry_not_before is not None and now < record.retry_not_before:
            continue
        return True
    return False


def apply_stalled_pass_backoff(
    store: TapMessageCleanupStore,
    *,
    session: GraphSession,
    now: datetime | None = None,
) -> int:
    """Persist retry_not_before for DUE records that would immediately rerun."""

    reference = now or datetime.now(timezone.utc)
    try:
        records = store.load_records()
    except RuntimeError:
        return 0

    deferred = 0
    for record in records:
        if not record_matches_session(record, session):
            continue
        if record.status is not TapCleanupStatus.DUE:
            continue
        if reference < record.cleanup_due_at:
            continue
        if record.retry_not_before is not None and reference < record.retry_not_before:
            continue

        delay_seconds = scheduler_pass_backoff_seconds(attempt_count=record.attempt_count)
        proposed = reference + timedelta(seconds=delay_seconds)
        existing = record.retry_not_before
        if existing is not None and existing >= proposed:
            continue
        retry_at = proposed if existing is None else max(proposed, existing)
        if existing == retry_at:
            continue
        updated = replace(record, retry_not_before=retry_at)
        store.upsert(updated)
        deferred += 1
        logger.info(
            "Deferred TAP cleanup record %s until %s after a pass made no progress",
            record.record_id,
            retry_at.astimezone(timezone.utc).isoformat(),
        )
    return deferred

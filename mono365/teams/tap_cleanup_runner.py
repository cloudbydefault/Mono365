"""Run due TAP message cleanups while Mono365 is connected."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import (
    attempt_tap_message_cleanup,
    reconcile_cleanup_records,
    record_matches_session,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store

logger = logging.getLogger(__name__)


def run_due_tap_message_cleanups(
    *,
    session: GraphSession,
    auth: GraphTokenProvider,
    store: TapMessageCleanupStore | None = None,
    now: datetime | None = None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    target_store = store or default_tap_cleanup_store()
    reference = now or datetime.now(timezone.utc)
    try:
        reconcile_cleanup_records(target_store, now=reference)
    except RuntimeError:
        logger.warning("TAP cleanup reconciliation skipped", exc_info=True)
        return 0

    try:
        records = target_store.load_records()
    except RuntimeError:
        logger.warning("TAP cleanup records could not be loaded", exc_info=True)
        return 0

    processed = 0
    for record in records:
        if record.status is not TapCleanupStatus.DUE:
            continue
        if not record_matches_session(record, session):
            continue
        try:
            attempt_tap_message_cleanup(
                store=target_store,
                session=session,
                auth=auth,
                record=record,
                now=reference,
                sleep=sleep,
            )
            processed += 1
        except Exception:
            logger.exception(
                "TAP cleanup attempt failed for record %s",
                record.record_id,
            )
    return processed

"""Run due TAP message cleanups while Mono365 is connected."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import (
    attempt_tap_message_cleanup,
    cleanup_automation_eligible,
    reconcile_cleanup_records,
    record_matches_session,
)
from mono365.teams.tap_cleanup_claim import reconcile_orphaned_in_progress_claims
from mono365.teams.tap_cleanup_models import TapCleanupStatus
from mono365.teams.tap_cleanup_pass_backoff import (
    apply_stalled_pass_backoff,
    has_immediate_automation_due_work,
)
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store

logger = logging.getLogger(__name__)


def run_due_tap_message_cleanups(
    *,
    session: GraphSession,
    auth: GraphTokenProvider,
    store: TapMessageCleanupStore | None = None,
    now: datetime | None = None,
) -> int:
    target_store = store or default_tap_cleanup_store()
    reference = now or datetime.now(timezone.utc)
    try:
        reconcile_cleanup_records(target_store, now=reference)
        reconcile_orphaned_in_progress_claims(
            target_store,
            now=reference,
            minimum_age=timedelta(minutes=30),
        )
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
        if not record_matches_session(record, session):
            continue
        if not cleanup_automation_eligible(record, now=reference):
            continue
        if record.status is not TapCleanupStatus.DUE:
            continue
        try:
            attempt_tap_message_cleanup(
                store=target_store,
                session=session,
                auth=auth,
                record=record,
                now=reference,
            )
            processed += 1
        except Exception:
            logger.exception(
                "TAP cleanup attempt failed for record %s",
                record.record_id,
            )

    try:
        records_after = target_store.load_records()
    except RuntimeError:
        return processed

    if has_immediate_automation_due_work(
        records_after,
        session=session,
        now=reference,
    ):
        apply_stalled_pass_backoff(
            target_store,
            session=session,
            now=reference,
        )
    return processed

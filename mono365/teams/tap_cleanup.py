"""Execute best-effort Teams TAP message soft-delete cleanup."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import GraphSession
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.tap_cleanup_claim import (
    TapCleanupClaimOutcome,
    claim_tap_message_cleanup,
    execution_snapshot_from_record,
    finalize_tap_message_cleanup_claim,
)
from mono365.teams.tap_cleanup_models import (
    TapCleanupErrorCategory,
    TapCleanupStatus,
    TapMessageCleanupRecord,
)
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore

logger = logging.getLogger(__name__)

_MAX_RATE_LIMIT_ATTEMPTS = 3

_RETRY_ELIGIBLE = frozenset(
    {
        TapCleanupStatus.DUE,
        TapCleanupStatus.PENDING_AUTHORIZATION,
        TapCleanupStatus.FAILED,
        TapCleanupStatus.UNCERTAIN,
    }
)


def cleanup_retry_eligible(
    record: TapMessageCleanupRecord,
    *,
    now: datetime | None = None,
) -> bool:
    reference = now or datetime.now(timezone.utc)
    if record.status is TapCleanupStatus.COMPLETED:
        return False
    if reference < record.cleanup_due_at:
        return False
    if record.retry_not_before is not None and reference < record.retry_not_before:
        return False
    return record.status in _RETRY_ELIGIBLE


def cleanup_automation_eligible(
    record: TapMessageCleanupRecord,
    *,
    now: datetime | None = None,
) -> bool:
    reference = now or datetime.now(timezone.utc)
    if record.status is TapCleanupStatus.COMPLETED:
        return False
    if reference < record.cleanup_due_at:
        return False
    if record.retry_not_before is not None and reference < record.retry_not_before:
        return False
    return record.status is TapCleanupStatus.DUE


def reconcile_cleanup_records(
    store: TapMessageCleanupStore,
    *,
    now: datetime | None = None,
) -> None:
    reference = now or datetime.now(timezone.utc)

    def mutate(
        records: tuple[TapMessageCleanupRecord, ...],
    ) -> tuple[TapMessageCleanupRecord, ...]:
        updated: list[TapMessageCleanupRecord] = []
        for record in records:
            if record.status is TapCleanupStatus.SCHEDULED and reference >= record.cleanup_due_at:
                updated.append(replace(record, status=TapCleanupStatus.DUE))
            else:
                updated.append(record)
        return tuple(updated)

    store.replace_all(mutate)


def record_matches_session(
    record: TapMessageCleanupRecord,
    session: GraphSession,
) -> bool:
    operator = session.operator
    if operator is None:
        return False
    return (
        record.tenant_id.casefold() == session.tenant_id.casefold()
        and record.sender_object_id.casefold() == operator.object_id.casefold()
    )


def attempt_tap_message_cleanup(
    *,
    store: TapMessageCleanupStore,
    session: GraphSession,
    auth: GraphTokenProvider,
    record: TapMessageCleanupRecord,
    now: datetime | None = None,
    allow_before_due_at: bool = False,
) -> TapMessageCleanupRecord:
    reference = now or datetime.now(timezone.utc)
    if not record_matches_session(record, session):
        return record
    if record.status is TapCleanupStatus.COMPLETED:
        return record

    snapshot = execution_snapshot_from_record(record)
    claim = claim_tap_message_cleanup(
        store,
        session=session,
        snapshot=snapshot,
        allow_before_due_at=allow_before_due_at,
        now=reference,
    )
    if claim.outcome is TapCleanupClaimOutcome.ALREADY_COMPLETED:
        return claim.record or record
    if claim.outcome is TapCleanupClaimOutcome.IN_PROGRESS:
        return claim.record or record
    if claim.outcome is not TapCleanupClaimOutcome.CLAIMED or claim.record is None:
        return claim.record or record

    claimed = claim.record
    attempt = claimed.attempt_count
    claim_token = claimed.active_claim_token
    if not claim_token:
        return claimed
    client = TeamsGraphClient(auth)

    try:
        client.soft_delete_chat_message(
            sender_user_id=claimed.sender_object_id,
            chat_id=claimed.chat_id,
            message_id=claimed.message_id,
        )
        completed = replace(
            claimed,
            status=TapCleanupStatus.COMPLETED,
            last_error_category=TapCleanupErrorCategory.NONE,
            retry_not_before=None,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=completed,
        )
    except GraphNotConnectedError:
        updated = replace(
            claimed,
            status=TapCleanupStatus.PENDING_AUTHORIZATION,
            last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )
    except GraphPermissionError:
        updated = replace(
            claimed,
            status=TapCleanupStatus.PENDING_AUTHORIZATION,
            last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )
    except GraphAuthenticationExpiredError:
        updated = replace(
            claimed,
            status=TapCleanupStatus.PENDING_AUTHORIZATION,
            last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )
    except GraphNotFoundError:
        updated = replace(
            claimed,
            status=TapCleanupStatus.UNCERTAIN,
            last_error_category=TapCleanupErrorCategory.NOT_FOUND,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )
    except GraphNetworkError:
        updated = replace(
            claimed,
            status=TapCleanupStatus.UNCERTAIN,
            last_error_category=TapCleanupErrorCategory.NETWORK,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )
    except GraphRequestError as error:
        if error.details.status == 429:
            retry_after = error.details.retry_after or 0.0
            if retry_after > 0 and attempt < _MAX_RATE_LIMIT_ATTEMPTS:
                retry_at = reference + timedelta(seconds=retry_after)
                updated = replace(
                    claimed,
                    status=TapCleanupStatus.DUE,
                    last_error_category=TapCleanupErrorCategory.RATE_LIMIT,
                    retry_not_before=retry_at,
                )
                return finalize_tap_message_cleanup_claim(
                    store,
                    record_id=claimed.record_id,
                    claimed_attempt_count=attempt,
                    claim_token=claim_token,
                    session=session,
                    finalize=updated,
                )
            updated = replace(
                claimed,
                status=TapCleanupStatus.UNCERTAIN,
                last_error_category=TapCleanupErrorCategory.RATE_LIMIT,
            )
            return finalize_tap_message_cleanup_claim(
                store,
                record_id=claimed.record_id,
                claimed_attempt_count=attempt,
                claim_token=claim_token,
                session=session,
                finalize=updated,
            )
        updated = replace(
            claimed,
            status=TapCleanupStatus.FAILED,
            last_error_category=TapCleanupErrorCategory.GRAPH,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )
    except Exception:
        logger.exception("Unexpected TAP cleanup failure")
        updated = replace(
            claimed,
            status=TapCleanupStatus.FAILED,
            last_error_category=TapCleanupErrorCategory.GRAPH,
        )
        return finalize_tap_message_cleanup_claim(
            store,
            record_id=claimed.record_id,
            claimed_attempt_count=attempt,
            claim_token=claim_token,
            session=session,
            finalize=updated,
        )

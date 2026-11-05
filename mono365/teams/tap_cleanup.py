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
        updated = replace(
            record,
            status=TapCleanupStatus.FAILED,
            last_error_category=TapCleanupErrorCategory.IDENTITY_MISMATCH,
        )
        store.upsert(updated)
        return updated
    if record.status is TapCleanupStatus.COMPLETED:
        return record
    if not allow_before_due_at and reference < record.cleanup_due_at:
        return record
    if record.retry_not_before is not None and reference < record.retry_not_before:
        return record
    if record.status is TapCleanupStatus.SCHEDULED:
        record = replace(record, status=TapCleanupStatus.DUE)

    client = TeamsGraphClient(auth)
    attempt = record.attempt_count + 1
    current = replace(
        record,
        status=TapCleanupStatus.DUE,
        attempt_count=record.attempt_count,
    )
    store.upsert(current)

    try:
        client.soft_delete_chat_message(
            sender_user_id=current.sender_object_id,
            chat_id=current.chat_id,
            message_id=current.message_id,
        )
        completed = replace(
            current,
            status=TapCleanupStatus.COMPLETED,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.NONE,
            retry_not_before=None,
        )
        store.upsert(completed)
        return completed
    except GraphNotConnectedError:
        updated = replace(
            current,
            status=TapCleanupStatus.PENDING_AUTHORIZATION,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
        )
        store.upsert(updated)
        return updated
    except GraphPermissionError:
        updated = replace(
            current,
            status=TapCleanupStatus.PENDING_AUTHORIZATION,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
        )
        store.upsert(updated)
        return updated
    except GraphAuthenticationExpiredError:
        updated = replace(
            current,
            status=TapCleanupStatus.PENDING_AUTHORIZATION,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
        )
        store.upsert(updated)
        return updated
    except GraphNotFoundError:
        updated = replace(
            current,
            status=TapCleanupStatus.UNCERTAIN,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.NOT_FOUND,
        )
        store.upsert(updated)
        return updated
    except GraphNetworkError:
        updated = replace(
            current,
            status=TapCleanupStatus.UNCERTAIN,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.NETWORK,
        )
        store.upsert(updated)
        return updated
    except GraphRequestError as error:
        if error.details.status == 429:
            retry_after = error.details.retry_after or 0.0
            if retry_after > 0 and attempt < _MAX_RATE_LIMIT_ATTEMPTS:
                retry_at = reference + timedelta(seconds=retry_after)
                updated = replace(
                    current,
                    status=TapCleanupStatus.DUE,
                    attempt_count=attempt,
                    last_error_category=TapCleanupErrorCategory.RATE_LIMIT,
                    retry_not_before=retry_at,
                )
                store.upsert(updated)
                return updated
            updated = replace(
                current,
                status=TapCleanupStatus.UNCERTAIN,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.RATE_LIMIT,
            )
            store.upsert(updated)
            return updated
        updated = replace(
            current,
            status=TapCleanupStatus.FAILED,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.GRAPH,
        )
        store.upsert(updated)
        return updated
    except Exception:
        logger.exception("Unexpected TAP cleanup failure")
        updated = replace(
            current,
            status=TapCleanupStatus.FAILED,
            attempt_count=attempt,
            last_error_category=TapCleanupErrorCategory.GRAPH,
        )
        store.upsert(updated)
        return updated

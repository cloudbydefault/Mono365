"""Execute best-effort Teams TAP message soft-delete cleanup."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphNetworkError,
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

_MAX_RATE_LIMIT_RETRIES = 1

_RETRY_ELIGIBLE = frozenset(
    {
        TapCleanupStatus.DUE,
        TapCleanupStatus.PENDING_AUTHORIZATION,
        TapCleanupStatus.FAILED,
        TapCleanupStatus.UNCERTAIN,
    }
)


def cleanup_retry_eligible(record: TapMessageCleanupRecord) -> bool:
    return record.status in _RETRY_ELIGIBLE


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
    sleep: Callable[[float], None] | None = None,
) -> TapMessageCleanupRecord:
    if not record_matches_session(record, session):
        updated = _with_update(
            record,
            status=TapCleanupStatus.FAILED,
            attempt_count=record.attempt_count,
            last_error_category=TapCleanupErrorCategory.IDENTITY_MISMATCH,
        )
        store.upsert(updated)
        return updated
    if record.status is TapCleanupStatus.COMPLETED:
        return record
    if record.status is TapCleanupStatus.SCHEDULED:
        reference = now or datetime.now(timezone.utc)
        if reference < record.cleanup_due_at:
            return record

    client = TeamsGraphClient(auth)
    attempt = record.attempt_count
    current = replace(
        record,
        status=TapCleanupStatus.DUE,
        attempt_count=attempt,
    )
    store.upsert(current)

    retries = 0
    while True:
        attempt += 1
        try:
            client.soft_delete_chat_message(
                sender_user_id=current.sender_object_id,
                chat_id=current.chat_id,
                message_id=current.message_id,
            )
            completed = _with_update(
                current,
                status=TapCleanupStatus.COMPLETED,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.NONE,
            )
            store.upsert(completed)
            return completed
        except GraphPermissionError:
            updated = _with_update(
                current,
                status=TapCleanupStatus.PENDING_AUTHORIZATION,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
            )
            store.upsert(updated)
            return updated
        except GraphAuthenticationExpiredError:
            updated = _with_update(
                current,
                status=TapCleanupStatus.PENDING_AUTHORIZATION,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.AUTHORIZATION,
            )
            store.upsert(updated)
            return updated
        except GraphNotFoundError:
            updated = _with_update(
                current,
                status=TapCleanupStatus.UNCERTAIN,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.NOT_FOUND,
            )
            store.upsert(updated)
            return updated
        except GraphNetworkError:
            updated = _with_update(
                current,
                status=TapCleanupStatus.UNCERTAIN,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.NETWORK,
            )
            store.upsert(updated)
            return updated
        except GraphRequestError as error:
            if error.details.status == 429 and retries < _MAX_RATE_LIMIT_RETRIES:
                retries += 1
                delay = error.details.retry_after or 0.0
                if sleep is not None and delay > 0:
                    sleep(delay)
                continue
            category = (
                TapCleanupErrorCategory.RATE_LIMIT
                if error.details.status == 429
                else TapCleanupErrorCategory.GRAPH
            )
            status = (
                TapCleanupStatus.UNCERTAIN
                if error.details.status == 429
                else TapCleanupStatus.FAILED
            )
            updated = _with_update(
                current,
                status=status,
                attempt_count=attempt,
                last_error_category=category,
            )
            store.upsert(updated)
            return updated
        except Exception:
            logger.exception("Unexpected TAP cleanup failure")
            updated = _with_update(
                current,
                status=TapCleanupStatus.FAILED,
                attempt_count=attempt,
                last_error_category=TapCleanupErrorCategory.GRAPH,
            )
            store.upsert(updated)
            return updated


def _with_update(
    record: TapMessageCleanupRecord,
    *,
    status: TapCleanupStatus,
    attempt_count: int,
    last_error_category: TapCleanupErrorCategory,
) -> TapMessageCleanupRecord:
    return TapMessageCleanupRecord(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        cleanup_due_at=record.cleanup_due_at,
        status=status,
        attempt_count=attempt_count,
        last_error_category=last_error_category,
    )

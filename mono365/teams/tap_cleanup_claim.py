"""Atomic claims for Teams TAP message soft-delete (manual and scheduled)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from uuid import uuid4

from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup_models import (
    TapCleanupErrorCategory,
    TapCleanupStatus,
    TapMessageCleanupRecord,
)
from mono365.teams.tap_cleanup_slots import canonical_tap_slots_digest
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore


def _record_matches_session(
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


class TapCleanupClaimOutcome(str, Enum):
    CLAIMED = "claimed"
    ALREADY_COMPLETED = "already_completed"
    REJECTED = "rejected"
    STALE = "stale"
    IN_PROGRESS = "in_progress"


@dataclass(frozen=True, slots=True)
class TapCleanupExecutionSnapshot:
    record_id: str
    tenant_id: str
    sender_object_id: str
    chat_id: str
    message_id: str
    status: TapCleanupStatus
    attempt_count: int
    cleanup_due_at: datetime
    retry_not_before: datetime | None
    tap_slots_digest: str
    active_claim_token: str | None
    claim_started_at: datetime | None


@dataclass(frozen=True, slots=True)
class TapCleanupClaimResult:
    outcome: TapCleanupClaimOutcome
    record: TapMessageCleanupRecord | None = None
    detail: str | None = None


def execution_snapshot_from_record(
    record: TapMessageCleanupRecord,
) -> TapCleanupExecutionSnapshot:
    return TapCleanupExecutionSnapshot(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
        status=record.status,
        attempt_count=record.attempt_count,
        cleanup_due_at=record.cleanup_due_at,
        retry_not_before=record.retry_not_before,
        tap_slots_digest=canonical_tap_slots_digest(record.tap_slots),
        active_claim_token=record.active_claim_token,
        claim_started_at=record.claim_started_at,
    )


def record_matches_execution_snapshot(
    record: TapMessageCleanupRecord,
    snapshot: TapCleanupExecutionSnapshot,
) -> bool:
    return (
        record.record_id.casefold() == snapshot.record_id.casefold()
        and record.tenant_id.casefold() == snapshot.tenant_id.casefold()
        and record.sender_object_id.casefold() == snapshot.sender_object_id.casefold()
        and record.chat_id == snapshot.chat_id
        and record.message_id == snapshot.message_id
        and record.status is snapshot.status
        and record.attempt_count == snapshot.attempt_count
        and record.cleanup_due_at.astimezone(timezone.utc)
        == snapshot.cleanup_due_at.astimezone(timezone.utc)
        and _optional_instant_equal(record.retry_not_before, snapshot.retry_not_before)
        and canonical_tap_slots_digest(record.tap_slots) == snapshot.tap_slots_digest
        and (record.active_claim_token or None) == snapshot.active_claim_token
        and _optional_instant_equal(record.claim_started_at, snapshot.claim_started_at)
    )


def reconcile_orphaned_in_progress_claims(
    store: TapMessageCleanupStore,
    *,
    now: datetime,
    minimum_age: timedelta = timedelta(0),
) -> int:
    pending = 0
    for record in store.load_records():
        if record.status is not TapCleanupStatus.IN_PROGRESS:
            continue
        started = record.claim_started_at
        if started is not None and now - started.astimezone(timezone.utc) < minimum_age:
            continue
        pending += 1
    if pending == 0:
        return 0

    reconciled = 0

    def mutate(
        records: tuple[TapMessageCleanupRecord, ...],
    ) -> tuple[TapMessageCleanupRecord, ...]:
        nonlocal reconciled
        updated: list[TapMessageCleanupRecord] = []
        for record in records:
            if record.status is not TapCleanupStatus.IN_PROGRESS:
                updated.append(record)
                continue
            started = record.claim_started_at
            if started is not None and now - started.astimezone(timezone.utc) < minimum_age:
                updated.append(record)
                continue
            reconciled += 1
            updated.append(
                replace(
                    record,
                    status=TapCleanupStatus.UNCERTAIN,
                    active_claim_token=None,
                    claim_started_at=None,
                    last_error_category=TapCleanupErrorCategory.PERSISTENCE,
                )
            )
        return tuple(updated)

    store.replace_all(mutate)
    return reconciled


def claim_tap_message_cleanup(
    store: TapMessageCleanupStore,
    *,
    session: GraphSession,
    snapshot: TapCleanupExecutionSnapshot,
    allow_before_due_at: bool,
    now: datetime,
) -> TapCleanupClaimResult:
    claim_result: TapCleanupClaimResult | None = None

    def mutate(
        records: tuple[TapMessageCleanupRecord, ...],
    ) -> tuple[TapMessageCleanupRecord, ...]:
        nonlocal claim_result
        updated: list[TapMessageCleanupRecord] = []
        found = False
        for existing in records:
            if existing.record_id.casefold() != snapshot.record_id.casefold():
                updated.append(existing)
                continue
            found = True
            result = _claim_locked_record(
                existing,
                session=session,
                snapshot=snapshot,
                allow_before_due_at=allow_before_due_at,
                now=now,
            )
            claim_result = result
            if result.outcome is TapCleanupClaimOutcome.CLAIMED and result.record is not None:
                updated.append(result.record)
            else:
                updated.append(existing)
        if not found:
            claim_result = TapCleanupClaimResult(
                outcome=TapCleanupClaimOutcome.REJECTED,
                detail="Cleanup record is missing.",
            )
        return tuple(updated)

    store.replace_all(mutate)
    return claim_result or TapCleanupClaimResult(
        outcome=TapCleanupClaimOutcome.REJECTED,
        detail="Cleanup claim did not run.",
    )


def finalize_tap_message_cleanup_claim(
    store: TapMessageCleanupStore,
    *,
    record_id: str,
    claimed_attempt_count: int,
    claim_token: str,
    session: GraphSession,
    finalize: TapMessageCleanupRecord,
) -> TapMessageCleanupRecord:
    cleared = replace(
        finalize,
        active_claim_token=None,
        claim_started_at=None,
        attempt_count=claimed_attempt_count,
    )

    def mutate(
        records: tuple[TapMessageCleanupRecord, ...],
    ) -> tuple[TapMessageCleanupRecord, ...]:
        updated: list[TapMessageCleanupRecord] = []
        for existing in records:
            if existing.record_id.casefold() != record_id.casefold():
                updated.append(existing)
                continue
            if not _record_matches_session(existing, session):
                updated.append(existing)
                continue
            if existing.attempt_count != claimed_attempt_count:
                updated.append(existing)
                continue
            if existing.status is not TapCleanupStatus.IN_PROGRESS:
                updated.append(existing)
                continue
            if (existing.active_claim_token or "").casefold() != claim_token.casefold():
                updated.append(existing)
                continue
            updated.append(cleared)
        return tuple(updated)

    current = store.get(record_id)
    if current is None:
        return cleared
    if not _record_matches_session(current, session):
        return current
    if current.attempt_count != claimed_attempt_count:
        return current
    if current.status is not TapCleanupStatus.IN_PROGRESS:
        return current
    if (current.active_claim_token or "").casefold() != claim_token.casefold():
        return current
    store.replace_all(mutate)
    refreshed = store.get(record_id)
    return refreshed or cleared


def _claim_locked_record(
    record: TapMessageCleanupRecord,
    *,
    session: GraphSession,
    snapshot: TapCleanupExecutionSnapshot,
    allow_before_due_at: bool,
    now: datetime,
) -> TapCleanupClaimResult:
    if not _record_matches_session(record, session):
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.REJECTED,
            detail="Cleanup record does not belong to this tenant and operator.",
        )
    if record.status is TapCleanupStatus.IN_PROGRESS:
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.IN_PROGRESS,
            record=record,
            detail="A Teams message soft-delete is already in progress for this record.",
        )
    if not record_matches_execution_snapshot(record, snapshot):
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.STALE,
            record=record,
            detail="Cleanup record changed before the delete claim could be acquired.",
        )
    if record.status is TapCleanupStatus.COMPLETED:
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.ALREADY_COMPLETED,
            record=record,
        )
    if record.status is TapCleanupStatus.UNCERTAIN:
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.REJECTED,
            record=record,
            detail="Cleanup is uncertain; automatic retry is blocked.",
        )
    if not allow_before_due_at and now < record.cleanup_due_at:
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.REJECTED,
            record=record,
            detail="Scheduled cleanup due time has not passed.",
        )
    if record.retry_not_before is not None and now < record.retry_not_before:
        return TapCleanupClaimResult(
            outcome=TapCleanupClaimOutcome.REJECTED,
            record=record,
            detail="Cleanup retry is not yet allowed.",
        )

    claim_token = str(uuid4())
    claimed = replace(
        record,
        status=TapCleanupStatus.IN_PROGRESS,
        attempt_count=record.attempt_count + 1,
        active_claim_token=claim_token,
        claim_started_at=now.astimezone(timezone.utc),
    )
    return TapCleanupClaimResult(
        outcome=TapCleanupClaimOutcome.CLAIMED,
        record=claimed,
    )


def _optional_instant_equal(
    left: datetime | None,
    right: datetime | None,
) -> bool:
    if left is None and right is None:
        return True
    if left is None or right is None:
        return False
    return left.astimezone(timezone.utc) == right.astimezone(timezone.utc)

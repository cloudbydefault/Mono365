"""Operator-initiated early Teams TAP message cleanup after revoke."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup, record_matches_session
from mono365.teams.tap_cleanup_early import (
    TapEarlyCleanupReview,
    evaluate_early_cleanup_review,
    find_associated_cleanup_records,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore


@dataclass(frozen=True, slots=True)
class TapEarlyCleanupRecordBinding:
    record_id: str
    tenant_id: str
    sender_object_id: str
    chat_id: str
    message_id: str


@dataclass(frozen=True, slots=True)
class TapEarlyCleanupExecuteResult:
    review: TapEarlyCleanupReview
    record: TapMessageCleanupRecord


def binding_from_record(record: TapMessageCleanupRecord) -> TapEarlyCleanupRecordBinding:
    return TapEarlyCleanupRecordBinding(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        sender_object_id=record.sender_object_id,
        chat_id=record.chat_id,
        message_id=record.message_id,
    )


def record_matches_binding(
    record: TapMessageCleanupRecord,
    binding: TapEarlyCleanupRecordBinding,
) -> bool:
    return (
        record.record_id.casefold() == binding.record_id.casefold()
        and record.tenant_id.casefold() == binding.tenant_id.casefold()
        and record.sender_object_id.casefold() == binding.sender_object_id.casefold()
        and record.chat_id == binding.chat_id
        and record.message_id == binding.message_id
    )


def build_early_cleanup_reviews(
    store: TapMessageCleanupStore,
    read_client: GraphClient,
    *,
    user_object_id: str,
    authentication_method_id: str,
) -> tuple[TapEarlyCleanupReview, ...]:
    records = find_associated_cleanup_records(
        store,
        user_object_id=user_object_id,
        authentication_method_id=authentication_method_id,
    )
    return tuple(
        evaluate_early_cleanup_review(record, read_client) for record in records
    )


def build_early_cleanup_review(
    store: TapMessageCleanupStore,
    read_client: GraphClient,
    *,
    user_object_id: str,
    authentication_method_id: str,
) -> TapEarlyCleanupReview | None:
    reviews = build_early_cleanup_reviews(
        store,
        read_client,
        user_object_id=user_object_id,
        authentication_method_id=authentication_method_id,
    )
    if not reviews:
        return None
    return reviews[0]


def require_early_cleanup_session(
    session: GraphSession,
    *,
    expected_generation: int,
    live_generation: int,
) -> str | None:
    if live_generation != expected_generation:
        return (
            "The Microsoft Graph session changed during cleanup review. "
            "Start the Teams message removal again."
        )
    if session.operator is None or not session.operator.object_id.strip():
        return "Operator identity is unavailable for Teams cleanup."
    if GraphCapability.USER_TAP_READWRITE not in session.granted_capabilities:
        return (
            "This session is missing UserAuthMethod-TAP.ReadWrite.All required to "
            "verify TAP state before cleanup."
        )
    if GraphCapability.TEAMS_CHAT_READWRITE not in session.granted_capabilities:
        return (
            "This session is missing Chat.ReadWrite delegated permission required "
            "to soft-delete Teams messages."
        )
    return None


def load_verified_record_for_execution(
    store: TapMessageCleanupStore,
    binding: TapEarlyCleanupRecordBinding,
) -> TapMessageCleanupRecord:
    record = store.get(binding.record_id)
    if record is None:
        raise ValueError(
            "The selected cleanup record is missing or no longer integrity-verified."
        )
    if not record_matches_binding(record, binding):
        raise ValueError(
            "The cleanup record changed since confirmation (tenant, sender, chat, or message ID)."
        )
    if record.status is TapCleanupStatus.COMPLETED:
        raise ValueError("This Teams message cleanup is already completed.")
    if record.status is TapCleanupStatus.UNCERTAIN:
        raise ValueError(
            "This cleanup is in an uncertain state after a prior attempt. "
            "Resolve manually before retrying."
        )
    return record


def _record_execution_snapshot_unchanged(
    before: TapMessageCleanupRecord,
    after: TapMessageCleanupRecord,
) -> bool:
    return (
        before.record_id == after.record_id
        and before.status == after.status
        and before.attempt_count == after.attempt_count
        and before.message_id == after.message_id
        and before.chat_id == after.chat_id
        and before.tenant_id == after.tenant_id
        and before.sender_object_id == after.sender_object_id
    )


def execute_early_cleanup(
    *,
    store: TapMessageCleanupStore,
    session: GraphSession,
    auth: GraphTokenProvider,
    read_client: GraphClient,
    binding: TapEarlyCleanupRecordBinding,
    expected_session_generation: int,
    live_session_generation: int,
) -> TapEarlyCleanupExecuteResult:
    session_error = require_early_cleanup_session(
        session,
        expected_generation=expected_session_generation,
        live_generation=live_session_generation,
    )
    if session_error is not None:
        record = store.get(binding.record_id)
        placeholder = record or TapMessageCleanupRecord(
            record_id=binding.record_id,
            tenant_id=binding.tenant_id,
            sender_object_id=binding.sender_object_id,
            chat_id=binding.chat_id,
            message_id=binding.message_id,
            cleanup_due_at=session.connected_at,
            status=TapCleanupStatus.SCHEDULED,
        )
        review = TapEarlyCleanupReview(
            record=placeholder,
            tap_count=len(placeholder.tap_slots),
            eligible=False,
            summary="Early cleanup aborted",
            detail=session_error,
        )
        return TapEarlyCleanupExecuteResult(review=review, record=placeholder)

    try:
        record = load_verified_record_for_execution(store, binding)
    except ValueError as error:
        stale = store.get(binding.record_id)
        placeholder = stale or TapMessageCleanupRecord(
            record_id=binding.record_id,
            tenant_id=binding.tenant_id,
            sender_object_id=binding.sender_object_id,
            chat_id=binding.chat_id,
            message_id=binding.message_id,
            cleanup_due_at=session.connected_at,
            status=TapCleanupStatus.SCHEDULED,
        )
        review = TapEarlyCleanupReview(
            record=placeholder,
            tap_count=len(placeholder.tap_slots),
            eligible=False,
            summary="Early cleanup aborted",
            detail=str(error),
        )
        return TapEarlyCleanupExecuteResult(review=review, record=placeholder)

    review = evaluate_early_cleanup_review(record, read_client)
    if not review.eligible:
        return TapEarlyCleanupExecuteResult(review=review, record=record)

    if not record_matches_session(record, session):
        updated = attempt_tap_message_cleanup(
            store=store,
            session=session,
            auth=auth,
            record=record,
            allow_before_due_at=True,
        )
        return TapEarlyCleanupExecuteResult(review=review, record=updated)

    try:
        fresh = load_verified_record_for_execution(store, binding)
    except ValueError as error:
        review = TapEarlyCleanupReview(
            record=record,
            tap_count=review.tap_count,
            eligible=False,
            summary="Early cleanup aborted",
            detail=str(error),
        )
        return TapEarlyCleanupExecuteResult(review=review, record=record)

    if not _record_execution_snapshot_unchanged(record, fresh):
        review = TapEarlyCleanupReview(
            record=fresh,
            tap_count=review.tap_count,
            eligible=False,
            summary="Early cleanup aborted",
            detail=(
                "The cleanup record changed while eligibility was verified "
                "(for example scheduled cleanup or another operator action). "
                "Review again before deleting the Teams message."
            ),
        )
        return TapEarlyCleanupExecuteResult(review=review, record=fresh)

    session_error = require_early_cleanup_session(
        session,
        expected_generation=expected_session_generation,
        live_generation=live_session_generation,
    )
    if session_error is not None:
        review = TapEarlyCleanupReview(
            record=fresh,
            tap_count=review.tap_count,
            eligible=False,
            summary="Early cleanup aborted",
            detail=session_error,
        )
        return TapEarlyCleanupExecuteResult(review=review, record=fresh)

    review = evaluate_early_cleanup_review(fresh, read_client)
    if not review.eligible:
        return TapEarlyCleanupExecuteResult(review=review, record=fresh)

    updated = attempt_tap_message_cleanup(
        store=store,
        session=session,
        auth=auth,
        record=fresh,
        allow_before_due_at=True,
    )
    if updated.status is TapCleanupStatus.COMPLETED:
        review = TapEarlyCleanupReview(
            record=updated,
            tap_count=review.tap_count,
            eligible=True,
            summary="Teams message soft-delete accepted",
            detail=(
                "Microsoft Teams accepted the soft-delete request. This does not "
                "guarantee permanent erasure from Microsoft 365 retention or "
                "compliance archives."
            ),
        )
    return TapEarlyCleanupExecuteResult(review=review, record=updated)

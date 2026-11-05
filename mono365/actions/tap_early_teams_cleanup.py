"""Operator-initiated early Teams TAP message cleanup after revoke."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup, record_matches_session
from mono365.teams.tap_cleanup_claim import (
    execution_snapshot_from_record,
    record_matches_execution_snapshot,
)
from mono365.teams.tap_cleanup_early import (
    TapEarlyCleanupReview,
    evaluate_early_cleanup_review,
    find_associated_cleanup_records,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore

LiveSessionResolver = Callable[[], tuple[GraphSession | None, int]]
LiveAuthResolver = Callable[[], GraphTokenProvider | None]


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
    binding: TapEarlyCleanupRecordBinding | None = None,
) -> str | None:
    if live_generation != expected_generation:
        return (
            "The Microsoft Graph session changed during cleanup review. "
            "Start the Teams message removal again."
        )
    if session.operator is None or not session.operator.object_id.strip():
        return "Operator identity is unavailable for Teams cleanup."
    if binding is not None:
        if session.tenant_id.strip().casefold() != binding.tenant_id.casefold():
            return "The signed-in tenant no longer matches the confirmed cleanup record."
        if (
            session.operator.object_id.strip().casefold()
            != binding.sender_object_id.casefold()
        ):
            return "The signed-in operator no longer matches the original message sender."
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
    if record.status is TapCleanupStatus.IN_PROGRESS:
        raise ValueError(
            "A Teams message soft-delete is already in progress for this record."
        )
    return record


def _resolve_live_cleanup_context(
    *,
    resolve_live_session: LiveSessionResolver,
    resolve_live_auth: LiveAuthResolver,
    expected_session_generation: int,
    binding: TapEarlyCleanupRecordBinding,
) -> tuple[GraphSession, GraphTokenProvider] | TapEarlyCleanupExecuteResult:
    session, generation = resolve_live_session()
    if session is None:
        return _abort_result(
            binding,
            summary="Early cleanup aborted",
            detail="The Microsoft Graph session is no longer available.",
        )
    session_error = require_early_cleanup_session(
        session,
        expected_generation=expected_session_generation,
        live_generation=generation,
        binding=binding,
    )
    if session_error is not None:
        return _abort_result(binding, summary="Early cleanup aborted", detail=session_error)
    auth = resolve_live_auth()
    if auth is None:
        return _abort_result(
            binding,
            summary="Early cleanup aborted",
            detail="Deployment Graph sign-in is required for Teams cleanup.",
        )
    return session, auth


def _abort_result(
    binding: TapEarlyCleanupRecordBinding,
    *,
    summary: str,
    detail: str,
    record: TapMessageCleanupRecord | None = None,
    tap_count: int = 0,
) -> TapEarlyCleanupExecuteResult:
    placeholder = record or TapMessageCleanupRecord(
        record_id=binding.record_id,
        tenant_id=binding.tenant_id,
        sender_object_id=binding.sender_object_id,
        chat_id=binding.chat_id,
        message_id=binding.message_id,
        cleanup_due_at=_placeholder_now(),
        status=TapCleanupStatus.SCHEDULED,
    )
    review = TapEarlyCleanupReview(
        record=placeholder,
        tap_count=tap_count or len(placeholder.tap_slots),
        eligible=False,
        summary=summary,
        detail=detail,
    )
    return TapEarlyCleanupExecuteResult(review=review, record=placeholder)


def _placeholder_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def execute_early_cleanup(
    *,
    store: TapMessageCleanupStore,
    read_client: GraphClient,
    binding: TapEarlyCleanupRecordBinding,
    expected_session_generation: int,
    resolve_live_session: LiveSessionResolver,
    resolve_live_auth: LiveAuthResolver,
) -> TapEarlyCleanupExecuteResult:
    initial = _resolve_live_cleanup_context(
        resolve_live_session=resolve_live_session,
        resolve_live_auth=resolve_live_auth,
        expected_session_generation=expected_session_generation,
        binding=binding,
    )
    if isinstance(initial, TapEarlyCleanupExecuteResult):
        return initial
    session, _auth = initial

    try:
        record = load_verified_record_for_execution(store, binding)
    except ValueError as error:
        stale = store.get(binding.record_id)
        return _abort_result(
            binding,
            summary="Early cleanup aborted",
            detail=str(error),
            record=stale,
        )

    if not record_matches_session(record, session):
        return _abort_result(
            binding,
            summary="Early cleanup aborted",
            detail="Cleanup record does not belong to this tenant and operator.",
            record=record,
            tap_count=len(record.tap_slots),
        )

    review = evaluate_early_cleanup_review(record, read_client)
    if not review.eligible:
        return TapEarlyCleanupExecuteResult(review=review, record=record)

    eligibility_snapshot = execution_snapshot_from_record(record)

    before_delete = _resolve_live_cleanup_context(
        resolve_live_session=resolve_live_session,
        resolve_live_auth=resolve_live_auth,
        expected_session_generation=expected_session_generation,
        binding=binding,
    )
    if isinstance(before_delete, TapEarlyCleanupExecuteResult):
        return before_delete
    live_session, live_auth = before_delete

    try:
        fresh = load_verified_record_for_execution(store, binding)
    except ValueError as error:
        return _abort_result(
            binding,
            summary="Early cleanup aborted",
            detail=str(error),
            record=record,
            tap_count=review.tap_count,
        )

    if not record_matches_execution_snapshot(fresh, eligibility_snapshot):
        return _abort_result(
            binding,
            summary="Early cleanup aborted",
            detail=(
                "The cleanup record changed while eligibility was verified "
                "(for example scheduled cleanup or another operator action). "
                "Review again before deleting the Teams message."
            ),
            record=fresh,
            tap_count=review.tap_count,
        )

    review = evaluate_early_cleanup_review(fresh, read_client)
    if not review.eligible:
        return TapEarlyCleanupExecuteResult(review=review, record=fresh)

    final_context = _resolve_live_cleanup_context(
        resolve_live_session=resolve_live_session,
        resolve_live_auth=resolve_live_auth,
        expected_session_generation=expected_session_generation,
        binding=binding,
    )
    if isinstance(final_context, TapEarlyCleanupExecuteResult):
        return final_context
    final_session, final_auth = final_context

    updated = attempt_tap_message_cleanup(
        store=store,
        session=final_session,
        auth=final_auth,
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

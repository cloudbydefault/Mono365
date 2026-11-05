"""Operator-initiated early Teams TAP message cleanup after revoke."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.client import GraphClient
from mono365.graph.models import GraphSession
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup
from mono365.teams.tap_cleanup_early import (
    TapEarlyCleanupReview,
    evaluate_early_cleanup_review,
    find_associated_cleanup_records,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore


@dataclass(frozen=True, slots=True)
class TapEarlyCleanupExecuteResult:
    review: TapEarlyCleanupReview
    record: TapMessageCleanupRecord


def build_early_cleanup_review(
    store: TapMessageCleanupStore,
    read_client: GraphClient,
    *,
    user_object_id: str,
    authentication_method_id: str,
) -> TapEarlyCleanupReview | None:
    records = find_associated_cleanup_records(
        store,
        user_object_id=user_object_id,
        authentication_method_id=authentication_method_id,
    )
    if not records:
        return None
    return evaluate_early_cleanup_review(records[0], read_client)


def execute_early_cleanup(
    *,
    store: TapMessageCleanupStore,
    session: GraphSession,
    auth: GraphTokenProvider,
    read_client: GraphClient,
    record: TapMessageCleanupRecord,
) -> TapEarlyCleanupExecuteResult:
    review = evaluate_early_cleanup_review(record, read_client)
    if not review.eligible:
        return TapEarlyCleanupExecuteResult(review=review, record=record)
    updated = attempt_tap_message_cleanup(
        store=store,
        session=session,
        auth=auth,
        record=record,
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

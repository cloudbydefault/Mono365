"""Schedule Teams TAP message cleanup after confirmed sends."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from mono365.actions.ephemeral import EphemeralCredential
from mono365.graph.models import GraphSession
from mono365.teams.destination import TeamsDestination
from mono365.teams.tap_cleanup_models import (
    TapCleanupErrorCategory,
    TapCleanupStatus,
    TapMessageCleanupRecord,
    latest_tap_expiration_utc,
)
from mono365.teams.tap_cleanup_slots import tap_slots_from_credentials
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.teams.tap_sharing import TeamsTapShareSendResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TapCleanupScheduleOutcome:
    record: TapMessageCleanupRecord | None
    promised: bool
    summary: str


def schedule_tap_message_cleanup(
    *,
    store: TapMessageCleanupStore,
    session: GraphSession,
    destination: TeamsDestination,
    send_result: TeamsTapShareSendResult,
    credentials: tuple[EphemeralCredential, ...],
    now: datetime | None = None,
) -> TapCleanupScheduleOutcome:
    """Create a cleanup record only after HTTP 201 with a valid message ID."""

    graph = send_result.graph_result
    if graph.http_status != 201 or not graph.message_id:
        return TapCleanupScheduleOutcome(
            record=None,
            promised=False,
            summary="Cleanup was not scheduled because the Teams message was not confirmed.",
        )
    operator = session.operator
    if operator is None:
        return TapCleanupScheduleOutcome(
            record=None,
            promised=False,
            summary="Cleanup was not scheduled because the signed-in operator is unknown.",
        )
    reference = now or datetime.now(timezone.utc)
    try:
        cleanup_due_at = latest_tap_expiration_utc(credentials)
    except ValueError as error:
        return TapCleanupScheduleOutcome(
            record=None,
            promised=False,
            summary=str(error),
        )
    record = TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=session.tenant_id,
        sender_object_id=operator.object_id,
        chat_id=destination.chat_id,
        message_id=graph.message_id,
        cleanup_due_at=cleanup_due_at,
        status=(
            TapCleanupStatus.DUE
            if reference >= cleanup_due_at
            else TapCleanupStatus.SCHEDULED
        ),
        tap_slots=tap_slots_from_credentials(credentials),
    )
    try:
        store.upsert(record)
    except RuntimeError as error:
        logger.warning("TAP cleanup record could not be persisted", exc_info=True)
        return TapCleanupScheduleOutcome(
            record=None,
            promised=False,
            summary="Cleanup could not be scheduled because the local record could not be saved.",
        )
    except ValueError:
        return TapCleanupScheduleOutcome(
            record=None,
            promised=False,
            summary="Cleanup could not be scheduled because the record was invalid.",
        )
    return TapCleanupScheduleOutcome(
        record=record,
        promised=True,
        summary="Cleanup scheduled for after TAP expiration.",
    )

"""Non-secret Teams TAP message cleanup records (Checkpoint C)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID

from mono365.actions.ephemeral import EphemeralCredential
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot
from mono365.teams.tap_validation import require_timezone_aware_utc

_MESSAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,512}$")
_CHAT_ID_PATTERN = re.compile(r"^[A-Za-z0-9@._:-]{8,512}$")


class TapCleanupStatus(str, Enum):
    SCHEDULED = "scheduled"
    DUE = "due"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    PENDING_AUTHORIZATION = "pending_authorization"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


class TapCleanupErrorCategory(str, Enum):
    NONE = "none"
    AUTHORIZATION = "authorization"
    NOT_FOUND = "not_found"
    RATE_LIMIT = "rate_limit"
    NETWORK = "network"
    PERSISTENCE = "persistence"
    IDENTITY_MISMATCH = "identity_mismatch"
    TAMPERED = "tampered"
    GRAPH = "graph"


@dataclass(frozen=True, slots=True)
class TapMessageCleanupRecord:
    record_id: str
    tenant_id: str
    sender_object_id: str
    chat_id: str
    message_id: str
    cleanup_due_at: datetime
    status: TapCleanupStatus
    attempt_count: int = 0
    last_error_category: TapCleanupErrorCategory = TapCleanupErrorCategory.NONE
    retry_not_before: datetime | None = None
    tap_slots: tuple[TapCleanupTapSlot, ...] = ()
    active_claim_token: str | None = None
    claim_started_at: datetime | None = None

    def to_mapping(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "record_id": self.record_id,
            "tenant_id": self.tenant_id,
            "sender_object_id": self.sender_object_id,
            "chat_id": self.chat_id,
            "message_id": self.message_id,
            "cleanup_due_at": self.cleanup_due_at.astimezone(timezone.utc).isoformat(),
            "status": self.status.value,
            "attempt_count": self.attempt_count,
            "last_error_category": self.last_error_category.value,
        }
        if self.retry_not_before is not None:
            payload["retry_not_before"] = self.retry_not_before.astimezone(
                timezone.utc
            ).isoformat()
        if self.tap_slots:
            payload["tap_slots"] = [slot.to_mapping() for slot in self.tap_slots]
        if self.active_claim_token is not None:
            payload["active_claim_token"] = self.active_claim_token
        if self.claim_started_at is not None:
            payload["claim_started_at"] = self.claim_started_at.astimezone(
                timezone.utc
            ).isoformat()
        return payload

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> TapMessageCleanupRecord:
        return cls(
            record_id=_canonical_uuid(values.get("record_id"), "record"),
            tenant_id=_canonical_uuid(values.get("tenant_id"), "tenant"),
            sender_object_id=_canonical_uuid(values.get("sender_object_id"), "sender"),
            chat_id=_validate_chat_id(values.get("chat_id")),
            message_id=_validate_message_id(values.get("message_id")),
            cleanup_due_at=_parse_utc_datetime(values.get("cleanup_due_at")),
            status=_parse_status(values.get("status")),
            attempt_count=_non_negative_int(values.get("attempt_count")),
            last_error_category=_parse_error_category(values.get("last_error_category")),
            retry_not_before=_parse_optional_utc_datetime(values.get("retry_not_before")),
            tap_slots=_parse_tap_slots(values.get("tap_slots")),
            active_claim_token=_parse_optional_uuid(values.get("active_claim_token")),
            claim_started_at=_parse_optional_utc_datetime(values.get("claim_started_at")),
        )


def cleanup_status_display(status: TapCleanupStatus | None) -> str:
    if status is None:
        return "Not scheduled"
    labels = {
        TapCleanupStatus.SCHEDULED: "Scheduled",
        TapCleanupStatus.DUE: "Due",
        TapCleanupStatus.IN_PROGRESS: "Delete in progress",
        TapCleanupStatus.COMPLETED: "Completed (soft-delete accepted)",
        TapCleanupStatus.PENDING_AUTHORIZATION: "Pending authorization",
        TapCleanupStatus.FAILED: "Failed",
        TapCleanupStatus.UNCERTAIN: "Failed / uncertain",
    }
    return labels[status]


def latest_tap_expiration_utc(
    credentials: tuple[EphemeralCredential, ...],
) -> datetime:
    latest: datetime | None = None
    for item in credentials:
        if item.expires_at is None:
            raise ValueError("Each TAP must include a timezone-aware expiration time.")
        expires = require_timezone_aware_utc(item.expires_at, field="expiration time")
        if latest is None or expires > latest:
            latest = expires
    if latest is None:
        raise ValueError("No TAP expiration timestamps are available.")
    return latest


def _canonical_uuid(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Cleanup {label} ID is required.")
    try:
        return str(UUID(value.strip()))
    except ValueError as error:
        raise ValueError(f"Cleanup {label} ID must be a GUID.") from error


def _validate_message_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Cleanup message_id is required.")
    message_id = value.strip()
    if not _MESSAGE_ID_PATTERN.fullmatch(message_id):
        raise ValueError("Cleanup message_id format is invalid.")
    return message_id


def _validate_chat_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Cleanup chat_id is required.")
    chat_id = value.strip()
    if not _CHAT_ID_PATTERN.fullmatch(chat_id):
        raise ValueError("Cleanup chat_id format is invalid.")
    return chat_id


def _parse_utc_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("cleanup_due_at is required.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("cleanup_due_at must include a timezone.")
    return parsed.astimezone(timezone.utc)


def _parse_status(value: object) -> TapCleanupStatus:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Cleanup status is required.")
    try:
        return TapCleanupStatus(value.strip())
    except ValueError as error:
        raise ValueError(f"Unknown cleanup status: {value}") from error


def _parse_optional_utc_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        return None
    return _parse_utc_datetime(value)


def _parse_error_category(value: object) -> TapCleanupErrorCategory:
    if not isinstance(value, str) or not value.strip():
        return TapCleanupErrorCategory.NONE
    try:
        return TapCleanupErrorCategory(value)
    except ValueError as error:
        raise ValueError(f"Unknown cleanup error category: {value}") from error


def _non_negative_int(value: object) -> int:
    if not isinstance(value, int) or value < 0:
        return 0
    return value


def _parse_tap_slots(value: object) -> tuple[TapCleanupTapSlot, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("tap_slots must be a list when present.")
    slots: list[TapCleanupTapSlot] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Each tap_slots entry must be an object.")
        slots.append(TapCleanupTapSlot.from_mapping(item))
    return tuple(slots)


def _parse_optional_uuid(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return _canonical_uuid(value, "claim")

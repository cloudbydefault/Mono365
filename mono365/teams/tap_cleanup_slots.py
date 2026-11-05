"""Non-secret TAP identity slots bound to Teams cleanup records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind


@dataclass(frozen=True, slots=True)
class TapCleanupTapSlot:
    """Entra user and TAP authentication method represented in a shared message."""

    user_object_id: str
    authentication_method_id: str | None = None
    method_created_at: datetime | None = None

    def to_mapping(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "user_object_id": self.user_object_id,
        }
        if self.authentication_method_id is not None:
            payload["authentication_method_id"] = self.authentication_method_id
        if self.method_created_at is not None:
            payload["method_created_at"] = self.method_created_at.astimezone(
                timezone.utc
            ).isoformat()
        return payload

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> TapCleanupTapSlot:
        user_object_id = _canonical_uuid(values.get("user_object_id"), "user")
        method_id = values.get("authentication_method_id")
        parsed_method_id: str | None = None
        if isinstance(method_id, str) and method_id.strip():
            parsed_method_id = _canonical_uuid(method_id, "authentication method")
        created = values.get("method_created_at")
        parsed_created: datetime | None = None
        if isinstance(created, str) and created.strip():
            parsed_created = _parse_utc_datetime(created)
        return cls(
            user_object_id=user_object_id,
            authentication_method_id=parsed_method_id,
            method_created_at=parsed_created,
        )


def tap_slots_from_credentials(
    credentials: tuple[EphemeralCredential, ...],
) -> tuple[TapCleanupTapSlot, ...]:
    slots: list[TapCleanupTapSlot] = []
    for item in credentials:
        if item.kind is not EphemeralCredentialKind.TEMPORARY_ACCESS_PASS:
            continue
        slots.append(
            TapCleanupTapSlot(
                user_object_id=_canonical_uuid(item.target_object_id, "user"),
                authentication_method_id=(
                    _optional_method_uuid(item.authentication_method_id)
                ),
                method_created_at=item.method_created_at,
            )
        )
    return tuple(slots)


def canonical_tap_slots_digest(slots: tuple[TapCleanupTapSlot, ...]) -> str:
    if not slots:
        return ""
    parts: list[str] = []
    for slot in sorted(slots, key=_slot_sort_key):
        created = (
            slot.method_created_at.astimezone(timezone.utc).isoformat()
            if slot.method_created_at is not None
            else ""
        )
        method_id = (slot.authentication_method_id or "").casefold()
        parts.append(
            "|".join((slot.user_object_id.casefold(), method_id, created))
        )
    return ";".join(parts)


def record_has_slot_association(
    slots: tuple[TapCleanupTapSlot, ...],
    *,
    user_object_id: str,
    authentication_method_id: str,
) -> bool:
    user_key = user_object_id.strip().casefold()
    method_key = authentication_method_id.strip().casefold()
    for slot in slots:
        if slot.authentication_method_id is None:
            continue
        if (
            slot.user_object_id.casefold() == user_key
            and slot.authentication_method_id.casefold() == method_key
        ):
            return True
    return False


def _slot_sort_key(slot: TapCleanupTapSlot) -> tuple[str, str, str]:
    created = (
        slot.method_created_at.astimezone(timezone.utc).isoformat()
        if slot.method_created_at is not None
        else ""
    )
    return (
        slot.user_object_id.casefold(),
        (slot.authentication_method_id or "").casefold(),
        created,
    )


def _optional_method_uuid(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return _canonical_uuid(value, "authentication method")


def _canonical_uuid(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Cleanup {label} ID is required.")
    try:
        return str(UUID(value.strip()))
    except ValueError as error:
        raise ValueError(f"Cleanup {label} ID must be a GUID.") from error


def _parse_utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("method_created_at must include a timezone.")
    return parsed.astimezone(timezone.utc)

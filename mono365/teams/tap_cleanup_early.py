"""Early Teams TAP message cleanup eligibility (post-revoke, operator-initiated)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError, GraphRequestError
from mono365.graph.tap_methods import (
    TapAuthenticationMethod,
    TapMethodReadError,
    get_user_tap_method,
    read_user_tap_method_state,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot, record_has_slot_association
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore


class TapSlotUsability(str, Enum):
    SAFE = "safe"
    ACTIVE = "active"
    REPLACED = "replaced"
    UNKNOWN = "unknown"
    UNASSOCIATED = "unassociated"


@dataclass(frozen=True, slots=True)
class TapEarlyCleanupReview:
    record: TapMessageCleanupRecord
    tap_count: int
    eligible: bool
    summary: str
    detail: str | None = None


def find_associated_cleanup_records(
    store: TapMessageCleanupStore,
    *,
    user_object_id: str,
    authentication_method_id: str,
) -> tuple[TapMessageCleanupRecord, ...]:
    matches: list[TapMessageCleanupRecord] = []
    for record in store.load_records():
        if record.status is TapCleanupStatus.COMPLETED:
            continue
        if record_has_slot_association(
            record.tap_slots,
            user_object_id=user_object_id,
            authentication_method_id=authentication_method_id,
        ):
            matches.append(record)
    return tuple(matches)


def evaluate_early_cleanup_review(
    record: TapMessageCleanupRecord,
    client: GraphClient,
    *,
    now: datetime | None = None,
) -> TapEarlyCleanupReview:
    reference = now or datetime.now(timezone.utc)
    tap_count = len(record.tap_slots)
    if tap_count == 0:
        return TapEarlyCleanupReview(
            record=record,
            tap_count=0,
            eligible=False,
            summary="Early cleanup unavailable",
            detail=(
                "This cleanup record has no TAP identity associations. "
                "It will still be removed after scheduled TAP expiration."
            ),
        )
    if record.status is TapCleanupStatus.COMPLETED:
        return TapEarlyCleanupReview(
            record=record,
            tap_count=tap_count,
            eligible=False,
            summary="Cleanup already completed",
            detail="This Teams message was already soft-deleted.",
        )
    unsafe: list[str] = []
    unknown: list[str] = []
    for index, slot in enumerate(record.tap_slots, start=1):
        state, message = _assess_slot(client, slot, reference=reference)
        if state is TapSlotUsability.ACTIVE:
            unsafe.append(message or f"TAP {index} is still usable.")
        elif state is TapSlotUsability.REPLACED:
            unsafe.append(message or f"TAP {index} may have been replaced.")
        elif state is TapSlotUsability.UNKNOWN:
            unknown.append(message or f"TAP {index} state could not be verified.")
        elif state is TapSlotUsability.UNASSOCIATED:
            unsafe.append(
                message
                or f"TAP {index} lacks a trusted authentication method association."
            )
    if unsafe:
        return TapEarlyCleanupReview(
            record=record,
            tap_count=tap_count,
            eligible=False,
            summary="Early cleanup blocked",
            detail=" ".join(unsafe),
        )
    if unknown:
        return TapEarlyCleanupReview(
            record=record,
            tap_count=tap_count,
            eligible=False,
            summary="Early cleanup uncertain",
            detail=" ".join(unknown),
        )
    if reference < record.cleanup_due_at:
        return TapEarlyCleanupReview(
            record=record,
            tap_count=tap_count,
            eligible=True,
            summary="Eligible for early removal",
            detail=(
                "Every TAP represented in this message is revoked, expired, or "
                "otherwise unusable. Scheduled expiration cleanup remains a fallback."
            ),
        )
    return TapEarlyCleanupReview(
        record=record,
        tap_count=tap_count,
        eligible=True,
        summary="Eligible for cleanup",
        detail="Every represented TAP is unusable and the scheduled due time has passed.",
    )


def _assess_slot(
    client: GraphClient,
    slot: TapCleanupTapSlot,
    *,
    reference: datetime,
) -> tuple[TapSlotUsability, str | None]:
    if slot.authentication_method_id is None:
        return (
            TapSlotUsability.UNASSOCIATED,
            "Legacy record slot without authentication method ID.",
        )
    try:
        current = get_user_tap_method(
            client,
            slot.user_object_id,
            slot.authentication_method_id,
        )
    except GraphNotFoundError:
        return _assess_slot_after_get_not_found(client, slot, reference=reference)
    except GraphPermissionError:
        return TapSlotUsability.UNKNOWN, "Microsoft Graph denied TAP state verification."
    except GraphNetworkError:
        return TapSlotUsability.UNKNOWN, "Network error while verifying TAP state."
    except GraphRequestError as error:
        return TapSlotUsability.UNKNOWN, error.details.message or "Could not verify TAP state."
    except TapMethodReadError as error:
        return TapSlotUsability.UNKNOWN, str(error)

    return _assess_trusted_method(slot, current, reference=reference)


def _assess_slot_after_get_not_found(
    client: GraphClient,
    slot: TapCleanupTapSlot,
    *,
    reference: datetime,
) -> tuple[TapSlotUsability, str | None]:
    replacement, error = read_user_tap_method_state(client, slot.user_object_id)
    if error is not None:
        if "Multiple" in error:
            return (
                TapSlotUsability.UNKNOWN,
                "Multiple TAP methods exist; cannot prove early cleanup is safe.",
            )
        return TapSlotUsability.UNKNOWN, error
    if replacement is None:
        return TapSlotUsability.SAFE, None
    if replacement.method_id.casefold() != slot.authentication_method_id.casefold():
        return (
            TapSlotUsability.REPLACED,
            "A different Temporary Access Pass method is present for a represented account.",
        )
    # GET returned 404 but LIST returned the same method ID — revalidate usability; never assume safe.
    return _assess_trusted_method(
        slot,
        replacement,
        reference=reference,
        contradictory_get_list=True,
    )


def _assess_trusted_method(
    slot: TapCleanupTapSlot,
    method: TapAuthenticationMethod,
    *,
    reference: datetime,
    contradictory_get_list: bool = False,
) -> tuple[TapSlotUsability, str | None]:
    identity_message = _slot_identity_conflict(slot, method)
    if identity_message is not None:
        return TapSlotUsability.REPLACED, identity_message

    if method.is_usable is False:
        return TapSlotUsability.SAFE, None

    expires = method.expires_at
    if expires is not None and expires <= reference:
        return TapSlotUsability.SAFE, None

    if contradictory_get_list:
        return (
            TapSlotUsability.UNKNOWN,
            (
                "Microsoft Graph returned inconsistent TAP read results; "
                "early cleanup is blocked until state can be verified."
            ),
        )

    return (
        TapSlotUsability.ACTIVE,
        "A represented Temporary Access Pass is still usable.",
    )


def _slot_identity_conflict(
    slot: TapCleanupTapSlot,
    method: TapAuthenticationMethod,
) -> str | None:
    expected_id = slot.authentication_method_id
    if expected_id is None:
        return "Legacy record slot without authentication method ID."
    if method.method_id.casefold() != expected_id.casefold():
        return "Method ID does not match the recorded association."
    if slot.method_created_at is not None and not _created_at_matches(
        slot.method_created_at,
        method.created_at,
    ):
        return "The TAP method metadata changed since this message was sent."
    return None


def _created_at_matches(expected: datetime, actual: datetime | None) -> bool:
    if actual is None:
        return False
    return expected.astimezone(timezone.utc) == actual.astimezone(timezone.utc)

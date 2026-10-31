"""Validate TAP credentials before Teams sharing."""

from __future__ import annotations

from datetime import datetime, timezone

from mono365.actions.ephemeral import EphemeralCredential
from mono365.teams.tap_message import shareable_tap_credentials


class TapShareValidationError(ValueError):
    """TAP bundle cannot be shared safely."""


def require_timezone_aware_utc(value: datetime, *, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise TapShareValidationError(
            f"TAP {field} is missing a timezone and cannot be shared safely."
        )
    return value.astimezone(timezone.utc)


def validate_taps_for_teams_send(
    credentials: tuple[EphemeralCredential, ...],
    *,
    now: datetime | None = None,
) -> tuple[EphemeralCredential, ...]:
    """Reject expired or not-yet-valid TAPs; preserve caller ordering for pairing."""

    taps = shareable_tap_credentials(credentials)
    if not taps:
        raise TapShareValidationError(
            "No Temporary Access Pass credentials are available to share."
        )
    if now is not None:
        reference = require_timezone_aware_utc(now, field="reference time")
    else:
        reference = datetime.now(timezone.utc)
    for item in taps:
        upn = (item.target_upn or "").strip()
        if not upn:
            raise TapShareValidationError(
                "Each Temporary Access Pass must include a target user principal name."
            )
        if item.expires_at is None:
            raise TapShareValidationError(
                f"The TAP for {upn} has no expiration time and cannot be shared."
            )
        expires = require_timezone_aware_utc(item.expires_at, field="expiration time")
        if item.starts_at is not None:
            starts = require_timezone_aware_utc(item.starts_at, field="start time")
            if reference < starts:
                raise TapShareValidationError(
                    f"The TAP for {upn} is not yet valid at the current time."
                )
        if reference >= expires:
            raise TapShareValidationError(
                f"The TAP for {upn} has expired and cannot be shared."
            )
    return taps

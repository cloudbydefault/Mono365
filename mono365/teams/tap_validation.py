"""Validate TAP credentials before Teams sharing."""

from __future__ import annotations

from datetime import datetime, timezone

from mono365.actions.ephemeral import EphemeralCredential
from mono365.teams.tap_message import shareable_tap_credentials


class TapShareValidationError(ValueError):
    """TAP bundle cannot be shared safely."""


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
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
    reference = _as_utc(now or datetime.now(timezone.utc))
    for item in taps:
        upn = item.target_upn or "the target user"
        if item.starts_at is not None:
            starts = _as_utc(item.starts_at)
            if reference < starts:
                raise TapShareValidationError(
                    f"The TAP for {upn} is not yet valid at the current time."
                )
        if item.expires_at is not None:
            expires = _as_utc(item.expires_at)
            if reference >= expires:
                raise TapShareValidationError(
                    f"The TAP for {upn} has expired and cannot be shared."
                )
    return taps

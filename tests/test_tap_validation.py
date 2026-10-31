"""TAP expiration and timezone validation for Teams sharing."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.teams.tap_validation import TapShareValidationError, validate_taps_for_teams_send

NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


def _tap(**kwargs) -> EphemeralCredential:
    defaults = {
        "operation_id": "op-tap",
        "target_object_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        "target_upn": "user@contoso.com",
        "target_display_name": "User",
        "kind": EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        "secret_value": "SYNTH-TAP",
        "expires_at": NOW + timedelta(hours=2),
    }
    defaults.update(kwargs)
    return EphemeralCredential(**defaults)


def test_missing_expiration_rejected() -> None:
    with pytest.raises(TapShareValidationError, match="no expiration"):
        validate_taps_for_teams_send((_tap(expires_at=None),), now=NOW)


def test_missing_upn_rejected() -> None:
    with pytest.raises(TapShareValidationError, match="user principal name"):
        validate_taps_for_teams_send((_tap(target_upn=""),), now=NOW)


def test_naive_expiration_rejected() -> None:
    naive = datetime(2026, 10, 30, 18, 0)
    with pytest.raises(TapShareValidationError, match="missing a timezone"):
        validate_taps_for_teams_send((_tap(expires_at=naive),), now=NOW)


def test_non_utc_offset_normalized_for_comparison() -> None:
    eastern = timezone(timedelta(hours=-5))
    expires = datetime(2026, 10, 30, 10, 0, tzinfo=eastern)
    validate_taps_for_teams_send((_tap(expires_at=expires),), now=NOW)


def test_expired_and_not_yet_valid_still_rejected() -> None:
    with pytest.raises(TapShareValidationError, match="expired"):
        validate_taps_for_teams_send(
            (_tap(expires_at=NOW - timedelta(minutes=1)),),
            now=NOW,
        )
    future = NOW + timedelta(hours=1)
    with pytest.raises(TapShareValidationError, match="not yet valid"):
        validate_taps_for_teams_send(
            (
                _tap(
                    starts_at=future,
                    expires_at=future + timedelta(hours=1),
                ),
            ),
            now=NOW,
        )

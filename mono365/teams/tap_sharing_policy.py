"""Organizational authorization gate for real TAP Teams transmission (Checkpoint B)."""

from __future__ import annotations

import os


class TeamsTapSharingPolicyError(RuntimeError):
    """Real TAP credential transmission is not authorized for this environment."""


def real_tap_teams_transmission_allowed() -> bool:
    """Fail-closed gate — not exposed in Settings; requires explicit environment authorization."""

    return os.environ.get("MONO365_TEAMS_TAP_SHARING_APPROVED", "").strip() == "1"


def require_real_tap_teams_transmission_allowed() -> None:
    if not real_tap_teams_transmission_allowed():
        raise TeamsTapSharingPolicyError(
            "Sharing real Temporary Access Pass values via Teams is not enabled for "
            "this environment. Organizational security approval is required before "
            "MONO365_TEAMS_TAP_SHARING_APPROVED=1 can be set for authorized UAT or "
            "production use."
        )

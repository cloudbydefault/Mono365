"""Autopilot cleanup classification and Intune-first correlation."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

from mono365.actions.autopilot_cleanup import (
    AutopilotCleanupEligibility,
    AutopilotIntuneCorrelation,
    WARNING_RECENTLY_CONTACTED,
    WARNING_USER_ASSIGNMENT,
    classify_autopilot_cleanup,
    correlate_autopilot_intune,
)
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
)
from mono365.graph.models import LiveAutopilotDevice

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)


def _device(**kwargs) -> LiveAutopilotDevice:
    defaults = {
        "id": "ap-1",
        "serial_number": "SN123",
        "group_tag": None,
        "azure_ad_device_id": "entra-1",
        "managed_device_id": "md-1",
        "user_principal_name": None,
        "last_contacted_date_time": "2025-01-01T00:00:00Z",
    }
    defaults.update(kwargs)
    return LiveAutopilotDevice(**defaults)


def test_live_managed_device_blocks_cleanup() -> None:
    candidate = classify_autopilot_cleanup(
        _device(),
        AutopilotIntuneCorrelation.PRESENT,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT
    assert candidate.autopilot_id == "ap-1"


def test_managed_device_404_eligible_when_serial_present() -> None:
    candidate = classify_autopilot_cleanup(
        _device(),
        AutopilotIntuneCorrelation.ABSENT,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.ELIGIBLE


def test_correlation_404_is_absent() -> None:
    api = MagicMock()
    api.get_managed.side_effect = GraphNotFoundError(
        GraphErrorDetails(404, "NotFound", "gone")
    )
    assert (
        correlate_autopilot_intune(api, "md-1") is AutopilotIntuneCorrelation.ABSENT
    )


def test_correlation_permission_failure_is_incomplete_not_absent() -> None:
    api = MagicMock()
    api.get_managed.side_effect = GraphPermissionError(
        GraphErrorDetails(403, "Forbidden", "no")
    )
    assert (
        correlate_autopilot_intune(api, "md-1")
        is AutopilotIntuneCorrelation.INCOMPLETE
    )
    candidate = classify_autopilot_cleanup(
        _device(),
        AutopilotIntuneCorrelation.INCOMPLETE,
        now=NOW,
    )
    assert (
        candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    )


def test_correlation_network_failure_is_incomplete() -> None:
    api = MagicMock()
    api.get_managed.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "Network", "down")
    )
    assert (
        correlate_autopilot_intune(api, "md-1")
        is AutopilotIntuneCorrelation.INCOMPLETE
    )


def test_missing_serial_blocked() -> None:
    candidate = classify_autopilot_cleanup(
        _device(serial_number="  ", managed_device_id=None),
        AutopilotIntuneCorrelation.ABSENT,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_MISSING_SERIAL


def test_intune_present_takes_precedence_over_missing_serial() -> None:
    candidate = classify_autopilot_cleanup(
        _device(serial_number=None),
        AutopilotIntuneCorrelation.PRESENT,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT


def test_recent_contact_warning() -> None:
    candidate = classify_autopilot_cleanup(
        _device(last_contacted_date_time="2026-09-20T00:00:00Z"),
        AutopilotIntuneCorrelation.ABSENT,
        now=NOW,
    )
    assert WARNING_RECENTLY_CONTACTED in candidate.warnings


def test_assigned_user_warning() -> None:
    candidate = classify_autopilot_cleanup(
        _device(user_principal_name="alex@contoso.com"),
        AutopilotIntuneCorrelation.ABSENT,
        now=NOW,
    )
    assert WARNING_USER_ASSIGNMENT in candidate.warnings


def test_empty_managed_device_id_skips_lookup() -> None:
    api = MagicMock()
    assert correlate_autopilot_intune(api, None) is AutopilotIntuneCorrelation.ABSENT
    api.get_managed.assert_not_called()

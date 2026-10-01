"""Autopilot cleanup classification and snapshot Intune correlation."""

from datetime import datetime, timezone
from unittest.mock import MagicMock

from mono365.actions.autopilot_cleanup import (
    AutopilotCleanupEligibility,
    AutopilotIntuneCorrelation,
    CORRELATION_METHOD_CONFLICT,
    CORRELATION_METHOD_ENTRA,
    CORRELATION_METHOD_ID,
    CORRELATION_METHOD_SERIAL,
    WARNING_RECENTLY_CONTACTED,
    WARNING_USER_ASSIGNMENT,
    build_autopilot_cleanup_candidates,
    build_managed_inventory_index,
    classify_autopilot_cleanup,
    correlate_autopilot_device,
)
from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)


def _autopilot(**kwargs) -> LiveAutopilotDevice:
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


def _managed(**kwargs) -> LiveManagedDevice:
    defaults = {
        "id": "md-1",
        "device_name": "LAPTOP",
        "azure_ad_device_id": "entra-1",
        "serial_number": "SN123",
        "user_principal_name": "u@x.com",
        "operating_system": "Windows",
        "compliance_state": "compliant",
        "owner_type": "company",
        "last_sync": "2026-05-01T00:00:00Z",
    }
    defaults.update(kwargs)
    return LiveManagedDevice(**defaults)


def _index(*managed: LiveManagedDevice, complete: bool = True):
    return build_managed_inventory_index(managed, complete=complete)


def _correlate(autopilot: LiveAutopilotDevice, *managed: LiveManagedDevice):
    return correlate_autopilot_device(autopilot, _index(*managed))


def test_managed_device_id_exact_match_blocked_present() -> None:
    result = _correlate(_autopilot(), _managed())
    assert result.kind is AutopilotIntuneCorrelation.PRESENT_ID
    assert result.method == CORRELATION_METHOD_ID
    candidate = classify_autopilot_cleanup(_autopilot(), result, now=NOW)
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT
    assert candidate.matched_managed_device_id == "md-1"
    assert candidate.autopilot_id == "ap-1"


def test_blank_managed_id_unique_serial_match_blocked() -> None:
    result = _correlate(
        _autopilot(managed_device_id=None),
        _managed(),
    )
    assert result.kind is AutopilotIntuneCorrelation.PRESENT_SERIAL
    assert result.method == CORRELATION_METHOD_SERIAL
    candidate = classify_autopilot_cleanup(
        _autopilot(managed_device_id=None),
        result,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT


def test_stale_managed_id_unique_serial_still_present() -> None:
    result = _correlate(
        _autopilot(managed_device_id="stale-md"),
        _managed(),
    )
    assert result.kind is AutopilotIntuneCorrelation.PRESENT_SERIAL
    candidate = classify_autopilot_cleanup(
        _autopilot(managed_device_id="stale-md"),
        result,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT


def test_blank_managed_id_unique_entra_match_blocked() -> None:
    result = _correlate(
        _autopilot(managed_device_id=None, serial_number=None),
        _managed(serial_number="OTHER"),
    )
    assert result.kind is AutopilotIntuneCorrelation.PRESENT_ENTRA_ID
    assert result.method == CORRELATION_METHOD_ENTRA
    candidate = classify_autopilot_cleanup(
        _autopilot(managed_device_id=None, serial_number=None),
        result,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT


def test_no_id_serial_or_entra_match_is_absent_eligible() -> None:
    result = _correlate(
        _autopilot(managed_device_id=None, serial_number="NOPE", azure_ad_device_id="nope"),
        _managed(),
    )
    assert result.kind is AutopilotIntuneCorrelation.ABSENT
    candidate = classify_autopilot_cleanup(
        _autopilot(
            managed_device_id=None,
            serial_number="NOPE",
            azure_ad_device_id="nope",
        ),
        result,
        now=NOW,
    )
    assert candidate.eligibility is AutopilotCleanupEligibility.ELIGIBLE


def test_duplicate_serial_matches_are_incomplete() -> None:
    result = _correlate(
        _autopilot(managed_device_id=None),
        _managed(id="md-a", azure_ad_device_id="entra-a"),
        _managed(id="md-b", azure_ad_device_id="entra-b"),
    )
    assert result.kind is AutopilotIntuneCorrelation.AMBIGUOUS
    candidate = classify_autopilot_cleanup(
        _autopilot(managed_device_id=None),
        result,
        now=NOW,
    )
    assert (
        candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    )


def test_duplicate_entra_id_matches_are_incomplete() -> None:
    result = _correlate(
        _autopilot(managed_device_id=None, serial_number=None),
        _managed(id="md-a", serial_number="S-A"),
        _managed(id="md-b", serial_number="S-B"),
    )
    assert result.kind is AutopilotIntuneCorrelation.AMBIGUOUS
    candidate = classify_autopilot_cleanup(
        _autopilot(managed_device_id=None, serial_number=None),
        result,
        now=NOW,
    )
    assert (
        candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    )


def test_id_and_serial_point_to_different_devices_conflict() -> None:
    result = _correlate(
        _autopilot(managed_device_id="md-a", serial_number="SN-B", azure_ad_device_id=None),
        _managed(id="md-a", serial_number="SN-A", azure_ad_device_id="entra-a"),
        _managed(id="md-b", serial_number="SN-B", azure_ad_device_id="entra-b"),
    )
    assert result.kind is AutopilotIntuneCorrelation.CONFLICT
    assert result.method == CORRELATION_METHOD_CONFLICT
    candidate = classify_autopilot_cleanup(
        _autopilot(managed_device_id="md-a", serial_number="SN-B", azure_ad_device_id=None),
        result,
        now=NOW,
    )
    assert (
        candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    )


def test_serial_and_entra_point_to_different_devices_conflict() -> None:
    result = _correlate(
        _autopilot(
            managed_device_id=None,
            serial_number="SN-A",
            azure_ad_device_id="entra-b",
        ),
        _managed(id="md-a", serial_number="SN-A", azure_ad_device_id="entra-a"),
        _managed(id="md-b", serial_number="SN-B", azure_ad_device_id="entra-b"),
    )
    assert result.kind is AutopilotIntuneCorrelation.CONFLICT
    candidate = classify_autopilot_cleanup(
        _autopilot(
            managed_device_id=None,
            serial_number="SN-A",
            azure_ad_device_id="entra-b",
        ),
        result,
        now=NOW,
    )
    assert (
        candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    )


def test_incomplete_managed_inventory_blocks_all() -> None:
    devices = (
        _autopilot(id="ap-1"),
        _autopilot(id="ap-2", serial_number="SN999", managed_device_id=None),
    )
    candidates = build_autopilot_cleanup_candidates(
        devices,
        (_managed(),),
        managed_inventory_complete=False,
        now=NOW,
    )
    assert len(candidates) == 2
    assert all(
        row.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
        for row in candidates
    )
    assert all(
        row.correlation is AutopilotIntuneCorrelation.INCOMPLETE for row in candidates
    )


def test_complete_inventory_is_required_before_absence() -> None:
    api = MagicMock()
    candidates = build_autopilot_cleanup_candidates(
        (_autopilot(managed_device_id=None, azure_ad_device_id=None),),
        (),
        managed_inventory_complete=True,
        now=NOW,
    )
    api.get_managed.assert_not_called()
    assert candidates[0].correlation is AutopilotIntuneCorrelation.ABSENT
    assert candidates[0].eligibility is AutopilotCleanupEligibility.ELIGIBLE


def test_blank_serial_and_entra_without_managed_id_absent_but_not_eligible() -> None:
    candidates = build_autopilot_cleanup_candidates(
        (
            _autopilot(
                managed_device_id=None,
                serial_number="  ",
                azure_ad_device_id=None,
            ),
        ),
        (_managed(serial_number="OTHER", azure_ad_device_id="entra-other"),),
        managed_inventory_complete=True,
        now=NOW,
    )
    assert candidates[0].correlation is AutopilotIntuneCorrelation.ABSENT
    assert candidates[0].eligibility is AutopilotCleanupEligibility.BLOCKED_MISSING_SERIAL


def test_recent_contact_warning() -> None:
    candidate = classify_autopilot_cleanup(
        _autopilot(last_contacted_date_time="2026-09-20T00:00:00Z"),
        AutopilotIntuneCorrelation.ABSENT,
        now=NOW,
    )
    assert WARNING_RECENTLY_CONTACTED in candidate.warnings


def test_assigned_user_warning() -> None:
    candidate = classify_autopilot_cleanup(
        _autopilot(user_principal_name="alex@contoso.com"),
        AutopilotIntuneCorrelation.ABSENT,
        now=NOW,
    )
    assert WARNING_USER_ASSIGNMENT in candidate.warnings


def test_blank_values_are_not_matched() -> None:
    result = _correlate(
        _autopilot(managed_device_id="  ", serial_number="  ", azure_ad_device_id="  "),
        _managed(id="md-blank", serial_number="  ", azure_ad_device_id="  "),
    )
    assert result.kind is AutopilotIntuneCorrelation.ABSENT

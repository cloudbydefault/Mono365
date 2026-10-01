"""Intune cleanup effect and eligibility safety."""

from datetime import datetime, timezone

from mono365.actions.intune_cleanup import (
    AutopilotMatchEvidence,
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
    autopilot_match_label,
    build_autopilot_inventory_index,
    classify_intune_cleanup,
    classify_intune_delete_effect,
    correlate_managed_to_autopilot,
    intune_cleanup_status_label,
    intune_effect_label,
    matches_stale_filter,
)
from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)
STALE_SYNC = "2026-05-01T00:00:00Z"
RECENT_SYNC = "2026-09-20T00:00:00Z"


def _managed(**kwargs) -> LiveManagedDevice:
    defaults = {
        "id": "md-1",
        "device_name": "LAPTOP",
        "azure_ad_device_id": "entra-1",
        "serial_number": "SN1",
        "user_principal_name": "u@x.com",
        "operating_system": "Windows",
        "compliance_state": "compliant",
        "owner_type": "company",
        "last_sync": STALE_SYNC,
        "management_state": "managed",
        "device_enrollment_type": "windowsAzureADJoin",
    }
    defaults.update(kwargs)
    return LiveManagedDevice(**defaults)


def test_windows_delete_effect_is_retire() -> None:
    assert classify_intune_delete_effect(_managed()) is IntuneDeleteEffect.RETIRE
    assert intune_effect_label(IntuneDeleteEffect.RETIRE) == "Retire"


def test_ios_delete_effect_is_retire() -> None:
    assert (
        classify_intune_delete_effect(_managed(operating_system="iOS"))
        is IntuneDeleteEffect.RETIRE
    )


def test_macos_delete_effect_is_retire() -> None:
    assert (
        classify_intune_delete_effect(_managed(operating_system="macOS"))
        is IntuneDeleteEffect.RETIRE
    )


def test_corporate_android_wipe() -> None:
    device = _managed(
        operating_system="Android",
        device_enrollment_type="androidEnterpriseFullyManaged",
    )
    assert classify_intune_delete_effect(device) is IntuneDeleteEffect.WIPE
    assert intune_effect_label(IntuneDeleteEffect.WIPE) == "Wipe"


def test_android_insufficient_evidence_unknown() -> None:
    device = _managed(operating_system="Android", device_enrollment_type=None)
    assert classify_intune_delete_effect(device) is IntuneDeleteEffect.UNKNOWN
    candidate = classify_intune_cleanup(device, now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_UNKNOWN_EFFECT
    assert intune_effect_label(candidate.effect) == "Unknown — blocked"


def test_missing_last_sync_evidence_incomplete() -> None:
    candidate = classify_intune_cleanup(_managed(last_sync=None), now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    assert intune_cleanup_status_label(candidate) == "Last sync unknown"


def test_unparseable_last_sync_evidence_incomplete() -> None:
    candidate = classify_intune_cleanup(_managed(last_sync="not-a-date"), now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    assert intune_cleanup_status_label(candidate) == "Last sync unknown"


def test_pending_retire_blocked() -> None:
    candidate = classify_intune_cleanup(
        _managed(management_state="retirePending"),
        now=NOW,
    )
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_PENDING_ACTION


def test_pending_wipe_blocked() -> None:
    candidate = classify_intune_cleanup(
        _managed(management_state="wipeIssued"),
        now=NOW,
    )
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_PENDING_ACTION


def test_pending_delete_blocked() -> None:
    candidate = classify_intune_cleanup(
        _managed(management_state="deletePending"),
        now=NOW,
    )
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_PENDING_ACTION


def test_stale_windows_is_eligible() -> None:
    candidate = classify_intune_cleanup(_managed(), now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.ELIGIBLE
    assert candidate.managed_device_id == "md-1"


def test_missing_serial_blocks_deletion() -> None:
    candidate = classify_intune_cleanup(_managed(serial_number=None), now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_MISSING_SERIAL
    assert intune_cleanup_status_label(candidate) == "Serial unavailable — deletion blocked"


def test_blank_serial_blocks_deletion() -> None:
    candidate = classify_intune_cleanup(_managed(serial_number="  "), now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.BLOCKED_MISSING_SERIAL


def test_recently_active_is_warning_not_eligible() -> None:
    candidate = classify_intune_cleanup(_managed(last_sync=RECENT_SYNC), now=NOW)
    assert candidate.eligibility is IntuneCleanupEligibility.WARNING_RECENT


def test_stale_filter_hides_recent_never_selects() -> None:
    recent = classify_intune_cleanup(_managed(last_sync=RECENT_SYNC), now=NOW)
    stale = classify_intune_cleanup(_managed(), now=NOW)
    assert not matches_stale_filter(
        recent, stale_days=90, show_all=False, now=NOW
    )
    assert matches_stale_filter(stale, stale_days=90, show_all=False, now=NOW)
    assert matches_stale_filter(recent, stale_days=90, show_all=True, now=NOW)


def test_unknown_last_sync_is_not_stale() -> None:
    unknown = classify_intune_cleanup(_managed(last_sync=None), now=NOW)
    assert not matches_stale_filter(
        unknown, stale_days=90, show_all=False, now=NOW
    )


def test_personally_owned_android_device_admin_is_retire() -> None:
    device = _managed(operating_system="Android", device_enrollment_type="android")
    assert classify_intune_delete_effect(device) is IntuneDeleteEffect.RETIRE


def _autopilot(**kwargs) -> LiveAutopilotDevice:
    defaults = {
        "id": "ap-1",
        "serial_number": "SN1",
        "group_tag": None,
        "azure_ad_device_id": "entra-1",
        "managed_device_id": "md-1",
    }
    defaults.update(kwargs)
    return LiveAutopilotDevice(**defaults)


def _autopilot_index(*rows: LiveAutopilotDevice, complete: bool = True):
    return build_autopilot_inventory_index(rows, complete=complete)


def test_intune_autopilot_match_by_managed_device_id() -> None:
    device = _managed()
    match_id, evidence = correlate_managed_to_autopilot(
        device,
        _autopilot_index(_autopilot()),
    )
    assert evidence is AutopilotMatchEvidence.REGISTERED
    assert match_id == "ap-1"
    candidate = classify_intune_cleanup(
        device,
        autopilot_id=match_id,
        autopilot_match=evidence,
        now=NOW,
    )
    assert autopilot_match_label(candidate) == "Autopilot registered"
    assert candidate.eligibility is IntuneCleanupEligibility.ELIGIBLE


def test_intune_autopilot_match_by_serial_fallback() -> None:
    device = _managed()
    match_id, evidence = correlate_managed_to_autopilot(
        device,
        _autopilot_index(_autopilot(managed_device_id=None)),
    )
    assert evidence is AutopilotMatchEvidence.REGISTERED
    assert match_id == "ap-1"


def test_intune_autopilot_match_by_entra_fallback() -> None:
    device = _managed()
    match_id, evidence = correlate_managed_to_autopilot(
        device,
        _autopilot_index(
            _autopilot(managed_device_id=None, serial_number="OTHER")
        ),
    )
    assert evidence is AutopilotMatchEvidence.REGISTERED
    assert match_id == "ap-1"


def test_intune_autopilot_ambiguous_label() -> None:
    device = _managed()
    match_id, evidence = correlate_managed_to_autopilot(
        device,
        _autopilot_index(
            _autopilot(id="ap-a", managed_device_id=None, azure_ad_device_id="x"),
            _autopilot(id="ap-b", managed_device_id=None, azure_ad_device_id="y"),
        ),
    )
    assert match_id is None
    assert evidence is AutopilotMatchEvidence.AMBIGUOUS
    candidate = classify_intune_cleanup(
        device,
        autopilot_match=evidence,
        now=NOW,
    )
    assert autopilot_match_label(candidate) == "Autopilot correlation ambiguous"


def test_intune_autopilot_conflicting_label() -> None:
    device = _managed(serial_number="SN-A", azure_ad_device_id="entra-b")
    match_id, evidence = correlate_managed_to_autopilot(
        device,
        _autopilot_index(
            _autopilot(
                id="ap-a",
                managed_device_id=None,
                serial_number="SN-A",
                azure_ad_device_id="entra-a",
            ),
            _autopilot(
                id="ap-b",
                managed_device_id=None,
                serial_number="SN-B",
                azure_ad_device_id="entra-b",
            ),
        ),
    )
    assert match_id is None
    assert evidence is AutopilotMatchEvidence.AMBIGUOUS
    candidate = classify_intune_cleanup(
        device,
        autopilot_match=evidence,
        now=NOW,
    )
    assert autopilot_match_label(candidate) == "Autopilot correlation ambiguous"
    assert candidate.eligibility is IntuneCleanupEligibility.ELIGIBLE


def test_intune_autopilot_inventory_unavailable_unknown() -> None:
    device = _managed()
    match_id, evidence = correlate_managed_to_autopilot(
        device,
        _autopilot_index(_autopilot(), complete=False),
    )
    assert match_id is None
    assert evidence is AutopilotMatchEvidence.UNKNOWN
    candidate = classify_intune_cleanup(
        device,
        autopilot_inventory_complete=False,
        autopilot_match=evidence,
        now=NOW,
    )
    assert autopilot_match_label(candidate) == "Autopilot unknown"
    assert candidate.eligibility is IntuneCleanupEligibility.ELIGIBLE

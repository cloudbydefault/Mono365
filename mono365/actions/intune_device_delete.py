"""Frozen Intune managed-device delete scope — exact ID, Retire/Wipe separated."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.intune_cleanup import (
    AutopilotMatchEvidence,
    IntuneCleanupCandidate,
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
    autopilot_match_label,
    os_family,
)
from mono365.graph.models import LiveManagedDevice

MAX_INTUNE_DELETE_RETIRE_TARGETS = 25
INTUNE_DELETE_VERIFY_TIMEOUT_SECONDS = 30.0
INTUNE_DELETE_VERIFY_INTERVAL_SECONDS = 2.0

STEP_DELETE = "Delete Intune record"

IDENTITY_CHANGED_MESSAGE = (
    "Intune device identity changed. Reload cleanup inventory "
    "and select the device again."
)
EFFECT_CHANGED_MESSAGE = (
    "Intune delete effect changed. Reload cleanup inventory "
    "and select the device again."
)
ELIGIBILITY_CHANGED_MESSAGE = (
    "Intune cleanup eligibility changed. Reload cleanup inventory "
    "and select the device again."
)
ALREADY_REMOVED_MESSAGE = "Already removed from Intune"
MISSING_SERIAL_MESSAGE = "Serial unavailable — deletion blocked"
MIXED_EFFECT_MESSAGE = (
    "Retire-effect and Wipe-effect devices must be reviewed separately."
)
RETIRE_LIMIT_MESSAGE = (
    "Review at most 25 Retire-effect devices per operation."
)
WIPE_LIMIT_MESSAGE = (
    "Wipe-effect Intune deletion is limited to one device per operation."
)
NO_SELECTION_MESSAGE = "Select at least one eligible Intune device."
GATE_BLOCK_MESSAGE = (
    "One or more Intune managed devices changed after preview. "
    "No devices were modified. Refresh the cleanup inventory and review again."
)
DELETE_DELAYED_DETAIL = (
    "Microsoft Graph accepted the Delete request, but the Intune "
    "managed-device record is still visible."
)
SYSTEMIC_STOP_DETAIL = (
    "Execution stopped because Microsoft Graph connectivity or authorization "
    "became unreliable."
)
RETIRE_SUCCESS_DETAIL = (
    "Intune record removed server-side. "
    "Retire was initiated; client completion is not verified."
)
WIPE_SUCCESS_DETAIL = (
    "Intune record removed server-side. "
    "Wipe was initiated; client factory-reset completion is not verified."
)
NETWORK_VERIFIED_DETAIL = (
    "Delete response was interrupted; server-side removal was verified."
)
BITLOCKER_WARNING = (
    "Microsoft documents that deleting or retiring an Entra-joined "
    "BitLocker-protected device can suspend BitLocker key protectors. "
    "Ensure required recovery information / local admin credentials "
    "are available before proceeding."
)
CONFIRMATION_RETIRE = "DELETE INTUNE"
CONFIRMATION_WIPE = "WIPE AND DELETE INTUNE"


@dataclass(frozen=True, slots=True)
class IntuneDeviceDeleteTarget:
    managed_device_id: str
    device_name: str | None
    serial_number: str
    user_principal_name: str | None
    operating_system: str | None
    os_version: str | None
    owner_type: str | None
    enrollment_type: str | None
    management_state: str | None
    management_agent: str | None
    last_sync: str | None
    enrolled_date_time: str | None
    azure_ad_device_id: str | None
    effect: IntuneDeleteEffect
    autopilot_match: AutopilotMatchEvidence
    autopilot_id: str | None


@dataclass(frozen=True, slots=True)
class IntuneDeviceDeleteAlreadyGone:
    managed_device_id: str
    serial_number: str
    device_name: str | None


@dataclass(frozen=True, slots=True)
class IntuneDeviceDeleteScope:
    tenant_id: str
    graph_generation: int
    effect: IntuneDeleteEffect
    devices: tuple[IntuneDeviceDeleteTarget, ...]
    already_removed: tuple[IntuneDeviceDeleteAlreadyGone, ...] = ()


def normalize_serial(value: str | None) -> str | None:
    text = (value or "").strip()
    return text.casefold() if text else None


def serials_match(left: str | None, right: str | None) -> bool:
    normalized_left = normalize_serial(left)
    normalized_right = normalize_serial(right)
    if normalized_left is None or normalized_right is None:
        return False
    return normalized_left == normalized_right


def enrollment_matches(left: str | None, right: str | None) -> bool:
    return (left or "").strip().casefold() == (right or "").strip().casefold()


def device_display_name(device: IntuneDeviceDeleteTarget) -> str:
    return device.device_name or device.serial_number or "Intune device"


def autopilot_evidence_label(device: IntuneDeviceDeleteTarget) -> str:
    fake = IntuneCleanupCandidate(
        managed_device_id=device.managed_device_id,
        device_name=device.device_name,
        serial_number=device.serial_number,
        user_principal_name=device.user_principal_name,
        operating_system=device.operating_system,
        owner_type=device.owner_type,
        enrollment_type=device.enrollment_type,
        last_sync=device.last_sync,
        management_state=device.management_state,
        azure_ad_device_id=device.azure_ad_device_id,
        autopilot_id=device.autopilot_id,
        autopilot_inventory_complete=device.autopilot_match
        is not AutopilotMatchEvidence.UNKNOWN,
        effect=device.effect,
        eligibility=IntuneCleanupEligibility.ELIGIBLE,
        warnings=(),
        autopilot_match=device.autopilot_match,
    )
    return autopilot_match_label(fake)


def current_state_label(device: IntuneDeviceDeleteTarget) -> str:
    lines = [
        "Managed in Intune",
        f"Last sync: {device.last_sync or '—'}",
        f"User: {device.user_principal_name or '—'}",
        f"OS: {device.operating_system or '—'}"
        + (f" {device.os_version}" if device.os_version else ""),
        f"Autopilot: {autopilot_evidence_label(device)}",
    ]
    return "\n".join(lines)


def planned_change_label(device: IntuneDeviceDeleteTarget) -> str:
    if device.effect is IntuneDeleteEffect.WIPE:
        effect_line = "Expected client effect: WIPE / factory reset"
    else:
        effect_line = "Expected client effect: Retire"
    return "\n".join(
        (
            "Delete Intune managed-device record",
            effect_line,
            "Entra record: untouched",
            "Autopilot registration: untouched",
        )
    )


def requested_change_label(device: IntuneDeviceDeleteTarget) -> str:
    if device.effect is IntuneDeleteEffect.WIPE:
        return "Delete Intune managed-device record · expected effect WIPE"
    return "Delete Intune managed-device record · expected effect RETIRE"


def success_detail(effect: IntuneDeleteEffect, *, interrupted: bool = False) -> str:
    prefix = NETWORK_VERIFIED_DETAIL + " " if interrupted else ""
    if effect is IntuneDeleteEffect.WIPE:
        return prefix + WIPE_SUCCESS_DETAIL
    return prefix + RETIRE_SUCCESS_DETAIL


def delete_pre_state(device: IntuneDeviceDeleteTarget) -> str:
    return (
        f"device={device.device_name or '—'}; serial={device.serial_number}; "
        f"OS={device.operating_system or '—'}; enrollment={device.enrollment_type or '—'}; "
        f"last_sync={device.last_sync or '—'}; management_state={device.management_state or '—'}; "
        f"expected_effect={device.effect.value}; "
        f"autopilot={autopilot_evidence_label(device)}"
    )


def frozen_from_live(
    live: LiveManagedDevice,
    *,
    serial_number: str,
    effect: IntuneDeleteEffect,
    autopilot_match: AutopilotMatchEvidence,
    autopilot_id: str | None,
) -> IntuneDeviceDeleteTarget:
    return IntuneDeviceDeleteTarget(
        managed_device_id=live.id,
        device_name=live.device_name,
        serial_number=serial_number,
        user_principal_name=live.user_principal_name,
        operating_system=live.operating_system,
        os_version=live.os_version,
        owner_type=live.owner_type,
        enrollment_type=live.device_enrollment_type,
        management_state=live.management_state,
        management_agent=live.management_agent,
        last_sync=live.last_sync,
        enrolled_date_time=live.enrolled_date_time,
        azure_ad_device_id=live.azure_ad_device_id,
        effect=effect,
        autopilot_match=autopilot_match,
        autopilot_id=autopilot_id,
    )


def target_warnings(device: IntuneDeviceDeleteTarget) -> tuple[str, ...]:
    warnings: list[str] = []
    if os_family(device.operating_system) == "windows":
        warnings.append(BITLOCKER_WARNING)
    return tuple(warnings)


def validate_intune_delete_selection(
    selected: tuple[IntuneCleanupCandidate, ...],
) -> str | None:
    if not selected:
        return NO_SELECTION_MESSAGE
    if any(
        row.eligibility is not IntuneCleanupEligibility.ELIGIBLE for row in selected
    ):
        return "Only eligible Intune devices can be reviewed for deletion."
    effects = {row.effect for row in selected}
    if len(effects) > 1:
        return MIXED_EFFECT_MESSAGE
    effect = next(iter(effects))
    if effect is IntuneDeleteEffect.WIPE and len(selected) != 1:
        return WIPE_LIMIT_MESSAGE
    if effect is IntuneDeleteEffect.RETIRE and len(selected) > MAX_INTUNE_DELETE_RETIRE_TARGETS:
        return RETIRE_LIMIT_MESSAGE
    if effect not in {IntuneDeleteEffect.RETIRE, IntuneDeleteEffect.WIPE}:
        return "Unknown delete effect cannot be reviewed."
    return None

"""Frozen Autopilot deregistration scope — exact object ID, Intune-first."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.autopilot_cleanup import AutopilotIntuneCorrelation
from mono365.graph.models import LiveAutopilotDevice

AUTOPILOT_DEREGISTRATION_VERIFY_TIMEOUT_SECONDS = 45.0
AUTOPILOT_DEREGISTRATION_VERIFY_INTERVAL_SECONDS = 2.0

STEP_UNASSIGN = "Unassign user"
STEP_DEREGISTER = "Deregister Autopilot"

IDENTITY_CHANGED_MESSAGE = (
    "Autopilot device identity changed. Reload cleanup inventory "
    "and select the device again."
)
INTUNE_UNSAFE_MESSAGE = (
    "One or more selected Autopilot registrations still have a live Intune "
    "managed-device correlation, or Intune evidence is incomplete. "
    "Autopilot deregistration cannot proceed."
)
INCOMPLETE_MANAGED_MESSAGE = (
    "Managed-device inventory is incomplete. Autopilot deregistration "
    "cannot proceed."
)
GATE_BLOCK_MESSAGE = (
    "One or more Autopilot registrations changed after preview. "
    "No devices were modified. Refresh the cleanup inventory and review again."
)
UNASSIGN_DELAYED_SKIP_DETAIL = (
    "User unassignment is still processing. Deregistration was not attempted."
)
DELETE_DELAYED_DETAIL = (
    "Microsoft Graph accepted deregistration, but the registration "
    "is still visible."
)
SYSTEMIC_STOP_DETAIL = (
    "Execution stopped after Graph connectivity/authentication became unreliable."
)
CONFIRMATION_PHRASE = "DELETE AUTOPILOT"

_UNSAFE_CORRELATIONS = frozenset(
    {
        AutopilotIntuneCorrelation.PRESENT_ID,
        AutopilotIntuneCorrelation.PRESENT_SERIAL,
        AutopilotIntuneCorrelation.PRESENT_ENTRA_ID,
        AutopilotIntuneCorrelation.CONFLICT,
        AutopilotIntuneCorrelation.AMBIGUOUS,
        AutopilotIntuneCorrelation.INCOMPLETE,
    }
)


@dataclass(frozen=True, slots=True)
class AutopilotDeregistrationDevice:
    autopilot_id: str
    serial_number: str
    manufacturer: str | None
    model: str | None
    group_tag: str | None
    enrollment_state: str | None
    last_contacted_date_time: str | None
    current_user_principal_name: str | None
    current_addressable_user_name: str | None
    azure_ad_device_id: str | None
    original_managed_device_id: str | None
    correlation: AutopilotIntuneCorrelation
    correlation_method: str | None
    requires_user_unassignment: bool


@dataclass(frozen=True, slots=True)
class AutopilotDeregistrationAlreadyGone:
    autopilot_id: str
    serial_number: str


@dataclass(frozen=True, slots=True)
class AutopilotDeregistrationScope:
    tenant_id: str
    devices: tuple[AutopilotDeregistrationDevice, ...]
    already_deregistered: tuple[AutopilotDeregistrationAlreadyGone, ...] = ()
    graph_generation: int = 0


def normalize_serial(value: str | None) -> str | None:
    text = (value or "").strip()
    return text.casefold() if text else None


def normalize_upn(value: str | None) -> str | None:
    text = (value or "").strip()
    return text.casefold() if text else None


def assigned_upn(value: str | None) -> str | None:
    text = (value or "").strip()
    return text or None


def serials_match(left: str | None, right: str | None) -> bool:
    normalized_left = normalize_serial(left)
    normalized_right = normalize_serial(right)
    if normalized_left is None or normalized_right is None:
        return False
    return normalized_left == normalized_right


def upns_match(left: str | None, right: str | None) -> bool:
    return normalize_upn(left) == normalize_upn(right)


def correlation_is_unsafe(kind: AutopilotIntuneCorrelation) -> bool:
    return kind in _UNSAFE_CORRELATIONS


def device_display_name(device: AutopilotDeregistrationDevice) -> str:
    return (
        device.model
        or device.manufacturer
        or device.serial_number
        or "Autopilot device"
    )


def current_state_label(device: AutopilotDeregistrationDevice) -> str:
    upn = assigned_upn(device.current_user_principal_name)
    if upn is not None:
        return f"Assigned user: {upn}"
    return "No assigned Autopilot user"


def planned_change_label(device: AutopilotDeregistrationDevice) -> str:
    if device.requires_user_unassignment:
        return "Unassign user\nDeregister Autopilot"
    return "Deregister Autopilot"


def frozen_from_live(
    live: LiveAutopilotDevice,
    *,
    serial_number: str,
    correlation: AutopilotIntuneCorrelation,
    correlation_method: str | None,
) -> AutopilotDeregistrationDevice:
    upn = assigned_upn(live.user_principal_name)
    return AutopilotDeregistrationDevice(
        autopilot_id=live.id,
        serial_number=serial_number,
        manufacturer=live.manufacturer,
        model=live.model,
        group_tag=live.group_tag,
        enrollment_state=live.enrollment_state,
        last_contacted_date_time=live.last_contacted_date_time,
        current_user_principal_name=upn,
        current_addressable_user_name=assigned_upn(live.addressable_user_name),
        azure_ad_device_id=live.azure_ad_device_id,
        original_managed_device_id=live.managed_device_id,
        correlation=correlation,
        correlation_method=correlation_method,
        requires_user_unassignment=upn is not None,
    )


def delete_pre_state(device: AutopilotDeregistrationDevice) -> str:
    return (
        f"serial={device.serial_number}; Intune correlation = absent"
    )

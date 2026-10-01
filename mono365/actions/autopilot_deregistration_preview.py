"""Operator-facing Autopilot deregistration preview summary."""

from __future__ import annotations

from mono365.actions.autopilot_deregistration import AutopilotDeregistrationScope

_SERIAL_PREVIEW_LIMIT = 8


def format_autopilot_deregistration_preview_summary(
    scope: AutopilotDeregistrationScope,
) -> str:
    deregister_count = len(scope.devices)
    already = len(scope.already_deregistered)
    devices = deregister_count + already
    unassign_count = sum(
        1 for device in scope.devices if device.requires_user_unassignment
    )
    lines = [
        "AUTOPILOT DEREGISTRATION",
        "",
        f"Devices: {devices}",
        f"Deregister: {deregister_count}",
        f"User unassignment required: {unassign_count}",
        "",
        "This removes the selected registrations from Windows Autopilot.",
        "Intune and Entra records are not deleted by this action.",
        "",
        "Every selected device has been verified to have no matching",
        "live Intune managed-device record.",
        "",
    ]
    serials = [device.serial_number for device in scope.devices]
    serials.extend(
        item.serial_number
        for item in scope.already_deregistered
        if item.serial_number
    )
    if len(serials) <= _SERIAL_PREVIEW_LIMIT:
        lines.extend(serials)
    else:
        lines.extend(serials[:_SERIAL_PREVIEW_LIMIT])
        remaining = len(serials) - _SERIAL_PREVIEW_LIMIT
        lines.append(f"+ {remaining} more")
    if already:
        lines.append("")
        lines.append(f"Already deregistered: {already}")
    return "\n".join(lines).rstrip()

"""Operator-facing Intune managed-device delete preview summary."""

from __future__ import annotations

from mono365.actions.intune_cleanup import IntuneDeleteEffect
from mono365.actions.intune_device_delete import (
    IntuneDeviceDeleteScope,
    IntuneDeviceDeleteTarget,
    device_display_name,
)

_SERIAL_PREVIEW_LIMIT = 8


def format_intune_device_delete_preview_summary(
    scope: IntuneDeviceDeleteScope,
) -> str:
    if scope.effect is IntuneDeleteEffect.WIPE:
        return _wipe_summary(scope)
    return _retire_summary(scope)


def format_intune_device_delete_confirmation_lines(
    scope: IntuneDeviceDeleteScope,
) -> tuple[str, ...]:
    if scope.effect is IntuneDeleteEffect.WIPE:
        device = scope.devices[0] if scope.devices else None
        lines = [
            "WARNING — THIS IS EXPECTED TO FACTORY RESET THE DEVICE",
        ]
        if device is not None:
            lines.extend(
                (
                    f"Device: {device_display_name(device)}",
                    f"Serial: {device.serial_number}",
                    f"Enrollment: {device.enrollment_type or '—'}",
                )
            )
        return tuple(lines)
    count = len(scope.devices)
    return (
        f"{count} Intune managed-device records will be deleted.",
        "Expected client effect: RETIRE",
        "Client completion cannot be verified here.",
        "Entra and Autopilot records are not deleted.",
    )


def _retire_summary(scope: IntuneDeviceDeleteScope) -> str:
    count = len(scope.devices)
    already = len(scope.already_removed)
    lines = [
        "INTUNE DEVICE DELETE",
        "",
        f"Devices: {count}",
        "Expected effect: RETIRE",
        "",
        "Mono365 will delete the selected managed-device records from Intune.",
        "",
        "Microsoft Intune is expected to initiate Retire for these devices.",
        "Client-side Retire completion cannot be verified by this operation.",
        "",
        "Microsoft Entra device records are NOT deleted.",
        "Autopilot registrations are NOT deregistered.",
        "",
    ]
    serials = [device.serial_number for device in scope.devices]
    if len(serials) <= _SERIAL_PREVIEW_LIMIT:
        lines.extend(serials)
    else:
        lines.extend(serials[:_SERIAL_PREVIEW_LIMIT])
        remaining = len(serials) - _SERIAL_PREVIEW_LIMIT
        lines.append(f"+ {remaining} more")
    if already:
        lines.append("")
        lines.append(f"Already removed from Intune: {already}")
    return "\n".join(lines).rstrip()


def _wipe_summary(scope: IntuneDeviceDeleteScope) -> str:
    device: IntuneDeviceDeleteTarget | None = (
        scope.devices[0] if scope.devices else None
    )
    name = device_display_name(device) if device else "—"
    serial = device.serial_number if device else "—"
    enrollment = (device.enrollment_type if device else None) or "—"
    lines = [
        "INTUNE DEVICE DELETE — WIPE EFFECT",
        "",
        f"Device: {name}",
        f"Serial: {serial}",
        f"Enrollment: {enrollment}",
        "",
        "Deleting this Intune managed-device record is expected to",
        "initiate a WIPE / factory reset.",
        "",
        "This can erase data on the device.",
        "",
        "Microsoft Entra and Autopilot records are NOT deleted.",
    ]
    already = len(scope.already_removed)
    if already:
        lines.extend(("", f"Already removed from Intune: {already}"))
    return "\n".join(lines)

"""Read-only Autopilot assignment scope preparation."""

from __future__ import annotations

from collections.abc import Mapping

from mono365.actions.autopilot_assignment import (
    AutopilotAssignmentDevice,
    AutopilotAssignmentScope,
    AutopilotAssignmentUser,
    classify_autopilot_assignment_intent,
)
from mono365.graph.devices import GraphDevices
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.users import GraphUsers

_GRAPH_READ_ERRORS = (
    GraphNotFoundError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)


def build_autopilot_assignment_scope(
    *,
    tenant_id: str,
    devices_api: GraphDevices,
    users_api: GraphUsers,
    selected_autopilot_ids: tuple[str, ...],
    selected_user_object_id: str,
    expected_serial_by_autopilot_id: Mapping[str, str],
) -> AutopilotAssignmentScope:
    if not selected_autopilot_ids:
        raise ValueError("Select at least one Autopilot device.")
    seen: set[str] = set()
    ordered_ids: list[str] = []
    for autopilot_id in selected_autopilot_ids:
        key = autopilot_id.casefold()
        if key in seen:
            raise ValueError("Duplicate Autopilot device in assignment scope.")
        seen.add(key)
        ordered_ids.append(autopilot_id)

    target_user = _freeze_target_user(users_api, selected_user_object_id)
    frozen_devices: list[AutopilotAssignmentDevice] = []
    for autopilot_id in ordered_ids:
        frozen_devices.append(
            _freeze_device(
                devices_api,
                autopilot_id,
                target_user.user_principal_name,
                expected_serial_by_autopilot_id.get(autopilot_id),
            )
        )
    return AutopilotAssignmentScope(
        tenant_id=tenant_id,
        target_user=target_user,
        devices=tuple(frozen_devices),
    )


def _freeze_target_user(users_api: GraphUsers, object_id: str) -> AutopilotAssignmentUser:
    try:
        live = users_api.get(object_id)
    except _GRAPH_READ_ERRORS as error:
        raise ValueError("Target user could not be read from Microsoft Graph.") from error
    if not (live.user_principal_name or "").strip():
        raise ValueError("Target user is missing a user principal name.")
    if not (live.display_name or "").strip():
        raise ValueError("Target user is missing a display name.")
    if live.account_enabled is False:
        raise ValueError("Target user account is disabled.")
    display = (live.display_name or "").strip()
    upn = (live.user_principal_name or "").strip()
    return AutopilotAssignmentUser(
        object_id=live.id,
        display_name=display,
        user_principal_name=upn,
        addressable_user_name=display,
        account_enabled=True,
    )


def _freeze_device(
    devices_api: GraphDevices,
    autopilot_id: str,
    target_upn: str,
    expected_serial: str | None,
) -> AutopilotAssignmentDevice:
    try:
        live = devices_api.get_autopilot(autopilot_id)
    except _GRAPH_READ_ERRORS as error:
        raise ValueError(
            f"Autopilot device {autopilot_id} could not be read from Microsoft Graph."
        ) from error
    if expected_serial is not None:
        expected = expected_serial.strip()
        actual = (live.serial_number or "").strip()
        if expected and actual and expected.casefold() != actual.casefold():
            raise ValueError(
                "Autopilot device serial no longer matches the selected row. "
                "Reload inventory and select the device again."
            )
    current_upn = (live.user_principal_name or "").strip() or None
    current_addressable = (live.addressable_user_name or live.display_name or "").strip()
    current_addressable = current_addressable or None
    return AutopilotAssignmentDevice(
        autopilot_id=live.id,
        serial_number=live.serial_number,
        manufacturer=live.manufacturer,
        model=live.model,
        group_tag=live.group_tag,
        enrollment_state=live.enrollment_state,
        current_user_principal_name=current_upn,
        current_addressable_user_name=current_addressable,
        intent=classify_autopilot_assignment_intent(current_upn, target_upn),
    )

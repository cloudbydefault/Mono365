from unittest.mock import MagicMock

import pytest

from mono365.actions.autopilot_assignment import (
    AutopilotAssignmentIntent,
)
from mono365.actions.autopilot_assignment_prepare import build_autopilot_assignment_scope
from mono365.graph.errors import GraphErrorDetails, GraphNotFoundError
from mono365.graph.models import LiveAutopilotDevice, LiveUser


def _user(**kwargs) -> LiveUser:
    defaults = {
        "id": "user-1",
        "display_name": "Alex Wilber",
        "user_principal_name": "alex@contoso.com",
        "mail": None,
        "account_enabled": True,
        "user_type": "Member",
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _autopilot(**kwargs) -> LiveAutopilotDevice:
    defaults = {
        "id": "ap-1",
        "serial_number": "SN1",
        "group_tag": "g",
        "azure_ad_device_id": "entra-1",
        "user_principal_name": None,
    }
    defaults.update(kwargs)
    return LiveAutopilotDevice(**defaults)


def test_prepare_rereads_user_by_object_id() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    devices.get_autopilot.return_value = _autopilot()
    scope = build_autopilot_assignment_scope(
        tenant_id="tenant",
        devices_api=devices,
        users_api=users,
        selected_autopilot_ids=("ap-1",),
        selected_user_object_id="user-1",
        expected_serial_by_autopilot_id={"ap-1": "SN1"},
    )
    users.get.assert_called_once_with("user-1")
    assert scope.target_user.addressable_user_name == "Alex Wilber"
    assert scope.target_user.user_principal_name == "alex@contoso.com"


def test_prepare_user_missing_blocked() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(404, "Request_ResourceNotFound", "gone")
    )
    with pytest.raises(ValueError, match="Target user"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1",),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_user_disabled_blocked() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user(account_enabled=False)
    with pytest.raises(ValueError, match="disabled"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1",),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_user_missing_upn_blocked() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user(user_principal_name=None)
    with pytest.raises(ValueError, match="principal name"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1",),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_user_missing_display_name_blocked() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user(display_name="  ")
    with pytest.raises(ValueError, match="display name"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1",),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_calls_get_autopilot_for_each_device() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    devices.get_autopilot.side_effect = [
        _autopilot(id="ap-1", serial_number="S1"),
        _autopilot(id="ap-2", serial_number="S2"),
    ]
    build_autopilot_assignment_scope(
        tenant_id="tenant",
        devices_api=devices,
        users_api=users,
        selected_autopilot_ids=("ap-1", "ap-2"),
        selected_user_object_id="user-1",
        expected_serial_by_autopilot_id={"ap-1": "S1", "ap-2": "S2"},
    )
    assert devices.get_autopilot.call_count == 2


def test_prepare_device_missing_fails_whole_scope() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    devices.get_autopilot.side_effect = GraphNotFoundError(
        GraphErrorDetails(404, "Request_ResourceNotFound", "missing")
    )
    with pytest.raises(ValueError, match="could not be read"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1",),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_duplicate_autopilot_rejected() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    with pytest.raises(ValueError, match="Duplicate"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1", "ap-1"),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_preserves_device_order() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    devices.get_autopilot.side_effect = [
        _autopilot(id="ap-b", serial_number="B"),
        _autopilot(id="ap-a", serial_number="A"),
    ]
    scope = build_autopilot_assignment_scope(
        tenant_id="tenant",
        devices_api=devices,
        users_api=users,
        selected_autopilot_ids=("ap-b", "ap-a"),
        selected_user_object_id="user-1",
        expected_serial_by_autopilot_id={"ap-b": "B", "ap-a": "A"},
    )
    assert [d.autopilot_id for d in scope.devices] == ["ap-b", "ap-a"]


def test_prepare_serial_drift_rejected() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    devices.get_autopilot.return_value = _autopilot(serial_number="SN2")
    with pytest.raises(ValueError, match="serial"):
        build_autopilot_assignment_scope(
            tenant_id="tenant",
            devices_api=devices,
            users_api=users,
            selected_autopilot_ids=("ap-1",),
            selected_user_object_id="user-1",
            expected_serial_by_autopilot_id={"ap-1": "SN1"},
        )


def test_prepare_intent_counts() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user()
    devices.get_autopilot.side_effect = [
        _autopilot(id="ap-1", user_principal_name=None),
        _autopilot(id="ap-2", user_principal_name="other@contoso.com"),
        _autopilot(id="ap-3", user_principal_name="alex@contoso.com"),
    ]
    scope = build_autopilot_assignment_scope(
        tenant_id="tenant",
        devices_api=devices,
        users_api=users,
        selected_autopilot_ids=("ap-1", "ap-2", "ap-3"),
        selected_user_object_id="user-1",
        expected_serial_by_autopilot_id={
            "ap-1": "SN1",
            "ap-2": "SN1",
            "ap-3": "SN1",
        },
    )
    assert scope.intent_counts() == (1, 1, 1)
    assert scope.devices[0].intent is AutopilotAssignmentIntent.ASSIGN
    assert scope.devices[1].intent is AutopilotAssignmentIntent.REASSIGN
    assert scope.devices[2].intent is AutopilotAssignmentIntent.NO_CHANGE


def test_prepare_uses_live_user_not_ui_snapshot() -> None:
    users = MagicMock()
    devices = MagicMock()
    users.get.return_value = _user(
        display_name="Live Name",
        user_principal_name="live@contoso.com",
    )
    devices.get_autopilot.return_value = _autopilot(
        user_principal_name="stale@contoso.com",
        addressable_user_name="Stale",
    )
    scope = build_autopilot_assignment_scope(
        tenant_id="tenant",
        devices_api=devices,
        users_api=users,
        selected_autopilot_ids=("ap-1",),
        selected_user_object_id="user-1",
        expected_serial_by_autopilot_id={"ap-1": "SN1"},
    )
    assert scope.devices[0].intent is AutopilotAssignmentIntent.REASSIGN
    assert scope.devices[0].current_user_principal_name == "stale@contoso.com"

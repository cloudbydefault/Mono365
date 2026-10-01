"""Autopilot deregistration preview preparation."""

from __future__ import annotations

import pytest

from mono365.actions.autopilot_cleanup import AutopilotIntuneCorrelation
from mono365.actions.autopilot_deregistration import IDENTITY_CHANGED_MESSAGE, INTUNE_UNSAFE_MESSAGE
from mono365.actions.autopilot_deregistration_prepare import (
    build_autopilot_deregistration_scope,
)
from tests.autopilot_deregistration_fakes import (
    FakeDevices,
    candidate,
    live_autopilot,
    live_managed,
)

TENANT = "tenant-1"


def test_prepare_rereads_exact_ids_and_full_managed_inventory() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1"), "ap-2": live_autopilot("ap-2", serial="SN002")},
    )
    prepared = build_autopilot_deregistration_scope(
        tenant_id=TENANT,
        devices_api=devices,
        selected=(candidate("ap-1"), candidate("ap-2", serial="SN002")),
        graph_generation=3,
    )
    assert devices.get_calls == ["ap-1", "ap-2"]
    assert devices.list_calls == 1
    assert [row.autopilot_id for row in prepared.scope.devices] == ["ap-1", "ap-2"]
    assert prepared.scope.graph_generation == 3


def test_prepare_preserves_selection_order() -> None:
    devices = FakeDevices(
        autopilot={
            "ap-b": live_autopilot("ap-b", serial="SNB"),
            "ap-a": live_autopilot("ap-a", serial="SNA"),
            "ap-c": live_autopilot("ap-c", serial="SNC"),
        }
    )
    prepared = build_autopilot_deregistration_scope(
        tenant_id=TENANT,
        devices_api=devices,
        selected=(
            candidate("ap-b", serial="SNB"),
            candidate("ap-a", serial="SNA"),
            candidate("ap-c", serial="SNC"),
        ),
        graph_generation=1,
    )
    assert [row.autopilot_id for row in prepared.scope.devices] == ["ap-b", "ap-a", "ap-c"]


def test_serial_same_allowed() -> None:
    devices = FakeDevices(autopilot={"ap-1": live_autopilot("ap-1", serial="sn001")})
    prepared = build_autopilot_deregistration_scope(
        tenant_id=TENANT,
        devices_api=devices,
        selected=(candidate("ap-1", serial="SN001"),),
        graph_generation=1,
    )
    assert prepared.scope.devices[0].serial_number == "sn001"


def test_serial_changed_blocked() -> None:
    devices = FakeDevices(autopilot={"ap-1": live_autopilot("ap-1", serial="SN456")})
    with pytest.raises(ValueError, match="identity changed"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1", serial="SN123"),),
            graph_generation=1,
        )


def test_serial_disappears_blocked() -> None:
    devices = FakeDevices(autopilot={"ap-1": live_autopilot("ap-1", serial=None)})
    with pytest.raises(ValueError, match="identity changed"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1", serial="SN001"),),
            graph_generation=1,
        )
    assert IDENTITY_CHANGED_MESSAGE


def test_autopilot_404_is_no_change() -> None:
    devices = FakeDevices(missing={"ap-1"})
    prepared = build_autopilot_deregistration_scope(
        tenant_id=TENANT,
        devices_api=devices,
        selected=(candidate("ap-1"),),
        graph_generation=1,
    )
    assert prepared.scope.devices == ()
    assert prepared.scope.already_deregistered[0].autopilot_id == "ap-1"


def test_intune_match_by_managed_id_blocked() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1", managed_id="md-1")},
        managed=(live_managed("md-1"),),
    )
    with pytest.raises(ValueError, match="Intune"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1"),),
            graph_generation=1,
        )


def test_intune_match_by_serial_blocked() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1", serial="SN001")},
        managed=(live_managed("md-9", serial="SN001"),),
    )
    with pytest.raises(ValueError, match="Intune"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1"),),
            graph_generation=1,
        )


def test_intune_match_by_entra_id_blocked() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1", entra_id="entra-1")},
        managed=(live_managed("md-9", serial="OTHER", entra_id="entra-1"),),
    )
    with pytest.raises(ValueError, match="Intune"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1"),),
            graph_generation=1,
        )


def test_ambiguous_intune_blocked() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1", serial="SN001")},
        managed=(
            live_managed("md-1", serial="SN001", entra_id="e1"),
            live_managed("md-2", serial="SN001", entra_id="e2"),
        ),
    )
    with pytest.raises(ValueError, match="Intune"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1"),),
            graph_generation=1,
        )


def test_conflict_intune_blocked() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1", serial="SN001", managed_id="md-1")},
        managed=(
            live_managed("md-1", serial="OTHER", entra_id="e1"),
            live_managed("md-2", serial="SN001", entra_id="e2"),
        ),
    )
    with pytest.raises(ValueError, match="Intune"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1"),),
            graph_generation=1,
        )
    assert INTUNE_UNSAFE_MESSAGE
    assert AutopilotIntuneCorrelation.CONFLICT


def test_incomplete_managed_inventory_blocked() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1")},
        incomplete=True,
    )
    with pytest.raises(ValueError, match="incomplete"):
        build_autopilot_deregistration_scope(
            tenant_id=TENANT,
            devices_api=devices,
            selected=(candidate("ap-1"),),
            graph_generation=1,
        )


def test_assigned_user_freezes_unassign_step() -> None:
    devices = FakeDevices(
        autopilot={"ap-1": live_autopilot("ap-1", upn="alex@contoso.com")},
    )
    prepared = build_autopilot_deregistration_scope(
        tenant_id=TENANT,
        devices_api=devices,
        selected=(candidate("ap-1"),),
        graph_generation=1,
    )
    device = prepared.scope.devices[0]
    assert device.requires_user_unassignment is True
    assert device.current_user_principal_name == "alex@contoso.com"


def test_unassigned_device_is_delete_only() -> None:
    devices = FakeDevices(autopilot={"ap-1": live_autopilot("ap-1")})
    prepared = build_autopilot_deregistration_scope(
        tenant_id=TENANT,
        devices_api=devices,
        selected=(candidate("ap-1"),),
        graph_generation=1,
    )
    assert prepared.scope.devices[0].requires_user_unassignment is False

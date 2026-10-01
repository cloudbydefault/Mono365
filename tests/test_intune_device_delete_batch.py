"""Intune delete execution order and systemic stop."""

from __future__ import annotations

from mono365.actions.intune_cleanup import IntuneDeleteEffect
from mono365.actions.intune_device_delete import (
    SYSTEMIC_STOP_DETAIL,
    IntuneDeviceDeleteScope,
)
from mono365.actions.intune_device_delete_execution import (
    execute_delete_intune_devices_scope,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphErrorDetails,
    GraphPermissionError,
    GraphRequestError,
)
from tests.intune_device_delete_fakes import (
    TENANT,
    FakeDevices,
    FakeMutation,
    frozen_device,
    live_managed,
    network_error,
)

GENERATION = 1


def _target(device, live):
    return ActionTarget(
        target_type="device",
        object_id=device.managed_device_id,
        display_name=device.device_name,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=live,
    )


def _three():
    devices = (
        frozen_device("md-1", serial="SN001"),
        frozen_device("md-2", serial="SN002"),
        frozen_device("md-3", serial="SN003"),
    )
    managed = {
        "md-1": live_managed("md-1", serial="SN001"),
        "md-2": live_managed("md-2", serial="SN002"),
        "md-3": live_managed("md-3", serial="SN003"),
    }
    return devices, managed


def test_three_retire_devices_preserve_order() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    mutation = FakeMutation(auto_remove=api)
    results = execute_delete_intune_devices_scope(
        tuple(_target(device, managed[device.managed_device_id]) for device in devices),
        IntuneDeviceDeleteScope(
            tenant_id=TENANT,
            graph_generation=GENERATION,
            effect=IntuneDeleteEffect.RETIRE,
            devices=devices,
        ),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["md-1", "md-2", "md-3"]
    assert [row.target.object_id for row in results] == ["md-1", "md-2", "md-3"]
    assert all(row.outcome is TargetOutcome.SUCCEEDED for row in results)


def test_network_failure_skips_remaining() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    mutation = FakeMutation(
        auto_remove=api,
        errors={"md-2": network_error()},
    )
    results = execute_delete_intune_devices_scope(
        tuple(_target(device, managed[device.managed_device_id]) for device in devices),
        IntuneDeviceDeleteScope(
            tenant_id=TENANT,
            graph_generation=GENERATION,
            effect=IntuneDeleteEffect.RETIRE,
            devices=devices,
        ),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.UNCERTAIN
    assert results[2].outcome is TargetOutcome.SKIPPED
    assert results[2].safe_error == SYSTEMIC_STOP_DETAIL


def test_permission_lost_skips_remaining() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    error = GraphPermissionError(
        GraphErrorDetails(status=403, code="Authorization_RequestDenied", message="denied")
    )
    mutation = FakeMutation(auto_remove=api, errors={"md-2": error})
    results = execute_delete_intune_devices_scope(
        tuple(_target(device, managed[device.managed_device_id]) for device in devices),
        IntuneDeviceDeleteScope(
            tenant_id=TENANT,
            graph_generation=GENERATION,
            effect=IntuneDeleteEffect.RETIRE,
            devices=devices,
        ),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.FAILED
    assert results[2].outcome is TargetOutcome.SKIPPED


def test_auth_expired_skips_remaining() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    error = GraphAuthenticationExpiredError(
        GraphErrorDetails(status=401, code="InvalidAuthenticationToken", message="expired")
    )
    mutation = FakeMutation(auto_remove=api, errors={"md-2": error})
    results = execute_delete_intune_devices_scope(
        tuple(_target(device, managed[device.managed_device_id]) for device in devices),
        IntuneDeviceDeleteScope(
            tenant_id=TENANT,
            graph_generation=GENERATION,
            effect=IntuneDeleteEffect.RETIRE,
            devices=devices,
        ),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[1].outcome is TargetOutcome.FAILED
    assert results[2].outcome is TargetOutcome.SKIPPED


def test_device_specific_4xx_continues() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    error = GraphRequestError(
        GraphErrorDetails(status=400, code="BadRequest", message="device busy")
    )
    mutation = FakeMutation(auto_remove=api, errors={"md-2": error})
    results = execute_delete_intune_devices_scope(
        tuple(_target(device, managed[device.managed_device_id]) for device in devices),
        IntuneDeviceDeleteScope(
            tenant_id=TENANT,
            graph_generation=GENERATION,
            effect=IntuneDeleteEffect.RETIRE,
            devices=devices,
        ),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
        sleep=lambda _s: None,
        clock=lambda: 0.0,
    )
    assert mutation.delete_calls == ["md-1", "md-2", "md-3"]
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.FAILED
    assert results[2].outcome is TargetOutcome.SUCCEEDED
    assert results[0].pre_state is not None
    assert "expected_effect=retire" in results[0].pre_state

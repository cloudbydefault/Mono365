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
from mono365.actions.plan import TargetOutcome, VerificationState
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


def _request_error(status: int) -> GraphRequestError:
    return GraphRequestError(
        GraphErrorDetails(status=status, code="ServiceError", message=f"status {status}")
    )


def _run_three_device_scope(mutation, api, *, sleep=None, clock=None):
    devices, managed = _three()
    return execute_delete_intune_devices_scope(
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
        sleep=sleep or (lambda _s: None),
        clock=clock or (lambda: 0.0),
    )


class _GateThenVerifyDevices(FakeDevices):
    """Gate reads succeed; later reads for one ID follow verify behavior."""

    def __init__(
        self,
        managed,
        *,
        verify_id: str,
        verify_present: bool | None,
    ) -> None:
        super().__init__(managed=managed)
        self._verify_id = verify_id
        self._verify_present = verify_present
        self._seen: dict[str, int] = {}

    def get_managed(self, managed_device_id: str):
        self.get_calls.append(managed_device_id)
        count = self._seen.get(managed_device_id, 0) + 1
        self._seen[managed_device_id] = count
        if managed_device_id == self._verify_id and count > 1:
            if self._verify_present is False:
                from tests.intune_device_delete_fakes import not_found

                raise not_found()
            if self._verify_present is None:
                raise network_error()
        return super().get_managed(managed_device_id)


def test_429_on_second_device_skips_third() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    mutation = FakeMutation(
        auto_remove=api,
        errors={"md-2": _request_error(429)},
    )
    results = _run_three_device_scope(mutation, api)
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.FAILED
    assert results[2].outcome is TargetOutcome.SKIPPED
    assert results[2].safe_error == SYSTEMIC_STOP_DETAIL


def test_503_on_second_device_still_present_skips_third() -> None:
    devices, managed = _three()
    api = FakeDevices(managed=dict(managed))
    mutation = FakeMutation(
        auto_remove=api,
        errors={"md-2": _request_error(503)},
    )
    results = _run_three_device_scope(mutation, api)
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.UNCERTAIN
    assert results[2].outcome is TargetOutcome.SKIPPED


def test_503_then_verify_404_skips_third() -> None:
    devices, managed = _three()
    api = _GateThenVerifyDevices(dict(managed), verify_id="md-2", verify_present=False)
    mutation = FakeMutation(
        auto_remove=api,
        errors={"md-2": _request_error(503)},
    )
    results = _run_three_device_scope(mutation, api)
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[1].outcome is TargetOutcome.SUCCEEDED
    assert results[1].verification is VerificationState.VERIFIED_SUCCESS
    assert results[2].outcome is TargetOutcome.SKIPPED


def test_503_then_verify_unreadable_skips_third() -> None:
    devices, managed = _three()
    api = _GateThenVerifyDevices(dict(managed), verify_id="md-2", verify_present=None)
    mutation = FakeMutation(
        auto_remove=api,
        errors={"md-2": _request_error(503)},
    )
    results = _run_three_device_scope(mutation, api)
    assert mutation.delete_calls == ["md-1", "md-2"]
    assert results[1].outcome is TargetOutcome.UNCERTAIN
    assert results[1].verification is VerificationState.UNCERTAIN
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

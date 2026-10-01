"""Global Intune delete gate — all-or-nothing live identity and eligibility."""

from __future__ import annotations

from mono365.actions.intune_cleanup import IntuneDeleteEffect
from mono365.actions.intune_device_delete import GATE_BLOCK_MESSAGE, IntuneDeviceDeleteScope
from mono365.actions.intune_device_delete_execution import (
    execute_delete_intune_devices_scope,
)
from mono365.actions.intune_device_delete_gate import (
    run_intune_device_delete_global_gate,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.models import LiveUser
from tests.intune_device_delete_fakes import (
    TENANT,
    FakeDevices,
    FakeMutation,
    frozen_device,
    frozen_wipe,
    live_android_wipe,
    live_managed,
)

GENERATION = 1


def _target(device, live=None) -> ActionTarget:
    return ActionTarget(
        target_type="device",
        object_id=device.managed_device_id,
        display_name=device.device_name,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=live or live_managed(device.managed_device_id, serial=device.serial_number),
    )


def _scope(*devices, generation: int = GENERATION, tenant: str = TENANT, effect=None):
    inferred = effect or (devices[0].effect if devices else IntuneDeleteEffect.RETIRE)
    return IntuneDeviceDeleteScope(
        tenant_id=tenant,
        graph_generation=generation,
        effect=inferred,
        devices=devices,
    )


def test_gate_passes_when_unchanged() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is None
    assert api.get_calls == ["md-1"]


def test_extra_action_target_zero_mutation() -> None:
    device = frozen_device()
    extra = frozen_device("md-extra", serial="SNX")
    live = live_managed()
    api = FakeDevices(managed={"md-1": live, "md-extra": live_managed("md-extra", serial="SNX")})
    mutation = FakeMutation()
    results = execute_delete_intune_devices_scope(
        (_target(device, live), _target(extra)),
        _scope(device),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_missing_action_target_zero_mutation() -> None:
    first = frozen_device("md-1")
    second = frozen_device("md-2", serial="SN002")
    live = live_managed()
    api = FakeDevices(managed={"md-1": live, "md-2": live_managed("md-2", serial="SN002")})
    mutation = FakeMutation()
    results = execute_delete_intune_devices_scope(
        (_target(first, live),),
        _scope(first, second),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_duplicate_target_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(managed={"md-1": live})
    mutation = FakeMutation()
    target = _target(device, live)
    results = execute_delete_intune_devices_scope(
        (target, target),
        _scope(device),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_user_shaped_target_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(managed={"md-1": live})
    mutation = FakeMutation()
    user = ActionTarget(
        target_type="user",
        object_id=device.managed_device_id,
        display_name="User",
        user_principal_name="u@x.com",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            id=device.managed_device_id,
            display_name="User",
            user_principal_name="u@x.com",
            mail=None,
            account_enabled=True,
            user_type=None,
            on_premises_sync_enabled=None,
        ),
    )
    results = execute_delete_intune_devices_scope(
        (user,),
        _scope(device),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_unresolved_device_target_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(managed={"md-1": live})
    mutation = FakeMutation()
    unresolved = ActionTarget(
        target_type="device",
        object_id=device.managed_device_id,
        display_name="LAPTOP",
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=None,
    )
    results = execute_delete_intune_devices_scope(
        (unresolved,),
        _scope(device),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_same_ids_different_order_restores_frozen_order() -> None:
    first = frozen_device("md-1", serial="SN001")
    second = frozen_device("md-2", serial="SN002")
    live1 = live_managed("md-1", serial="SN001")
    live2 = live_managed("md-2", serial="SN002")
    api = FakeDevices(managed={"md-1": live1, "md-2": live2})
    result = run_intune_device_delete_global_gate(
        _scope(first, second),
        (_target(second, live2), _target(first, live1)),
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message is None
    assert [row.object_id for row in result.ordered_targets] == ["md-1", "md-2"]


def test_tenant_changed_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id="other-tenant",
        graph_generation=GENERATION,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_graph_generation_changed_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=99,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_exact_managed_device_missing_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed()
    api = FakeDevices(missing={"md-1"})
    mutation = FakeMutation()
    results = execute_delete_intune_devices_scope(
        (_target(device, live),),
        _scope(device),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_serial_drift_zero_mutation() -> None:
    device = frozen_device(serial="SN001")
    live = live_managed(serial="SN999")
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_effect_drift_zero_mutation() -> None:
    device = frozen_device()
    live = live_android_wipe("md-1")
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_recent_sync_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed(last_sync="2099-01-01T00:00:00Z")
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_pending_management_state_zero_mutation() -> None:
    device = frozen_device()
    live = live_managed(management_state="wipePending")
    api = FakeDevices(managed={"md-1": live})
    result = run_intune_device_delete_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_wipe_scope_count_over_one_zero_mutation() -> None:
    first = frozen_wipe("md-w1")
    second = frozen_wipe("md-w2")
    live1 = live_android_wipe("md-w1")
    live2 = live_android_wipe("md-w2")
    api = FakeDevices(managed={"md-w1": live1, "md-w2": live2})
    mutation = FakeMutation()
    results = execute_delete_intune_devices_scope(
        (_target(first, live1), _target(second, live2)),
        _scope(first, second, effect=IntuneDeleteEffect.WIPE),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_retire_scope_count_over_25_zero_mutation() -> None:
    devices = tuple(frozen_device(f"md-{index}", serial=f"SN{index:03d}") for index in range(26))
    managed = {
        f"md-{index}": live_managed(f"md-{index}", serial=f"SN{index:03d}")
        for index in range(26)
    }
    api = FakeDevices(managed=managed)
    mutation = FakeMutation()
    targets = tuple(_target(device, managed[device.managed_device_id]) for device in devices)
    results = execute_delete_intune_devices_scope(
        targets,
        _scope(*devices),
        mutation,
        api,
        session_tenant_id=TENANT,
        graph_generation=GENERATION,
    )
    assert mutation.delete_calls == []
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)

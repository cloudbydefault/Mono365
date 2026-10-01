"""Global Autopilot deregistration gate — all-or-nothing."""

from __future__ import annotations

from mono365.actions.autopilot_deregistration import (
    GATE_BLOCK_MESSAGE,
    AutopilotDeregistrationScope,
)
from mono365.actions.autopilot_deregistration_execution import (
    execute_deregister_autopilot_scope,
)
from mono365.actions.autopilot_deregistration_gate import (
    run_autopilot_deregistration_global_gate,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.models import LiveUser
from tests.autopilot_deregistration_fakes import (
    FakeDevices,
    FakeMutation,
    frozen_device,
    live_autopilot,
    live_managed,
)

TENANT = "tenant-1"


def _target(device, live=None) -> ActionTarget:
    return ActionTarget(
        target_type="device",
        object_id=device.autopilot_id,
        display_name=device.model,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=live or live_autopilot(device.autopilot_id, serial=device.serial_number),
    )


def _scope(*devices, generation: int = 1, tenant: str = TENANT) -> AutopilotDeregistrationScope:
    return AutopilotDeregistrationScope(
        tenant_id=tenant,
        devices=devices,
        graph_generation=generation,
    )


def test_gate_passes_when_unchanged() -> None:
    device = frozen_device()
    live = live_autopilot()
    api = FakeDevices(autopilot={"ap-1": live})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message is None
    assert api.list_calls == 1


def test_serial_drift_blocks_all() -> None:
    device = frozen_device(serial="SN001")
    api = FakeDevices(autopilot={"ap-1": live_autopilot(serial="SN999")})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_intune_match_blocks_all() -> None:
    device = frozen_device()
    api = FakeDevices(
        autopilot={"ap-1": live_autopilot(serial="SN001")},
        managed=(live_managed("md-1", serial="SN001"),),
    )
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_ambiguous_correlation_blocks_all() -> None:
    device = frozen_device()
    api = FakeDevices(
        autopilot={"ap-1": live_autopilot(serial="SN001")},
        managed=(
            live_managed("md-1", serial="SN001", entra_id="e1"),
            live_managed("md-2", serial="SN001", entra_id="e2"),
        ),
    )
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_user_assignment_change_blocks_all() -> None:
    device = frozen_device(upn=None)
    api = FakeDevices(autopilot={"ap-1": live_autopilot(upn="alex@contoso.com")})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_user_assignment_swap_blocks_all() -> None:
    device = frozen_device(upn="alex@contoso.com")
    api = FakeDevices(autopilot={"ap-1": live_autopilot(upn="other@contoso.com")})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_user_assignment_cleared_blocks_all() -> None:
    device = frozen_device(upn="alex@contoso.com")
    api = FakeDevices(autopilot={"ap-1": live_autopilot(upn=None)})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_missing_target_blocks_all() -> None:
    device = frozen_device()
    api = FakeDevices(missing={"ap-1"})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_duplicate_frozen_target_blocks_all() -> None:
    device = frozen_device()
    other = frozen_device()
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    result = run_autopilot_deregistration_global_gate(
        _scope(device, other),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_tenant_change_blocks_all() -> None:
    device = frozen_device()
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device),),
        api,
        session_tenant_id="other-tenant",
        graph_generation=1,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE


def test_graph_generation_change_blocks_all() -> None:
    device = frozen_device()
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    result = run_autopilot_deregistration_global_gate(
        _scope(device, generation=1),
        (_target(device),),
        api,
        session_tenant_id=TENANT,
        graph_generation=9,
    )
    assert result.block_message == GATE_BLOCK_MESSAGE
    assert api.list_calls == 0


def _assert_gate_blocks_without_mutations(
    scope: AutopilotDeregistrationScope,
    targets: tuple[ActionTarget, ...],
    *,
    api: FakeDevices | None = None,
) -> None:
    devices_api = api or FakeDevices(autopilot={"ap-1": live_autopilot()})
    mutation = FakeMutation()
    gate = run_autopilot_deregistration_global_gate(
        scope,
        targets,
        devices_api,
        session_tenant_id=TENANT,
        graph_generation=scope.graph_generation,
    )
    assert gate.block_message == GATE_BLOCK_MESSAGE
    execute_deregister_autopilot_scope(
        targets,
        scope,
        mutation,
        devices_api,
        session_tenant_id=TENANT,
        graph_generation=scope.graph_generation,
    )
    assert mutation.unassign_calls == []
    assert mutation.delete_calls == []


def test_exact_target_set_passes() -> None:
    device = frozen_device()
    live = live_autopilot()
    api = FakeDevices(autopilot={"ap-1": live})
    result = run_autopilot_deregistration_global_gate(
        _scope(device),
        (_target(device, live),),
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message is None
    assert len(result.ordered_targets) == 1
    assert result.ordered_targets[0].object_id == "ap-1"


def test_missing_frozen_action_target_blocks() -> None:
    first = frozen_device("ap-1", serial="SN001")
    second = frozen_device("ap-2", serial="SN002")
    scope = _scope(first, second)
    live = live_autopilot("ap-1", serial="SN001")
    api = FakeDevices(
        autopilot={
            "ap-1": live,
            "ap-2": live_autopilot("ap-2", serial="SN002"),
        }
    )
    _assert_gate_blocks_without_mutations(
        scope,
        (_target(first, live),),
        api=api,
    )


def test_extra_resolved_device_target_blocks() -> None:
    first = frozen_device("ap-1", serial="SN001")
    extra = frozen_device("ap-2", serial="SN002")
    scope = _scope(first)
    live_one = live_autopilot("ap-1", serial="SN001")
    live_two = live_autopilot("ap-2", serial="SN002")
    api = FakeDevices(autopilot={"ap-1": live_one, "ap-2": live_two})
    _assert_gate_blocks_without_mutations(
        scope,
        (_target(first, live_one), _target(extra, live_two)),
        api=api,
    )


def test_extra_target_with_live_device_none_blocks() -> None:
    device = frozen_device()
    scope = _scope(device)
    live = live_autopilot()
    extra = ActionTarget(
        target_type="device",
        object_id="ap-extra",
        display_name="Extra",
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number="SNX",
        live_device=None,
    )
    api = FakeDevices(autopilot={"ap-1": live})
    _assert_gate_blocks_without_mutations(
        scope,
        (_target(device, live), extra),
        api=api,
    )


def test_duplicate_action_target_id_blocks() -> None:
    device = frozen_device()
    scope = _scope(device)
    live = live_autopilot()
    duplicate = _target(device, live)
    api = FakeDevices(autopilot={"ap-1": live})
    _assert_gate_blocks_without_mutations(
        scope,
        (duplicate, duplicate),
        api=api,
    )


def test_object_id_none_blocks() -> None:
    device = frozen_device()
    scope = _scope(device)
    bad = ActionTarget(
        target_type="device",
        object_id=None,
        display_name="Bad",
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number="SN001",
        live_device=live_autopilot(),
    )
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    _assert_gate_blocks_without_mutations(scope, (bad,), api=api)


def test_user_target_with_same_frozen_object_id_blocks() -> None:
    device = frozen_device()
    scope = _scope(device)
    user_shaped = ActionTarget(
        target_type="user",
        object_id=device.autopilot_id,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            id=device.autopilot_id,
            display_name="User",
            user_principal_name="user@example.test",
            mail=None,
            account_enabled=True,
            user_type=None,
        ),
    )
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    _assert_gate_blocks_without_mutations(scope, (user_shaped,), api=api)


def test_unresolved_device_target_blocks() -> None:
    device = frozen_device()
    scope = _scope(device)
    unresolved = ActionTarget(
        target_type="device",
        object_id=device.autopilot_id,
        display_name=device.model,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        live_device=None,
        resolution_error="Device is unresolved.",
    )
    api = FakeDevices(autopilot={"ap-1": live_autopilot()})
    _assert_gate_blocks_without_mutations(scope, (unresolved,), api=api)


def test_same_ids_different_order_passes_and_ordered_follows_scope() -> None:
    first = frozen_device("ap-a", serial="SNA")
    second = frozen_device("ap-b", serial="SNB")
    scope = _scope(first, second)
    live_a = live_autopilot("ap-a", serial="SNA")
    live_b = live_autopilot("ap-b", serial="SNB")
    api = FakeDevices(autopilot={"ap-a": live_a, "ap-b": live_b})
    targets = (_target(second, live_b), _target(first, live_a))
    result = run_autopilot_deregistration_global_gate(
        scope,
        targets,
        api,
        session_tenant_id=TENANT,
        graph_generation=1,
    )
    assert result.block_message is None
    assert [t.object_id for t in result.ordered_targets] == ["ap-a", "ap-b"]

"""Global Autopilot deregistration gate — all-or-nothing."""

from __future__ import annotations

from mono365.actions.autopilot_deregistration import (
    GATE_BLOCK_MESSAGE,
    AutopilotDeregistrationScope,
)
from mono365.actions.autopilot_deregistration_gate import (
    run_autopilot_deregistration_global_gate,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from tests.autopilot_deregistration_fakes import (
    FakeDevices,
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

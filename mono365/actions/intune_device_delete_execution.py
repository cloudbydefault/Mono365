"""Execute frozen Intune managed-device delete after the global live gate."""

from __future__ import annotations

from collections.abc import Callable

from mono365.actions.intune_device_delete import (
    IntuneDeviceDeleteTarget,
    IntuneDeviceDeleteScope,
    delete_pre_state,
    device_display_name,
)
from mono365.actions.intune_device_delete_gate import (
    run_intune_device_delete_global_gate,
)
from mono365.actions.operations_intune_device_delete import (
    MutationStopKind,
    blocked_device_result,
    execute_delete_managed_device,
    no_change_already_removed,
    skipped_remaining,
)
from mono365.actions.plan import ActionTargetResult
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.devices import GraphDevices
from mono365.graph.mutation import GraphMutationClient


def execute_delete_intune_devices_scope(
    targets: tuple[ActionTarget, ...],
    scope: IntuneDeviceDeleteScope,
    mutation: GraphMutationClient,
    devices_api: GraphDevices,
    *,
    session_tenant_id: str,
    graph_generation: int,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> tuple[ActionTargetResult, ...]:
    gate = run_intune_device_delete_global_gate(
        scope,
        targets,
        devices_api,
        session_tenant_id=session_tenant_id,
        graph_generation=graph_generation,
    )
    if gate.block_message is not None:
        return _blocked_scope(scope, gate.ordered_targets, gate.block_message)

    by_id = {
        (target.object_id or "").casefold(): target
        for target in gate.ordered_targets
        if target.object_id
    }
    frozen_ids = {device.managed_device_id.casefold() for device in scope.devices}
    results: list[ActionTargetResult] = []
    for target in gate.ordered_targets:
        object_id = (target.object_id or "").casefold()
        if object_id and object_id not in frozen_ids:
            results.append(no_change_already_removed(target))

    stop = False
    for device in scope.devices:
        target = by_id.get(device.managed_device_id.casefold())
        if target is None:
            continue
        if stop:
            results.append(skipped_remaining(target, device))
            continue
        deletion = execute_delete_managed_device(
            target,
            device,
            mutation,
            devices_api,
            sleep=sleep,
            clock=clock,
        )
        results.append(deletion.result)
        if deletion.stop_kind is MutationStopKind.SYSTEMIC:
            stop = True
    return tuple(results)


def _blocked_scope(
    scope: IntuneDeviceDeleteScope,
    targets: tuple[ActionTarget, ...],
    message: str,
) -> tuple[ActionTargetResult, ...]:
    by_id = {
        (target.object_id or "").casefold(): target
        for target in targets
        if target.object_id
    }
    frozen_ids = {device.managed_device_id.casefold() for device in scope.devices}
    results: list[ActionTargetResult] = []
    for target in targets:
        object_id = (target.object_id or "").casefold()
        if object_id and object_id not in frozen_ids:
            results.append(
                blocked_device_result(
                    target,
                    message=message,
                    pre_state="Already removed from Intune",
                )
            )
    for device in scope.devices:
        target = by_id.get(device.managed_device_id.casefold())
        if target is None:
            continue
        results.append(
            blocked_device_result(
                target,
                message=message,
                pre_state=delete_pre_state(device),
            )
        )
    return tuple(results)


def action_target_for_intune_device(
    device: IntuneDeviceDeleteTarget,
    *,
    live_device,
) -> ActionTarget:
    return ActionTarget(
        target_type="device",
        object_id=device.managed_device_id,
        display_name=device_display_name(device),
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        device_name=device.device_name,
        live_device=live_device,
    )

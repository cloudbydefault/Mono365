"""Execute frozen Autopilot deregistration after the global live gate."""

from __future__ import annotations

from collections.abc import Callable

from mono365.actions.autopilot_deregistration import (
    GATE_BLOCK_MESSAGE,
    STEP_DEREGISTER,
    STEP_UNASSIGN,
    AutopilotDeregistrationDevice,
    AutopilotDeregistrationScope,
    current_state_label,
    delete_pre_state,
)
from mono365.actions.autopilot_deregistration_gate import (
    run_autopilot_deregistration_global_gate,
)
from mono365.actions.operations_autopilot_deregistration import (
    MutationStopKind,
    blocked_device_result,
    execute_delete_autopilot_device,
    execute_unassign_autopilot_user,
    no_change_already_deregistered,
    skipped_delete_after_unassign_delay,
    skipped_remaining,
)
from mono365.actions.plan import (
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget
from mono365.graph.devices import GraphDevices
from mono365.graph.mutation import GraphMutationClient


def execute_deregister_autopilot_scope(
    targets: tuple[ActionTarget, ...],
    scope: AutopilotDeregistrationScope,
    mutation: GraphMutationClient,
    devices_api: GraphDevices,
    *,
    session_tenant_id: str,
    graph_generation: int,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> tuple[ActionTargetResult, ...]:
    gate = run_autopilot_deregistration_global_gate(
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
    frozen_ids = {device.autopilot_id.casefold() for device in scope.devices}
    results: list[ActionTargetResult] = []
    for target in gate.ordered_targets:
        object_id = (target.object_id or "").casefold()
        if object_id and object_id not in frozen_ids:
            results.append(no_change_already_deregistered(target))

    stop = False
    for device in scope.devices:
        target = by_id.get(device.autopilot_id.casefold())
        if target is None:
            continue
        if stop:
            if device.requires_user_unassignment:
                results.append(
                    skipped_remaining(target, device, step=STEP_UNASSIGN)
                )
            results.append(skipped_remaining(target, device, step=STEP_DEREGISTER))
            continue
        if device.requires_user_unassignment:
            unassign = execute_unassign_autopilot_user(
                target,
                device,
                mutation,
                devices_api,
                sleep=sleep,
                clock=clock,
            )
            results.append(unassign.result)
            if unassign.stop_kind is MutationStopKind.SYSTEMIC:
                stop = True
                results.append(
                    skipped_remaining(
                        target,
                        device,
                        step=STEP_DEREGISTER,
                        request_id=unassign.result.request_id,
                    )
                )
                continue
            if not _unassign_allows_delete(unassign.result):
                results.append(
                    skipped_delete_after_unassign_delay(
                        target,
                        device,
                        request_id=unassign.result.request_id,
                    )
                )
                continue
        deletion = execute_delete_autopilot_device(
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


def _unassign_allows_delete(result: ActionTargetResult) -> bool:
    return (
        result.outcome is TargetOutcome.SUCCEEDED
        and result.verification is VerificationState.VERIFIED_SUCCESS
    )


def _blocked_scope(
    scope: AutopilotDeregistrationScope,
    targets: tuple[ActionTarget, ...],
    message: str,
) -> tuple[ActionTargetResult, ...]:
    by_id = {
        (target.object_id or "").casefold(): target
        for target in targets
        if target.object_id
    }
    frozen_ids = {device.autopilot_id.casefold() for device in scope.devices}
    results: list[ActionTargetResult] = []
    for target in targets:
        object_id = (target.object_id or "").casefold()
        if object_id and object_id not in frozen_ids:
            results.append(
                blocked_device_result(
                    target,
                    step=STEP_DEREGISTER,
                    message=message,
                    pre_state="Already deregistered",
                )
            )
    for device in scope.devices:
        target = by_id.get(device.autopilot_id.casefold())
        if target is None:
            continue
        if device.requires_user_unassignment:
            results.append(
                blocked_device_result(
                    target,
                    step=STEP_UNASSIGN,
                    message=message,
                    pre_state=device.current_user_principal_name,
                )
            )
        results.append(
            blocked_device_result(
                target,
                step=STEP_DEREGISTER,
                message=message,
                pre_state=delete_pre_state(device),
            )
        )
    return tuple(results)


def action_target_for_device(
    device: AutopilotDeregistrationDevice,
    *,
    live_device,
) -> ActionTarget:
    from mono365.actions.autopilot_deregistration import device_display_name
    from mono365.actions.targets import ActionTargetOrigin

    return ActionTarget(
        target_type="device",
        object_id=device.autopilot_id,
        display_name=device_display_name(device),
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=device.serial_number,
        device_name=device.model or device.serial_number,
        live_device=live_device,
    )


# Preserve current_state_label for plan construction callers.
_ = current_state_label

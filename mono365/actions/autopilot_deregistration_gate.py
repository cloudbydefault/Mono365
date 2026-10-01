"""All-or-nothing live gate immediately before Autopilot deregistration."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.autopilot_cleanup import (
    AutopilotIntuneCorrelation,
    build_managed_inventory_index,
    correlate_autopilot_device,
)
from mono365.actions.autopilot_deregistration import (
    GATE_BLOCK_MESSAGE,
    AutopilotDeregistrationScope,
    correlation_is_unsafe,
    serials_match,
    upns_match,
)
from mono365.actions.targets import ActionTarget
from mono365.graph.devices import GraphDevices, IncompleteManagedQuery
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)

_GRAPH_ERRORS = (
    GraphNotConnectedError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)


@dataclass(frozen=True, slots=True)
class AutopilotDeregistrationGateResult:
    block_message: str | None
    ordered_targets: tuple[ActionTarget, ...]


def run_autopilot_deregistration_global_gate(
    scope: AutopilotDeregistrationScope,
    targets: tuple[ActionTarget, ...],
    devices_api: GraphDevices,
    *,
    session_tenant_id: str,
    graph_generation: int,
) -> AutopilotDeregistrationGateResult:
    ordered = _ordered_targets(scope, targets)
    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    if graph_generation != scope.graph_generation:
        return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    if _duplicate_frozen_ids(scope):
        return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    if _target_set_mismatch(scope, targets):
        return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    try:
        managed = devices_api.list_managed_devices()
    except IncompleteManagedQuery:
        return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    except _GRAPH_ERRORS:
        return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    index = build_managed_inventory_index(managed, complete=True)
    for device in scope.devices:
        try:
            live = devices_api.get_autopilot(device.autopilot_id)
        except GraphNotFoundError:
            return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
        except _GRAPH_ERRORS:
            return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
        if not serials_match(device.serial_number, live.serial_number):
            return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
        if not upns_match(
            device.current_user_principal_name,
            live.user_principal_name,
        ):
            return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
        correlation = correlate_autopilot_device(live, index)
        if correlation_is_unsafe(correlation.kind):
            return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
        if correlation.kind is not AutopilotIntuneCorrelation.ABSENT:
            return AutopilotDeregistrationGateResult(GATE_BLOCK_MESSAGE, ordered)
    return AutopilotDeregistrationGateResult(None, ordered)


def _duplicate_frozen_ids(scope: AutopilotDeregistrationScope) -> bool:
    keys = [device.autopilot_id.casefold() for device in scope.devices]
    return len(keys) != len(set(keys))


def _target_set_mismatch(
    scope: AutopilotDeregistrationScope,
    targets: tuple[ActionTarget, ...],
) -> bool:
    frozen_ids = {device.autopilot_id.casefold() for device in scope.devices}
    seen: set[str] = set()
    for target in targets:
        object_id = target.object_id
        if object_id is None:
            return True
        key = object_id.casefold()
        if key in seen:
            return True
        seen.add(key)
        if key not in frozen_ids and target.live_device is not None:
            return True
    return not frozen_ids <= seen


def _ordered_targets(
    scope: AutopilotDeregistrationScope,
    targets: tuple[ActionTarget, ...],
) -> tuple[ActionTarget, ...]:
    by_id = {
        target.object_id.casefold(): target
        for target in targets
        if target.object_id is not None
    }
    ordered: list[ActionTarget] = []
    used: set[str] = set()
    for device in scope.devices:
        key = device.autopilot_id.casefold()
        if key in by_id:
            ordered.append(by_id[key])
            used.add(key)
    for target in targets:
        object_id = target.object_id
        if object_id is None:
            ordered.append(target)
            continue
        if object_id.casefold() not in used:
            ordered.append(target)
            used.add(object_id.casefold())
    return tuple(ordered)

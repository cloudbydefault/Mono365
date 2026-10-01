"""All-or-nothing live gate immediately before Intune managed-device DELETE."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.intune_cleanup import (
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
    classify_intune_cleanup,
    classify_intune_delete_effect,
    os_family,
)
from mono365.actions.intune_device_delete import (
    GATE_BLOCK_MESSAGE,
    MAX_INTUNE_DELETE_RETIRE_TARGETS,
    IntuneDeviceDeleteScope,
    enrollment_matches,
    serials_match,
)
from mono365.actions.targets import ActionTarget
from mono365.graph.devices import GraphDevices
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
class IntuneDeviceDeleteGateResult:
    block_message: str | None
    ordered_targets: tuple[ActionTarget, ...]


def run_intune_device_delete_global_gate(
    scope: IntuneDeviceDeleteScope,
    targets: tuple[ActionTarget, ...],
    devices_api: GraphDevices,
    *,
    session_tenant_id: str,
    graph_generation: int,
) -> IntuneDeviceDeleteGateResult:
    ordered = _ordered_targets(scope, targets)
    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    if graph_generation != scope.graph_generation:
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    if _duplicate_frozen_ids(scope):
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    if _target_set_mismatch(scope, targets):
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    if scope.effect is IntuneDeleteEffect.WIPE and len(scope.devices) != 1:
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    if (
        scope.effect is IntuneDeleteEffect.RETIRE
        and len(scope.devices) > MAX_INTUNE_DELETE_RETIRE_TARGETS
    ):
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    if scope.effect not in {IntuneDeleteEffect.RETIRE, IntuneDeleteEffect.WIPE}:
        return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    for device in scope.devices:
        try:
            live = devices_api.get_managed(device.managed_device_id)
        except GraphNotFoundError:
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
        except _GRAPH_ERRORS:
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
        if not serials_match(device.serial_number, live.serial_number):
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
        if os_family(device.operating_system) != os_family(live.operating_system):
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
        if not enrollment_matches(device.enrollment_type, live.device_enrollment_type):
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
        live_effect = classify_intune_delete_effect(live)
        if live_effect is not device.effect or live_effect is not scope.effect:
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
        classified = classify_intune_cleanup(live)
        if classified.eligibility is not IntuneCleanupEligibility.ELIGIBLE:
            return IntuneDeviceDeleteGateResult(GATE_BLOCK_MESSAGE, ordered)
    return IntuneDeviceDeleteGateResult(None, ordered)


def _duplicate_frozen_ids(scope: IntuneDeviceDeleteScope) -> bool:
    keys = [device.managed_device_id.casefold() for device in scope.devices]
    return len(keys) != len(set(keys))


def _target_set_mismatch(
    scope: IntuneDeviceDeleteScope,
    targets: tuple[ActionTarget, ...],
) -> bool:
    frozen_ids = {device.managed_device_id.casefold() for device in scope.devices}
    seen: set[str] = set()
    execution_ids: set[str] = set()
    for target in targets:
        if target.target_type != "device":
            return True
        object_id = target.object_id
        if object_id is None or not object_id.strip():
            return True
        if not target.is_resolved:
            return True
        key = object_id.casefold()
        if key in seen:
            return True
        seen.add(key)
        execution_ids.add(key)
    return execution_ids != frozen_ids


def _ordered_targets(
    scope: IntuneDeviceDeleteScope,
    targets: tuple[ActionTarget, ...],
) -> tuple[ActionTarget, ...]:
    by_id = {
        target.object_id.casefold(): target
        for target in targets
        if target.object_id is not None
    }
    ordered: list[ActionTarget] = []
    for device in scope.devices:
        key = device.managed_device_id.casefold()
        if key in by_id:
            ordered.append(by_id[key])
    return tuple(ordered)

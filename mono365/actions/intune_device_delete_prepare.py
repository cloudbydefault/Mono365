"""Reread live Intune managed devices into a frozen delete scope."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.intune_cleanup import (
    AutopilotMatchEvidence,
    IntuneCleanupCandidate,
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
    build_autopilot_inventory_index,
    classify_intune_cleanup,
    classify_intune_delete_effect,
    correlate_managed_to_autopilot,
)
from mono365.actions.intune_device_delete import (
    EFFECT_CHANGED_MESSAGE,
    ELIGIBILITY_CHANGED_MESSAGE,
    IDENTITY_CHANGED_MESSAGE,
    IntuneDeviceDeleteAlreadyGone,
    IntuneDeviceDeleteScope,
    frozen_from_live,
    normalize_serial,
    serials_match,
    validate_intune_delete_selection,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import GraphDevices, IncompleteAutopilotQuery
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveManagedDevice


@dataclass(frozen=True, slots=True)
class IntuneDeviceDeletePrepared:
    scope: IntuneDeviceDeleteScope
    live_devices: dict[str, LiveManagedDevice]


def build_intune_device_delete_scope(
    *,
    tenant_id: str,
    devices_api: GraphDevices,
    selected: tuple[IntuneCleanupCandidate, ...],
    graph_generation: int,
    granted_capabilities: frozenset[GraphCapability] = frozenset(),
) -> IntuneDeviceDeletePrepared:
    policy = validate_intune_delete_selection(selected)
    if policy is not None:
        raise ValueError(policy)
    _reject_duplicate_selection(selected)
    index = _load_autopilot_index(devices_api, granted_capabilities)
    frozen: list = []
    already_gone: list[IntuneDeviceDeleteAlreadyGone] = []
    live_devices: dict[str, LiveManagedDevice] = {}
    for candidate in selected:
        live = _reread_managed(devices_api, candidate.managed_device_id)
        if live is None:
            already_gone.append(
                IntuneDeviceDeleteAlreadyGone(
                    managed_device_id=candidate.managed_device_id,
                    serial_number=candidate.serial_number or "",
                    device_name=candidate.device_name,
                )
            )
            continue
        _reject_serial_drift(candidate, live.serial_number)
        live_effect = classify_intune_delete_effect(live)
        if live_effect is not candidate.effect:
            raise ValueError(EFFECT_CHANGED_MESSAGE)
        if live_effect not in {IntuneDeleteEffect.RETIRE, IntuneDeleteEffect.WIPE}:
            raise ValueError(EFFECT_CHANGED_MESSAGE)
        classified = classify_intune_cleanup(
            live,
            autopilot_inventory_complete=index.complete,
        )
        if classified.eligibility is not IntuneCleanupEligibility.ELIGIBLE:
            raise ValueError(ELIGIBILITY_CHANGED_MESSAGE)
        autopilot_id, match = correlate_managed_to_autopilot(live, index)
        serial = (live.serial_number or "").strip()
        frozen.append(
            frozen_from_live(
                live,
                serial_number=serial,
                effect=live_effect,
                autopilot_match=match,
                autopilot_id=autopilot_id,
            )
        )
        live_devices[live.id.casefold()] = live
    if frozen:
        effects = {device.effect for device in frozen}
        if len(effects) > 1:
            raise ValueError(
                "Retire-effect and Wipe-effect devices must be reviewed separately."
            )
        remaining = tuple(
            IntuneCleanupCandidate(
                managed_device_id=device.managed_device_id,
                device_name=device.device_name,
                serial_number=device.serial_number,
                user_principal_name=device.user_principal_name,
                operating_system=device.operating_system,
                owner_type=device.owner_type,
                enrollment_type=device.enrollment_type,
                last_sync=device.last_sync,
                management_state=device.management_state,
                azure_ad_device_id=device.azure_ad_device_id,
                autopilot_id=device.autopilot_id,
                autopilot_inventory_complete=device.autopilot_match
                is not AutopilotMatchEvidence.UNKNOWN,
                effect=device.effect,
                eligibility=IntuneCleanupEligibility.ELIGIBLE,
                warnings=(),
                autopilot_match=device.autopilot_match,
            )
            for device in frozen
        )
        policy = validate_intune_delete_selection(remaining)
        if policy is not None:
            raise ValueError(policy)
        effect = frozen[0].effect
    else:
        effect = selected[0].effect
    return IntuneDeviceDeletePrepared(
        scope=IntuneDeviceDeleteScope(
            tenant_id=tenant_id,
            graph_generation=graph_generation,
            effect=effect,
            devices=tuple(frozen),
            already_removed=tuple(already_gone),
        ),
        live_devices=live_devices,
    )


def _reject_duplicate_selection(selected: tuple[IntuneCleanupCandidate, ...]) -> None:
    seen: set[str] = set()
    for candidate in selected:
        key = candidate.managed_device_id.strip().casefold()
        if not key or "/" in candidate.managed_device_id:
            raise ValueError("Exact Intune managed-device ID is required.")
        if key in seen:
            raise ValueError("Duplicate Intune managed devices cannot be reviewed.")
        seen.add(key)


def _load_autopilot_index(
    devices_api: GraphDevices,
    granted_capabilities: frozenset[GraphCapability],
):
    if GraphCapability.AUTOPILOT_DEVICES_READ not in granted_capabilities:
        return build_autopilot_inventory_index(None, complete=False)
    try:
        devices = devices_api.list_autopilot_devices()
    except (
        IncompleteAutopilotQuery,
        GraphNetworkError,
        GraphPermissionError,
        GraphRequestError,
    ):
        return build_autopilot_inventory_index(None, complete=False)
    return build_autopilot_inventory_index(devices, complete=True)


def _reread_managed(devices_api: GraphDevices, managed_device_id: str):
    try:
        return devices_api.get_managed(managed_device_id)
    except GraphNotFoundError:
        return None
    except (GraphNetworkError, GraphPermissionError, GraphRequestError) as error:
        raise ValueError(
            "Could not reread the selected Intune managed device from Microsoft Graph."
        ) from error


def _reject_serial_drift(
    candidate: IntuneCleanupCandidate,
    live_serial: str | None,
) -> None:
    selected_serial = normalize_serial(candidate.serial_number)
    if selected_serial is None:
        raise ValueError(IDENTITY_CHANGED_MESSAGE)
    if normalize_serial(live_serial) is None:
        raise ValueError(IDENTITY_CHANGED_MESSAGE)
    if not serials_match(candidate.serial_number, live_serial):
        raise ValueError(IDENTITY_CHANGED_MESSAGE)

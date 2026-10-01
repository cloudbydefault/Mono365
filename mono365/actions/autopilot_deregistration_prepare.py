"""Reread live Autopilot and Intune state into a frozen deregistration scope."""

from __future__ import annotations

from mono365.actions.autopilot_cleanup import (
    AutopilotCleanupCandidate,
    AutopilotIntuneCorrelation,
    build_managed_inventory_index,
    correlate_autopilot_device,
)
from mono365.actions.autopilot_deregistration import (
    IDENTITY_CHANGED_MESSAGE,
    INCOMPLETE_MANAGED_MESSAGE,
    INTUNE_UNSAFE_MESSAGE,
    AutopilotDeregistrationAlreadyGone,
    AutopilotDeregistrationScope,
    correlation_is_unsafe,
    frozen_from_live,
    normalize_serial,
    serials_match,
)
from dataclasses import dataclass

from mono365.graph.devices import GraphDevices, IncompleteManagedQuery
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveAutopilotDevice


@dataclass(frozen=True, slots=True)
class AutopilotDeregistrationPrepared:
    scope: AutopilotDeregistrationScope
    live_devices: dict[str, LiveAutopilotDevice]


def build_autopilot_deregistration_scope(
    *,
    tenant_id: str,
    devices_api: GraphDevices,
    selected: tuple[AutopilotCleanupCandidate, ...],
    graph_generation: int,
) -> AutopilotDeregistrationPrepared:
    if not selected:
        raise ValueError("Select at least one Autopilot registration.")
    _reject_duplicate_selection(selected)
    managed = _load_complete_managed_inventory(devices_api)
    index = build_managed_inventory_index(managed, complete=True)
    frozen: list = []
    already_gone: list[AutopilotDeregistrationAlreadyGone] = []
    live_devices: dict[str, LiveAutopilotDevice] = {}
    for candidate in selected:
        live = _reread_autopilot(devices_api, candidate.autopilot_id)
        if live is None:
            already_gone.append(
                AutopilotDeregistrationAlreadyGone(
                    autopilot_id=candidate.autopilot_id,
                    serial_number=candidate.serial_number or "",
                )
            )
            continue
        _reject_serial_drift(candidate, live.serial_number)
        correlation = correlate_autopilot_device(live, index)
        if correlation_is_unsafe(correlation.kind):
            raise ValueError(INTUNE_UNSAFE_MESSAGE)
        if correlation.kind is not AutopilotIntuneCorrelation.ABSENT:
            raise ValueError(INTUNE_UNSAFE_MESSAGE)
        serial = (live.serial_number or "").strip()
        frozen.append(
            frozen_from_live(
                live,
                serial_number=serial,
                correlation=correlation.kind,
                correlation_method=correlation.method,
            )
        )
        live_devices[live.id.casefold()] = live
    return AutopilotDeregistrationPrepared(
        scope=AutopilotDeregistrationScope(
            tenant_id=tenant_id,
            devices=tuple(frozen),
            already_deregistered=tuple(already_gone),
            graph_generation=graph_generation,
        ),
        live_devices=live_devices,
    )


def _reject_duplicate_selection(
    selected: tuple[AutopilotCleanupCandidate, ...],
) -> None:
    seen: set[str] = set()
    for candidate in selected:
        key = candidate.autopilot_id.strip().casefold()
        if not key:
            raise ValueError("Autopilot object ID is required.")
        if key in seen:
            raise ValueError("Duplicate Autopilot registrations cannot be reviewed.")
        seen.add(key)


def _load_complete_managed_inventory(devices_api: GraphDevices):
    try:
        return devices_api.list_managed_devices()
    except IncompleteManagedQuery as error:
        raise ValueError(INCOMPLETE_MANAGED_MESSAGE) from error
    except (GraphNetworkError, GraphPermissionError, GraphRequestError) as error:
        raise ValueError(INCOMPLETE_MANAGED_MESSAGE) from error


def _reread_autopilot(devices_api: GraphDevices, autopilot_id: str):
    try:
        return devices_api.get_autopilot(autopilot_id)
    except GraphNotFoundError:
        return None
    except (GraphNetworkError, GraphPermissionError, GraphRequestError) as error:
        raise ValueError(
            "Could not reread the selected Autopilot registration from Microsoft Graph."
        ) from error


def _reject_serial_drift(candidate: AutopilotCleanupCandidate, live_serial: str | None) -> None:
    selected_serial = normalize_serial(candidate.serial_number)
    if selected_serial is None:
        raise ValueError(IDENTITY_CHANGED_MESSAGE)
    if normalize_serial(live_serial) is None:
        raise ValueError(IDENTITY_CHANGED_MESSAGE)
    if not serials_match(candidate.serial_number, live_serial):
        raise ValueError(IDENTITY_CHANGED_MESSAGE)

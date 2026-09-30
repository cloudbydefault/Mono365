"""Bulk live Graph device resolution for Resolve Devices / Serials."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from enum import Enum

from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import (
    GraphDevices,
    _IncompleteAutopilotQuery,
    _IncompleteManagedQuery,
)
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import (
    GraphSession,
    LiveAutopilotDevice,
    LiveDirectoryDevice,
    LiveManagedDevice,
)

MAX_DEVICE_RESOLVE_ROWS = 500
MAX_DEVICE_RESOLVE_WORKERS = 4

_INTUNE_REQUIRED = (
    "Intune managed device read permission is required to resolve this identifier."
)


class DeviceResolveStatus(str, Enum):
    RESOLVED = "resolved"
    MULTIPLE = "multiple"
    NOT_FOUND = "not_found"
    PARTIAL = "partial"
    CONFLICT = "conflict"
    ERROR = "error"


class DeviceResolverInputError(ValueError):
    """Invalid pasted input (e.g. too many lines)."""


@dataclass(frozen=True, slots=True)
class DeviceResolveCandidate:
    candidate_id: str
    intune_managed_device_id: str | None
    device_name: str | None
    managed_device_name: str | None
    serial_number: str | None
    user_principal_name: str | None
    operating_system: str | None
    os_version: str | None
    compliance_state: str | None
    owner_type: str | None
    last_sync: str | None
    entra_device_id: str | None
    entra_object_id: str | None
    autopilot_object_id: str | None
    autopilot_group_tag: str | None
    model: str | None
    manufacturer: str | None
    source_intune: bool
    source_entra: bool
    source_autopilot: bool
    has_identity_conflict: bool
    conflict_messages: tuple[str, ...]
    correlation_warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DeviceResolveInputResult:
    row_id: str
    original_input: str
    status: DeviceResolveStatus
    candidates: tuple[DeviceResolveCandidate, ...]
    message: str | None
    services_unavailable: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DeviceResolutionBatch:
    batch_id: str
    tenant_id: str
    graph_generation: int
    results: tuple[DeviceResolveInputResult, ...]


@dataclass(frozen=True, slots=True)
class DeviceTableRow:
    """Flattened candidate row for UI and clipboard output."""

    row_id: str
    original_input: str
    status: DeviceResolveStatus
    candidate: DeviceResolveCandidate | None
    message: str | None


def parse_device_resolver_input(text: str) -> tuple[str, ...]:
    rows: list[str] = []
    for line in text.splitlines():
        value = line.strip()
        if value:
            rows.append(value)
    if len(rows) > MAX_DEVICE_RESOLVE_ROWS:
        raise DeviceResolverInputError(
            f"Paste at most {MAX_DEVICE_RESOLVE_ROWS} non-empty lines per resolve."
        )
    return tuple(rows)


def flatten_batch(batch: DeviceResolutionBatch) -> tuple[DeviceTableRow, ...]:
    flat: list[DeviceTableRow] = []
    for result in batch.results:
        if not result.candidates:
            flat.append(
                DeviceTableRow(
                    row_id=result.row_id,
                    original_input=result.original_input,
                    status=result.status,
                    candidate=None,
                    message=result.message,
                )
            )
            continue
        for candidate in result.candidates:
            flat.append(
                DeviceTableRow(
                    row_id=result.row_id,
                    original_input=result.original_input,
                    status=result.status,
                    candidate=candidate,
                    message=result.message,
                )
            )
    return tuple(flat)


def candidate_is_selectable(candidate: DeviceResolveCandidate) -> bool:
    if candidate.has_identity_conflict:
        return False
    serial = (candidate.serial_number or "").strip()
    return bool(serial)


def default_selected_candidate_ids(
    batch: DeviceResolutionBatch,
) -> frozenset[str]:
    selected: set[str] = set()
    for result in batch.results:
        if result.status is not DeviceResolveStatus.RESOLVED:
            continue
        if len(result.candidates) != 1:
            continue
        candidate = result.candidates[0]
        if candidate_is_selectable(candidate):
            selected.add(candidate.candidate_id)
    return frozenset(selected)


def summary_counts(
    batch: DeviceResolutionBatch,
    *,
    selected_candidate_ids: frozenset[str],
) -> dict[str, int]:
    inputs = len(batch.results)
    by_status: dict[DeviceResolveStatus, int] = {}
    for result in batch.results:
        by_status[result.status] = by_status.get(result.status, 0) + 1
    return {
        "inputs": inputs,
        "resolved": by_status.get(DeviceResolveStatus.RESOLVED, 0),
        "multiple": by_status.get(DeviceResolveStatus.MULTIPLE, 0),
        "not_found": by_status.get(DeviceResolveStatus.NOT_FOUND, 0),
        "partial": by_status.get(DeviceResolveStatus.PARTIAL, 0),
        "conflicts": by_status.get(DeviceResolveStatus.CONFLICT, 0),
        "errors": by_status.get(DeviceResolveStatus.ERROR, 0),
        "selected": len(selected_candidate_ids),
    }


def format_summary_text(counts: dict[str, int]) -> str:
    return (
        f"Inputs: {counts['inputs']} · "
        f"Resolved: {counts['resolved']} · "
        f"Multiple: {counts['multiple']} · "
        f"Not found: {counts['not_found']} · "
        f"Partial: {counts['partial']} · "
        f"Conflicts: {counts['conflicts']} · "
        f"Selected: {counts['selected']}"
    )


def format_selected_serials(
    rows: tuple[DeviceTableRow, ...],
    selected_candidate_ids: frozenset[str],
) -> str:
    lines: list[str] = []
    for row in rows:
        if row.candidate is None:
            continue
        if row.candidate.candidate_id not in selected_candidate_ids:
            continue
        serial = (row.candidate.serial_number or "").strip()
        if serial:
            lines.append(serial)
    return "\n".join(lines)


def format_input_serial_mapping(
    rows: tuple[DeviceTableRow, ...],
    selected_candidate_ids: frozenset[str],
) -> str:
    lines: list[str] = []
    for row in rows:
        if row.candidate is None:
            continue
        if row.candidate.candidate_id not in selected_candidate_ids:
            continue
        serial = (row.candidate.serial_number or "").strip()
        if not serial:
            continue
        lines.append(f"{row.original_input}\t{serial}")
    return "\n".join(lines)


def format_selected_details_tsv(
    rows: tuple[DeviceTableRow, ...],
    selected_candidate_ids: frozenset[str],
) -> str:
    header = (
        "Input\tDevice\tManagedName\tSerial\tUPN\tOS\tCompliance\t"
        "IntuneDeviceId\tEntraDeviceId\tAutopilotId"
    )
    lines = [header]
    for row in rows:
        if row.candidate is None:
            continue
        if row.candidate.candidate_id not in selected_candidate_ids:
            continue
        candidate = row.candidate
        os_label = candidate.operating_system or ""
        if candidate.os_version:
            os_label = f"{os_label} {candidate.os_version}".strip()
        lines.append(
            "\t".join(
                [
                    row.original_input,
                    candidate.device_name or "",
                    candidate.managed_device_name or "",
                    candidate.serial_number or "",
                    candidate.user_principal_name or "",
                    os_label,
                    candidate.compliance_state or "",
                    candidate.intune_managed_device_id or "",
                    candidate.entra_device_id or "",
                    candidate.autopilot_object_id or "",
                ]
            )
        )
    return "\n".join(lines)


def format_unresolved_inputs(batch: DeviceResolutionBatch) -> str:
    lines: list[str] = []
    for result in batch.results:
        if result.status in {
            DeviceResolveStatus.NOT_FOUND,
            DeviceResolveStatus.ERROR,
            DeviceResolveStatus.PARTIAL,
        }:
            lines.append(result.original_input)
    return "\n".join(lines)


def sources_label(candidate: DeviceResolveCandidate) -> str:
    parts: list[str] = []
    if candidate.source_intune:
        parts.append("Intune")
    if candidate.source_entra:
        parts.append("Entra")
    if candidate.source_autopilot:
        parts.append("Autopilot")
    return ", ".join(parts) if parts else "—"


def status_display(status: DeviceResolveStatus) -> str:
    labels = {
        DeviceResolveStatus.RESOLVED: "Resolved",
        DeviceResolveStatus.MULTIPLE: "Multiple",
        DeviceResolveStatus.NOT_FOUND: "Not found",
        DeviceResolveStatus.PARTIAL: "Partial",
        DeviceResolveStatus.CONFLICT: "Conflict",
        DeviceResolveStatus.ERROR: "Error",
    }
    return labels.get(status, status.value)


def resolve_device_batch(
    inputs: tuple[str, ...],
    devices: GraphDevices,
    session: GraphSession,
    *,
    tenant_id: str,
    graph_generation: int,
    progress: Callable[[int, int], None] | None = None,
    max_workers: int = MAX_DEVICE_RESOLVE_WORKERS,
) -> DeviceResolutionBatch:
    total = len(inputs)
    row_specs: list[tuple[str, str]] = [
        (str(uuid.uuid4()), original) for original in inputs
    ]
    groups: dict[str, list[str]] = {}
    key_to_original: dict[str, str] = {}
    for row_id, original in row_specs:
        key = original.strip().casefold()
        groups.setdefault(key, []).append(row_id)
        key_to_original[key] = original

    resolved_by_key: dict[str, DeviceResolveInputResult] = {}
    completed_rows = 0

    def report(delta: int) -> None:
        nonlocal completed_rows
        completed_rows += delta
        if progress is not None:
            progress(completed_rows, total)

    def resolve_key(key: str) -> DeviceResolveInputResult:
        original = key_to_original[key]
        template = _resolve_single(original, devices, session)
        return template

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(resolve_key, key): key for key in groups
        }
        for future in as_completed(futures):
            key = futures[future]
            row_ids = groups[key]
            try:
                template = future.result()
            except Exception:
                template = DeviceResolveInputResult(
                    row_id="",
                    original_input=key_to_original[key],
                    status=DeviceResolveStatus.ERROR,
                    candidates=(),
                    message="Device resolution failed because of an unexpected internal error.",
                    services_unavailable=(),
                )
            resolved_by_key[key] = template
            report(len(row_ids))

    results: list[DeviceResolveInputResult] = []
    for row_id, original in row_specs:
        key = original.strip().casefold()
        template = resolved_by_key[key]
        results.append(
            DeviceResolveInputResult(
                row_id=row_id,
                original_input=original,
                status=template.status,
                candidates=_clone_candidates_with_new_ids(template.candidates),
                message=template.message,
                services_unavailable=template.services_unavailable,
            )
        )

    return DeviceResolutionBatch(
        batch_id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        graph_generation=graph_generation,
        results=tuple(results),
    )


def _resolve_single(
    original: str,
    devices: GraphDevices,
    session: GraphSession,
) -> DeviceResolveInputResult:
    unavailable: list[str] = []
    intune = session.has(GraphCapability.INTUNE_MANAGED_DEVICES_READ)
    entra = session.has(GraphCapability.ENTRA_DEVICES_READ)
    autopilot = session.has(GraphCapability.AUTOPILOT_DEVICES_READ)
    if not intune:
        unavailable.append("Intune")
    if not entra:
        unavailable.append("Entra")
    if not autopilot:
        unavailable.append("Autopilot")

    try:
        if "@" in original:
            return _resolve_upn(
                original,
                devices,
                intune=intune,
                entra=entra,
                autopilot=autopilot,
                unavailable=unavailable,
            )
        return _resolve_identifier(
            original,
            devices,
            intune=intune,
            entra=entra,
            autopilot=autopilot,
            unavailable=unavailable,
        )
    except GraphNotConnectedError as error:
        return _error_result(original, str(error), unavailable)
    except GraphPermissionError as error:
        return _error_result(original, error.details.message, unavailable)
    except GraphNetworkError:
        return _error_result(
            original,
            "Microsoft Graph could not be reached while resolving this device.",
            unavailable,
        )
    except GraphRequestError as error:
        return _error_result(original, error.details.message, unavailable)
    except _IncompleteManagedQuery:
        return _error_result(
            original,
            "Intune managed device results were truncated before discovery completed.",
            unavailable,
        )


def _resolve_upn(
    original: str,
    devices: GraphDevices,
    *,
    intune: bool,
    entra: bool,
    autopilot: bool,
    unavailable: list[str],
) -> DeviceResolveInputResult:
    if not intune:
        return DeviceResolveInputResult(
            row_id="",
            original_input=original,
            status=DeviceResolveStatus.ERROR,
            candidates=(),
            message=_INTUNE_REQUIRED,
            services_unavailable=tuple(unavailable),
        )
    managed = devices.find_managed_by_upn(original)
    if not managed:
        return DeviceResolveInputResult(
            row_id="",
            original_input=original,
            status=DeviceResolveStatus.NOT_FOUND,
            candidates=(),
            message=None,
            services_unavailable=tuple(unavailable),
        )
    candidates = _correlate_managed_candidates(
        managed,
        devices,
        entra=entra,
        autopilot=autopilot,
    )
    return _finalize_result(original, candidates, unavailable)


def _clone_candidates_with_new_ids(
    candidates: tuple[DeviceResolveCandidate, ...],
) -> tuple[DeviceResolveCandidate, ...]:
    return tuple(
        replace(candidate, candidate_id=str(uuid.uuid4())) for candidate in candidates
    )


def _resolve_identifier(
    original: str,
    devices: GraphDevices,
    *,
    intune: bool,
    entra: bool,
    autopilot: bool,
    unavailable: list[str],
) -> DeviceResolveInputResult:
    pending_warnings: list[str] = []
    managed: tuple[LiveManagedDevice, ...] = ()
    if intune:
        managed = devices.find_managed_by_serial(original)
    if managed:
        candidates = _correlate_managed_candidates(
            managed,
            devices,
            entra=entra,
            autopilot=autopilot,
            pending_warnings=tuple(pending_warnings),
        )
        return _finalize_result(original, candidates, unavailable)

    autopilot_matches: tuple[LiveAutopilotDevice, ...] = ()
    if autopilot:
        try:
            autopilot_matches = devices.find_autopilot_by_serial(original)
        except _OPTIONAL_GRAPH_FAILURES as error:
            if intune:
                pending_warnings.append(_autopilot_correlation_warning(error))
            else:
                raise
        except _IncompleteAutopilotQuery:
            if intune:
                pending_warnings.append(
                    "Autopilot correlation unavailable: results were truncated "
                    "before discovery completed."
                )
            else:
                raise
    if autopilot_matches and not intune:
        candidates = tuple(
            _candidate_from_autopilot_only(device) for device in autopilot_matches
        )
        return _finalize_result(
            original,
            candidates,
            unavailable,
            default_partial=True,
        )
    if autopilot_matches and intune:
        candidates = tuple(
            _candidate_from_autopilot_only(device) for device in autopilot_matches
        )
        return _finalize_result(
            original,
            candidates,
            unavailable,
            default_partial=True,
        )

    if not intune:
        return DeviceResolveInputResult(
            row_id="",
            original_input=original,
            status=DeviceResolveStatus.ERROR,
            candidates=(),
            message=_INTUNE_REQUIRED,
            services_unavailable=tuple(unavailable),
        )

    managed = devices.find_managed_by_device_name(original)
    if managed:
        candidates = _correlate_managed_candidates(
            managed,
            devices,
            entra=entra,
            autopilot=autopilot,
            pending_warnings=tuple(pending_warnings),
        )
        return _finalize_result(original, candidates, unavailable)

    managed = devices.find_managed_by_managed_name(original)
    if managed:
        candidates = _correlate_managed_candidates(
            managed,
            devices,
            entra=entra,
            autopilot=autopilot,
            pending_warnings=tuple(pending_warnings),
        )
        return _finalize_result(original, candidates, unavailable)

    return DeviceResolveInputResult(
        row_id="",
        original_input=original,
        status=DeviceResolveStatus.NOT_FOUND,
        candidates=(),
        message=None,
        services_unavailable=tuple(unavailable),
    )


_OPTIONAL_GRAPH_FAILURES = (
    GraphNotConnectedError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)


def _entra_correlation_warning(error: Exception) -> str:
    if isinstance(error, GraphPermissionError):
        return f"Entra correlation unavailable: {error.details.message}"
    if isinstance(error, GraphRequestError):
        return f"Entra correlation unavailable: {error.details.message}"
    if isinstance(error, GraphNetworkError):
        return "Entra correlation unavailable: Microsoft Graph could not be reached."
    if isinstance(error, GraphNotConnectedError):
        return f"Entra correlation unavailable: {error}"
    return "Entra correlation unavailable."


def _autopilot_correlation_warning(error: Exception) -> str:
    if isinstance(error, GraphPermissionError):
        return f"Autopilot correlation unavailable: {error.details.message}"
    if isinstance(error, GraphRequestError):
        return f"Autopilot correlation unavailable: {error.details.message}"
    if isinstance(error, GraphNetworkError):
        return (
            "Autopilot correlation unavailable: Microsoft Graph could not be reached."
        )
    if isinstance(error, GraphNotConnectedError):
        return f"Autopilot correlation unavailable: {error}"
    return "Autopilot correlation unavailable."


def _correlate_managed_candidates(
    managed_devices: tuple[LiveManagedDevice, ...],
    devices: GraphDevices,
    *,
    entra: bool,
    autopilot: bool,
    pending_warnings: tuple[str, ...] = (),
) -> tuple[DeviceResolveCandidate, ...]:
    seen_intune: set[str] = set()
    candidates: list[DeviceResolveCandidate] = []
    for managed in managed_devices:
        if managed.id in seen_intune:
            continue
        seen_intune.add(managed.id)
        directory: LiveDirectoryDevice | None = None
        autopilot_device: LiveAutopilotDevice | None = None
        conflicts: list[str] = []
        correlation_warnings = list(pending_warnings)

        if entra and managed.azure_ad_device_id:
            try:
                matches = devices.find_directory_by_device_id(
                    managed.azure_ad_device_id
                )
            except _OPTIONAL_GRAPH_FAILURES as error:
                correlation_warnings.append(_entra_correlation_warning(error))
            else:
                if len(matches) > 1:
                    conflicts.append(
                        "Multiple Entra directory devices share this azureADDeviceId."
                    )
                elif len(matches) == 1:
                    directory = matches[0]

        if autopilot and managed.serial_number:
            try:
                autopilot_matches = devices.find_autopilot_by_serial(
                    managed.serial_number
                )
            except _OPTIONAL_GRAPH_FAILURES as error:
                correlation_warnings.append(_autopilot_correlation_warning(error))
            except _IncompleteAutopilotQuery:
                correlation_warnings.append(
                    "Autopilot correlation unavailable: results were truncated "
                    "before discovery completed."
                )
            else:
                picked, ambiguous = _pick_autopilot_for_managed(
                    managed,
                    autopilot_matches,
                )
                if ambiguous:
                    conflicts.append(
                        "Autopilot serial correlation is ambiguous across "
                        "multiple records."
                    )
                autopilot_device = picked

        candidate = _candidate_from_managed(
            managed,
            directory=directory,
            autopilot=autopilot_device,
            extra_conflicts=tuple(conflicts),
            correlation_warnings=tuple(correlation_warnings),
        )
        candidates.append(candidate)
    return tuple(candidates)


def _pick_autopilot_for_managed(
    managed: LiveManagedDevice,
    matches: tuple[LiveAutopilotDevice, ...],
) -> tuple[LiveAutopilotDevice | None, bool]:
    if not matches:
        return None, False
    if len(matches) == 1:
        return matches[0], False
    narrowed = matches
    if managed.azure_ad_device_id:
        by_entra = tuple(
            item
            for item in narrowed
            if _ids_equal(item.azure_ad_device_id, managed.azure_ad_device_id)
        )
        if len(by_entra) == 1:
            return by_entra[0], False
        if by_entra:
            narrowed = by_entra
    by_managed = tuple(
        item
        for item in narrowed
        if _ids_equal(item.managed_device_id, managed.id)
    )
    if len(by_managed) == 1:
        return by_managed[0], False
    if len(narrowed) > 1:
        return None, True
    return narrowed[0], False


def _candidate_from_managed(
    managed: LiveManagedDevice,
    *,
    directory: LiveDirectoryDevice | None,
    autopilot: LiveAutopilotDevice | None,
    extra_conflicts: tuple[str, ...],
    correlation_warnings: tuple[str, ...] = (),
) -> DeviceResolveCandidate:
    conflicts = list(extra_conflicts)
    entra_device_id = managed.azure_ad_device_id
    entra_object_id = directory.id if directory else None
    if directory and managed.azure_ad_device_id and directory.device_id:
        if not _ids_equal(managed.azure_ad_device_id, directory.device_id):
            conflicts.append(
                "Entra deviceId does not match Intune azureADDeviceId."
            )
    if autopilot:
        if managed.serial_number and autopilot.serial_number:
            if not _ids_equal(managed.serial_number, autopilot.serial_number):
                conflicts.append("Autopilot serial conflicts with Intune serial.")
        if managed.azure_ad_device_id and autopilot.azure_ad_device_id:
            if not _ids_equal(
                managed.azure_ad_device_id,
                autopilot.azure_ad_device_id,
            ):
                conflicts.append(
                    "Autopilot azureADDeviceId conflicts with Intune azureADDeviceId."
                )
        if managed.id and autopilot.managed_device_id:
            if not _ids_equal(managed.id, autopilot.managed_device_id):
                conflicts.append(
                    "Autopilot managedDeviceId conflicts with Intune managed device ID."
                )
    model = managed.model or (autopilot.model if autopilot else None)
    manufacturer = managed.manufacturer or (
        autopilot.manufacturer if autopilot else None
    )
    return DeviceResolveCandidate(
        candidate_id=str(uuid.uuid4()),
        intune_managed_device_id=managed.id,
        device_name=managed.device_name,
        managed_device_name=managed.managed_device_name,
        serial_number=managed.serial_number,
        user_principal_name=managed.user_principal_name,
        operating_system=managed.operating_system,
        os_version=managed.os_version,
        compliance_state=managed.compliance_state,
        owner_type=managed.owner_type,
        last_sync=managed.last_sync,
        entra_device_id=entra_device_id,
        entra_object_id=entra_object_id,
        autopilot_object_id=autopilot.id if autopilot else None,
        autopilot_group_tag=autopilot.group_tag if autopilot else None,
        model=model,
        manufacturer=manufacturer,
        source_intune=True,
        source_entra=directory is not None,
        source_autopilot=autopilot is not None,
        has_identity_conflict=bool(conflicts),
        conflict_messages=tuple(conflicts),
        correlation_warnings=correlation_warnings,
    )


def _candidate_from_autopilot_only(
    autopilot: LiveAutopilotDevice,
) -> DeviceResolveCandidate:
    return DeviceResolveCandidate(
        candidate_id=str(uuid.uuid4()),
        intune_managed_device_id=autopilot.managed_device_id,
        device_name=autopilot.display_name,
        managed_device_name=None,
        serial_number=autopilot.serial_number,
        user_principal_name=autopilot.user_principal_name,
        operating_system=None,
        os_version=None,
        compliance_state=None,
        owner_type=None,
        last_sync=None,
        entra_device_id=autopilot.azure_ad_device_id,
        entra_object_id=None,
        autopilot_object_id=autopilot.id,
        autopilot_group_tag=autopilot.group_tag,
        model=autopilot.model,
        manufacturer=autopilot.manufacturer,
        source_intune=False,
        source_entra=False,
        source_autopilot=True,
        has_identity_conflict=False,
        conflict_messages=(),
    )


def _finalize_result(
    original: str,
    candidates: tuple[DeviceResolveCandidate, ...],
    unavailable: list[str],
    *,
    default_partial: bool = False,
) -> DeviceResolveInputResult:
    if not candidates:
        return DeviceResolveInputResult(
            row_id="",
            original_input=original,
            status=DeviceResolveStatus.NOT_FOUND,
            candidates=(),
            message=None,
            services_unavailable=tuple(unavailable),
        )
    conflicted = [c for c in candidates if c.has_identity_conflict]
    if len(candidates) == 1 and conflicted:
        return DeviceResolveInputResult(
            row_id="",
            original_input=original,
            status=DeviceResolveStatus.CONFLICT,
            candidates=candidates,
            message="; ".join(conflicted[0].conflict_messages),
            services_unavailable=tuple(unavailable),
        )
    if default_partial and all(not c.source_intune for c in candidates):
        status = DeviceResolveStatus.PARTIAL
    elif len(candidates) == 1 and not conflicted:
        if candidates[0].correlation_warnings:
            status = DeviceResolveStatus.PARTIAL
        else:
            status = DeviceResolveStatus.RESOLVED
    elif len(candidates) > 1:
        status = DeviceResolveStatus.MULTIPLE
    else:
        status = DeviceResolveStatus.MULTIPLE
    return DeviceResolveInputResult(
        row_id="",
        original_input=original,
        status=status,
        candidates=candidates,
        message=None,
        services_unavailable=tuple(unavailable),
    )


def _error_result(
    original: str,
    message: str,
    unavailable: list[str],
) -> DeviceResolveInputResult:
    return DeviceResolveInputResult(
        row_id="",
        original_input=original,
        status=DeviceResolveStatus.ERROR,
        candidates=(),
        message=message,
        services_unavailable=tuple(unavailable),
    )


def _ids_equal(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    return left.strip().casefold() == right.strip().casefold()

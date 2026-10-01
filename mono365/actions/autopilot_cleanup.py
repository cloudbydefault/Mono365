"""Read-only Autopilot cleanup classification and frozen candidates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice

RECENT_CONTACT_DAYS = 30
WARNING_RECENTLY_CONTACTED = "Recently contacted"
WARNING_USER_ASSIGNMENT = "User assignment still present"
WARNING_ENROLLMENT_ENROLLED = "Enrollment state: enrolled"
WARNING_GROUP_TAG_PRESENT = "Group tag present"

CORRELATION_METHOD_ID = "Exact managedDeviceId"
CORRELATION_METHOD_SERIAL = "Serial match"
CORRELATION_METHOD_ENTRA = "Entra device ID match"
CORRELATION_METHOD_AMBIGUOUS = (
    "Multiple live Intune devices match this Autopilot registration."
)
CORRELATION_METHOD_CONFLICT = "Intune correlation evidence is inconsistent."
CORRELATION_METHOD_INCOMPLETE = "Managed-device inventory is incomplete."


class AutopilotCleanupEligibility(str, Enum):
    ELIGIBLE = "eligible"
    BLOCKED_INTUNE_PRESENT = "blocked_intune_present"
    BLOCKED_MISSING_SERIAL = "blocked_missing_serial"
    BLOCKED_EVIDENCE_INCOMPLETE = "blocked_evidence_incomplete"


class AutopilotIntuneCorrelation(str, Enum):
    ABSENT = "absent"
    PRESENT_ID = "present_id"
    PRESENT_SERIAL = "present_serial"
    PRESENT_ENTRA_ID = "present_entra_id"
    CONFLICT = "conflict"
    AMBIGUOUS = "ambiguous"
    INCOMPLETE = "incomplete"


_PRESENT_CORRELATIONS = frozenset(
    {
        AutopilotIntuneCorrelation.PRESENT_ID,
        AutopilotIntuneCorrelation.PRESENT_SERIAL,
        AutopilotIntuneCorrelation.PRESENT_ENTRA_ID,
    }
)
_INCOMPLETE_CORRELATIONS = frozenset(
    {
        AutopilotIntuneCorrelation.INCOMPLETE,
        AutopilotIntuneCorrelation.CONFLICT,
        AutopilotIntuneCorrelation.AMBIGUOUS,
    }
)


@dataclass(frozen=True, slots=True)
class AutopilotCleanupCandidate:
    autopilot_id: str
    serial_number: str | None
    manufacturer: str | None
    model: str | None
    group_tag: str | None
    user_principal_name: str | None
    enrollment_state: str | None
    last_contacted_date_time: str | None
    managed_device_id: str | None
    eligibility: AutopilotCleanupEligibility
    warnings: tuple[str, ...]
    matched_managed_device_id: str | None = None
    correlation_method: str | None = None
    correlation: AutopilotIntuneCorrelation = AutopilotIntuneCorrelation.ABSENT


@dataclass(frozen=True, slots=True)
class AutopilotIntuneCorrelationResult:
    kind: AutopilotIntuneCorrelation
    matched_managed_device_id: str | None = None
    method: str | None = None


@dataclass(frozen=True, slots=True)
class ManagedInventoryIndex:
    by_id: dict[str, tuple[LiveManagedDevice, ...]]
    by_serial: dict[str, tuple[LiveManagedDevice, ...]]
    by_entra: dict[str, tuple[LiveManagedDevice, ...]]
    complete: bool


def correlation_key(value: str | None) -> str | None:
    text = (value or "").strip()
    return text.casefold() if text else None


def classify_autopilot_cleanup(
    device: LiveAutopilotDevice,
    correlation: AutopilotIntuneCorrelation | AutopilotIntuneCorrelationResult,
    *,
    now: datetime | None = None,
) -> AutopilotCleanupCandidate:
    result = (
        correlation
        if isinstance(correlation, AutopilotIntuneCorrelationResult)
        else AutopilotIntuneCorrelationResult(kind=correlation)
    )
    kind = result.kind
    if kind in _INCOMPLETE_CORRELATIONS:
        eligibility = AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    elif kind in _PRESENT_CORRELATIONS:
        eligibility = AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT
    elif not (device.serial_number or "").strip():
        eligibility = AutopilotCleanupEligibility.BLOCKED_MISSING_SERIAL
    else:
        eligibility = AutopilotCleanupEligibility.ELIGIBLE
    warnings = (
        autopilot_cleanup_warnings(device, now=now)
        if eligibility is AutopilotCleanupEligibility.ELIGIBLE
        else ()
    )
    return AutopilotCleanupCandidate(
        autopilot_id=device.id,
        serial_number=device.serial_number,
        manufacturer=device.manufacturer,
        model=device.model,
        group_tag=device.group_tag,
        user_principal_name=device.user_principal_name,
        enrollment_state=device.enrollment_state,
        last_contacted_date_time=device.last_contacted_date_time,
        managed_device_id=device.managed_device_id,
        eligibility=eligibility,
        warnings=warnings,
        matched_managed_device_id=result.matched_managed_device_id,
        correlation_method=result.method,
        correlation=kind,
    )


def autopilot_cleanup_warnings(
    device: LiveAutopilotDevice,
    *,
    now: datetime | None = None,
) -> tuple[str, ...]:
    warnings: list[str] = []
    if _recently_contacted(device.last_contacted_date_time, now=now):
        warnings.append(WARNING_RECENTLY_CONTACTED)
    if (device.user_principal_name or "").strip():
        warnings.append(WARNING_USER_ASSIGNMENT)
    enrollment = (device.enrollment_state or "").strip().casefold()
    if enrollment == "enrolled":
        warnings.append(WARNING_ENROLLMENT_ENROLLED)
    if (device.group_tag or "").strip():
        warnings.append(WARNING_GROUP_TAG_PRESENT)
    return tuple(warnings)


def autopilot_cleanup_status_label(candidate: AutopilotCleanupCandidate) -> str:
    if candidate.eligibility is AutopilotCleanupEligibility.ELIGIBLE:
        if candidate.warnings:
            return "Eligible · " + "; ".join(candidate.warnings)
        return "Eligible"
    if candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT:
        return "Intune device still present"
    if candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_MISSING_SERIAL:
        return "Serial missing"
    return "Evidence incomplete"


def autopilot_intune_status_label(candidate: AutopilotCleanupCandidate) -> str:
    if candidate.correlation in _PRESENT_CORRELATIONS:
        return "Intune device still present"
    if candidate.correlation in _INCOMPLETE_CORRELATIONS:
        return "Intune evidence incomplete"
    return "No live Intune record"


def parse_graph_datetime(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _recently_contacted(value: str | None, *, now: datetime | None) -> bool:
    contacted = parse_graph_datetime(value)
    if contacted is None:
        return False
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current - contacted < timedelta(days=RECENT_CONTACT_DAYS)


def _group_managed(
    devices: tuple[LiveManagedDevice, ...],
    attr: str,
) -> dict[str, tuple[LiveManagedDevice, ...]]:
    buckets: dict[str, list[LiveManagedDevice]] = {}
    for device in devices:
        key = correlation_key(getattr(device, attr))
        if key is None:
            continue
        buckets.setdefault(key, []).append(device)
    return {key: tuple(rows) for key, rows in buckets.items()}


def build_managed_inventory_index(
    devices: tuple[LiveManagedDevice, ...] | None,
    *,
    complete: bool,
) -> ManagedInventoryIndex:
    rows = devices if complete and devices is not None else ()
    return ManagedInventoryIndex(
        by_id=_group_managed(rows, "id"),
        by_serial=_group_managed(rows, "serial_number"),
        by_entra=_group_managed(rows, "azure_ad_device_id"),
        complete=complete,
    )


def correlate_autopilot_device(
    device: LiveAutopilotDevice,
    index: ManagedInventoryIndex,
) -> AutopilotIntuneCorrelationResult:
    if not index.complete:
        return AutopilotIntuneCorrelationResult(
            kind=AutopilotIntuneCorrelation.INCOMPLETE,
            method=CORRELATION_METHOD_INCOMPLETE,
        )

    id_key = correlation_key(device.managed_device_id)
    serial_key = correlation_key(device.serial_number)
    entra_key = correlation_key(device.azure_ad_device_id)
    id_rows = index.by_id.get(id_key, ()) if id_key else ()
    serial_rows = index.by_serial.get(serial_key, ()) if serial_key else ()
    entra_rows = index.by_entra.get(entra_key, ()) if entra_key else ()

    if len(id_rows) > 1 or len(serial_rows) > 1 or len(entra_rows) > 1:
        return AutopilotIntuneCorrelationResult(
            kind=AutopilotIntuneCorrelation.AMBIGUOUS,
            method=CORRELATION_METHOD_AMBIGUOUS,
        )

    id_match = id_rows[0] if id_rows else None
    serial_match = serial_rows[0] if serial_rows else None
    entra_match = entra_rows[0] if entra_rows else None

    matched_ids: list[str] = []
    for row in (id_match, serial_match, entra_match):
        if row is None:
            continue
        key = row.id.casefold()
        if key not in matched_ids:
            matched_ids.append(key)
    if len(matched_ids) > 1:
        return AutopilotIntuneCorrelationResult(
            kind=AutopilotIntuneCorrelation.CONFLICT,
            method=CORRELATION_METHOD_CONFLICT,
        )

    if id_match is not None:
        return AutopilotIntuneCorrelationResult(
            kind=AutopilotIntuneCorrelation.PRESENT_ID,
            matched_managed_device_id=id_match.id,
            method=CORRELATION_METHOD_ID,
        )
    if serial_match is not None:
        return AutopilotIntuneCorrelationResult(
            kind=AutopilotIntuneCorrelation.PRESENT_SERIAL,
            matched_managed_device_id=serial_match.id,
            method=CORRELATION_METHOD_SERIAL,
        )
    if entra_match is not None:
        return AutopilotIntuneCorrelationResult(
            kind=AutopilotIntuneCorrelation.PRESENT_ENTRA_ID,
            matched_managed_device_id=entra_match.id,
            method=CORRELATION_METHOD_ENTRA,
        )
    return AutopilotIntuneCorrelationResult(kind=AutopilotIntuneCorrelation.ABSENT)


def build_autopilot_cleanup_candidates(
    devices: tuple[LiveAutopilotDevice, ...],
    managed: tuple[LiveManagedDevice, ...] | None,
    *,
    managed_inventory_complete: bool,
    now: datetime | None = None,
) -> tuple[AutopilotCleanupCandidate, ...]:
    index = build_managed_inventory_index(
        managed,
        complete=managed_inventory_complete,
    )
    return tuple(
        classify_autopilot_cleanup(
            device,
            correlate_autopilot_device(device, index),
            now=now,
        )
        for device in devices
    )

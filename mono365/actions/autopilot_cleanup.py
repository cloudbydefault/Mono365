"""Read-only Autopilot cleanup classification and frozen candidates."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from mono365.graph.devices import GraphDevices
from mono365.graph.errors import (
    GraphAuthError,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveAutopilotDevice

RECENT_CONTACT_DAYS = 30
MAX_CLEANUP_CORRELATION_WORKERS = 4
WARNING_RECENTLY_CONTACTED = "Recently contacted"
WARNING_USER_ASSIGNMENT = "User assignment still present"
WARNING_ENROLLMENT_ENROLLED = "Enrollment state: enrolled"
WARNING_GROUP_TAG_PRESENT = "Group tag present"


class AutopilotCleanupEligibility(str, Enum):
    ELIGIBLE = "eligible"
    BLOCKED_INTUNE_PRESENT = "blocked_intune_present"
    BLOCKED_MISSING_SERIAL = "blocked_missing_serial"
    BLOCKED_EVIDENCE_INCOMPLETE = "blocked_evidence_incomplete"


class AutopilotIntuneCorrelation(str, Enum):
    ABSENT = "absent"
    PRESENT = "present"
    INCOMPLETE = "incomplete"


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


def classify_autopilot_cleanup(
    device: LiveAutopilotDevice,
    correlation: AutopilotIntuneCorrelation,
    *,
    now: datetime | None = None,
) -> AutopilotCleanupCandidate:
    if correlation is AutopilotIntuneCorrelation.INCOMPLETE:
        eligibility = AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    elif correlation is AutopilotIntuneCorrelation.PRESENT:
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
    if candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT:
        return "Intune device still present"
    if candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE:
        return "Intune evidence incomplete"
    if candidate.managed_device_id:
        return "No live Intune record"
    return "No Intune link"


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


def correlate_autopilot_intune(
    devices_api: GraphDevices,
    managed_device_id: str | None,
) -> AutopilotIntuneCorrelation:
    if not (managed_device_id or "").strip():
        return AutopilotIntuneCorrelation.ABSENT
    try:
        devices_api.get_managed(managed_device_id.strip())
    except GraphNotFoundError:
        return AutopilotIntuneCorrelation.ABSENT
    except (
        GraphPermissionError,
        GraphNetworkError,
        GraphRequestError,
        GraphAuthError,
    ):
        return AutopilotIntuneCorrelation.INCOMPLETE
    except Exception:
        return AutopilotIntuneCorrelation.INCOMPLETE
    return AutopilotIntuneCorrelation.PRESENT


def build_autopilot_cleanup_candidates(
    devices_api: GraphDevices,
    devices: tuple[LiveAutopilotDevice, ...],
    *,
    now: datetime | None = None,
    max_workers: int = MAX_CLEANUP_CORRELATION_WORKERS,
) -> tuple[AutopilotCleanupCandidate, ...]:
    if not devices:
        return ()
    workers = max(1, min(max_workers, len(devices)))

    def _one(device: LiveAutopilotDevice) -> AutopilotCleanupCandidate:
        correlation = correlate_autopilot_intune(devices_api, device.managed_device_id)
        return classify_autopilot_cleanup(device, correlation, now=now)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return tuple(pool.map(_one, devices))


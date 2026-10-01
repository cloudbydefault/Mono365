"""Read-only Intune cleanup classification and frozen candidates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from mono365.actions.autopilot_cleanup import correlation_key, parse_graph_datetime
from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice

DEFAULT_STALE_DAYS = 90
RECENT_SYNC_DAYS = 90

PENDING_MANAGEMENT_STATES = frozenset(
    {
        "retirepending",
        "retireissued",
        "retirefailed",
        "wipepending",
        "wipeissued",
        "wipefailed",
        "deletepending",
    }
)
KNOWN_HEALTHY_MANAGEMENT_STATES = frozenset(
    {
        "managed",
        "unhealthy",
    }
)
ANDROID_WIPE_ENROLLMENT_TYPES = frozenset(
    {
        "androidenterprisededicateddevice",
        "androidenterprisefullymanaged",
        "androidenterprisecorporateownedworkprofile",
        "androidaospuserlessdeviceenrollment",
    }
)
ANDROID_RETIRE_ENROLLMENT_TYPES = frozenset(
    {
        "android",
        "androidforwork",
        "androidaospuserowneddeviceenrollment",
    }
)


class IntuneDeleteEffect(str, Enum):
    RETIRE = "retire"
    WIPE = "wipe"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


class IntuneCleanupEligibility(str, Enum):
    ELIGIBLE = "eligible"
    WARNING_RECENT = "warning_recent"
    BLOCKED_PENDING_ACTION = "blocked_pending_action"
    BLOCKED_UNKNOWN_EFFECT = "blocked_unknown_effect"
    BLOCKED_EVIDENCE_INCOMPLETE = "blocked_evidence_incomplete"
    BLOCKED_UNSUPPORTED_PLATFORM = "blocked_unsupported_platform"
    BLOCKED_MISSING_SERIAL = "blocked_missing_serial"


class AutopilotMatchEvidence(str, Enum):
    NONE = "none"
    REGISTERED = "registered"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class IntuneCleanupCandidate:
    managed_device_id: str
    device_name: str | None
    serial_number: str | None
    user_principal_name: str | None
    operating_system: str | None
    owner_type: str | None
    enrollment_type: str | None
    last_sync: str | None
    management_state: str | None
    azure_ad_device_id: str | None
    autopilot_id: str | None
    autopilot_inventory_complete: bool
    effect: IntuneDeleteEffect
    eligibility: IntuneCleanupEligibility
    warnings: tuple[str, ...]
    autopilot_match: AutopilotMatchEvidence = AutopilotMatchEvidence.NONE


def classify_intune_delete_effect(device: LiveManagedDevice) -> IntuneDeleteEffect:
    family = _os_family(device.operating_system)
    if family in {"windows", "ios", "macos"}:
        return IntuneDeleteEffect.RETIRE
    if family == "android":
        enrollment = (device.device_enrollment_type or "").strip().casefold()
        if enrollment in ANDROID_WIPE_ENROLLMENT_TYPES:
            return IntuneDeleteEffect.WIPE
        if enrollment in ANDROID_RETIRE_ENROLLMENT_TYPES:
            return IntuneDeleteEffect.RETIRE
        return IntuneDeleteEffect.UNKNOWN
    if family is None:
        return IntuneDeleteEffect.UNKNOWN
    return IntuneDeleteEffect.UNSUPPORTED


def classify_intune_cleanup(
    device: LiveManagedDevice,
    *,
    autopilot_id: str | None = None,
    autopilot_inventory_complete: bool = True,
    autopilot_match: AutopilotMatchEvidence | None = None,
    now: datetime | None = None,
) -> IntuneCleanupCandidate:
    effect = classify_intune_delete_effect(device)
    last_sync = parse_graph_datetime(device.last_sync)
    management = (device.management_state or "").strip().casefold()
    warnings: list[str] = []

    if management in PENDING_MANAGEMENT_STATES:
        eligibility = IntuneCleanupEligibility.BLOCKED_PENDING_ACTION
    elif last_sync is None:
        eligibility = IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    elif effect is IntuneDeleteEffect.UNSUPPORTED:
        eligibility = IntuneCleanupEligibility.BLOCKED_UNSUPPORTED_PLATFORM
    elif effect is IntuneDeleteEffect.UNKNOWN:
        eligibility = IntuneCleanupEligibility.BLOCKED_UNKNOWN_EFFECT
    elif management and management not in KNOWN_HEALTHY_MANAGEMENT_STATES:
        eligibility = IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    elif not management:
        eligibility = IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
    elif not (device.serial_number or "").strip():
        eligibility = IntuneCleanupEligibility.BLOCKED_MISSING_SERIAL
    elif _is_recent(last_sync, now=now, days=RECENT_SYNC_DAYS):
        eligibility = IntuneCleanupEligibility.WARNING_RECENT
        warnings.append("Recently active")
    else:
        eligibility = IntuneCleanupEligibility.ELIGIBLE

    if not autopilot_inventory_complete:
        match = AutopilotMatchEvidence.UNKNOWN
        matched_autopilot_id = None
    elif autopilot_match is not None:
        match = autopilot_match
        matched_autopilot_id = (
            autopilot_id if match is AutopilotMatchEvidence.REGISTERED else None
        )
    elif autopilot_id:
        match = AutopilotMatchEvidence.REGISTERED
        matched_autopilot_id = autopilot_id
    else:
        match = AutopilotMatchEvidence.NONE
        matched_autopilot_id = None

    return IntuneCleanupCandidate(
        managed_device_id=device.id,
        device_name=device.device_name,
        serial_number=device.serial_number,
        user_principal_name=device.user_principal_name,
        operating_system=device.operating_system,
        owner_type=device.owner_type,
        enrollment_type=device.device_enrollment_type,
        last_sync=device.last_sync,
        management_state=device.management_state,
        azure_ad_device_id=device.azure_ad_device_id,
        autopilot_id=matched_autopilot_id,
        autopilot_inventory_complete=autopilot_inventory_complete,
        effect=effect,
        eligibility=eligibility,
        warnings=tuple(warnings),
        autopilot_match=match,
    )


def intune_cleanup_status_label(candidate: IntuneCleanupCandidate) -> str:
    if (
        candidate.eligibility is IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE
        and parse_graph_datetime(candidate.last_sync) is None
    ):
        return "Last sync unknown"
    labels = {
        IntuneCleanupEligibility.ELIGIBLE: "Eligible",
        IntuneCleanupEligibility.WARNING_RECENT: "Recently active — not eligible",
        IntuneCleanupEligibility.BLOCKED_PENDING_ACTION: "Pending retire/wipe/delete",
        IntuneCleanupEligibility.BLOCKED_UNKNOWN_EFFECT: "Unknown — blocked",
        IntuneCleanupEligibility.BLOCKED_EVIDENCE_INCOMPLETE: "Evidence incomplete",
        IntuneCleanupEligibility.BLOCKED_UNSUPPORTED_PLATFORM: "Unsupported platform",
        IntuneCleanupEligibility.BLOCKED_MISSING_SERIAL: "Serial unavailable — deletion blocked",
    }
    return labels[candidate.eligibility]


def intune_effect_label(effect: IntuneDeleteEffect) -> str:
    if effect is IntuneDeleteEffect.RETIRE:
        return "Retire"
    if effect is IntuneDeleteEffect.WIPE:
        return "Wipe"
    if effect is IntuneDeleteEffect.UNKNOWN:
        return "Unknown — blocked"
    return "Unsupported"


def last_sync_age_days(value: str | None, *, now: datetime | None = None) -> int | None:
    parsed = parse_graph_datetime(value)
    if parsed is None:
        return None
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    delta = current - parsed
    if delta.total_seconds() < 0:
        return 0
    return delta.days


def matches_stale_filter(
    candidate: IntuneCleanupCandidate,
    *,
    stale_days: int,
    show_all: bool,
    now: datetime | None = None,
) -> bool:
    if show_all:
        return True
    age = last_sync_age_days(candidate.last_sync, now=now)
    if age is None:
        return False
    return age >= stale_days


def autopilot_match_label(candidate: IntuneCleanupCandidate) -> str:
    if (
        not candidate.autopilot_inventory_complete
        or candidate.autopilot_match is AutopilotMatchEvidence.UNKNOWN
    ):
        return "Autopilot unknown"
    if candidate.autopilot_match is AutopilotMatchEvidence.AMBIGUOUS:
        return "Autopilot correlation ambiguous"
    if (
        candidate.autopilot_match is AutopilotMatchEvidence.REGISTERED
        or candidate.autopilot_id
    ):
        return "Autopilot registered"
    return "No Autopilot match"


def _group_autopilot(
    devices: tuple[LiveAutopilotDevice, ...],
    attr: str,
) -> dict[str, tuple[LiveAutopilotDevice, ...]]:
    buckets: dict[str, list[LiveAutopilotDevice]] = {}
    for device in devices:
        key = correlation_key(getattr(device, attr))
        if key is None:
            continue
        buckets.setdefault(key, []).append(device)
    return {key: tuple(rows) for key, rows in buckets.items()}


@dataclass(frozen=True, slots=True)
class AutopilotInventoryIndex:
    by_managed_id: dict[str, tuple[LiveAutopilotDevice, ...]]
    by_serial: dict[str, tuple[LiveAutopilotDevice, ...]]
    by_entra: dict[str, tuple[LiveAutopilotDevice, ...]]
    complete: bool


def build_autopilot_inventory_index(
    devices: tuple[LiveAutopilotDevice, ...] | None,
    *,
    complete: bool,
) -> AutopilotInventoryIndex:
    rows = devices if complete and devices is not None else ()
    return AutopilotInventoryIndex(
        by_managed_id=_group_autopilot(rows, "managed_device_id"),
        by_serial=_group_autopilot(rows, "serial_number"),
        by_entra=_group_autopilot(rows, "azure_ad_device_id"),
        complete=complete,
    )


def correlate_managed_to_autopilot(
    device: LiveManagedDevice,
    index: AutopilotInventoryIndex,
) -> tuple[str | None, AutopilotMatchEvidence]:
    if not index.complete:
        return None, AutopilotMatchEvidence.UNKNOWN
    id_key = correlation_key(device.id)
    serial_key = correlation_key(device.serial_number)
    entra_key = correlation_key(device.azure_ad_device_id)
    id_rows = index.by_managed_id.get(id_key, ()) if id_key else ()
    serial_rows = index.by_serial.get(serial_key, ()) if serial_key else ()
    entra_rows = index.by_entra.get(entra_key, ()) if entra_key else ()
    if len(id_rows) > 1 or len(serial_rows) > 1 or len(entra_rows) > 1:
        return None, AutopilotMatchEvidence.AMBIGUOUS
    matched_ids: list[str] = []
    for row in (
        id_rows[0] if id_rows else None,
        serial_rows[0] if serial_rows else None,
        entra_rows[0] if entra_rows else None,
    ):
        if row is None:
            continue
        key = row.id.casefold()
        if key not in matched_ids:
            matched_ids.append(key)
    if len(matched_ids) > 1:
        return None, AutopilotMatchEvidence.AMBIGUOUS
    if len(matched_ids) == 1:
        winner = (id_rows or serial_rows or entra_rows)[0]
        return winner.id, AutopilotMatchEvidence.REGISTERED
    return None, AutopilotMatchEvidence.NONE


def build_intune_cleanup_candidates(
    managed: tuple[LiveManagedDevice, ...],
    autopilot: tuple[LiveAutopilotDevice, ...] | None,
    *,
    autopilot_inventory_complete: bool,
    now: datetime | None = None,
) -> tuple[IntuneCleanupCandidate, ...]:
    index = build_autopilot_inventory_index(
        autopilot,
        complete=autopilot_inventory_complete,
    )
    candidates: list[IntuneCleanupCandidate] = []
    for device in managed:
        autopilot_id, match = correlate_managed_to_autopilot(device, index)
        candidates.append(
            classify_intune_cleanup(
                device,
                autopilot_id=autopilot_id,
                autopilot_inventory_complete=autopilot_inventory_complete,
                autopilot_match=match,
                now=now,
            )
        )
    return tuple(candidates)


def _is_recent(parsed: datetime, *, now: datetime | None, days: int) -> bool:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current - parsed < timedelta(days=days)


def os_family(operating_system: str | None) -> str | None:
    return _os_family(operating_system)


def _os_family(operating_system: str | None) -> str | None:
    text = (operating_system or "").strip().casefold()
    if not text:
        return None
    if text.startswith("win"):
        return "windows"
    if text in {"ios", "ipados"} or text.startswith("ios") or text.startswith("ipad"):
        return "ios"
    if "mac" in text:
        return "macos"
    if "android" in text:
        return "android"
    return "other"

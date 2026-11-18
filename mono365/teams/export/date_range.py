"""Export date range calculation (aligned with Export-TeamsChats semantics)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from mono365.teams.export.constants import (
    DEFAULT_ROLLING_DAYS,
    MODIFIED_LOWER_BOUND_SLACK,
    ROLLING_DAY_PRESETS,
)
from mono365.teams.export.errors import TeamsExportError
from mono365.teams.export.models import (
    ExportDateRangeKind,
    FrozenExportWindow,
    TeamsExportDateSpec,
)

_EPOCH_LOWER = datetime(1970, 1, 1, tzinfo=timezone.utc)


def preset_days_for_kind(kind: ExportDateRangeKind) -> int | None:
    mapping = {
        ExportDateRangeKind.LAST_7: 7,
        ExportDateRangeKind.LAST_15: 15,
        ExportDateRangeKind.LAST_30: DEFAULT_ROLLING_DAYS,
        ExportDateRangeKind.LAST_90: 90,
        ExportDateRangeKind.LAST_180: 180,
        ExportDateRangeKind.LAST_365: 365,
    }
    return mapping.get(kind)


def freeze_export_window(
    date_spec: TeamsExportDateSpec,
    *,
    frozen_at: datetime | None = None,
    local_tz: str | ZoneInfo = "UTC",
) -> FrozenExportWindow:
    """Compute UTC createdDateTime bounds and Graph lastModified lower bound."""

    if isinstance(local_tz, str):
        tz = ZoneInfo(local_tz)
    else:
        tz = local_tz

    if frozen_at is None:
        frozen_at = datetime.now(timezone.utc)
    elif frozen_at.tzinfo is None:
        frozen_at = frozen_at.replace(tzinfo=timezone.utc)
    else:
        frozen_at = frozen_at.astimezone(timezone.utc)

    kind = date_spec.kind
    created_start: datetime | None
    created_end_exclusive: datetime | None

    if kind is ExportDateRangeKind.ALL:
        created_start = None
        created_end_exclusive = None
        graph_lower = _EPOCH_LOWER
    elif kind is ExportDateRangeKind.CUSTOM_DATES:
        if date_spec.custom_start is None or date_spec.custom_end is None:
            raise TeamsExportError(
                "Custom start and end dates are required for custom date range.",
                code="invalid_date_spec",
            )
        if date_spec.custom_end < date_spec.custom_start:
            raise TeamsExportError(
                "Custom end date must not be before start date.",
                code="invalid_date_spec",
            )
        created_start = _local_date_start_utc(date_spec.custom_start, tz)
        created_end_exclusive = _local_date_start_utc(
            date_spec.custom_end + timedelta(days=1), tz
        )
        graph_lower = _conservative_modified_lower(created_start)
    elif kind is ExportDateRangeKind.CUSTOM_DAYS:
        days = date_spec.custom_day_count
        if days is None:
            raise TeamsExportError(
                "Custom day count is required.",
                code="invalid_date_spec",
            )
        validate_custom_day_count(days)
        created_end_exclusive = frozen_at
        created_start = frozen_at - timedelta(days=days)
        graph_lower = _conservative_modified_lower(created_start)
    else:
        days = preset_days_for_kind(kind)
        if days is None:
            raise TeamsExportError(
                f"Unsupported date range kind: {kind.value}",
                code="invalid_date_spec",
            )
        created_end_exclusive = frozen_at
        created_start = frozen_at - timedelta(days=days)
        graph_lower = _conservative_modified_lower(created_start)

    return FrozenExportWindow(
        frozen_at_utc=frozen_at,
        created_start_utc=created_start,
        created_end_exclusive_utc=created_end_exclusive,
        graph_last_modified_lower_utc=graph_lower,
        local_timezone=getattr(tz, "key", str(tz)),
    )


def message_created_in_window(
    created: datetime | None,
    window: FrozenExportWindow,
) -> bool:
    if created is None:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    else:
        created = created.astimezone(timezone.utc)
    start = window.created_start_utc
    end = window.created_end_exclusive_utc
    if start is not None and created < start:
        return False
    if end is not None and created >= end:
        return False
    return True


def graph_filter_last_modified_lower(window: FrozenExportWindow) -> str | None:
    if window.graph_last_modified_lower_utc <= _EPOCH_LOWER:
        return None
    stamp = window.graph_last_modified_lower_utc.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return f"lastModifiedDateTime gt {stamp}"


def _local_date_start_utc(day: date, tz: ZoneInfo) -> datetime:
    local_midnight = datetime(day.year, day.month, day.day, tzinfo=tz)
    return local_midnight.astimezone(timezone.utc)


def _conservative_modified_lower(created_start: datetime) -> datetime:
    if created_start.tzinfo is None:
        created_start = created_start.replace(tzinfo=timezone.utc)
    return created_start.astimezone(timezone.utc) - MODIFIED_LOWER_BOUND_SLACK


def validate_custom_day_count(days: int) -> None:
    if days < 1 or days > 36500:
        raise TeamsExportError(
            "Custom day count must be between 1 and 36500.",
            code="invalid_date_spec",
        )
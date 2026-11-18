"""Resolve operator local timezone for calendar-bound exports."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from mono365.teams.export.errors import TeamsExportError

try:
    import tzdata  # noqa: F401 — packaged IANA zones on Windows
except ImportError:
    tzdata = None  # type: ignore[assignment]


def resolve_operator_timezone(
    explicit: str | None = None,
    *,
    require_for_calendar: bool = False,
) -> ZoneInfo:
    """Resolve IANA timezone; never silently fall back to UTC."""

    if explicit and explicit.strip():
        name = explicit.strip()
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError as error:
            raise TeamsExportError(
                f"Unknown timezone {name!r}.",
                code="invalid_timezone",
            ) from error

    resolved = _system_iana_timezone()
    if resolved is not None:
        return resolved

    if require_for_calendar:
        raise TeamsExportError(
            "Local timezone could not be determined. Select an explicit IANA timezone "
            "for calendar-date exports.",
            code="unknown_local_timezone",
        )
    raise TeamsExportError(
        "Local timezone could not be determined. Set an explicit IANA timezone.",
        code="unknown_local_timezone",
    )


def suggest_operator_timezones() -> tuple[str, ...]:
    preferred = ("Europe/Paris", "America/Toronto", "UTC")
    known = available_timezones()
    items = [zone for zone in preferred if zone in known]
    return tuple(items)


def _system_iana_timezone() -> ZoneInfo | None:
    local = datetime.now().astimezone().tzinfo
    if isinstance(local, ZoneInfo):
        return local
    key = getattr(local, "key", None)
    if isinstance(key, str) and key and key in available_timezones():
        try:
            return ZoneInfo(key)
        except ZoneInfoNotFoundError:
            pass
    qt_name = _qt_system_timezone_id()
    if qt_name and qt_name in available_timezones():
        try:
            return ZoneInfo(qt_name)
        except ZoneInfoNotFoundError:
            return None
    return None


def _qt_system_timezone_id() -> str | None:
    try:
        from PyQt6.QtCore import QTimeZone

        raw = QTimeZone.systemTimeZoneId()
        if raw:
            text = bytes(raw).decode("utf-8", errors="ignore").strip()
            return text or None
    except Exception:
        return None
    return None
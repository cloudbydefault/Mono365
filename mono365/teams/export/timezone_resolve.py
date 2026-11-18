"""Resolve operator local timezone for calendar-bound exports."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mono365.teams.export.errors import TeamsExportError


def resolve_operator_timezone(explicit: str | None = None) -> ZoneInfo:
    """Pick explicit IANA zone, system local zone, or UTC (with tzdata on Windows)."""

    if explicit and explicit.strip():
        name = explicit.strip()
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError as error:
            raise TeamsExportError(
                f"Unknown timezone {name!r}.",
                code="invalid_timezone",
            ) from error

    local = datetime.now().astimezone().tzinfo
    if isinstance(local, ZoneInfo):
        return local
    key = getattr(local, "key", None)
    if isinstance(key, str) and key:
        try:
            return ZoneInfo(key)
        except ZoneInfoNotFoundError:
            pass
    return ZoneInfo("UTC")
"""Diffasaurus-compatible report filename parsing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


_SNAPSHOT_FILENAME = re.compile(
    r"^(?P<family>.+)_(?P<date>\d{8})[-_](?P<time>\d{6})\.csv$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ParsedReportFilename:
    """Family and capture time derived from a compatible snapshot filename."""

    family: str
    captured_at: datetime


def parse_report_filename(path: str | Path) -> ParsedReportFilename:
    """Parse a report family and local capture timestamp from its filename."""

    filename = Path(path).name
    match = _SNAPSHOT_FILENAME.fullmatch(filename)
    if match is None:
        raise ValueError(f"Unsupported report snapshot filename: {filename}")

    family = match.group("family")
    if not family.strip("_"):
        raise ValueError(f"Report family is missing from filename: {filename}")

    timestamp = f"{match.group('date')}{match.group('time')}"
    try:
        captured_at = datetime.strptime(timestamp, "%Y%m%d%H%M%S")
    except ValueError as error:
        raise ValueError(f"Invalid report snapshot timestamp: {filename}") from error

    return ParsedReportFilename(family=family, captured_at=captured_at)

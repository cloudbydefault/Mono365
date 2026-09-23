"""Boundary for future report snapshot discovery."""

from __future__ import annotations

from typing import Protocol

from mono365.reports.models import ReportSnapshot


class ReportSource(Protocol):
    """Supplies the latest compatible snapshot for each report family."""

    def latest_snapshots(self) -> tuple[ReportSnapshot, ...]:
        """Return at most one, latest snapshot per report family."""

        ...

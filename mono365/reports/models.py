"""Typed metadata for report snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ReportSnapshot:
    """Metadata only; snapshot rows are deliberately not loaded in v0.1."""

    path: Path
    family: str
    captured_at: datetime
    row_count: int | None = None
    headers: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not self.family.strip():
            raise ValueError("Report family must not be empty")
        if self.row_count is not None and self.row_count < 0:
            raise ValueError("Report row count must not be negative")

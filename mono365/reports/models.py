"""Typed metadata for report snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ReportSnapshot:
    """Metadata only; snapshot rows are deliberately not loaded."""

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


class ReportSourceState(str, Enum):
    """Availability of the configured filesystem source."""

    NOT_CONFIGURED = "not_configured"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class FreshnessState(str, Enum):
    """Age of snapshot context, never the freshness of live tenant state."""

    NO_DATA = "no_data"
    FRESH = "fresh"
    AGING = "aging"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class FreshnessPolicy:
    """Central age thresholds for locally timestamped report artifacts."""

    fresh_through: timedelta = timedelta(hours=24)
    aging_through: timedelta = timedelta(hours=72)

    def classify(
        self,
        captured_at: datetime | None,
        *,
        now: datetime,
    ) -> FreshnessState:
        if captured_at is None:
            return FreshnessState.NO_DATA

        age = _as_local_wall_time(now) - _as_local_wall_time(captured_at)
        if age <= self.fresh_through:
            return FreshnessState.FRESH
        if age <= self.aging_through:
            return FreshnessState.AGING
        return FreshnessState.STALE


@dataclass(frozen=True, slots=True)
class CurrentSnapshotCatalog:
    """One current snapshot per raw report family plus scan diagnostics."""

    source_directory: Path | None
    source_label: str
    source_state: ReportSourceState
    snapshots: tuple[ReportSnapshot, ...]
    total_compatible_snapshots: int
    skipped_file_count: int
    scanned_at: datetime
    warnings: tuple[str, ...] = ()
    skipped_artifacts: tuple[str, ...] = ()

    @property
    def family_count(self) -> int:
        return len(self.snapshots)

    @property
    def newest_snapshot_timestamp(self) -> datetime | None:
        return max(
            (snapshot.captured_at for snapshot in self.snapshots),
            default=None,
        )

    @property
    def oldest_current_snapshot_timestamp(self) -> datetime | None:
        return min(
            (snapshot.captured_at for snapshot in self.snapshots),
            default=None,
        )

    def snapshot_for(self, family: str) -> ReportSnapshot | None:
        return next(
            (snapshot for snapshot in self.snapshots if snapshot.family == family),
            None,
        )

    def freshness(
        self,
        *,
        now: datetime | None = None,
        policy: FreshnessPolicy | None = None,
    ) -> FreshnessState:
        reference = now or datetime.now().astimezone().replace(tzinfo=None)
        return (policy or FreshnessPolicy()).classify(
            self.newest_snapshot_timestamp,
            now=reference,
        )


def _as_local_wall_time(value: datetime) -> datetime:
    """Return local wall time because filenames contain no timezone offset."""

    if value.tzinfo is None:
        return value
    return value.astimezone().replace(tzinfo=None)

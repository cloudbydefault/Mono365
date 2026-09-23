"""Read-only filesystem discovery for current report snapshots."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Protocol

from mono365.reports.configuration import ResolvedReportSource
from mono365.reports.family import parse_report_filename
from mono365.reports.models import (
    CurrentSnapshotCatalog,
    ReportSnapshot,
    ReportSourceState,
)


class ReportSource(Protocol):
    """Supplies the latest compatible snapshot for each report family."""

    def scan(self) -> CurrentSnapshotCatalog:
        """Scan metadata and return at most one snapshot per family."""

        ...


class FilesystemReportSource:
    """Discover top-level snapshots using filenames only."""

    def __init__(
        self,
        resolved: ResolvedReportSource,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._resolved = resolved
        self._clock = clock or _local_now

    def scan(self) -> CurrentSnapshotCatalog:
        scanned_at = self._clock()
        directory = self._resolved.directory
        if (
            self._resolved.state is not ReportSourceState.AVAILABLE
            or directory is None
        ):
            return CurrentSnapshotCatalog(
                source_directory=directory,
                source_label=self._resolved.label,
                source_state=self._resolved.state,
                snapshots=(),
                total_compatible_snapshots=0,
                skipped_file_count=0,
                scanned_at=scanned_at,
                warnings=(self._resolved.detail,),
            )

        latest: dict[str, ReportSnapshot] = {}
        compatible_count = 0
        skipped: list[str] = []
        warnings: list[str] = []

        try:
            with os.scandir(directory) as entries:
                ordered_entries = sorted(entries, key=lambda item: (item.name.casefold(), item.name))
        except OSError as error:
            return self._unavailable_catalog(
                directory,
                scanned_at,
                f"Could not scan report source: {error}",
            )

        for entry in ordered_entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    continue
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    skipped.append(entry.name)
                    continue
            except OSError as error:
                skipped.append(entry.name)
                warnings.append(f"Could not inspect {entry.name}: {error}")
                continue

            try:
                parsed = parse_report_filename(entry.name)
            except ValueError:
                skipped.append(entry.name)
                continue

            compatible_count += 1
            candidate = ReportSnapshot(
                path=directory / entry.name,
                family=parsed.family,
                captured_at=parsed.captured_at,
            )
            current = latest.get(parsed.family)
            if current is None or candidate.captured_at > current.captured_at:
                latest[parsed.family] = candidate
            # Equal timestamps retain the lexicographically first filename
            # because entries are sorted before selection.

        snapshots = tuple(
            sorted(
                latest.values(),
                key=lambda snapshot: (snapshot.family.casefold(), snapshot.family),
            )
        )
        return CurrentSnapshotCatalog(
            source_directory=directory,
            source_label=self._resolved.label,
            source_state=ReportSourceState.AVAILABLE,
            snapshots=snapshots,
            total_compatible_snapshots=compatible_count,
            skipped_file_count=len(skipped),
            scanned_at=scanned_at,
            warnings=tuple(warnings),
            skipped_artifacts=tuple(skipped),
        )

    def _unavailable_catalog(
        self,
        directory: Path,
        scanned_at: datetime,
        message: str,
    ) -> CurrentSnapshotCatalog:
        return CurrentSnapshotCatalog(
            source_directory=directory,
            source_label=self._resolved.label,
            source_state=ReportSourceState.UNAVAILABLE,
            snapshots=(),
            total_compatible_snapshots=0,
            skipped_file_count=0,
            scanned_at=scanned_at,
            warnings=(message,),
        )


def _local_now() -> datetime:
    return datetime.now().astimezone().replace(tzinfo=None)

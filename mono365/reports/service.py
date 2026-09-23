"""Application-facing state service for the current snapshot catalog."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings
from mono365.reports.configuration import resolve_report_source
from mono365.reports.models import CurrentSnapshotCatalog
from mono365.reports.source import FilesystemReportSource


class CurrentSnapshotService:
    """Own report-source settings and the latest immutable catalog."""

    def __init__(
        self,
        paths: AppPaths,
        settings: AppSettings,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._paths = paths
        self._settings = settings
        self._clock = clock
        self._catalog: CurrentSnapshotCatalog | None = None

    @property
    def settings(self) -> AppSettings:
        return self._settings

    @property
    def catalog(self) -> CurrentSnapshotCatalog | None:
        return self._catalog

    def update_settings(self, settings: AppSettings) -> None:
        self._settings = settings

    def scan(self, settings: AppSettings) -> CurrentSnapshotCatalog:
        """Scan a specific configuration without changing active settings."""

        resolved = resolve_report_source(settings, self._paths)
        source = FilesystemReportSource(resolved, clock=self._clock)
        return source.scan()

    def apply_catalog(self, catalog: CurrentSnapshotCatalog) -> None:
        self._catalog = catalog

    def refresh(self) -> CurrentSnapshotCatalog:
        catalog = self.scan(self._settings)
        self._catalog = catalog
        return catalog

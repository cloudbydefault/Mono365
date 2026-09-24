"""Lazy current-table loading, caching, and repository construction."""

from __future__ import annotations

from threading import RLock

from mono365.current_data.devices import CurrentDeviceRepository
from mono365.current_data.families import (
    DEVICE_FAMILIES,
    USER_ACTIVITY,
    USER_PROPERTIES,
)
from mono365.current_data.models import CurrentSearchResult
from mono365.current_data.users import CurrentUserRepository
from mono365.reports.models import CurrentSnapshotCatalog, ReportSnapshot
from mono365.reports.reader import CurrentSnapshotReader
from mono365.reports.table import (
    CurrentReportTable,
    CurrentReportUnavailableError,
)


class CurrentDataService:
    """Serve only catalog-selected current snapshots and invalidate by identity."""

    def __init__(
        self,
        catalog: CurrentSnapshotCatalog | None = None,
        *,
        reader: CurrentSnapshotReader | None = None,
    ) -> None:
        self._catalog = catalog
        self._reader = reader or CurrentSnapshotReader()
        self._tables: dict[str, CurrentReportTable] = {}
        self._users: CurrentUserRepository | None = None
        self._devices: CurrentDeviceRepository | None = None
        self._lock = RLock()

    @property
    def catalog(self) -> CurrentSnapshotCatalog | None:
        return self._catalog

    def update_catalog(self, catalog: CurrentSnapshotCatalog) -> frozenset[str]:
        """Update current metadata and invalidate only changed family caches."""

        with self._lock:
            old = _snapshot_map(self._catalog)
            new = _snapshot_map(catalog)
            changed = {
                family
                for family in old.keys() | new.keys()
                if _snapshot_key(old.get(family)) != _snapshot_key(new.get(family))
            }
            for family in changed:
                self._tables.pop(family, None)
            if changed.intersection((USER_PROPERTIES, USER_ACTIVITY)):
                self._users = None
            if changed.intersection(DEVICE_FAMILIES):
                self._devices = None
            self._catalog = catalog
            return frozenset(changed)

    def load_family(self, family: str) -> CurrentReportTable:
        with self._lock:
            cached = self._tables.get(family)
            if cached is not None:
                return cached
            snapshot = self._snapshot_for(family)
        table = self._reader.read(snapshot)
        with self._lock:
            current = self._snapshot_for(family)
            if _snapshot_key(current) != _snapshot_key(snapshot):
                raise CurrentReportUnavailableError(
                    f"Current snapshot changed while loading {family}; retry"
                )
            existing = self._tables.get(family)
            if existing is not None:
                return existing
            self._tables[family] = table
            return table

    def users(self) -> CurrentUserRepository:
        with self._lock:
            cached = self._users
        if cached is not None:
            return cached
        table = self.load_family(USER_PROPERTIES)
        enrichments: list[CurrentReportTable] = []
        try:
            enrichments.append(self.load_family(USER_ACTIVITY))
        except CurrentReportUnavailableError:
            pass
        repository = CurrentUserRepository(table, tuple(enrichments))
        with self._lock:
            if _snapshot_key(self._snapshot_for(USER_PROPERTIES)) != _snapshot_key(
                table.snapshot
            ):
                raise CurrentReportUnavailableError(
                    "Current user snapshot changed while indexing; retry"
                )
            for enrichment in enrichments:
                current = self._snapshot_for_optional(enrichment.family)
                if _snapshot_key(current) != _snapshot_key(enrichment.snapshot):
                    raise CurrentReportUnavailableError(
                        "Current user enrichment changed while indexing; retry"
                    )
            if self._users is None:
                self._users = repository
            return self._users

    def devices(self) -> CurrentDeviceRepository:
        with self._lock:
            cached = self._devices
        if cached is not None:
            return cached
        tables: list[CurrentReportTable] = []
        for family in DEVICE_FAMILIES:
            try:
                tables.append(self.load_family(family))
            except CurrentReportUnavailableError:
                continue
        repository = CurrentDeviceRepository(tuple(tables))
        with self._lock:
            current_keys = {
                family: _snapshot_key(self._snapshot_for_optional(family))
                for family in DEVICE_FAMILIES
            }
            loaded_keys = {
                table.family: _snapshot_key(table.snapshot)
                for table in tables
            }
            if any(
                loaded_keys.get(family) != key
                for family, key in current_keys.items()
            ):
                raise CurrentReportUnavailableError(
                    "Current device snapshots changed while indexing; retry"
                )
            if self._devices is None:
                self._devices = repository
            return self._devices

    def search(self, query: str, *, limit: int = 50) -> tuple[CurrentSearchResult, ...]:
        results: list[CurrentSearchResult] = []
        try:
            for user in self.users().search(query, limit=limit):
                results.append(
                    CurrentSearchResult(
                        kind="User",
                        label=user.label,
                        primary_identifier=user.primary_identifier,
                        secondary_text=user.department or user.user_type or "",
                        entity=user,
                    )
                )
        except CurrentReportUnavailableError:
            pass
        for device in self.devices().search(query, limit=limit):
            results.append(
                CurrentSearchResult(
                    kind="Device",
                    label=device.label,
                    primary_identifier=device.primary_identifier,
                    secondary_text=device.associated_upn or device.platform or "",
                    entity=device,
                )
            )
        return tuple(results[:limit])

    def _snapshot_for(self, family: str) -> ReportSnapshot:
        catalog = self._catalog
        snapshot = catalog.snapshot_for(family) if catalog is not None else None
        if snapshot is None:
            raise CurrentReportUnavailableError(
                f"No current snapshot is available for {family}"
            )
        return snapshot

    def _snapshot_for_optional(self, family: str) -> ReportSnapshot | None:
        catalog = self._catalog
        return catalog.snapshot_for(family) if catalog is not None else None


def _snapshot_map(
    catalog: CurrentSnapshotCatalog | None,
) -> dict[str, ReportSnapshot]:
    if catalog is None:
        return {}
    return {snapshot.family: snapshot for snapshot in catalog.snapshots}


def _snapshot_key(snapshot: ReportSnapshot | None) -> tuple[object, ...] | None:
    if snapshot is None:
        return None
    return (snapshot.path, snapshot.captured_at)

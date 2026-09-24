"""Current snapshot device inventory and search repository."""

from __future__ import annotations

from types import MappingProxyType

from mono365.current_data import adapters
from mono365.current_data.models import DeviceSummary, SnapshotProvenance
from mono365.reports.table import CurrentReportRow, CurrentReportTable


class CurrentDeviceRepository:
    """Normalized devices across available current device families."""

    def __init__(self, tables: tuple[CurrentReportTable, ...]) -> None:
        candidates = tuple(
            _adapt_device(table, row)
            for table in tables
            for row in table.rows
        )
        self._devices = _merge_cross_family_devices(candidates)
        self._by_identifier: dict[str, DeviceSummary] = {}
        self._duplicates: set[str] = set()
        self._search_text: dict[int, str] = {}

        for device in self._devices:
            for identifier in (
                device.serial_number,
                device.intune_device_id,
                device.entra_device_id,
                device.autopilot_object_id,
            ):
                normalized = adapters.normalize_identifier(identifier)
                if normalized:
                    _index_unique(
                        self._by_identifier,
                        normalized,
                        device,
                        self._duplicates,
                    )
            self._search_text[id(device)] = " ".join(
                value.casefold()
                for value in (
                    device.device_name,
                    device.serial_number,
                    device.intune_device_id,
                    device.entra_device_id,
                    device.autopilot_object_id,
                    device.associated_upn,
                    device.platform,
                    device.operating_system,
                )
                if value
            )

    @property
    def devices(self) -> tuple[DeviceSummary, ...]:
        return self._devices

    @property
    def duplicate_identifiers(self) -> frozenset[str]:
        return frozenset(self._duplicates)

    def by_identifier(self, identifier: str) -> DeviceSummary | None:
        return self._by_identifier.get(identifier.strip().casefold())

    def search(
        self,
        query: str,
        *,
        limit: int | None = None,
    ) -> tuple[DeviceSummary, ...]:
        terms = tuple(part.casefold() for part in query.split() if part)
        if not terms:
            result = self._devices
        else:
            result = tuple(
                device
                for device in self._devices
                if all(term in self._search_text[id(device)] for term in terms)
            )
        return result[:limit] if limit is not None else result


def _adapt_device(
    table: CurrentReportTable,
    row: CurrentReportRow,
) -> DeviceSummary:
    values = row.values
    return DeviceSummary(
        device_name=adapters.value(values, adapters.DEVICE_NAME),
        serial_number=adapters.value(values, adapters.DEVICE_SERIAL),
        intune_device_id=adapters.value(values, adapters.DEVICE_INTUNE_ID),
        entra_device_id=adapters.value(values, adapters.DEVICE_ENTRA_ID),
        autopilot_object_id=adapters.value(values, adapters.DEVICE_AUTOPILOT_ID),
        associated_upn=adapters.value(values, adapters.DEVICE_UPN),
        platform=adapters.value(values, adapters.DEVICE_PLATFORM),
        operating_system=adapters.value(values, adapters.DEVICE_OS),
        compliance=adapters.value(values, adapters.DEVICE_COMPLIANCE),
        ownership=adapters.value(values, adapters.DEVICE_OWNERSHIP),
        last_sync=adapters.value(values, adapters.DEVICE_LAST_SYNC),
        provenance=SnapshotProvenance(
            family=table.family,
            snapshot_path=table.snapshot.path,
            captured_at=table.snapshot.captured_at,
            source_row=row.number,
        ),
        raw_values=values,
    )


def _index_unique(
    index: dict[str, DeviceSummary],
    key: str,
    device: DeviceSummary,
    duplicates: set[str],
) -> None:
    existing = index.get(key)
    if existing is device:
        return
    if existing is not None:
        duplicates.add(key)
        index.pop(key, None)
    elif key not in duplicates:
        index[key] = device


def _merge_cross_family_devices(
    candidates: tuple[DeviceSummary, ...],
) -> tuple[DeviceSummary, ...]:
    """Merge only unambiguous identifiers across different current families."""

    devices: list[DeviceSummary] = []
    key_to_indexes: dict[str, set[int]] = {}
    for candidate in candidates:
        keys = _device_keys(candidate)
        matching = {
            index
            for key in keys
            for index in key_to_indexes.get(key, set())
            if devices[index].provenance.family != candidate.provenance.family
        }
        if len(matching) == 1:
            index = matching.pop()
            existing = devices[index]
            if not _identity_conflict(existing, candidate):
                devices[index] = _merge_device(existing, candidate)
                for key in _device_keys(devices[index]):
                    key_to_indexes.setdefault(key, set()).add(index)
                continue

        index = len(devices)
        devices.append(candidate)
        for key in keys:
            key_to_indexes.setdefault(key, set()).add(index)
    return tuple(devices)


def _identity_conflict(left: DeviceSummary, right: DeviceSummary) -> bool:
    """True when both records populate the same identity field with different values."""

    for left_value, right_value in (
        (left.intune_device_id, right.intune_device_id),
        (left.entra_device_id, right.entra_device_id),
        (left.autopilot_object_id, right.autopilot_object_id),
        (left.serial_number, right.serial_number),
    ):
        normalized_left = adapters.normalize_identifier(left_value)
        normalized_right = adapters.normalize_identifier(right_value)
        if (
            normalized_left is not None
            and normalized_right is not None
            and normalized_left != normalized_right
        ):
            return True
    return False


def _device_keys(device: DeviceSummary) -> tuple[str, ...]:
    return tuple(
        normalized
        for value in (
            device.intune_device_id,
            device.autopilot_object_id,
            device.entra_device_id,
            device.serial_number,
        )
        if (normalized := adapters.normalize_identifier(value)) is not None
    )


def _merge_device(
    primary: DeviceSummary,
    enrichment: DeviceSummary,
) -> DeviceSummary:
    raw = dict(enrichment.raw_values)
    raw.update(primary.raw_values)
    return DeviceSummary(
        device_name=primary.device_name or enrichment.device_name,
        serial_number=primary.serial_number or enrichment.serial_number,
        intune_device_id=primary.intune_device_id or enrichment.intune_device_id,
        entra_device_id=primary.entra_device_id or enrichment.entra_device_id,
        autopilot_object_id=(
            primary.autopilot_object_id or enrichment.autopilot_object_id
        ),
        associated_upn=primary.associated_upn or enrichment.associated_upn,
        platform=primary.platform or enrichment.platform,
        operating_system=primary.operating_system or enrichment.operating_system,
        compliance=primary.compliance or enrichment.compliance,
        ownership=primary.ownership or enrichment.ownership,
        last_sync=primary.last_sync or enrichment.last_sync,
        provenance=primary.provenance,
        raw_values=MappingProxyType(raw),
    )

from datetime import datetime
from pathlib import Path

from mono365.current_data.service import CurrentDataService
from mono365.reports.models import (
    CurrentSnapshotCatalog,
    ReportSnapshot,
    ReportSourceState,
)
from mono365.reports.reader import CurrentSnapshotReader


NOW = datetime(2026, 9, 23, 12, 0)


class CountingReader(CurrentSnapshotReader):
    def __init__(self) -> None:
        self.read_paths: list[Path] = []

    def read(self, snapshot: ReportSnapshot):
        self.read_paths.append(snapshot.path)
        return super().read(snapshot)


def _catalog(*snapshots: ReportSnapshot) -> CurrentSnapshotCatalog:
    return CurrentSnapshotCatalog(
        source_directory=Path("/reports"),
        source_label="test",
        source_state=ReportSourceState.AVAILABLE,
        snapshots=tuple(snapshots),
        total_compatible_snapshots=len(snapshots),
        skipped_file_count=0,
        scanned_at=NOW,
    )


def _snapshot(path: Path, family: str, hour: int) -> ReportSnapshot:
    return ReportSnapshot(path, family, datetime(2026, 9, 23, hour, 0))


def test_family_is_loaded_lazily_and_cache_is_reused(tmp_path: Path) -> None:
    path = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    path.write_text("Id,UPN\n1,a@example.com\n", encoding="utf-8")
    reader = CountingReader()
    service = CurrentDataService(
        _catalog(_snapshot(path, "Entra_Users_Properties", 10)),
        reader=reader,
    )

    assert reader.read_paths == []
    first = service.load_family("Entra_Users_Properties")
    second = service.load_family("Entra_Users_Properties")

    assert first is second
    assert reader.read_paths == [path]


def test_changed_snapshot_invalidates_only_changed_family(tmp_path: Path) -> None:
    users_old = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    users_new = tmp_path / "Entra_Users_Properties_20260923-110000.csv"
    devices = tmp_path / "Intune_Devices_Autopilot_20260923-100000.csv"
    for path, content in (
        (users_old, "Id,UPN\n1,a@example.com\n"),
        (users_new, "Id,UPN\n2,b@example.com\n"),
        (devices, "SerialNumber,DeviceName\nS1,PC1\n"),
    ):
        path.write_text(content, encoding="utf-8")
    reader = CountingReader()
    service = CurrentDataService(
        _catalog(
            _snapshot(users_old, "Entra_Users_Properties", 10),
            _snapshot(devices, "Intune_Devices_Autopilot", 10),
        ),
        reader=reader,
    )
    old_users = service.load_family("Entra_Users_Properties")
    old_devices = service.load_family("Intune_Devices_Autopilot")

    changed = service.update_catalog(
        _catalog(
            _snapshot(users_new, "Entra_Users_Properties", 11),
            _snapshot(devices, "Intune_Devices_Autopilot", 10),
        )
    )

    assert changed == frozenset({"Entra_Users_Properties"})
    assert service.load_family("Entra_Users_Properties") is not old_users
    assert service.load_family("Intune_Devices_Autopilot") is old_devices
    assert users_old in reader.read_paths
    assert users_new in reader.read_paths


def test_only_catalog_selected_snapshot_is_opened(tmp_path: Path) -> None:
    historical = tmp_path / "Entra_Users_Properties_20260922-100000.csv"
    current = tmp_path / "Entra_Users_Properties_20260923-100000.csv"
    historical.write_text("Id,UPN\nold,old@example.com\n", encoding="utf-8")
    current.write_text("Id,UPN\nnew,new@example.com\n", encoding="utf-8")
    reader = CountingReader()
    service = CurrentDataService(
        _catalog(_snapshot(current, "Entra_Users_Properties", 10)),
        reader=reader,
    )

    table = service.load_family("Entra_Users_Properties")

    assert table.rows[0].values["Id"] == "new"
    assert reader.read_paths == [current]
    assert historical not in reader.read_paths


def test_device_repository_loads_legacy_report_family(tmp_path: Path) -> None:
    legacy = tmp_path / "Intune_iOS_Devices_Report_20260923-100000.csv"
    legacy.write_text(
        "DeviceName,IntuneDeviceId,OperatingSystem\n"
        "Legacy iPhone,IOS-1,iOS\n",
        encoding="utf-8",
    )
    service = CurrentDataService(
        _catalog(_snapshot(legacy, "Intune_iOS_Devices_Report", 10))
    )

    repository = service.devices()

    assert repository.by_identifier("ios-1") is not None

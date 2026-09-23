from datetime import datetime
from pathlib import Path

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.reports.models import ReportSourceState
from mono365.reports.service import CurrentSnapshotService


NOW = datetime(2026, 9, 23, 22, 30, 0)


def _external_settings(directory: Path) -> AppSettings:
    return AppSettings(
        report_source_mode=ReportSourceMode.EXTERNAL,
        external_report_source=str(directory),
    )


def test_refresh_updates_current_catalog(tmp_path: Path) -> None:
    source = tmp_path / "reports"
    source.mkdir()
    (source / "Entra_Users_20260920-010000.csv").touch()
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(source),
        clock=lambda: NOW,
    )

    first = service.refresh()
    (source / "Entra_Users_20260922-010000.csv").touch()
    second = service.refresh()

    assert first.newest_snapshot_timestamp == datetime(2026, 9, 20, 1, 0)
    assert second.newest_snapshot_timestamp == datetime(2026, 9, 22, 1, 0)
    assert service.catalog is second


def test_missing_source_returns_unavailable_catalog(tmp_path: Path) -> None:
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(tmp_path / "missing"),
        clock=lambda: NOW,
    )

    catalog = service.refresh()

    assert catalog.source_state is ReportSourceState.UNAVAILABLE
    assert catalog.family_count == 0


def test_scan_does_not_replace_active_catalog(tmp_path: Path) -> None:
    active = tmp_path / "active"
    other = tmp_path / "other"
    active.mkdir()
    other.mkdir()
    (active / "Entra_Users_20260920-010000.csv").touch()
    (other / "Intune_Devices_20260921-010000.csv").touch()
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(active),
        clock=lambda: NOW,
    )
    service.refresh()

    scanned = service.scan(_external_settings(other))

    assert service.catalog is not None
    assert service.catalog.snapshot_for("Entra_Users") is not None
    assert scanned.snapshot_for("Intune_Devices") is not None


def test_source_change_updates_service_state(tmp_path: Path) -> None:
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    first_source.mkdir()
    second_source.mkdir()
    (first_source / "Entra_Users_20260920-010000.csv").touch()
    (second_source / "Intune_Devices_20260921-010000.csv").touch()
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(first_source),
        clock=lambda: NOW,
    )

    service.refresh()
    service.update_settings(_external_settings(second_source))
    catalog = service.refresh()

    assert catalog.source_directory == second_source
    assert catalog.snapshot_for("Entra_Users") is None
    assert catalog.snapshot_for("Intune_Devices") is not None

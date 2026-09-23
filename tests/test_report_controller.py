"""Report state controller behavior (transient tests vs active refresh)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.reports.service import CurrentSnapshotService
from mono365.ui.report_state import ReportStateController


NOW = datetime(2026, 9, 23, 22, 30, 0)


class _SyncThreadPool:
    def start(self, runnable: object) -> None:
        runnable.run()  # type: ignore[attr-defined]
        application = QApplication.instance()
        if application is not None:
            application.processEvents()


class _BackgroundThreadPool:
    def __init__(self) -> None:
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def start(self, runnable: object) -> None:
        thread = threading.Thread(target=runnable.run, daemon=True)  # type: ignore[attr-defined]
        with self._lock:
            self._threads.append(thread)
        thread.start()

    def join_all(self) -> None:
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join(timeout=5)


def _external_settings(directory: Path) -> AppSettings:
    return AppSettings(
        report_source_mode=ReportSourceMode.EXTERNAL,
        external_report_source=str(directory),
    )


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    return application


def _make_service(tmp_path: Path, source: Path) -> CurrentSnapshotService:
    source.mkdir(parents=True, exist_ok=True)
    (source / "Entra_Users_20260920-010000.csv").touch()
    return CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(source),
        clock=lambda: NOW,
    )


def test_candidate_scan_does_not_mutate_active_settings_or_catalog(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    active_source = tmp_path / "active"
    candidate_source = tmp_path / "candidate"
    candidate_source.mkdir()
    (candidate_source / "Intune_Devices_20260921-010000.csv").touch()
    service = _make_service(tmp_path, active_source)
    controller = ReportStateController(service, thread_pool=_SyncThreadPool())
    completed: list[object] = []
    controller.candidate_test_completed.connect(completed.append)
    controller.refresh()
    active_catalog = service.catalog

    controller.test_candidate(_external_settings(candidate_source))

    assert service.settings.external_report_source == str(active_source)
    assert service.catalog is active_catalog
    assert completed
    assert completed[0].snapshot_for("Intune_Devices") is not None
    assert completed[0].snapshot_for("Entra_Users") is None


def test_configure_updates_active_settings_and_catalog(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    second_source.mkdir()
    (second_source / "Intune_Devices_20260921-010000.csv").touch()
    service = _make_service(tmp_path, first_source)
    controller = ReportStateController(service, thread_pool=_SyncThreadPool())
    changed: list[object] = []
    controller.catalog_changed.connect(changed.append)

    controller.configure(_external_settings(second_source))

    assert service.settings.external_report_source == str(second_source)
    assert service.catalog is not None
    assert service.catalog.snapshot_for("Intune_Devices") is not None
    assert changed


def test_active_refresh_uses_settings_captured_for_request(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    first_source.mkdir(parents=True)
    second_source.mkdir()
    (first_source / "Entra_Users_20260920-010000.csv").touch()
    (second_source / "Intune_Devices_20260921-010000.csv").touch()
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(first_source),
        clock=lambda: NOW,
    )
    scanned_paths: list[str | None] = []
    original_scan = service.scan

    def tracking_scan(settings: AppSettings) -> object:
        scanned_paths.append(settings.external_report_source)
        return original_scan(settings)

    service.scan = tracking_scan  # type: ignore[method-assign]
    controller = ReportStateController(service, thread_pool=_SyncThreadPool())
    service.update_settings(_external_settings(second_source))
    controller.refresh()

    assert scanned_paths == [str(second_source)]


def test_inflight_refresh_uses_original_settings_snapshot(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    first_source.mkdir(parents=True)
    second_source.mkdir()
    (first_source / "Entra_Users_20260920-010000.csv").touch()
    (second_source / "Intune_Devices_20260921-010000.csv").touch()
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(first_source),
        clock=lambda: NOW,
    )
    gate = threading.Event()
    scanned_paths: list[str | None] = []
    original_scan = service.scan

    def blocking_scan(settings: AppSettings) -> object:
        scanned_paths.append(settings.external_report_source)
        gate.wait(timeout=5)
        return original_scan(settings)

    service.scan = blocking_scan  # type: ignore[method-assign]
    pool = _BackgroundThreadPool()
    controller = ReportStateController(service, thread_pool=pool)
    controller.refresh()
    service.update_settings(_external_settings(second_source))
    gate.set()
    for _ in range(100):
        qapp.processEvents()
        pool.join_all()
        if scanned_paths:
            break
        time.sleep(0.02)

    assert scanned_paths == [str(first_source)]


def test_stale_active_refresh_does_not_replace_shared_catalog(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    first_source = tmp_path / "first"
    second_source = tmp_path / "second"
    first_source.mkdir(parents=True)
    second_source.mkdir()
    (first_source / "Entra_Users_20260920-010000.csv").touch()
    (second_source / "Intune_Devices_20260921-010000.csv").touch()
    service = CurrentSnapshotService(
        AppPaths(tmp_path / "app-data"),
        _external_settings(first_source),
        clock=lambda: NOW,
    )
    gate = threading.Event()
    original_scan = service.scan
    changed: list[object] = []

    def blocking_scan(settings: AppSettings) -> object:
        gate.wait(timeout=5)
        return original_scan(settings)

    service.scan = blocking_scan  # type: ignore[method-assign]
    pool = _BackgroundThreadPool()
    controller = ReportStateController(service, thread_pool=pool)
    controller.catalog_changed.connect(changed.append)
    controller.refresh()
    controller.configure(_external_settings(second_source))
    gate.set()
    for _ in range(100):
        qapp.processEvents()
        pool.join_all()
        if (
            service.catalog is not None
            and service.catalog.snapshot_for("Intune_Devices") is not None
        ):
            break
        time.sleep(0.02)

    assert service.catalog is not None
    assert service.catalog.snapshot_for("Intune_Devices") is not None
    assert service.catalog.snapshot_for("Entra_Users") is None
    assert len(changed) == 1


def test_candidate_result_is_emitted_separately_from_active_catalog(
    tmp_path: Path,
    qapp: QApplication,
) -> None:
    active_source = tmp_path / "active"
    candidate_source = tmp_path / "candidate"
    candidate_source.mkdir()
    (candidate_source / "Intune_Devices_20260921-010000.csv").touch()
    service = _make_service(tmp_path, active_source)
    controller = ReportStateController(service, thread_pool=_SyncThreadPool())
    active_changed: list[object] = []
    candidate_changed: list[object] = []
    controller.catalog_changed.connect(active_changed.append)
    controller.candidate_test_completed.connect(candidate_changed.append)
    controller.refresh()

    controller.test_candidate(_external_settings(candidate_source))

    assert len(active_changed) == 1
    assert len(candidate_changed) == 1
    assert candidate_changed[0].source_directory == candidate_source

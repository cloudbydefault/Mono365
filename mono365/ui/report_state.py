"""Qt signal boundary for non-blocking report catalog refreshes."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import (
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    pyqtSignal,
    pyqtSlot,
)

from mono365.core.settings import AppSettings
from mono365.reports.models import CurrentSnapshotCatalog
from mono365.reports.service import CurrentSnapshotService


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, int, object, bool)
    failed = pyqtSignal(object, int, str, bool)


class _RefreshWorker(QRunnable):
    def __init__(
        self,
        request_token: int,
        settings: AppSettings,
        *,
        is_candidate: bool,
        operation: Callable[[AppSettings], CurrentSnapshotCatalog],
    ) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._request_token = request_token
        self._settings = settings
        self._is_candidate = is_candidate
        self._operation = operation

    def run(self) -> None:
        try:
            catalog = self._operation(self._settings)
        except Exception as error:  # pragma: no cover - defensive thread boundary
            self.signals.failed.emit(
                self,
                self._request_token,
                str(error),
                self._is_candidate,
            )
        else:
            self.signals.completed.emit(
                self,
                self._request_token,
                catalog,
                self._is_candidate,
            )


class ReportStateController(QObject):
    """Share one asynchronously refreshed active catalog across the UI."""

    catalog_changed = pyqtSignal(object)
    refresh_started = pyqtSignal()
    refresh_failed = pyqtSignal(str)
    candidate_test_started = pyqtSignal()
    candidate_test_completed = pyqtSignal(object)
    candidate_test_failed = pyqtSignal(str)

    def __init__(
        self,
        service: CurrentSnapshotService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._active_token = 0
        self._candidate_token = 0
        self._active_busy = False
        self._candidate_busy = False
        self._pending_active = False
        self._pending_candidate = False
        self._latest_candidate_settings: AppSettings | None = None
        self._workers: set[_RefreshWorker] = set()

    @property
    def catalog(self) -> CurrentSnapshotCatalog | None:
        return self._service.catalog

    def configure(self, settings: AppSettings) -> None:
        """Replace the active source configuration and refresh it."""

        self._service.update_settings(settings)
        self._request_active_refresh()

    def refresh(self) -> None:
        """Refresh the active source without changing persisted settings."""

        self._request_active_refresh()

    def test_candidate(self, settings: AppSettings) -> None:
        """Scan candidate settings without changing the active configuration."""

        self._candidate_token += 1
        self._latest_candidate_settings = settings
        if self._candidate_busy:
            self._pending_candidate = True
            return
        self._start_candidate(self._candidate_token, settings)

    def _request_active_refresh(self) -> None:
        self._active_token += 1
        if self._active_busy:
            self._pending_active = True
            return
        self._start_active(self._active_token)

    def _start_active(self, request_token: int) -> None:
        settings = self._service.settings
        self._active_busy = True
        self.refresh_started.emit()
        self._start_worker(request_token, settings, is_candidate=False)

    def _start_candidate(self, request_token: int, settings: AppSettings) -> None:
        self._candidate_busy = True
        self.candidate_test_started.emit()
        self._start_worker(request_token, settings, is_candidate=True)

    def _start_worker(
        self,
        request_token: int,
        settings: AppSettings,
        *,
        is_candidate: bool,
    ) -> None:
        worker = _RefreshWorker(
            request_token,
            settings,
            is_candidate=is_candidate,
            operation=self._service.scan,
        )
        self._workers.add(worker)
        worker.signals.completed.connect(
            self._complete,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.signals.failed.connect(
            self._fail,
            Qt.ConnectionType.QueuedConnection,
        )
        self._thread_pool.start(worker)

    @pyqtSlot(object, int, object, bool)
    def _complete(
        self,
        worker: _RefreshWorker,
        request_token: int,
        catalog: CurrentSnapshotCatalog,
        is_candidate: bool,
    ) -> None:
        self._workers.discard(worker)
        if is_candidate:
            self._candidate_busy = False
            if request_token == self._candidate_token:
                self.candidate_test_completed.emit(catalog)
            self._continue_candidate()
            return

        self._active_busy = False
        if request_token == self._active_token:
            self._service.apply_catalog(catalog)
            self.catalog_changed.emit(catalog)
        self._continue_active()

    @pyqtSlot(object, int, str, bool)
    def _fail(
        self,
        worker: _RefreshWorker,
        request_token: int,
        message: str,
        is_candidate: bool,
    ) -> None:
        self._workers.discard(worker)
        if is_candidate:
            self._candidate_busy = False
            if request_token == self._candidate_token:
                self.candidate_test_failed.emit(message)
            self._continue_candidate()
            return

        self._active_busy = False
        if request_token == self._active_token:
            self.refresh_failed.emit(message)
        self._continue_active()

    def _continue_active(self) -> None:
        if self._pending_active and not self._active_busy:
            self._pending_active = False
            self._start_active(self._active_token)

    def _continue_candidate(self) -> None:
        if (
            self._pending_candidate
            and not self._candidate_busy
            and self._latest_candidate_settings is not None
        ):
            self._pending_candidate = False
            self._start_candidate(
                self._candidate_token,
                self._latest_candidate_settings,
            )

"""Qt signal boundary for non-blocking report catalog refreshes."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.core.settings import AppSettings
from mono365.reports.models import CurrentSnapshotCatalog
from mono365.reports.service import CurrentSnapshotService


class _WorkerSignals(QObject):
    completed = pyqtSignal(object, object)
    failed = pyqtSignal(object, str)


class _RefreshWorker(QRunnable):
    def __init__(self, operation: Callable[[], CurrentSnapshotCatalog]) -> None:
        super().__init__()
        self.signals = _WorkerSignals()
        self._operation = operation

    def run(self) -> None:
        try:
            catalog = self._operation()
        except Exception as error:  # pragma: no cover - defensive thread boundary
            self.signals.failed.emit(self, str(error))
        else:
            self.signals.completed.emit(self, catalog)


class ReportStateController(QObject):
    """Share one asynchronously refreshed catalog across the UI."""

    catalog_changed = pyqtSignal(object)
    refresh_started = pyqtSignal()
    refresh_failed = pyqtSignal(str)

    def __init__(
        self,
        service: CurrentSnapshotService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._refreshing = False
        self._refresh_pending = False
        self._workers: set[_RefreshWorker] = set()

    @property
    def catalog(self) -> CurrentSnapshotCatalog | None:
        return self._service.catalog

    def configure(self, settings: AppSettings) -> None:
        self._service.update_settings(settings)
        self.refresh()

    def refresh(self) -> None:
        if self._refreshing:
            self._refresh_pending = True
            return

        self._refreshing = True
        self.refresh_started.emit()
        worker = _RefreshWorker(self._service.refresh)
        self._workers.add(worker)
        worker.signals.completed.connect(self._complete)
        worker.signals.failed.connect(self._fail)
        self._thread_pool.start(worker)

    @pyqtSlot(object, object)
    def _complete(
        self,
        worker: _RefreshWorker,
        catalog: CurrentSnapshotCatalog,
    ) -> None:
        self._workers.discard(worker)
        self._refreshing = False
        self.catalog_changed.emit(catalog)
        self._start_pending_refresh()

    @pyqtSlot(object, str)
    def _fail(self, worker: _RefreshWorker, message: str) -> None:
        self._workers.discard(worker)
        self._refreshing = False
        self.refresh_failed.emit(message)
        self._start_pending_refresh()

    def _start_pending_refresh(self) -> None:
        if self._refresh_pending:
            self._refresh_pending = False
            self.refresh()

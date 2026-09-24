"""Asynchronous Qt boundary for lazy current entity repositories."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.current_data.devices import CurrentDeviceRepository
from mono365.current_data.models import CurrentSearchResult
from mono365.current_data.service import CurrentDataService
from mono365.current_data.users import CurrentUserRepository
from mono365.reports.models import CurrentSnapshotCatalog


class _DataWorkerSignals(QObject):
    completed = pyqtSignal(object, int, str, object)
    failed = pyqtSignal(object, int, str, str)


class _DataWorker(QRunnable):
    def __init__(
        self,
        token: int,
        operation_name: str,
        operation: Callable[[], object],
    ) -> None:
        super().__init__()
        self.signals = _DataWorkerSignals()
        self._token = token
        self._operation_name = operation_name
        self._operation = operation

    def run(self) -> None:
        try:
            result = self._operation()
        except Exception as error:  # pragma: no cover - defensive thread boundary
            self.signals.failed.emit(
                self,
                self._token,
                self._operation_name,
                str(error),
            )
        else:
            self.signals.completed.emit(
                self,
                self._token,
                self._operation_name,
                result,
            )


class CurrentDataController(QObject):
    """Load/index current entities off the GUI thread."""

    users_loaded = pyqtSignal(object)
    devices_loaded = pyqtSignal(object)
    search_completed = pyqtSignal(object)
    loading_started = pyqtSignal(str)
    loading_failed = pyqtSignal(str, str)

    def __init__(
        self,
        service: CurrentDataService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._tokens: dict[str, int] = {}
        self._workers: set[_DataWorker] = set()

    def update_catalog(self, catalog: CurrentSnapshotCatalog) -> frozenset[str]:
        changed = self._service.update_catalog(catalog)
        if changed:
            for operation in ("users", "devices", "search"):
                self._tokens[operation] = self._tokens.get(operation, 0) + 1
        return changed

    def load_users(self) -> None:
        self._start("users", self._service.users)

    def load_devices(self) -> None:
        self._start("devices", self._service.devices)

    def search(self, query: str) -> None:
        normalized = query.strip()
        self._start(
            "search",
            lambda: self._service.search(normalized),
        )

    def _start(self, name: str, operation: Callable[[], object]) -> None:
        token = self._tokens.get(name, 0) + 1
        self._tokens[name] = token
        self.loading_started.emit(name)
        worker = _DataWorker(token, name, operation)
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

    @pyqtSlot(object, int, str, object)
    def _complete(
        self,
        worker: _DataWorker,
        token: int,
        name: str,
        result: object,
    ) -> None:
        self._workers.discard(worker)
        if token != self._tokens.get(name):
            return
        if name == "users" and isinstance(result, CurrentUserRepository):
            self.users_loaded.emit(result)
        elif name == "devices" and isinstance(result, CurrentDeviceRepository):
            self.devices_loaded.emit(result)
        elif name == "search" and isinstance(result, tuple):
            self.search_completed.emit(result)

    @pyqtSlot(object, int, str, str)
    def _fail(
        self,
        worker: _DataWorker,
        token: int,
        name: str,
        message: str,
    ) -> None:
        self._workers.discard(worker)
        if token == self._tokens.get(name):
            self.loading_failed.emit(name, message)

"""Qt boundary for asynchronous Graph sign-in and target validation."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.graph.batch import BatchTargetValidator
from mono365.graph.models import GraphConfiguration, GraphConnection
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity


class _GraphSignals(QObject):
    completed = pyqtSignal(object, str, object)
    failed = pyqtSignal(object, str, str)


class _GraphWorker(QRunnable):
    def __init__(self, name: str, operation: Callable[[], object]) -> None:
        super().__init__()
        self.signals = _GraphSignals()
        self._name = name
        self._operation = operation

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:  # pragma: no cover - defensive boundary
            self.signals.failed.emit(self, self._name, str(error))
        else:
            self.signals.completed.emit(self, self._name, value)


class GraphStateController(QObject):
    connection_changed = pyqtSignal(object)
    operation_started = pyqtSignal(str)
    operation_failed = pyqtSignal(str, str)
    validation_completed = pyqtSignal(object)

    def __init__(
        self,
        service: GraphSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._workers: set[_GraphWorker] = set()

    @property
    def service(self) -> GraphSessionService:
        return self._service

    def configure(self, configuration: GraphConfiguration | None) -> None:
        self._service.configure(configuration)
        self.connection_changed.emit(self._service.connection)

    def connect_graph(self) -> None:
        self._start("connect", self._service.connect)

    def sign_out(self) -> None:
        connection = self._service.sign_out()
        self.connection_changed.emit(connection)

    def validate_targets(self, targets: tuple[TargetIdentity, ...]) -> None:
        resolver = self._service.resolver
        if resolver is None:
            self.operation_failed.emit(
                "validate",
                "Not connected to Microsoft Graph.",
            )
            return
        validator = BatchTargetValidator(resolver)
        self._start("validate", lambda: validator.validate(targets))

    def _start(self, name: str, operation: Callable[[], object]) -> None:
        self.operation_started.emit(name)
        worker = _GraphWorker(name, operation)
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

    @pyqtSlot(object, str, object)
    def _complete(self, worker: _GraphWorker, name: str, value: object) -> None:
        self._workers.discard(worker)
        if name == "connect" and isinstance(value, GraphConnection):
            self.connection_changed.emit(value)
        elif name == "validate" and isinstance(value, tuple):
            self._service.resolutions.put_many(value)
            self.validation_completed.emit(value)

    @pyqtSlot(object, str, str)
    def _fail(self, worker: _GraphWorker, name: str, message: str) -> None:
        self._workers.discard(worker)
        self.operation_failed.emit(name, message)

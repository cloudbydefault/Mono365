"""Qt boundary for Exchange Online session management."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.exchange.models import ExchangeSessionStatus
from mono365.exchange.session import ExchangeSessionService


class _ExchangeSignals(QObject):
    completed = pyqtSignal(object, str, object, int)
    failed = pyqtSignal(object, str, str, int)


class _ExchangeWorker(QRunnable):
    def __init__(
        self,
        name: str,
        operation: Callable[[], object],
        *,
        graph_generation: int,
    ) -> None:
        super().__init__()
        self.signals = _ExchangeSignals()
        self._name = name
        self._operation = operation
        self._graph_generation = graph_generation

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:
            self.signals.failed.emit(
                self,
                self._name,
                str(error),
                self._graph_generation,
            )
        else:
            self.signals.completed.emit(
                self,
                self._name,
                value,
                self._graph_generation,
            )


class ExchangeStateController(QObject):
    state_changed = pyqtSignal(object)
    operation_started = pyqtSignal(str)
    operation_failed = pyqtSignal(str, str)

    def __init__(
        self,
        service: ExchangeSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._thread_pool = thread_pool or QThreadPool.globalInstance()
        self._workers: set[_ExchangeWorker] = set()
        self._graph_generation = 0

    @property
    def service(self) -> ExchangeSessionService:
        return self._service

    def bind_graph_generation(self, generation: int) -> None:
        if generation != self._graph_generation:
            self._graph_generation = generation
            self._service.invalidate_local_state()
            self.state_changed.emit(self._service.state)
            if self._service.worker_client().is_running:
                self._start(
                    "disconnect",
                    self._service.disconnect_best_effort,
                    graph_generation=generation,
                )

    def refresh_probe(self) -> None:
        self._service.refresh_environment_probe()
        self.state_changed.emit(self._service.state)

    def connect_exchange(
        self,
        *,
        user_principal_name: str,
        graph_tenant_id: str,
        graph_generation: int,
    ) -> None:
        self.bind_graph_generation(graph_generation)

        def operation() -> object:
            return self._service.connect(
                user_principal_name=user_principal_name,
                graph_tenant_id=graph_tenant_id,
                graph_generation=graph_generation,
            )

        self._start("connect", operation, graph_generation=graph_generation)

    def disconnect_exchange(self) -> None:
        self._service.invalidate_local_state()
        self.state_changed.emit(self._service.state)
        self._start("disconnect", self._service.disconnect_best_effort, graph_generation=self._graph_generation)

    def shutdown(self) -> None:
        self._service.shutdown_bounded(wait_s=2.0)

    def shutdown_bounded(self, *, wait_s: float = 2.0) -> None:
        self._service.shutdown_bounded(wait_s=wait_s)

    def _start(
        self,
        name: str,
        operation: Callable[[], object],
        *,
        graph_generation: int,
    ) -> None:
        self.operation_started.emit(name)
        worker = _ExchangeWorker(name, operation, graph_generation=graph_generation)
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

    @pyqtSlot(object, str, object, int)
    def _complete(
        self,
        worker: _ExchangeWorker,
        name: str,
        _value: object,
        graph_generation: int,
    ) -> None:
        self._workers.discard(worker)
        if graph_generation != self._graph_generation:
            return
        self.state_changed.emit(self._service.state)

    @pyqtSlot(object, str, str, int)
    def _fail(
        self,
        worker: _ExchangeWorker,
        name: str,
        message: str,
        graph_generation: int,
    ) -> None:
        self._workers.discard(worker)
        if graph_generation != self._graph_generation:
            return
        self.operation_failed.emit(name, message)
        self.state_changed.emit(self._service.state)

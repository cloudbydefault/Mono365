"""Qt boundary for Exchange Online session management."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.exchange.session import ExchangeSessionService


class _ExchangeSignals(QObject):
    completed = pyqtSignal(object, str, object, int, int)
    failed = pyqtSignal(object, str, str, int, int)


class _ExchangeWorker(QRunnable):
    def __init__(
        self,
        name: str,
        operation: Callable[[], object],
        *,
        graph_generation: int,
        operation_epoch: int,
    ) -> None:
        super().__init__()
        self.signals = _ExchangeSignals()
        self._name = name
        self._operation = operation
        self._graph_generation = graph_generation
        self._operation_epoch = operation_epoch

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:
            self.signals.failed.emit(
                self,
                self._name,
                str(error),
                self._graph_generation,
                self._operation_epoch,
            )
        else:
            self.signals.completed.emit(
                self,
                self._name,
                value,
                self._graph_generation,
                self._operation_epoch,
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
        self._teardown_in_flight = False

    @property
    def service(self) -> ExchangeSessionService:
        return self._service

    @property
    def teardown_in_flight(self) -> bool:
        return self._teardown_in_flight

    def bind_graph_generation(self, generation: int) -> None:
        if generation == self._graph_generation:
            return
        self._graph_generation = generation
        self._disconnect_local_and_maybe_teardown()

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
        if self._teardown_in_flight:
            return
        self._graph_generation = graph_generation
        epoch = self._service.begin_connect()

        def operation() -> object:
            return self._service.connect(
                user_principal_name=user_principal_name,
                graph_tenant_id=graph_tenant_id,
                graph_generation=graph_generation,
                lifecycle_epoch=epoch,
            )

        self._start(
            "connect",
            operation,
            graph_generation=graph_generation,
            operation_epoch=epoch,
        )

    def disconnect_exchange(self) -> None:
        self._disconnect_local_and_maybe_teardown()

    def shutdown(self) -> None:
        self._service.shutdown_bounded(wait_s=2.0)

    def shutdown_bounded(self, *, wait_s: float = 2.0) -> None:
        self._service.shutdown_bounded(wait_s=wait_s)

    def _disconnect_local_and_maybe_teardown(self) -> None:
        if self._teardown_in_flight:
            self.state_changed.emit(self._service.state)
            return
        self._service.invalidate_local_state()
        self.state_changed.emit(self._service.state)
        if not self._service.worker_client().is_running:
            return
        self._teardown_in_flight = True
        self._start(
            "disconnect",
            self._service.teardown_remote_best_effort,
            graph_generation=self._graph_generation,
            operation_epoch=self._service.lifecycle_epoch,
        )

    def _start(
        self,
        name: str,
        operation: Callable[[], object],
        *,
        graph_generation: int,
        operation_epoch: int,
    ) -> None:
        self.operation_started.emit(name)
        worker = _ExchangeWorker(
            name,
            operation,
            graph_generation=graph_generation,
            operation_epoch=operation_epoch,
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

    @pyqtSlot(object, str, object, int, int)
    def _complete(
        self,
        worker: _ExchangeWorker,
        name: str,
        _value: object,
        graph_generation: int,
        operation_epoch: int,
    ) -> None:
        self._workers.discard(worker)
        if name == "disconnect":
            self._teardown_in_flight = False
        if not self._completion_is_current(
            graph_generation,
            operation_epoch,
            operation_name=name,
        ):
            return
        self.state_changed.emit(self._service.state)

    @pyqtSlot(object, str, str, int, int)
    def _fail(
        self,
        worker: _ExchangeWorker,
        name: str,
        message: str,
        graph_generation: int,
        operation_epoch: int,
    ) -> None:
        self._workers.discard(worker)
        if name == "disconnect":
            self._teardown_in_flight = False
        if not self._completion_is_current(
            graph_generation,
            operation_epoch,
            operation_name=name,
        ):
            return
        self.operation_failed.emit(name, message)
        self.state_changed.emit(self._service.state)

    def _completion_is_current(
        self,
        graph_generation: int,
        operation_epoch: int,
        *,
        operation_name: str,
    ) -> bool:
        if operation_epoch != self._service.lifecycle_epoch:
            return False
        if operation_name == "disconnect":
            return True
        return graph_generation == self._graph_generation

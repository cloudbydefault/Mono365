"""Qt boundary for asynchronous Graph sign-in and target validation."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.batch import BatchTargetValidator
from mono365.graph.models import GraphConfiguration, GraphConnection
from mono365.graph.session import (
    UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE,
    GraphSessionService,
)
from mono365.powershell.test_sign_in import LIVE_VALIDATION_REQUIRES_DEPLOYMENT_MESSAGE
from mono365.targets.models import TargetIdentity

logger = logging.getLogger(__name__)


class _GraphSignals(QObject):
    completed = pyqtSignal(object, str, object, int, int)
    failed = pyqtSignal(object, str, str, int, int)


class _GraphWorker(QRunnable):
    def __init__(
        self,
        name: str,
        operation: Callable[[], object],
        *,
        session_generation: int,
        validation_token: int,
    ) -> None:
        super().__init__()
        self.signals = _GraphSignals()
        self._name = name
        self._operation = operation
        self._session_generation = session_generation
        self._validation_token = validation_token

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:  # pragma: no cover - defensive boundary
            if self._name == "connect":
                logger.exception(
                    "Microsoft Graph connect worker failed unexpectedly"
                )
                message = UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE
            else:
                message = str(error)
            self.signals.failed.emit(
                self,
                self._name,
                message,
                self._session_generation,
                self._validation_token,
            )
        else:
            self.signals.completed.emit(
                self,
                self._name,
                value,
                self._session_generation,
                self._validation_token,
            )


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
        self._validation_token = 0

    @property
    def service(self) -> GraphSessionService:
        return self._service

    def configure(self, configuration: GraphConfiguration | None) -> None:
        self._service.configure(configuration)
        self.connection_changed.emit(self._service.connection)

    def connect_graph(self) -> None:
        generation = self._service.invalidate()
        self._start("connect", self._service.connect, session_generation=generation)

    def sign_out(self) -> None:
        connection = self._service.sign_out()
        self.connection_changed.emit(connection)

    def validate_targets(self, targets: tuple[TargetIdentity, ...]) -> None:
        if self._service.auth_mode is GraphAuthMode.POWERSHELL_TEST:
            self.operation_failed.emit(
                "validate",
                LIVE_VALIDATION_REQUIRES_DEPLOYMENT_MESSAGE,
            )
            return
        resolver = self._service.resolver
        if resolver is None:
            self.operation_failed.emit(
                "validate",
                "Not connected to Microsoft Graph.",
            )
            return
        self._validation_token += 1
        validator = BatchTargetValidator(resolver)
        self._start(
            "validate",
            lambda: validator.validate(targets),
            session_generation=self._service.generation,
            validation_token=self._validation_token,
        )

    def _start(
        self,
        name: str,
        operation: Callable[[], object],
        *,
        session_generation: int,
        validation_token: int = 0,
    ) -> None:
        self.operation_started.emit(name)
        worker = _GraphWorker(
            name,
            operation,
            session_generation=session_generation,
            validation_token=validation_token,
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

    def _is_current(self, session_generation: int, validation_token: int, name: str) -> bool:
        if session_generation != self._service.generation:
            return False
        if name == "validate" and validation_token != self._validation_token:
            return False
        return True

    @pyqtSlot(object, str, object, int, int)
    def _complete(
        self,
        worker: _GraphWorker,
        name: str,
        value: object,
        session_generation: int,
        validation_token: int,
    ) -> None:
        self._workers.discard(worker)
        if not self._is_current(session_generation, validation_token, name):
            return
        if name == "connect" and isinstance(value, GraphConnection):
            self.connection_changed.emit(value)
        elif name == "validate" and isinstance(value, tuple):
            self._service.resolutions.put_many(value)
            self.validation_completed.emit(value)

    @pyqtSlot(object, str, str, int, int)
    def _fail(
        self,
        worker: _GraphWorker,
        name: str,
        message: str,
        session_generation: int,
        validation_token: int,
    ) -> None:
        self._workers.discard(worker)
        if not self._is_current(session_generation, validation_token, name):
            return
        self.operation_failed.emit(name, message)

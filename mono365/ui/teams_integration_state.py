"""Async Teams Checkpoint A operations for the Qt UI."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.errors import GraphRequestError
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.teams.destination import TeamsDestination
from mono365.teams.integration import (
    TeamsDestinationSessionError,
    discover_operator_self_chat,
    destination_matches_session,
    graph_error_message,
    send_checkpoint_test_message,
)
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.self_chat import SelfChatDiscoveryResult


class _TeamsSignals(QObject):
    completed = pyqtSignal(object, object, int)
    failed = pyqtSignal(object, str, int)


class _TeamsWorker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        session_generation: int,
    ) -> None:
        super().__init__()
        self.signals = _TeamsSignals()
        self._operation = operation
        self._session_generation = session_generation

    def run(self) -> None:
        try:
            value = self._operation()
        except GraphRequestError as error:
            self.signals.failed.emit(
                self,
                graph_error_message(error),
                self._session_generation,
            )
        except TeamsDestinationSessionError as error:
            self.signals.failed.emit(
                self,
                str(error),
                self._session_generation,
            )
        except Exception as error:  # pragma: no cover - defensive boundary
            self.signals.failed.emit(
                self,
                str(error),
                self._session_generation,
            )
        else:
            self.signals.completed.emit(
                self,
                value,
                self._session_generation,
            )


class TeamsIntegrationController(QObject):
    discovery_completed = pyqtSignal(object)
    send_completed = pyqtSignal(object)
    operation_failed = pyqtSignal(str)

    def __init__(
        self,
        service: GraphSessionService,
        *,
        thread_pool: QThreadPool | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._workers: set[_TeamsWorker] = set()
        self._destination: TeamsDestination | None = None

    @property
    def verified_destination(self) -> TeamsDestination | None:
        return self._destination

    def clear_destination(self) -> None:
        self._destination = None

    def discover_self_chat(self) -> None:
        session = self._require_session()
        auth = self._require_auth()
        generation = self._service.generation
        worker = _TeamsWorker(
            lambda: discover_operator_self_chat(TeamsGraphClient(auth), session),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._discovery_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_test_message(self) -> None:
        destination = self._destination
        if destination is None:
            raise ValueError("Discover a verified destination before sending.")
        session = self._require_session()
        try:
            destination_matches_session(destination, session)
        except TeamsDestinationSessionError as error:
            self._destination = None
            raise ValueError(str(error)) from error
        auth = self._require_auth()
        generation = self._service.generation
        worker = _TeamsWorker(
            lambda: send_checkpoint_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            ),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._send_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    @pyqtSlot(object, object, int)
    def _discovery_done(
        self,
        worker: _TeamsWorker,
        value: object,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._destination = None
            return
        assert isinstance(value, SelfChatDiscoveryResult)
        if value.destination is not None:
            self._destination = value.destination
        else:
            self._destination = None
        self.discovery_completed.emit(value)

    @pyqtSlot(object, object, int)
    def _send_done(self, worker: _TeamsWorker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._destination = None
            return
        self.send_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._destination = None
            return
        self.operation_failed.emit(message)

    def _require_session(self) -> GraphSession:
        session = self._service.session
        if session is None:
            raise ValueError("Sign in to Microsoft Graph before using Teams integration.")
        return session

    def _require_auth(self) -> GraphTokenProvider:
        auth = getattr(self._service, "_auth", None)
        if auth is None:
            raise ValueError("Deployment Graph sign-in is required for Teams integration.")
        return auth

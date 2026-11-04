"""Async Teams Checkpoint A operations for the Qt UI."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.errors import GraphRequestError
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.teams.destination import TeamsDestination
from mono365.teams.discovery import TeamsDestinationDiscoveryResult
from mono365.teams.integration import (
    TeamsDestinationSessionError,
    discover_operator_self_chat,
    discover_test_user_one_to_one_chat,
    destination_matches_session,
    graph_error_message,
    send_checkpoint_test_message,
)
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.tap_sharing import (
    TeamsTapShareSendResult,
    send_synthetic_tap_adaptive_card_test_message,
    send_synthetic_tap_graph_codeblock_test_message,
    send_synthetic_tap_hybrid_card_copy_test_message,
    send_synthetic_tap_hybrid_two_account_test_message,
)


class TeamsDiscoveryMode(str, Enum):
    OPERATOR_SELF_CHAT = "operator_self_chat"
    TEST_USER_ONE_TO_ONE = "test_user_one_to_one"


@dataclass(frozen=True, slots=True)
class TeamsDiscoveryRequestContext:
    token: int
    mode: TeamsDiscoveryMode
    test_user_upn: str = ""

    def normalized_test_user_upn(self) -> str:
        return self.test_user_upn.strip().casefold()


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


@dataclass(frozen=True, slots=True)
class _DiscoveryWorkerResult:
    context: TeamsDiscoveryRequestContext
    discovery: TeamsDestinationDiscoveryResult


class TeamsIntegrationController(QObject):
    discovery_completed = pyqtSignal(object)
    send_completed = pyqtSignal(object)
    synthetic_card_test_completed = pyqtSignal(object)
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
        self._send_in_flight = False
        self._discovery_token = 0
        self._active_discovery_context: TeamsDiscoveryRequestContext | None = None

    @property
    def verified_destination(self) -> TeamsDestination | None:
        return self._destination

    @property
    def send_in_flight(self) -> bool:
        return self._send_in_flight

    @property
    def active_discovery_context(self) -> TeamsDiscoveryRequestContext | None:
        return self._active_discovery_context

    def clear_destination(self) -> None:
        self._destination = None

    def invalidate_verification(self) -> None:
        self._active_discovery_context = None
        self._destination = None

    def begin_discovery(self, *, mode: TeamsDiscoveryMode, test_user_upn: str = "") -> TeamsDiscoveryRequestContext:
        self._discovery_token += 1
        context = TeamsDiscoveryRequestContext(
            token=self._discovery_token,
            mode=mode,
            test_user_upn=test_user_upn.strip(),
        )
        self._active_discovery_context = context
        self._destination = None
        return context

    def discover_self_chat(self, *, context: TeamsDiscoveryRequestContext) -> None:
        self._start_discovery(
            context,
            lambda client, session: discover_operator_self_chat(client, session),
        )

    def discover_test_user_chat(
        self,
        *,
        context: TeamsDiscoveryRequestContext,
        test_user_upn: str,
    ) -> None:
        upn = test_user_upn.strip()

        def operation(client: TeamsGraphClient, session: GraphSession):
            return discover_test_user_one_to_one_chat(
                client,
                session,
                test_user_upn=upn,
            )

        self._start_discovery(context, operation)

    def _start_discovery(
        self,
        context: TeamsDiscoveryRequestContext,
        operation: Callable[[TeamsGraphClient, GraphSession], TeamsDestinationDiscoveryResult],
    ) -> None:
        session = self._require_session()
        auth = self._require_auth()
        generation = self._service.generation

        def run() -> _DiscoveryWorkerResult:
            discovery = operation(TeamsGraphClient(auth), session)
            return _DiscoveryWorkerResult(context=context, discovery=discovery)

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._discovery_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_test_message(self) -> None:
        if self._send_in_flight:
            raise ValueError("A test message send is already in progress.")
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
        self._send_in_flight = True
        worker = _TeamsWorker(
            lambda: send_checkpoint_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            ),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._send_done)
        worker.signals.failed.connect(self._send_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_synthetic_adaptive_card_test(self) -> None:
        if self._send_in_flight:
            raise ValueError("A Teams send is already in progress.")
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
        self._send_in_flight = True
        worker = _TeamsWorker(
            lambda: send_synthetic_tap_adaptive_card_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            ),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._synthetic_card_test_done)
        worker.signals.failed.connect(self._send_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_synthetic_graph_codeblock_test(self) -> None:
        if self._send_in_flight:
            raise ValueError("A Teams send is already in progress.")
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
        self._send_in_flight = True
        worker = _TeamsWorker(
            lambda: send_synthetic_tap_graph_codeblock_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            ),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._synthetic_card_test_done)
        worker.signals.failed.connect(self._send_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_synthetic_hybrid_card_copy_test(self) -> None:
        if self._send_in_flight:
            raise ValueError("A Teams send is already in progress.")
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
        self._send_in_flight = True
        worker = _TeamsWorker(
            lambda: send_synthetic_tap_hybrid_card_copy_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            ),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._synthetic_card_test_done)
        worker.signals.failed.connect(self._send_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_synthetic_hybrid_two_account_test(self) -> None:
        if self._send_in_flight:
            raise ValueError("A Teams send is already in progress.")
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
        self._send_in_flight = True
        worker = _TeamsWorker(
            lambda: send_synthetic_tap_hybrid_two_account_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            ),
            session_generation=generation,
        )
        worker.signals.completed.connect(self._synthetic_card_test_done)
        worker.signals.failed.connect(self._send_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    @pyqtSlot(object, object, int)
    def _synthetic_card_test_done(
        self,
        worker: _TeamsWorker,
        value: object,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        self._send_in_flight = False
        if generation != self._service.generation:
            self._destination = None
            return
        assert isinstance(value, TeamsTapShareSendResult)
        self.synthetic_card_test_completed.emit(value)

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
        assert isinstance(value, _DiscoveryWorkerResult)
        result = value.discovery
        context = value.context
        if (
            self._active_discovery_context is None
            or self._active_discovery_context != context
        ):
            self.discovery_completed.emit(result)
            return
        if result.destination is not None:
            self._destination = result.destination
        else:
            self._destination = None
        self.discovery_completed.emit(result)

    @pyqtSlot(object, object, int)
    def _send_done(self, worker: _TeamsWorker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._send_in_flight = False
        if generation != self._service.generation:
            self._destination = None
            return
        self.send_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _send_failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        self._send_in_flight = False
        if generation != self._service.generation:
            self._destination = None
            return
        self.operation_failed.emit(message)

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

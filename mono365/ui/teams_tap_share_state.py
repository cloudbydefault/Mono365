"""Async Teams TAP share operations (Checkpoint B)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.ephemeral import EphemeralCredential
from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.teams.destination import TeamsDestination
from mono365.teams.discovery import discover_test_user_one_to_one_chat
from mono365.teams.integration import destination_matches_session
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.tap_sharing import TeamsTapShareSendResult, send_tap_share_message
from mono365.teams.tap_sharing_policy import TeamsTapSharingPolicyError
from mono365.ui.teams_integration_state import (
    TeamsDiscoveryMode,
    TeamsDiscoveryRequestContext,
    _DiscoveryWorkerResult,
    _TeamsWorker,
)


@dataclass(frozen=True, slots=True)
class TapShareDiscoveryContext:
    token: int
    coworker_upn: str


class TeamsTapShareController(QObject):
    discovery_completed = pyqtSignal(object)
    send_completed = pyqtSignal(object)
    operation_failed = pyqtSignal(str)

    def __init__(
        self,
        service: GraphSessionService,
        credentials: tuple[EphemeralCredential, ...],
        *,
        thread_pool: QThreadPool | None = None,
        transmission_allowed: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._credentials = credentials
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._workers: set[_TeamsWorker] = set()
        self._destination: TeamsDestination | None = None
        self._send_in_flight = False
        self._discovery_token = 0
        self._active_discovery_context: TapShareDiscoveryContext | None = None
        self._transmission_allowed = transmission_allowed

    @property
    def verified_destination(self) -> TeamsDestination | None:
        return self._destination

    @property
    def send_in_flight(self) -> bool:
        return self._send_in_flight

    def invalidate_verification(self) -> None:
        self._active_discovery_context = None
        self._destination = None

    def begin_discovery(self, *, coworker_upn: str) -> TapShareDiscoveryContext:
        self._discovery_token += 1
        context = TapShareDiscoveryContext(
            token=self._discovery_token,
            coworker_upn=coworker_upn.strip(),
        )
        self._active_discovery_context = context
        self._destination = None
        return context

    def discover_coworker_chat(self, *, context: TapShareDiscoveryContext) -> None:
        session = self._require_session()
        auth = self._require_auth()
        generation = self._service.generation
        upn = context.coworker_upn.strip()

        def run() -> _DiscoveryWorkerResult:
            discovery = discover_test_user_one_to_one_chat(
                TeamsGraphClient(auth),
                session,
                test_user_upn=upn,
            )
            teams_context = TeamsDiscoveryRequestContext(
                token=context.token,
                mode=TeamsDiscoveryMode.TEST_USER_ONE_TO_ONE,
                test_user_upn=upn,
            )
            return _DiscoveryWorkerResult(context=teams_context, discovery=discovery)

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._discovery_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_taps(self) -> None:
        if self._send_in_flight:
            raise ValueError("A Teams send is already in progress.")
        destination = self._destination
        if destination is None:
            raise ValueError("Verify the coworker destination before sending.")
        session = self._require_session()
        destination_matches_session(destination, session)
        auth = self._require_auth()
        generation = self._service.generation
        self._send_in_flight = True
        allowed = None
        if self._transmission_allowed is not None:
            allowed = self._transmission_allowed()

        def run() -> TeamsTapShareSendResult:
            try:
                return send_tap_share_message(
                    TeamsGraphClient(auth),
                    destination,
                    session,
                    self._credentials,
                    transmission_allowed=allowed,
                )
            except TeamsTapSharingPolicyError as error:
                raise ValueError(str(error)) from error

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._send_done)
        worker.signals.failed.connect(self._send_failed)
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
            return
        assert isinstance(value, _DiscoveryWorkerResult)
        result = value.discovery
        active = self._active_discovery_context
        if active is None or value.context.token != active.token:
            self.discovery_completed.emit(result)
            return
        self._destination = result.destination
        self.discovery_completed.emit(result)

    @pyqtSlot(object, object, int)
    def _send_done(self, worker: _TeamsWorker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._send_in_flight = False
        if generation != self._service.generation:
            return
        self.send_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _send_failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        self._send_in_flight = False
        if generation != self._service.generation:
            return
        self.operation_failed.emit(message)

    @pyqtSlot(object, str, int)
    def _failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            return
        self.operation_failed.emit(message)

    def _require_session(self) -> GraphSession:
        session = self._service.session
        if session is None:
            raise ValueError("Sign in to Microsoft Graph before sharing via Teams.")
        return session

    def _require_auth(self) -> GraphTokenProvider:
        auth = getattr(self._service, "_auth", None)
        if auth is None:
            raise ValueError("Deployment Graph sign-in is required for Teams sharing.")
        return auth

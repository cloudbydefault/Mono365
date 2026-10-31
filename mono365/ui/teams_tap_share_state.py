"""Async Teams TAP share operations (Checkpoint B)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.ephemeral import EphemeralCredential
from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.errors import GraphRequestError
from mono365.graph.models import GraphSession
from mono365.graph.session import GraphSessionService
from mono365.teams.destination import TeamsDestination
from mono365.teams.discovery import discover_test_user_one_to_one_chat
from mono365.teams.integration import destination_matches_session, graph_error_message
from mono365.teams.messaging import TeamsGraphClient
from mono365.teams.tap_sharing import (
    TeamsTapShareSendResult,
    send_synthetic_tap_adaptive_card_test_message,
    send_tap_share_message,
)
from mono365.teams.tap_presentation import TapTeamsPresentationFormat
from mono365.teams.tap_sharing_policy import TeamsTapSharingPolicyError
from mono365.teams.tap_cleanup import attempt_tap_message_cleanup
from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore, default_tap_cleanup_store
from mono365.ui.teams_integration_state import (
    TeamsDiscoveryMode,
    TeamsDiscoveryRequestContext,
    _DiscoveryWorkerResult,
    _TeamsWorker,
)

_SESSION_CHANGED_UNCERTAIN = (
    "Delivery uncertain. The Microsoft Graph session changed before the send "
    "could be confirmed. Inspect the Teams conversation before attempting anything else."
)


class TapShareSendState(str, Enum):
    NOT_VERIFIED = "not_verified"
    READY = "ready"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    DELIVERY_UNCERTAIN = "delivery_uncertain"


@dataclass(frozen=True, slots=True)
class TapShareDiscoveryContext:
    token: int
    coworker_upn: str


class TeamsTapShareController(QObject):
    discovery_completed = pyqtSignal(object)
    send_completed = pyqtSignal(object)
    synthetic_test_completed = pyqtSignal(object)
    operation_failed = pyqtSignal(str)
    send_state_changed = pyqtSignal(object)
    cleanup_completed = pyqtSignal(object)

    def __init__(
        self,
        service: GraphSessionService,
        credentials: tuple[EphemeralCredential, ...],
        *,
        cleanup_store: TapMessageCleanupStore | None = None,
        thread_pool: QThreadPool | None = None,
        presentation_format: TapTeamsPresentationFormat = TapTeamsPresentationFormat.STANDARD_MESSAGE,
    ) -> None:
        super().__init__()
        self._service = service
        self._credentials = credentials
        self._cleanup_store = cleanup_store
        self._pool = thread_pool or QThreadPool.globalInstance()
        self._presentation_format = presentation_format
        self._workers: set[_TeamsWorker] = set()
        self._destination: TeamsDestination | None = None
        self._discovery_token = 0
        self._active_discovery_context: TapShareDiscoveryContext | None = None
        self._send_state = TapShareSendState.NOT_VERIFIED
        self._ui_open = True

    @property
    def verified_destination(self) -> TeamsDestination | None:
        return self._destination

    @property
    def send_state(self) -> TapShareSendState:
        return self._send_state

    @property
    def ui_open(self) -> bool:
        return self._ui_open

    def mark_ui_closed(self) -> None:
        self._ui_open = False

    def release_retained_credentials(self) -> None:
        self._credentials = ()

    def invalidate_verification(self) -> None:
        if self._send_state in (
            TapShareSendState.SENT,
            TapShareSendState.DELIVERY_UNCERTAIN,
        ):
            return
        self._active_discovery_context = None
        self._destination = None
        self._set_send_state(TapShareSendState.NOT_VERIFIED)

    def set_presentation_format(self, presentation_format: TapTeamsPresentationFormat) -> None:
        self._presentation_format = presentation_format

    @property
    def presentation_format(self) -> TapTeamsPresentationFormat:
        return self._presentation_format

    def begin_discovery(self, *, coworker_upn: str) -> TapShareDiscoveryContext:
        if self._send_state is TapShareSendState.SENT:
            raise ValueError("These TAPs were already sent to Teams for this session.")
        if self._send_state is TapShareSendState.DELIVERY_UNCERTAIN:
            raise ValueError(
                "Delivery is uncertain for this TAP bundle. Inspect the Teams "
                "conversation before attempting anything else."
            )
        self._discovery_token += 1
        context = TapShareDiscoveryContext(
            token=self._discovery_token,
            coworker_upn=coworker_upn.strip(),
        )
        self._active_discovery_context = context
        self._destination = None
        self._set_send_state(TapShareSendState.NOT_VERIFIED)
        return context

    def discover_coworker_chat(self, *, context: TapShareDiscoveryContext) -> None:
        session = self._require_session()
        auth = self._require_auth()
        generation = self._service.generation
        upn = context.coworker_upn.strip()
        expected_token = context.token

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
        worker.signals.failed.connect(
            lambda w, message, gen: self._discovery_failed(
                w,
                message,
                gen,
                expected_token=expected_token,
            )
        )
        self._workers.add(worker)
        self._pool.start(worker)

    def send_taps(self) -> None:
        if not self._ui_open:
            raise ValueError("The share dialog is no longer active.")
        if self._send_state is TapShareSendState.SENT:
            raise ValueError("These TAPs were already sent to Teams.")
        if self._send_state is TapShareSendState.DELIVERY_UNCERTAIN:
            raise ValueError(
                "Delivery is uncertain for this TAP bundle. Inspect the Teams "
                "conversation before attempting anything else."
            )
        if self._send_state is TapShareSendState.SENDING:
            raise ValueError("A Teams send is already in progress.")
        destination = self._destination
        if destination is None:
            raise ValueError("Verify the coworker destination before sending.")
        session = self._require_session()
        destination_matches_session(destination, session)
        auth = self._require_auth()
        generation = self._service.generation
        self._set_send_state(TapShareSendState.SENDING)

        def run() -> TeamsTapShareSendResult:
            try:
                return send_tap_share_message(
                    TeamsGraphClient(auth),
                    destination,
                    session,
                    self._credentials,
                    presentation_format=self._presentation_format,
                )
            except TeamsTapSharingPolicyError as error:
                raise ValueError(str(error)) from error

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._send_done)
        worker.signals.failed.connect(self._send_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def send_synthetic_adaptive_card_test(self) -> None:
        if not self._ui_open:
            raise ValueError("The share dialog is no longer active.")
        if self._send_state is TapShareSendState.SENDING:
            raise ValueError("A Teams send is already in progress.")
        destination = self._destination
        if destination is None:
            raise ValueError("Verify the coworker destination before testing.")
        session = self._require_session()
        destination_matches_session(destination, session)
        auth = self._require_auth()
        generation = self._service.generation
        self._set_send_state(TapShareSendState.SENDING)

        def run() -> TeamsTapShareSendResult:
            return send_synthetic_tap_adaptive_card_test_message(
                TeamsGraphClient(auth),
                destination,
                session,
            )

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._synthetic_test_done)
        worker.signals.failed.connect(self._synthetic_test_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    @pyqtSlot(object, object, int)
    def _synthetic_test_done(
        self,
        worker: _TeamsWorker,
        value: object,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._resolve_stale_send()
            return
        if not self._ui_open:
            if self._send_state is TapShareSendState.SENDING:
                self._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
            return
        self._set_send_state(TapShareSendState.READY)
        self.synthetic_test_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _synthetic_test_failed(
        self,
        worker: _TeamsWorker,
        message: str,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._resolve_stale_send()
            return
        if not self._ui_open:
            if self._send_state is TapShareSendState.SENDING:
                self._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
            return
        self._set_send_state(TapShareSendState.READY)
        self.operation_failed.emit(message)

    def retry_message_cleanup(self, record: TapMessageCleanupRecord) -> None:
        session = self._require_session()
        auth = self._require_auth()
        generation = self._service.generation
        record_id = record.record_id

        def run() -> TapMessageCleanupRecord:
            store = self._cleanup_store or default_tap_cleanup_store()
            stored = store.get(record_id)
            if stored is None:
                raise ValueError("This cleanup record is no longer available.")
            return attempt_tap_message_cleanup(
                store=store,
                session=session,
                auth=auth,
                record=stored,
            )

        worker = _TeamsWorker(run, session_generation=generation)
        worker.signals.completed.connect(self._cleanup_retry_done)
        worker.signals.failed.connect(self._cleanup_retry_failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def _set_send_state(self, state: TapShareSendState) -> None:
        if self._send_state is state:
            return
        self._send_state = state
        self.send_state_changed.emit(state)

    def _resolve_stale_send(self) -> None:
        if self._send_state is not TapShareSendState.SENDING:
            return
        self.release_retained_credentials()
        self._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
        if self._ui_open:
            self.operation_failed.emit(_SESSION_CHANGED_UNCERTAIN)

    @pyqtSlot(object, object, int)
    def _discovery_done(
        self,
        worker: _TeamsWorker,
        value: object,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        if not self._ui_open or generation != self._service.generation:
            return
        assert isinstance(value, _DiscoveryWorkerResult)
        result = value.discovery
        active = self._active_discovery_context
        if active is None or value.context.token != active.token:
            return
        self._destination = result.destination
        if result.destination is not None and self._send_state is not TapShareSendState.SENT:
            self._set_send_state(TapShareSendState.READY)
        self.discovery_completed.emit(result)

    def _discovery_failed(
        self,
        worker: _TeamsWorker,
        message: str,
        generation: int,
        *,
        expected_token: int,
    ) -> None:
        self._workers.discard(worker)
        if not self._ui_open or generation != self._service.generation:
            return
        active = self._active_discovery_context
        if active is None or active.token != expected_token:
            return
        self.operation_failed.emit(message)

    @pyqtSlot(object, object, int)
    def _send_done(self, worker: _TeamsWorker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._resolve_stale_send()
            return
        if not self._ui_open:
            if self._send_state is TapShareSendState.SENDING:
                self._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
            return
        self.release_retained_credentials()
        self._set_send_state(TapShareSendState.SENT)
        self.send_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _send_failed(self, worker: _TeamsWorker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        if generation != self._service.generation:
            self._resolve_stale_send()
            return
        if not self._ui_open:
            if self._send_state is TapShareSendState.SENDING:
                self._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
            return
        if "delivery uncertain" in message.casefold():
            self._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
            self.release_retained_credentials()
        else:
            self._set_send_state(TapShareSendState.FAILED)
        self.operation_failed.emit(message)

    @pyqtSlot(object, object, int)
    def _cleanup_retry_done(
        self,
        worker: _TeamsWorker,
        value: object,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        if not self._ui_open or generation != self._service.generation:
            return
        assert isinstance(value, TapMessageCleanupRecord)
        self.cleanup_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _cleanup_retry_failed(
        self,
        worker: _TeamsWorker,
        message: str,
        generation: int,
    ) -> None:
        self._workers.discard(worker)
        if not self._ui_open or generation != self._service.generation:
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

"""Async controller for the TAP Management dashboard."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.assisted_resolution import rank_assisted_candidates
from mono365.actions.resolution import resolve_manual_users
from mono365.actions.tap_management_dashboard import (
    TapDashboardTapSnapshot,
    cleanup_records_for_dashboard,
    evaluate_tap_dashboard_status,
)
from mono365.graph.errors import GraphNotFoundError, GraphRequestError
from mono365.graph.models import GraphSession, LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.users import GraphUsers
from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.ui.tap_revoke_state import (
    TapRevokeConfirmUserPayload,
    TapRevokeResolvePayload,
    TapRevokeSearchPayload,
)


class _Signals(QObject):
    completed = pyqtSignal(object, object, int)
    failed = pyqtSignal(object, str, int)


class _Worker(QRunnable):
    def __init__(
        self,
        operation: Callable[[], object],
        *,
        session_generation: int,
    ) -> None:
        super().__init__()
        self.signals = _Signals()
        self._operation = operation
        self._session_generation = session_generation

    def run(self) -> None:
        try:
            value = self._operation()
        except Exception as error:
            self.signals.failed.emit(self, str(error), self._session_generation)
        else:
            self.signals.completed.emit(self, value, self._session_generation)


@dataclass(frozen=True, slots=True)
class TapManagementStatusPayload:
    user: LiveUser
    snapshot: TapDashboardTapSnapshot
    status_token: int
    session_generation: int


@dataclass(frozen=True, slots=True)
class TapManagementCleanupPayload:
    associated: tuple[TapMessageCleanupRecord, ...]
    legacy: tuple[TapMessageCleanupRecord, ...]
    cleanup_token: int
    session_generation: int


class TapManagementController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)
    confirm_user_completed = pyqtSignal(object)
    confirm_user_failed = pyqtSignal(str)
    resolve_completed = pyqtSignal(object)
    resolve_failed = pyqtSignal(str)
    tap_status_completed = pyqtSignal(object)
    cleanup_loaded = pyqtSignal(object)
    operation_failed = pyqtSignal(str)

    def __init__(
        self,
        service: GraphSessionService,
        *,
        cleanup_store: TapMessageCleanupStore | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._cleanup_store = cleanup_store
        self._pool = QThreadPool.globalInstance()
        self._workers: set[_Worker] = set()
        self._busy = False
        self._search_token = 0
        self._confirm_token = 0
        self._resolve_token = 0
        self._status_token = 0
        self._cleanup_token = 0

    def set_cleanup_store(self, store: TapMessageCleanupStore | None) -> None:
        self._cleanup_store = store

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def worker_count(self) -> int:
        return len(self._workers)

    def invalidate_pending(self) -> None:
        self._search_token += 1
        self._confirm_token += 1
        self._resolve_token += 1
        self._status_token += 1
        self._cleanup_token += 1

    def search_live_users(self, search_text: str) -> None:
        if self._busy:
            raise ValueError("Wait for the current dashboard operation to finish.")
        query = search_text.strip()
        if not query:
            raise ValueError("Enter a name, UPN, email, or object ID to search.")
        session = self._require_session()
        service = self._service
        self._search_token += 1
        token = self._search_token
        generation = service.generation
        tenant_id = session.tenant_id
        self._busy = True

        def run() -> TapRevokeSearchPayload:
            users_api = GraphUsers(service.graph_client())
            discovered = users_api.find_assisted_candidates(query)
            ranked = rank_assisted_candidates(
                query,
                discovered,
                original_input_token=query,
            )
            return TapRevokeSearchPayload(
                result=ranked,
                graph_generation=generation,
                tenant_id=tenant_id,
                search_token=token,
                search_text=query,
            )

        self._start_worker(run, generation, self._search_done)

    def confirm_selected_user(
        self,
        object_id: str,
        *,
        input_token: str,
        search_generation: int,
        search_tenant_id: str,
    ) -> None:
        if self._busy:
            raise ValueError("Wait for the current dashboard operation to finish.")
        session = self._require_session()
        if (
            self._service.generation != search_generation
            or session.tenant_id.casefold() != search_tenant_id.casefold()
        ):
            raise ValueError("Graph session changed before the user could be confirmed.")
        cleaned_id = object_id.strip()
        if not cleaned_id:
            raise ValueError("Select a user from the search results.")
        service = self._service
        self._confirm_token += 1
        token = self._confirm_token
        generation = service.generation
        self._busy = True

        def run() -> TapRevokeConfirmUserPayload:
            try:
                live = GraphUsers(service.graph_client()).get(cleaned_id)
            except GraphNotFoundError:
                return TapRevokeConfirmUserPayload(
                    live=None,
                    message="The selected user no longer exists in this tenant.",
                    object_id=cleaned_id,
                    input_token=input_token,
                    graph_generation=generation,
                    confirm_token=token,
                )
            except GraphRequestError as error:
                return TapRevokeConfirmUserPayload(
                    live=None,
                    message=error.details.message or "Could not confirm the selected user.",
                    object_id=cleaned_id,
                    input_token=input_token,
                    graph_generation=generation,
                    confirm_token=token,
                )
            return TapRevokeConfirmUserPayload(
                live=live,
                message=None,
                object_id=cleaned_id,
                input_token=input_token,
                graph_generation=generation,
                confirm_token=token,
            )

        self._start_worker(run, generation, self._confirm_done)

    def resolve_user(self, identifier: str) -> None:
        if self._busy:
            raise ValueError("Wait for the current dashboard operation to finish.")
        cleaned = identifier.strip()
        if not cleaned:
            raise ValueError("Enter a UPN, email, display name, or object ID to verify.")
        service = self._service
        self._resolve_token += 1
        token = self._resolve_token
        generation = service.generation
        self._busy = True

        def run() -> TapRevokeResolvePayload:
            users_api = GraphUsers(service.graph_client())
            target = resolve_manual_users((cleaned,), users_api)[0]
            if not target.is_resolved or target.live_user is None:
                return TapRevokeResolvePayload(
                    live=None,
                    message=target.resolution_error
                    or "No matching user was found. Try Search live users…",
                    input_token=cleaned,
                    graph_generation=generation,
                    resolve_token=token,
                )
            try:
                live = users_api.get(target.live_user.id)
            except GraphNotFoundError:
                return TapRevokeResolvePayload(
                    live=None,
                    message="The user no longer exists in this tenant.",
                    input_token=cleaned,
                    graph_generation=generation,
                    resolve_token=token,
                )
            return TapRevokeResolvePayload(
                live=live,
                message=None,
                input_token=cleaned,
                graph_generation=generation,
                resolve_token=token,
            )

        self._start_worker(run, generation, self._resolve_done)

    def refresh_tap_status(self, user: LiveUser) -> None:
        if self._busy:
            raise ValueError("Wait for the current dashboard operation to finish.")
        service = self._service
        session = self._require_session()
        self._status_token += 1
        token = self._status_token
        generation = service.generation
        self._busy = True

        def run() -> TapManagementStatusPayload:
            snapshot = evaluate_tap_dashboard_status(
                service.graph_client(),
                user,
                session=session,
            )
            return TapManagementStatusPayload(
                user=user,
                snapshot=snapshot,
                status_token=token,
                session_generation=generation,
            )

        self._start_worker(run, generation, self._status_done)

    def refresh_cleanup_records(self, *, selected_user_object_id: str | None) -> None:
        session = self._require_session()
        operator = session.operator
        if operator is None:
            self.operation_failed.emit(
                "Teams cleanup overview requires a signed-in operator with an Entra object ID."
            )
            return
        if self._cleanup_store is None:
            self.operation_failed.emit("Teams cleanup store is not available.")
            return
        self._cleanup_token += 1
        token = self._cleanup_token
        generation = self._service.generation
        try:
            records = self._cleanup_store.load_records()
        except RuntimeError as error:
            self.operation_failed.emit(str(error))
            return
        associated, legacy = cleanup_records_for_dashboard(
            records,
            tenant_id=session.tenant_id,
            operator_object_id=operator.object_id.strip(),
            selected_user_object_id=selected_user_object_id,
        )
        self.cleanup_loaded.emit(
            TapManagementCleanupPayload(
                associated=associated,
                legacy=legacy,
                cleanup_token=token,
                session_generation=generation,
            )
        )

    def _require_session(self) -> GraphSession:
        session = self._service.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before using TAP Management.")
        return session

    def _start_worker(
        self,
        operation: Callable[[], object],
        generation: int,
        done_slot: Callable[[_Worker, object, int], None],
    ) -> None:
        worker = _Worker(operation, session_generation=generation)
        worker.signals.completed.connect(done_slot)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    @pyqtSlot(object, object, int)
    def _search_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeSearchPayload)
        if value.search_token != self._search_token:
            return
        self.search_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _failed(self, worker: _Worker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        self.operation_failed.emit(message)

    @pyqtSlot(object, object, int)
    def _confirm_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeConfirmUserPayload)
        if value.confirm_token != self._confirm_token:
            return
        if value.message is not None or value.live is None:
            self.confirm_user_failed.emit(
                value.message or "Could not confirm the selected user."
            )
            return
        self.confirm_user_completed.emit(value)

    @pyqtSlot(object, object, int)
    def _resolve_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeResolvePayload)
        if value.resolve_token != self._resolve_token:
            return
        if value.live is None:
            self.resolve_failed.emit(value.message or "Could not verify the user.")
            return
        self.resolve_completed.emit(value)

    @pyqtSlot(object, object, int)
    def _status_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapManagementStatusPayload)
        if value.status_token != self._status_token:
            return
        self.tap_status_completed.emit(value)

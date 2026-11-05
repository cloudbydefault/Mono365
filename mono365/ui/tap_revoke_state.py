"""Async controller for Revoke Temporary Access Pass."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.assisted_resolution import AssistedResolutionResult, rank_assisted_candidates
from mono365.actions.resolution import resolve_manual_users
from mono365.actions.tap_early_teams_cleanup import (
    TapEarlyCleanupExecuteResult,
    build_early_cleanup_review,
    execute_early_cleanup,
)
from mono365.actions.tap_revocation import (
    TapRevokeOutcome,
    TapRevokeResult,
    TapRevokeSessionBinding,
    build_tap_revoke_session_binding,
    inspect_tap_for_user,
    revoke_temporary_access_pass,
    verify_tap_revoke_session_binding,
)
from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.errors import GraphNotFoundError, GraphRequestError
from mono365.graph.models import GraphSession, LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.graph.users import GraphUsers
from mono365.teams.tap_cleanup_early import TapEarlyCleanupReview
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore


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
class TapRevokeInspectPayload:
    user: LiveUser
    method: TapAuthenticationMethod | None
    result: TapRevokeResult | None
    binding: TapRevokeSessionBinding | None = None


@dataclass(frozen=True, slots=True)
class TapRevokeExecutePayload:
    result: TapRevokeResult


@dataclass(frozen=True, slots=True)
class TapRevokeSearchPayload:
    result: AssistedResolutionResult
    graph_generation: int
    tenant_id: str
    search_token: int
    search_text: str


@dataclass(frozen=True, slots=True)
class TapRevokeConfirmUserPayload:
    live: LiveUser | None
    message: str | None
    object_id: str
    input_token: str
    graph_generation: int
    confirm_token: int


@dataclass(frozen=True, slots=True)
class TapRevokeResolvePayload:
    live: LiveUser | None
    message: str | None
    input_token: str
    graph_generation: int
    resolve_token: int


@dataclass(frozen=True, slots=True)
class TapEarlyCleanupReviewPayload:
    review: TapEarlyCleanupReview | None
    user_object_id: str
    authentication_method_id: str
    early_token: int


@dataclass(frozen=True, slots=True)
class TapEarlyCleanupExecutePayload:
    result: TapEarlyCleanupExecuteResult
    early_token: int


class TapRevokeController(QObject):
    inspect_completed = pyqtSignal(object)
    revoke_completed = pyqtSignal(object)
    operation_failed = pyqtSignal(str)
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)
    confirm_user_completed = pyqtSignal(object)
    confirm_user_failed = pyqtSignal(str)
    resolve_completed = pyqtSignal(object)
    resolve_failed = pyqtSignal(str)
    early_review_completed = pyqtSignal(object)
    early_cleanup_completed = pyqtSignal(object)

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
        self._early_token = 0

    def set_cleanup_store(self, store: TapMessageCleanupStore | None) -> None:
        self._cleanup_store = store

    @property
    def has_cleanup_store(self) -> bool:
        return self._cleanup_store is not None

    @property
    def busy(self) -> bool:
        return self._busy

    def invalidate_pending(self) -> None:
        self._search_token += 1
        self._confirm_token += 1
        self._resolve_token += 1
        self._early_token += 1

    def review_early_teams_cleanup(
        self,
        *,
        user_object_id: str,
        authentication_method_id: str,
    ) -> None:
        if self._busy:
            raise ValueError("A TAP revoke operation is already in progress.")
        if self._cleanup_store is None:
            raise ValueError("Teams cleanup store is not available.")
        session = self._require_session()
        service = self._service
        self._early_token += 1
        token = self._early_token
        generation = service.generation
        self._busy = True

        def run() -> TapEarlyCleanupReviewPayload:
            review = build_early_cleanup_review(
                self._cleanup_store,
                service.graph_client(),
                user_object_id=user_object_id,
                authentication_method_id=authentication_method_id,
            )
            return TapEarlyCleanupReviewPayload(
                review=review,
                user_object_id=user_object_id,
                authentication_method_id=authentication_method_id,
                early_token=token,
            )

        worker = _Worker(run, session_generation=generation)
        worker.signals.completed.connect(self._early_review_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def execute_early_teams_cleanup(
        self,
        *,
        user_object_id: str,
        authentication_method_id: str,
    ) -> None:
        if self._busy:
            raise ValueError("A TAP revoke operation is already in progress.")
        if self._cleanup_store is None:
            raise ValueError("Teams cleanup store is not available.")
        session = self._require_session()
        service = self._service
        auth = self._require_auth()
        self._early_token += 1
        token = self._early_token
        generation = service.generation
        self._busy = True

        def run() -> TapEarlyCleanupExecutePayload:
            review = build_early_cleanup_review(
                self._cleanup_store,
                service.graph_client(),
                user_object_id=user_object_id,
                authentication_method_id=authentication_method_id,
            )
            if review is None:
                raise ValueError(
                    "No Teams cleanup record is associated with this Temporary Access Pass."
                )
            if not review.eligible:
                return TapEarlyCleanupExecutePayload(
                    result=TapEarlyCleanupExecuteResult(
                        review=review,
                        record=review.record,
                    )
                )
            result = execute_early_cleanup(
                store=self._cleanup_store,
                session=session,
                auth=auth,
                read_client=service.graph_client(),
                record=review.record,
            )
            return TapEarlyCleanupExecutePayload(result=result, early_token=token)

        worker = _Worker(run, session_generation=generation)
        worker.signals.completed.connect(self._early_cleanup_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def search_live_users(self, search_text: str) -> None:
        if self._busy:
            raise ValueError("A TAP revoke operation is already in progress.")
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
            raise ValueError("A TAP revoke operation is already in progress.")
        session = self._require_session()
        if (
            self._service.generation != search_generation
            or session.tenant_id.casefold() != search_tenant_id.casefold()
        ):
            raise ValueError(
                "Graph session changed before the user could be confirmed."
            )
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
            raise ValueError("A TAP revoke operation is already in progress.")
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

    def inspect_user(self, live: LiveUser) -> None:
        if self._busy:
            raise ValueError("A TAP revoke operation is already in progress.")
        if not (live.user_principal_name or "").strip():
            raise ValueError(
                "The selected user has no UPN in Microsoft Graph. "
                "Choose a different account."
            )
        session = self._require_session()
        service = self._service
        generation = self._service.generation
        self._busy = True

        def run() -> TapRevokeInspectPayload:
            client = service.graph_client()
            users = GraphUsers(client)
            try:
                user = users.get(live.id)
            except GraphNotFoundError:
                return TapRevokeInspectPayload(
                    user=live,
                    method=None,
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "The user no longer exists in this tenant.",
                    ),
                )
            canonical_upn = (user.user_principal_name or "").strip()
            if not canonical_upn:
                return TapRevokeInspectPayload(
                    user=user,
                    method=None,
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "The user has no UPN in Microsoft Graph.",
                    ),
                )
            if user.id.casefold() != live.id.casefold():
                return TapRevokeInspectPayload(
                    user=user,
                    method=None,
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "User identity mismatch after revalidation.",
                    ),
                )
            method, error = inspect_tap_for_user(client, user, session=session)
            binding: TapRevokeSessionBinding | None = None
            if error is None:
                built, build_error = build_tap_revoke_session_binding(
                    session,
                    session_generation=generation,
                    verified_upn=canonical_upn,
                )
                if build_error is not None:
                    return TapRevokeInspectPayload(
                        user=user,
                        method=method,
                        result=build_error,
                        binding=None,
                    )
                binding = built
            return TapRevokeInspectPayload(
                user=user,
                method=method,
                result=error,
                binding=binding,
            )

        self._start_worker(run, generation, self._inspect_done)

    def revoke(
        self,
        *,
        user: LiveUser,
        method: TapAuthenticationMethod,
        binding: TapRevokeSessionBinding,
    ) -> None:
        if self._busy:
            raise ValueError("A TAP revoke operation is already in progress.")
        session = self._require_session()
        service = self._service
        generation = self._service.generation
        mismatch = verify_tap_revoke_session_binding(
            binding,
            session,
            session_generation=generation,
        )
        if mismatch is not None:
            raise ValueError(mismatch.message)
        self._busy = True

        def run() -> TapRevokeExecutePayload:
            if service.session is None:
                return TapRevokeExecutePayload(
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "Connect to Microsoft Graph before revoking a TAP.",
                    )
                )
            read = service.graph_client()
            mutation = service.mutation_client()

            def resolve_live() -> tuple[GraphSession | None, int]:
                return service.session, service.generation

            result = revoke_temporary_access_pass(
                read,
                mutation,
                user=user,
                expected=method,
                binding=binding,
                resolve_live_session=resolve_live,
            )
            return TapRevokeExecutePayload(result=result)

        worker = _Worker(run, session_generation=generation)
        worker.signals.completed.connect(self._revoke_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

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

    def _require_session(self) -> GraphSession:
        session = self._service.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before revoking a TAP.")
        return session

    @pyqtSlot(object, object, int)
    def _inspect_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeInspectPayload)
        self.inspect_completed.emit(value)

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

    @pyqtSlot(object, object, int)
    def _confirm_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeConfirmUserPayload)
        if value.confirm_token != self._confirm_token:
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
        self.resolve_completed.emit(value)

    @pyqtSlot(object, object, int)
    def _revoke_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeExecutePayload)
        self.revoke_completed.emit(value)

    @pyqtSlot(object, object, int)
    def _early_review_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapEarlyCleanupReviewPayload)
        if value.early_token != self._early_token:
            return
        self.early_review_completed.emit(value)

    @pyqtSlot(object, object, int)
    def _early_cleanup_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapEarlyCleanupExecutePayload)
        if value.early_token != self._early_token:
            return
        self.early_cleanup_completed.emit(value)

    def _require_auth(self) -> GraphTokenProvider:
        auth = getattr(self._service, "_auth", None)
        if auth is None:
            raise ValueError("Deployment Graph sign-in is required for Teams cleanup.")
        return auth

    @pyqtSlot(object, str, int)
    def _failed(self, worker: _Worker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        self.operation_failed.emit(message)

"""Async controller for Revoke Temporary Access Pass."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.tap_revocation import (
    TapRevokeOutcome,
    TapRevokeResult,
    TapRevokeSessionBinding,
    build_tap_revoke_session_binding,
    inspect_tap_for_user,
    revoke_temporary_access_pass,
    verify_tap_revoke_session_binding,
)
from mono365.graph.models import GraphSession, LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.graph.users import GraphUsers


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


class TapRevokeController(QObject):
    inspect_completed = pyqtSignal(object)
    revoke_completed = pyqtSignal(object)
    operation_failed = pyqtSignal(str)

    def __init__(self, service: GraphSessionService) -> None:
        super().__init__()
        self._service = service
        self._pool = QThreadPool.globalInstance()
        self._workers: set[_Worker] = set()
        self._busy = False

    @property
    def busy(self) -> bool:
        return self._busy

    def inspect_user_upn(self, upn: str) -> None:
        if self._busy:
            raise ValueError("A TAP revoke operation is already in progress.")
        session = self._require_session()
        service = self._service
        normalized = upn.strip()
        if not normalized:
            raise ValueError("Enter a user principal name to verify.")
        generation = self._service.generation
        self._busy = True

        def run() -> TapRevokeInspectPayload:
            client = service.graph_client()
            users = GraphUsers(client)
            matches = users.find_by_upn(normalized)
            if not matches:
                return TapRevokeInspectPayload(
                    user=_placeholder_user(normalized),
                    method=None,
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "No matching user was found in this tenant.",
                    ),
                )
            if len(matches) > 1:
                return TapRevokeInspectPayload(
                    user=matches[0],
                    method=None,
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "Multiple users matched this UPN. Resolve ambiguity before revoking.",
                    ),
                )
            user = matches[0]
            method, error = inspect_tap_for_user(client, user, session=session)
            binding: TapRevokeSessionBinding | None = None
            if error is None:
                built, build_error = build_tap_revoke_session_binding(
                    session,
                    session_generation=generation,
                    verified_upn=normalized,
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

        worker = _Worker(run, session_generation=generation)
        worker.signals.completed.connect(self._inspect_done)
        worker.signals.failed.connect(self._failed)
        self._workers.add(worker)
        self._pool.start(worker)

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
            current_session = service.session
            if current_session is None:
                return TapRevokeExecutePayload(
                    result=TapRevokeResult(
                        TapRevokeOutcome.FAILED,
                        "Connect to Microsoft Graph before revoking a TAP.",
                    )
                )
            current_generation = service.generation
            mismatch_live = verify_tap_revoke_session_binding(
                binding,
                current_session,
                session_generation=current_generation,
            )
            if mismatch_live is not None:
                return TapRevokeExecutePayload(result=mismatch_live)
            read = service.graph_client()
            mutation = service.mutation_client()
            result = revoke_temporary_access_pass(
                read,
                mutation,
                user=user,
                expected=method,
                session=current_session,
                binding=binding,
                session_generation=current_generation,
            )
            return TapRevokeExecutePayload(result=result)

        worker = _Worker(run, session_generation=generation)
        worker.signals.completed.connect(self._revoke_done)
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
    def _revoke_done(self, worker: _Worker, value: object, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        assert isinstance(value, TapRevokeExecutePayload)
        self.revoke_completed.emit(value)

    @pyqtSlot(object, str, int)
    def _failed(self, worker: _Worker, message: str, generation: int) -> None:
        self._workers.discard(worker)
        self._busy = False
        if generation != self._service.generation:
            return
        self.operation_failed.emit(message)


def _placeholder_user(upn: str) -> LiveUser:
    return LiveUser(
        id="00000000-0000-0000-0000-000000000000",
        display_name="—",
        user_principal_name=upn,
        mail=None,
        account_enabled=None,
        user_type=None,
        external_user_state=None,
        on_premises_sync_enabled=None,
        department=None,
        company_name=None,
        job_title=None,
    )

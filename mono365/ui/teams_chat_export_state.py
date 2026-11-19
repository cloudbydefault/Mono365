"""Async controller for Teams Chat Export (Tools workflow)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

from mono365.actions.assisted_resolution import rank_assisted_candidates
from mono365.actions.audit import ActionAuditStore
from mono365.actions.resolution import resolve_manual_users
from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig
from mono365.graph.errors import GraphNotFoundError, GraphRequestError
from mono365.graph.models import GraphSession, LiveUser
from mono365.graph.session import GraphSessionService
from mono365.graph.users import GraphUsers
from mono365.teams.export.audit import TeamsExportAuditPayload, append_teams_export_audit
from mono365.teams.export.auth.client_credentials import (
    TeamsExportClientCredentialsProvider,
    TeamsExportProviderIdentity,
)
from mono365.teams.export.authorization import validate_export_request
from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.errors import TeamsExportCancelledError, TeamsExportError
from mono365.teams.export.graph_client import TeamsExportGraphClient
from mono365.teams.export.live_authorization import LiveExportAuthorizationGrant
from mono365.teams.export.models import (
    ExportDateRangeKind,
    FrozenExportWindow,
    TeamsExportAuthorization,
    TeamsExportProgress,
    TeamsExportRequest,
    TeamsExportResult,
    TeamsExportStatus,
    VerifiedExportUser,
)
from mono365.teams.export.orchestrator import TeamsChatExportOrchestrator
from mono365.teams.export.deployment_service import TeamsExportAssistantService
from mono365.teams.export.timezone_resolve import resolve_operator_timezone
from mono365.deployment.models import TeamsExportReadiness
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
class TeamsExportReadinessPayload:
    readiness: TeamsExportReadiness
    session_generation: int


@dataclass(frozen=True, slots=True)
class TeamsExportRunPayload:
    result: TeamsExportResult
    elapsed_s: float
    session_generation: int
    formats_label: str


class TeamsChatExportController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)
    confirm_user_completed = pyqtSignal(object)
    confirm_user_failed = pyqtSignal(str)
    resolve_completed = pyqtSignal(object)
    resolve_failed = pyqtSignal(str)
    readiness_completed = pyqtSignal(object)
    readiness_failed = pyqtSignal(str)
    export_progress = pyqtSignal(object, str)
    export_completed = pyqtSignal(object)
    export_failed = pyqtSignal(str)
    export_phase = pyqtSignal(str)

    def __init__(self, service: GraphSessionService) -> None:
        super().__init__()
        self._service = service
        self._pool = QThreadPool.globalInstance()
        self._workers: set[_Worker] = set()
        self._busy = False
        self._export_busy = False
        self._cancel_export = False
        self._search_token = 0
        self._confirm_token = 0
        self._resolve_token = 0
        self._readiness_token = 0

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def export_busy(self) -> bool:
        return self._export_busy

    def invalidate_pending(self) -> None:
        self._search_token += 1
        self._confirm_token += 1
        self._resolve_token += 1
        self._readiness_token += 1
        self.cancel_export()

    def cancel_export(self) -> None:
        self._cancel_export = True

    def reset_export_cancel(self) -> None:
        self._cancel_export = False

    def search_live_users(self, search_text: str) -> None:
        if self._busy or self._export_busy:
            raise ValueError("Wait for the current operation to finish.")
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

        self._start_worker(run, generation, self._search_done, self.search_failed.emit)

    def confirm_selected_user(
        self,
        object_id: str,
        *,
        input_token: str,
        search_generation: int,
        search_tenant_id: str,
    ) -> None:
        if self._busy or self._export_busy:
            raise ValueError("Wait for the current operation to finish.")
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

        self._start_worker(run, generation, self._confirm_done, self.confirm_user_failed.emit)

    def resolve_direct(self, text: str) -> None:
        if self._busy or self._export_busy:
            raise ValueError("Wait for the current operation to finish.")
        token_text = text.strip()
        if not token_text:
            raise ValueError("Enter a display name, UPN, email, or object ID.")
        session = self._require_session()
        service = self._service
        self._resolve_token += 1
        token = self._resolve_token
        generation = service.generation
        tenant_id = session.tenant_id
        self._busy = True

        def run() -> TapRevokeResolvePayload:
            users_api = GraphUsers(service.graph_client())
            target = resolve_manual_users((token_text,), users_api)[0]
            if not target.is_resolved or target.live_user is None:
                return TapRevokeResolvePayload(
                    live=None,
                    message=target.resolution_error
                    or "No matching user was found. Try assisted search.",
                    input_token=token_text,
                    graph_generation=generation,
                    resolve_token=token,
                )
            try:
                live = users_api.get(target.live_user.id)
            except GraphNotFoundError:
                return TapRevokeResolvePayload(
                    live=None,
                    message="The user no longer exists in this tenant.",
                    input_token=token_text,
                    graph_generation=generation,
                    resolve_token=token,
                )
            return TapRevokeResolvePayload(
                live=live,
                message=None,
                input_token=token_text,
                graph_generation=generation,
                resolve_token=token,
            )

        self._start_worker(run, generation, self._resolve_done, self.resolve_failed.emit)

    def inspect_readiness(
        self,
        deployment: DeploymentConfig | None,
        export_config: TeamsExportDeploymentConfig,
    ) -> None:
        if self._busy:
            raise ValueError("Wait for the current operation to finish.")
        self._readiness_token += 1
        token = self._readiness_token
        generation = self._service.generation
        self._busy = True

        def run() -> TeamsExportReadinessPayload:
            if deployment is None:
                from mono365.deployment.models import ReadinessState

                readiness = TeamsExportReadiness(
                    state=ReadinessState.PARTIAL,
                    enabled=export_config.enabled,
                    expected_tenant_id="",
                    export_client_id=export_config.application_client_id,
                    authenticated_tenant_id=None,
                    account=None,
                    app_found=False,
                    app_display_name=None,
                    application_object_id=None,
                    service_principal_present=False,
                    tenant_matches=False,
                    missing_app_roles=(),
                    missing_app_role_consent=(),
                    operator_message="Deployment is not configured.",
                )
            else:
                readiness = TeamsExportAssistantService().inspect(deployment, export_config)
            return TeamsExportReadinessPayload(
                readiness=readiness,
                session_generation=generation,
            )

        self._start_worker(
            run,
            generation,
            self._readiness_done,
            self.readiness_failed.emit,
            token=token,
        )

    def run_export(
        self,
        *,
        request: TeamsExportRequest,
        grant: LiveExportAuthorizationGrant,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
        client_secret: str,
        local_timezone: str | None,
        audit_store: ActionAuditStore | None,
        formats_label: str,
        date_scope_label: str,
    ) -> None:
        if self._export_busy or self._busy:
            raise ValueError("An export is already in progress.")
        session = self._require_session()
        if session.operator is None:
            raise ValueError("Operator identity is not available.")
        self._export_busy = True
        self.reset_export_cancel()
        generation = self._service.generation
        started = datetime.now(timezone.utc)
        tenant_id = session.tenant_id
        operator_id = session.operator.object_id
        operator_upn = session.operator.user_principal_name

        def run() -> TeamsExportRunPayload:
            provider = TeamsExportClientCredentialsProvider(
                tenant_id=deployment.tenant_id,
                client_id=export_config.application_client_id or "",
                client_secret=client_secret,
            )
            execution_id: str | None = None
            try:
                self.export_phase.emit("Authenticating…")
                provider.acquire_token(force_refresh=True)
                identity = provider.identity
                client = TeamsExportGraphClient(provider)
                orchestrator = TeamsChatExportOrchestrator(
                    client,
                    local_timezone=local_timezone,
                )

                def authorize() -> TeamsExportRequest:
                    nonlocal execution_id
                    auth = validate_export_request(
                        request,
                        deployment=deployment,
                        export_config=export_config,
                        session=session,
                        grant=grant,
                        session_generation=generation,
                        provider_identity=identity,
                        execution_id=execution_id,
                    )
                    if execution_id is None:
                        execution_id = grant.execution_id
                    return replace(request, authorization=auth)

                bound = authorize()
                self.export_phase.emit("Retrieving messages…")

                def progress_cb(progress: TeamsExportProgress) -> None:
                    self.export_progress.emit(progress, "retrieving")

                def cancel_check() -> bool:
                    return self._cancel_export

                def pre_publish() -> None:
                    authorize()

                result = orchestrator.run(
                    bound,
                    progress_callback=progress_cb,
                    cancel_check=cancel_check,
                    pre_publish_check=pre_publish,
                    frozen_at=bound.frozen_window.frozen_at_utc if bound.frozen_window else None,
                )
                self.export_phase.emit("Generating archive…")
                elapsed = (datetime.now(timezone.utc) - started).total_seconds()
                if audit_store is not None:
                    outcome = result.status.value
                    append_teams_export_audit(
                        audit_store,
                        TeamsExportAuditPayload(
                            tenant_id=tenant_id,
                            operator_object_id=operator_id,
                            operator_upn=operator_upn,
                            target_object_id=bound.user.object_id,
                            target_upn=bound.user.user_principal_name,
                            target_display_name=bound.user.display_name,
                            date_scope=date_scope_label,
                            output_formats=formats_label,
                            outcome=outcome,
                            messages_read=result.progress.messages_read,
                            messages_kept=result.progress.messages_kept,
                            messages_skipped=(
                                result.progress.messages_skipped_out_of_range
                                + result.progress.messages_skipped_missing_timestamp
                            ),
                            chat_count=result.chat_count,
                            export_dir=(
                                str(result.final_dir) if result.final_dir is not None else None
                            ),
                            safe_error=result.message,
                        ),
                        started_at=started,
                    )
                return TeamsExportRunPayload(
                    result=result,
                    elapsed_s=elapsed,
                    session_generation=generation,
                    formats_label=formats_label,
                )
            finally:
                provider.clear()

        def on_done(worker: _Worker, payload: object, gen: int) -> None:
            self._workers.discard(worker)
            self._export_busy = False
            if gen != self._service.generation:
                return
            self.export_completed.emit(payload)

        def on_fail(worker: _Worker, message: str, gen: int) -> None:
            self._workers.discard(worker)
            self._export_busy = False
            if gen != self._service.generation:
                return
            self.export_failed.emit(message)

        worker = _Worker(run, session_generation=generation)
        worker.signals.completed.connect(on_done)
        worker.signals.failed.connect(on_fail)
        self._workers.add(worker)
        self._pool.start(worker)

    @staticmethod
    def verified_user_from_live(live: LiveUser, tenant_id: str) -> VerifiedExportUser:
        upn = live.user_principal_name or live.mail or live.id
        return VerifiedExportUser(
            object_id=live.id,
            user_principal_name=upn,
            tenant_id=tenant_id,
            display_name=live.display_name,
        )

    @staticmethod
    def freeze_window_for_request(
        request: TeamsExportRequest,
        *,
        local_timezone: str | None,
    ) -> FrozenExportWindow:
        calendar = request.date_spec.kind is ExportDateRangeKind.CUSTOM_DATES
        tz = resolve_operator_timezone(
            local_timezone,
            require_for_calendar=calendar,
        )
        frozen_at = datetime.now(timezone.utc)
        return freeze_export_window(
            request.date_spec,
            frozen_at=frozen_at,
            local_tz=tz,
        )

    def _require_session(self) -> GraphSession:
        session = self._service.session
        if session is None:
            raise ValueError("Connect to Microsoft Graph before continuing.")
        return session

    def _start_worker(
        self,
        operation: Callable[[], object],
        session_generation: int,
        done_slot: Callable[[_Worker, object, int], None],
        fail_slot: Callable[[str], None],
        *,
        token: int | None = None,
    ) -> None:
        worker = _Worker(operation, session_generation=session_generation)

        @pyqtSlot(object, object, int)
        def completed(w: _Worker, payload: object, gen: int) -> None:
            self._workers.discard(w)
            self._busy = False
            if gen != self._service.generation:
                return
            if token is not None and isinstance(payload, TeamsExportReadinessPayload):
                if token != self._readiness_token:
                    return
            done_slot(w, payload, gen)

        @pyqtSlot(object, str, int)
        def failed(w: _Worker, message: str, gen: int) -> None:
            self._workers.discard(w)
            self._busy = False
            if gen != self._service.generation:
                return
            fail_slot(message)

        worker.signals.completed.connect(completed)
        worker.signals.failed.connect(failed)
        self._workers.add(worker)
        self._pool.start(worker)

    def _search_done(self, _worker: _Worker, payload: object, _gen: int) -> None:
        self.search_completed.emit(payload)

    def _confirm_done(self, _worker: _Worker, payload: object, _gen: int) -> None:
        self.confirm_user_completed.emit(payload)

    def _resolve_done(self, _worker: _Worker, payload: object, _gen: int) -> None:
        self.resolve_completed.emit(payload)

    def _readiness_done(self, _worker: _Worker, payload: object, _gen: int) -> None:
        self.readiness_completed.emit(payload)
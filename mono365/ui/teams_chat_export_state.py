"""Async controller for Teams Chat Export (Tools workflow)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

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
from mono365.core.teams_export_deployment import export_configuration_fingerprint
from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.live_authorization import LiveExportAuthorizationGrant
from mono365.teams.export.live_run import (
    LiveExportRuntimeAccessor,
    build_operation_context,
    execute_teams_export_run,
)
from mono365.teams.export.operation_context import ExportRuntimeBinding, LiveExportOperationContext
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
    readiness_token: int
    config_fingerprint: str


@dataclass(frozen=True, slots=True)
class TeamsExportProgressUpdate:
    progress: TeamsExportProgress
    phase: str
    elapsed_s: float


@dataclass(frozen=True, slots=True)
class TeamsExportRunPayload:
    result: TeamsExportResult
    elapsed_s: float
    session_generation: int
    run_token: int
    formats_label: str
    date_scope_label: str
    audit_warning: str | None = None


class TeamsChatExportController(QObject):
    search_completed = pyqtSignal(object)
    search_failed = pyqtSignal(str)
    confirm_user_completed = pyqtSignal(object)
    confirm_user_failed = pyqtSignal(str)
    resolve_completed = pyqtSignal(object)
    resolve_failed = pyqtSignal(str)
    readiness_completed = pyqtSignal(object)
    readiness_failed = pyqtSignal(str)
    export_progress = pyqtSignal(object)
    export_completed = pyqtSignal(object)
    export_failed = pyqtSignal(str)
    export_phase = pyqtSignal(str)
    export_started = pyqtSignal(int)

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
        self._export_run_token = 0
        self._binding = ExportRuntimeBinding()
        self._active_context: LiveExportOperationContext | None = None

    @property
    def binding(self) -> ExportRuntimeBinding:
        return self._binding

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
        self.invalidate_export_operations(reason="Session or configuration changed.")

    def notify_runtime_configuration(
        self,
        deployment: DeploymentConfig | None,
        export_config: TeamsExportDeploymentConfig,
    ) -> None:
        self._binding.update(deployment, export_config)
        if self._active_context is not None:
            self._active_context.invalidate(reason="Teams Export configuration changed.")

    def invalidate_export_operations(self, *, reason: str) -> None:
        self._export_run_token += 1
        self._cancel_export = True
        if self._active_context is not None:
            self._active_context.invalidate(reason=reason)
        self._active_context = None

    def cancel_export(self) -> None:
        if self._active_context is not None:
            self._active_context.cancel(reason="Operator cancelled export.")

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

        fingerprint = (
            export_configuration_fingerprint(deployment, export_config)
            if deployment is not None
            else f"none:{int(export_config.enabled)}"
        )

        def run() -> TeamsExportReadinessPayload:
            if not export_config.enabled:
                from mono365.deployment.models import ReadinessState

                readiness = TeamsExportReadiness(
                    state=ReadinessState.PARTIAL,
                    enabled=False,
                    expected_tenant_id=deployment.tenant_id if deployment else "",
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
                    operator_message="Enable Teams Chat Export in Advanced Deployment Setup.",
                )
                return TeamsExportReadinessPayload(
                    readiness=readiness,
                    session_generation=generation,
                    readiness_token=token,
                    config_fingerprint=fingerprint,
                )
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
                readiness_token=token,
                config_fingerprint=fingerprint,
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
        self._export_run_token += 1
        run_token = self._export_run_token
        self._export_busy = True
        self.reset_export_cancel()
        generation = self._service.generation
        operator_id = session.operator.object_id
        self._binding.update(deployment, export_config)
        context = build_operation_context(
            run_token=run_token,
            deployment=deployment,
            export_config=export_config,
            session_generation=generation,
            operator_object_id=operator_id,
        )
        self._active_context = context
        runtime = LiveExportRuntimeAccessor(self._service)
        self.export_started.emit(run_token)

        def run() -> TeamsExportRunPayload:
            def phase_callback(phase: str) -> None:
                label = {
                    "authenticating": "Authenticating…",
                    "retrieving": "Retrieving messages…",
                    "generating_archive": "Generating archive…",
                }.get(phase, phase)
                self.export_phase.emit(label)

            def progress_callback(
                progress: TeamsExportProgress,
                phase: str,
                elapsed_s: float,
            ) -> None:
                self.export_progress.emit(
                    TeamsExportProgressUpdate(
                        progress=progress,
                        phase=phase,
                        elapsed_s=elapsed_s,
                    )
                )

            outcome = execute_teams_export_run(
                request=request,
                grant=grant,
                binding=self._binding,
                client_secret=client_secret,
                local_timezone=local_timezone,
                context=context,
                runtime=runtime,
                audit_store=audit_store,
                formats_label=formats_label,
                date_scope_label=date_scope_label,
                progress_callback=progress_callback,
                phase_callback=phase_callback,
            )
            audit_warning = None
            if outcome.audit_error and outcome.result.status is TeamsExportStatus.COMPLETE:
                audit_warning = (
                    "Export finished but Activity History could not be updated. "
                    "No conversation content was written to the audit store."
                )
            return TeamsExportRunPayload(
                result=outcome.result,
                elapsed_s=outcome.elapsed_s,
                session_generation=generation,
                run_token=run_token,
                formats_label=formats_label,
                date_scope_label=date_scope_label,
                audit_warning=audit_warning,
            )

        def on_done(worker: _Worker, payload: object, gen: int) -> None:
            self._workers.discard(worker)
            self._export_busy = False
            self._active_context = None
            if not isinstance(payload, TeamsExportRunPayload):
                return
            if payload.run_token != self._export_run_token:
                return
            if gen != self._service.generation:
                self.export_failed.emit(
                    "Graph session changed before the export result could be shown."
                )
                return
            self.export_completed.emit(payload)

        def on_fail(worker: _Worker, message: str, gen: int) -> None:
            self._workers.discard(worker)
            self._export_busy = False
            self._active_context = None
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
            if isinstance(payload, TeamsExportReadinessPayload):
                if payload.readiness_token != self._readiness_token:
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
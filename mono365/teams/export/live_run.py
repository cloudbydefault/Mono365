"""Worker-thread export execution (Graph client + orchestrator, no Qt)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone

from mono365.actions.audit import ActionAuditStore
from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    export_configuration_fingerprint,
)
from mono365.graph.session import GraphSessionService
from mono365.teams.export.audit import TeamsExportAuditPayload, append_teams_export_audit
from mono365.teams.export.auth.client_credentials import TeamsExportClientCredentialsProvider
from mono365.teams.export.authorization import validate_export_request
from mono365.teams.export.errors import TeamsExportNotAuthorizedError
from mono365.teams.export.graph_client import TeamsExportGraphClient
from mono365.teams.export.http_session import create_teams_export_graph_http_session
from mono365.teams.export.live_authorization import (
    LiveExportAuthorizationGrant,
    deployment_fingerprint,
)
from mono365.teams.export.models import (
    TeamsExportProgress,
    TeamsExportRequest,
    TeamsExportResult,
    TeamsExportStatus,
)
from mono365.teams.export.operation_context import ExportRuntimeBinding, LiveExportOperationContext
from mono365.teams.export.orchestrator import TeamsChatExportOrchestrator

_logger = logging.getLogger(__name__)


class LiveExportRunOutcome:
    __slots__ = ("result", "elapsed_s", "audit_recorded", "audit_error")

    def __init__(
        self,
        *,
        result: TeamsExportResult,
        elapsed_s: float,
        audit_recorded: bool,
        audit_error: str | None = None,
    ) -> None:
        self.result = result
        self.elapsed_s = elapsed_s
        self.audit_recorded = audit_recorded
        self.audit_error = audit_error


class LiveExportRuntimeAccessor:
    """Read current Graph session state from the worker thread."""

    def __init__(self, service: GraphSessionService) -> None:
        self._service = service

    def session(self):
        return self._service.session

    @property
    def generation(self) -> int:
        return self._service.generation


def build_operation_context(
    *,
    run_token: int,
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
    session_generation: int,
    operator_object_id: str,
) -> LiveExportOperationContext:
    return LiveExportOperationContext(
        run_token=run_token,
        session_generation=session_generation,
        operator_object_id=operator_object_id,
        deployment_fingerprint=deployment_fingerprint(deployment),
        export_config_fingerprint=export_configuration_fingerprint(deployment, export_config),
    )


def execute_teams_export_run(
    *,
    request: TeamsExportRequest,
    grant: LiveExportAuthorizationGrant,
    binding: ExportRuntimeBinding,
    client_secret: str,
    local_timezone: str | None,
    context: LiveExportOperationContext,
    runtime: LiveExportRuntimeAccessor,
    audit_store: ActionAuditStore | None,
    formats_label: str,
    date_scope_label: str,
    progress_callback: Callable[[TeamsExportProgress, str, float], None] | None = None,
    phase_callback: Callable[[str], None] | None = None,
) -> LiveExportRunOutcome:
    started = datetime.now(timezone.utc)
    provider: TeamsExportClientCredentialsProvider | None = None
    http_session = create_teams_export_graph_http_session()
    execution_id: str | None = None

    def elapsed() -> float:
        return (datetime.now(timezone.utc) - started).total_seconds()

    def authorize() -> TeamsExportRequest:
        nonlocal execution_id
        session = runtime.session()
        context.assert_runtime_unchanged(
            session_generation=runtime.generation,
            operator_object_id=(
                session.operator.object_id if session and session.operator else None
            ),
            binding=binding,
        )
        deployment, export_config = binding.read()
        if deployment is None:
            raise TeamsExportNotAuthorizedError("Deployment is not configured.")
        if not export_config.enabled:
            raise TeamsExportNotAuthorizedError("Teams Chat Export is not enabled.")
        if session is None or session.operator is None:
            raise TeamsExportNotAuthorizedError("Operator session is not available.")
        if provider is None:
            raise TeamsExportNotAuthorizedError("Token provider is not available.")
        auth = validate_export_request(
            request,
            deployment=deployment,
            export_config=export_config,
            session=session,
            grant=grant,
            session_generation=runtime.generation,
            provider_identity=provider.identity,
            execution_id=execution_id,
        )
        if execution_id is None:
            execution_id = grant.execution_id
        return replace(request, authorization=auth)

    def cancel_check() -> bool:
        return context.is_stopped()

    def pre_request() -> None:
        authorize()

    try:
        deployment, export_config = binding.read()
        if deployment is None:
            raise TeamsExportNotAuthorizedError("Deployment is not configured.")
        if not export_config.enabled:
            raise TeamsExportNotAuthorizedError("Teams Chat Export is not enabled.")

        if phase_callback:
            phase_callback("authenticating")
        context.assert_may_continue()

        provider = TeamsExportClientCredentialsProvider(
            tenant_id=deployment.tenant_id,
            client_id=export_config.application_client_id or "",
            client_secret=client_secret,
        )
        provider.acquire_token(force_refresh=True)
        client = TeamsExportGraphClient(
            provider,
            http=http_session,
            pre_request_check=pre_request,
        )
        orchestrator = TeamsChatExportOrchestrator(client, local_timezone=local_timezone)

        bound = authorize()
        if phase_callback:
            phase_callback("retrieving")

        def on_progress(progress: TeamsExportProgress) -> None:
            if progress_callback is not None:
                progress_callback(progress, "retrieving", elapsed())

        def on_phase(phase: str) -> None:
            if phase_callback is not None:
                mapped = {
                    "generating_archive": "generating_archive",
                }.get(phase, phase)
                if mapped == "generating_archive":
                    phase_callback("generating_archive")

        result = orchestrator.run(
            bound,
            progress_callback=on_progress,
            cancel_check=cancel_check,
            pre_publish_check=authorize,
            phase_callback=on_phase,
            frozen_at=bound.frozen_window.frozen_at_utc if bound.frozen_window else None,
        )
        elapsed_s = elapsed()
        audit_recorded = False
        audit_error: str | None = None
        session = runtime.session()
        if audit_store is not None and session is not None:
            operator = session.operator
            try:
                append_teams_export_audit(
                    audit_store,
                    TeamsExportAuditPayload(
                        tenant_id=session.tenant_id,
                        operator_object_id=operator.object_id if operator else "",
                        operator_upn=operator.user_principal_name if operator else None,
                        target_object_id=bound.user.object_id,
                        target_upn=bound.user.user_principal_name,
                        target_display_name=bound.user.display_name,
                        date_scope=date_scope_label,
                        output_formats=formats_label,
                        outcome=result.status.value,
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
                audit_recorded = True
            except Exception as error:
                audit_error = type(error).__name__
                if result.status is TeamsExportStatus.COMPLETE:
                    _logger.warning(
                        "Teams export audit append failed after successful export: %s",
                        type(error).__name__,
                    )
                else:
                    raise
        return LiveExportRunOutcome(
            result=result,
            elapsed_s=elapsed_s,
            audit_recorded=audit_recorded,
            audit_error=audit_error,
        )
    finally:
        if provider is not None:
            provider.clear()
        try:
            http_session.close()
        except Exception:
            pass
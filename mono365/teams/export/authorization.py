"""Export authorization binding and invalidation."""

from __future__ import annotations

from dataclasses import dataclass, replace

from mono365.core.deployment import DeploymentConfig, deployment_identity
from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig
from mono365.graph.models import GraphSession
from mono365.teams.export.errors import TeamsExportNotAuthorizedError, TeamsExportTenantMismatchError
from mono365.teams.export.models import TeamsExportAuthorization, TeamsExportRequest


@dataclass(frozen=True, slots=True)
class ExportAuthorizationBinding:
    """In-memory export consent; invalidated when deployment or session changes."""

    authorization: TeamsExportAuthorization
    deployment_fingerprint: str | None
    export_app_client_id: str | None

    def with_grant(
        self,
        *,
        tenant_id: str,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
        session: GraphSession | None,
        session_generation: int | None = None,
    ) -> ExportAuthorizationBinding:
        operator_id = session.operator.object_id if session and session.operator else None
        generation = session_generation
        auth = TeamsExportAuthorization(
            tenant_id=tenant_id,
            authorized=True,
            deployment_client_id=deployment.client_id,
            export_app_client_id=export_config.application_client_id,
            graph_session_generation=generation,
            operator_object_id=operator_id,
        )
        return ExportAuthorizationBinding(
            authorization=auth,
            deployment_fingerprint=_deployment_fingerprint(deployment),
            export_app_client_id=export_config.application_client_id,
        )

    def invalidate(self) -> ExportAuthorizationBinding:
        return replace(
            self,
            authorization=TeamsExportAuthorization(
                tenant_id=self.authorization.tenant_id,
                authorized=False,
            ),
        )


def effective_authorization(
    binding: ExportAuthorizationBinding | None,
    *,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    session_generation: int | None = None,
) -> TeamsExportAuthorization:
    if binding is None:
        return TeamsExportAuthorization(
            tenant_id=deployment.tenant_id if deployment else "",
            authorized=False,
        )
    auth = binding.authorization
    if not auth.authorized:
        return auth
    if deployment is None:
        return auth.invalidate_fields()
    if binding.deployment_fingerprint != _deployment_fingerprint(deployment):
        return auth.invalidate_fields()
    if export_config.application_client_id != binding.export_app_client_id:
        return auth.invalidate_fields()
    if session_generation is not None and auth.graph_session_generation is not None:
        if auth.graph_session_generation != session_generation:
            return auth.invalidate_fields()
    if session is not None:
        if session.operator and auth.operator_object_id:
            if auth.operator_object_id != session.operator.object_id:
                return auth.invalidate_fields()
        session_tenant = session.tenant_id
        if session_tenant and session_tenant.casefold() != auth.tenant_id.casefold():
            return auth.invalidate_fields()
    if export_config.application_client_id:
        # Require export app tenant to match deployment tenant (configured on provider).
        if auth.tenant_id.casefold() != deployment.tenant_id.casefold():
            return auth.invalidate_fields()
    return auth


def validate_export_request(
    request: TeamsExportRequest,
    *,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    binding: ExportAuthorizationBinding | None,
    session_generation: int | None = None,
) -> None:
    auth = effective_authorization(
        binding,
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=session_generation,
    )
    checked = replace(request, authorization=auth)
    if deployment is not None:
        if request.user.tenant_id.casefold() != deployment.tenant_id.casefold():
            raise TeamsExportTenantMismatchError()
    if export_config.enabled and export_config.application_client_id:
        if deployment is None or (
            request.user.tenant_id.casefold() != deployment.tenant_id.casefold()
        ):
            raise TeamsExportTenantMismatchError()
    if not checked.authorization.authorized:
        raise TeamsExportNotAuthorizedError()
    if checked.authorization.tenant_id.casefold() != request.user.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()


def _deployment_fingerprint(deployment: DeploymentConfig) -> str:
    identity = deployment_identity(deployment)
    if identity is None:
        return ""
    tenant, client = identity
    return f"{tenant.casefold()}:{client.casefold()}"
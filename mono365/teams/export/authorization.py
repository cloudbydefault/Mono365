"""Export authorization binding helpers (delegated to live_authorization for runs)."""

from __future__ import annotations

from dataclasses import replace

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig
from mono365.graph.models import GraphSession
from mono365.teams.export.auth.client_credentials import TeamsExportProviderIdentity
from mono365.teams.export.errors import TeamsExportNotAuthorizedError, TeamsExportTenantMismatchError
from mono365.teams.export.live_authorization import (
    LiveExportAuthorizationGrant,
    require_effective_authorization,
    validate_live_export_prerequisites,
)
from mono365.teams.export.models import TeamsExportAuthorization, TeamsExportRequest


def validate_export_request(
    request: TeamsExportRequest,
    *,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    grant: LiveExportAuthorizationGrant | None,
    session_generation: int | None,
    provider_identity: TeamsExportProviderIdentity | None,
    execution_id: str | None = None,
) -> TeamsExportAuthorization:
    """Fail-closed boundary used by the export orchestrator before live retrieval."""

    auth = require_effective_authorization(
        grant,
        request=request,
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=session_generation,
        provider_identity=provider_identity,
        execution_id=execution_id,
    )
    if request.user.tenant_id.casefold() != deployment.tenant_id.casefold() if deployment else False:
        raise TeamsExportTenantMismatchError()
    checked = replace(request, authorization=auth)
    if not checked.authorization.authorized:
        raise TeamsExportNotAuthorizedError()
    if checked.authorization.tenant_id.casefold() != request.user.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()
    return auth


def assert_export_still_authorized(
    *,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    session_generation: int | None,
    provider_identity: TeamsExportProviderIdentity | None,
) -> None:
    validate_live_export_prerequisites(
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=session_generation,
        provider_identity=provider_identity,
    )


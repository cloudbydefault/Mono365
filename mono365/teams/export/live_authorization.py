"""Fail-closed live export authorization boundary for Milestone C."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, replace

from mono365.core.deployment import DeploymentConfig, deployment_identity
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    validate_teams_export_configuration,
)
from mono365.graph.models import GraphSession
from mono365.teams.export.auth.client_credentials import TeamsExportProviderIdentity
from mono365.teams.export.errors import (
    TeamsExportNotAuthorizedError,
    TeamsExportTenantMismatchError,
)
from mono365.teams.export.frozen_window import frozen_window_fingerprint
from mono365.teams.export.models import (
    ExportOutputFormat,
    TeamsExportAuthorization,
    TeamsExportDateSpec,
    TeamsExportRequest,
)


@dataclass(frozen=True, slots=True)
class ConfirmedExportSnapshot:
    target_object_id: str
    target_tenant_id: str
    date_spec_fingerprint: str
    frozen_window_fingerprint: str
    output_formats: frozenset[ExportOutputFormat]
    output_root: str | None
    operator_object_id: str
    deployment_fingerprint: str
    export_app_client_id: str
    graph_session_generation: int
    provider_identity: TeamsExportProviderIdentity


@dataclass
class LiveExportAuthorizationGrant:
    """Single-use operator confirmation bound to an immutable export request."""

    snapshot: ConfirmedExportSnapshot
    _consumed: bool = False
    _execution_id: str | None = None

    @property
    def consumed(self) -> bool:
        return self._consumed

    @property
    def execution_id(self) -> str | None:
        return self._execution_id

    def issue_authorization(self) -> TeamsExportAuthorization:
        snapshot = self.snapshot
        return TeamsExportAuthorization(
            tenant_id=snapshot.target_tenant_id,
            authorized=True,
            deployment_client_id=_deployment_client_from_fingerprint(
                snapshot.deployment_fingerprint
            ),
            export_app_client_id=snapshot.export_app_client_id,
            graph_session_generation=snapshot.graph_session_generation,
            operator_object_id=snapshot.operator_object_id,
        )

    def consume_for_run(
        self,
        request: TeamsExportRequest,
        *,
        provider_identity: TeamsExportProviderIdentity,
        session_generation: int,
    ) -> TeamsExportAuthorization:
        if self._consumed:
            raise TeamsExportNotAuthorizedError(
                "Export authorization was already used and cannot be reused."
            )
        _assert_snapshot_matches_request(
            self.snapshot,
            request,
            provider_identity=provider_identity,
            session_generation=session_generation,
        )
        self._consumed = True
        self._execution_id = secrets.token_hex(16)
        return self.issue_authorization()


def date_spec_fingerprint(spec: TeamsExportDateSpec) -> str:
    payload = {
        "kind": spec.kind.value,
        "custom_day_count": spec.custom_day_count,
        "custom_start": spec.custom_start.isoformat() if spec.custom_start else None,
        "custom_end": spec.custom_end.isoformat() if spec.custom_end else None,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_confirmed_snapshot(
    request: TeamsExportRequest,
    *,
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession,
    session_generation: int,
    provider_identity: TeamsExportProviderIdentity,
) -> ConfirmedExportSnapshot:
    validate_live_export_prerequisites(
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=session_generation,
        provider_identity=provider_identity,
    )
    if request.frozen_window is None:
        raise TeamsExportNotAuthorizedError(
            "Export time window must be frozen before operator confirmation."
        )
    operator_id = session.operator.object_id if session.operator else ""
    output_root = (
        str(request.output_root.resolve())
        if request.output_root is not None
        else None
    )
    return ConfirmedExportSnapshot(
        target_object_id=request.user.object_id,
        target_tenant_id=request.user.tenant_id,
        date_spec_fingerprint=date_spec_fingerprint(request.date_spec),
        frozen_window_fingerprint=frozen_window_fingerprint(request.frozen_window),
        output_formats=frozenset(request.output_formats),
        output_root=output_root,
        operator_object_id=operator_id,
        deployment_fingerprint=_deployment_fingerprint(deployment),
        export_app_client_id=export_config.application_client_id or "",
        graph_session_generation=session_generation,
        provider_identity=provider_identity,
    )


def validate_live_export_prerequisites(
    *,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    session_generation: int | None,
    provider_identity: TeamsExportProviderIdentity | None,
) -> None:
    if not export_config.enabled:
        raise TeamsExportNotAuthorizedError("Teams Chat Export is not enabled.")
    if deployment is None:
        raise TeamsExportNotAuthorizedError("Deployment is not configured.")
    try:
        validate_teams_export_configuration(deployment, export_config)
    except ValueError as error:
        raise TeamsExportNotAuthorizedError(str(error)) from error
    if session is None:
        raise TeamsExportNotAuthorizedError(
            "An active delegated Graph session is required."
        )
    if session.operator is None or not session.operator.object_id.strip():
        raise TeamsExportNotAuthorizedError("Operator identity is not available.")
    if session_generation is None:
        raise TeamsExportNotAuthorizedError("Session generation is not available.")
    export_client = export_config.application_client_id
    if not export_client:
        raise TeamsExportNotAuthorizedError(
            "Teams Export application client ID is not configured."
        )
    if session.tenant_id.casefold() != deployment.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()
    if provider_identity is None:
        raise TeamsExportNotAuthorizedError("Token provider identity is not available.")
    if provider_identity.tenant_id.casefold() != deployment.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()
    if provider_identity.client_id.casefold() != export_client.casefold():
        raise TeamsExportNotAuthorizedError(
            "Token provider does not match the configured Teams Export application."
        )


def require_effective_authorization(
    grant: LiveExportAuthorizationGrant | None,
    *,
    request: TeamsExportRequest,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    session_generation: int | None,
    provider_identity: TeamsExportProviderIdentity | None,
    execution_id: str | None = None,
) -> TeamsExportAuthorization:
    validate_live_export_prerequisites(
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=session_generation,
        provider_identity=provider_identity,
    )
    if grant is None:
        raise TeamsExportNotAuthorizedError("Export is not authorized.")
    assert provider_identity is not None
    assert session_generation is not None
    if not grant.consumed:
        if execution_id is not None:
            raise TeamsExportNotAuthorizedError(
                "Export authorization is not active for this operation."
            )
        auth = grant.consume_for_run(
            request,
            provider_identity=provider_identity,
            session_generation=session_generation,
        )
    else:
        if execution_id is None or grant.execution_id != execution_id:
            raise TeamsExportNotAuthorizedError(
                "Export authorization was already consumed."
            )
        _assert_snapshot_matches_request(
            grant.snapshot,
            request,
            provider_identity=provider_identity,
            session_generation=session_generation,
        )
        auth = grant.issue_authorization()
    _assert_grant_current(
        grant.snapshot,
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=session_generation,
        provider_identity=provider_identity,
    )
    checked = replace(request, authorization=auth)
    if checked.user.tenant_id.casefold() != auth.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()
    return auth


def _assert_grant_current(
    snapshot: ConfirmedExportSnapshot,
    *,
    deployment: DeploymentConfig | None,
    export_config: TeamsExportDeploymentConfig,
    session: GraphSession | None,
    session_generation: int,
    provider_identity: TeamsExportProviderIdentity,
) -> None:
    if deployment is None:
        raise TeamsExportNotAuthorizedError("Deployment is not configured.")
    if _deployment_fingerprint(deployment) != snapshot.deployment_fingerprint:
        raise TeamsExportNotAuthorizedError(
            "Deployment configuration changed since export was authorized."
        )
    if export_config.application_client_id != snapshot.export_app_client_id:
        raise TeamsExportNotAuthorizedError(
            "Teams Export application configuration changed since authorization."
        )
    if session_generation != snapshot.graph_session_generation:
        raise TeamsExportNotAuthorizedError(
            "Graph session changed since export was authorized."
        )
    if session is None or session.operator is None:
        raise TeamsExportNotAuthorizedError("Operator session is not available.")
    if session.operator.object_id != snapshot.operator_object_id:
        raise TeamsExportNotAuthorizedError("Signed-in operator changed.")
    if provider_identity.client_id.casefold() != snapshot.provider_identity.client_id.casefold():
        raise TeamsExportNotAuthorizedError("Token provider identity changed.")
    if provider_identity.tenant_id.casefold() != snapshot.provider_identity.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()


def _assert_snapshot_matches_request(
    snapshot: ConfirmedExportSnapshot,
    request: TeamsExportRequest,
    *,
    provider_identity: TeamsExportProviderIdentity,
    session_generation: int,
) -> None:
    if request.user.object_id.casefold() != snapshot.target_object_id.casefold():
        raise TeamsExportNotAuthorizedError(
            "Export target changed after operator confirmation."
        )
    if request.user.tenant_id.casefold() != snapshot.target_tenant_id.casefold():
        raise TeamsExportTenantMismatchError()
    if date_spec_fingerprint(request.date_spec) != snapshot.date_spec_fingerprint:
        raise TeamsExportNotAuthorizedError(
            "Export date range changed after operator confirmation."
        )
    if request.frozen_window is None:
        raise TeamsExportNotAuthorizedError(
            "Frozen export window is missing from the live request."
        )
    if frozen_window_fingerprint(request.frozen_window) != snapshot.frozen_window_fingerprint:
        raise TeamsExportNotAuthorizedError(
            "Export time window changed after operator confirmation."
        )
    if frozenset(request.output_formats) != snapshot.output_formats:
        raise TeamsExportNotAuthorizedError(
            "Export formats changed after operator confirmation."
        )
    output_root = (
        str(request.output_root.resolve()) if request.output_root is not None else None
    )
    if output_root != snapshot.output_root:
        raise TeamsExportNotAuthorizedError(
            "Export destination changed after operator confirmation."
        )
    if session_generation != snapshot.graph_session_generation:
        raise TeamsExportNotAuthorizedError(
            "Graph session changed after operator confirmation."
        )
    if provider_identity.client_id.casefold() != snapshot.provider_identity.client_id.casefold():
        raise TeamsExportNotAuthorizedError(
            "Token provider changed after operator confirmation."
        )
    if provider_identity.tenant_id.casefold() != snapshot.provider_identity.tenant_id.casefold():
        raise TeamsExportTenantMismatchError()


def _deployment_fingerprint(deployment: DeploymentConfig) -> str:
    identity = deployment_identity(deployment)
    if identity is None:
        return ""
    tenant, client = identity
    return f"{tenant.casefold()}:{client.casefold()}"


def _deployment_client_from_fingerprint(fingerprint: str) -> str | None:
    parts = fingerprint.split(":", 1)
    if len(parts) != 2:
        return None
    return parts[1]
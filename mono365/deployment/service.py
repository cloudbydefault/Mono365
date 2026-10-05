"""Orchestrate Deployment Assistant inspect / configure / consent flows."""

from __future__ import annotations

from uuid import UUID

from mono365.core.deployment import DeploymentConfig
from mono365.deployment.bootstrap_runner import (
    DeploymentBootstrapRunner,
    serialize_resource_access,
)
from mono365.deployment.errors import (
    DeploymentBlockedError,
    DeploymentError,
    DeploymentVerificationError,
)
from mono365.deployment.models import (
    BootstrapInspectPayload,
    BootstrapWritePayload,
    ConfigurePlan,
    ConsentPlan,
    DeploymentReadiness,
    DesktopAuthStatus,
    ReadinessState,
)
from mono365.deployment.permission_catalog import (
    all_principals_grant,
    consent_diff,
    desired_delegated_scopes,
    has_localhost_redirect,
    merge_consent_scope,
    merge_redirect_uris,
    merge_required_resource_access,
    permission_diff,
    split_grant_scopes,
)
from mono365.deployment.sanitization import (
    APP_NOT_FOUND_MESSAGE,
    WRONG_TENANT_MESSAGE,
)

RECONNECT_MESSAGE = (
    "Permission configuration changed. Sign out and sign in again to refresh "
    "Mono365 capabilities."
)
NO_CHANGES_REQUIRED = "No changes required"
ADMIN_CONSENT_ALREADY_COMPLETE = "Admin consent is already complete"
ADMIN_CONSENT_VERIFIED = "Admin consent verified"


class DeploymentAssistantService:
    def __init__(self, runner: DeploymentBootstrapRunner | None = None) -> None:
        self._runner = runner or DeploymentBootstrapRunner()

    @property
    def runner(self) -> DeploymentBootstrapRunner:
        return self._runner

    def inspect(self, deployment: DeploymentConfig) -> DeploymentReadiness:
        payload = self._runner.inspect(
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
        )
        return readiness_from_inspect(payload, deployment)

    def plan_configure(self, readiness: DeploymentReadiness, payload: BootstrapInspectPayload) -> ConfigurePlan:
        if readiness.state is ReadinessState.BLOCKED:
            raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
        if payload.application is None or readiness.application_object_id is None:
            raise DeploymentError(APP_NOT_FOUND_MESSAGE)
        missing = readiness.permissions.missing
        try:
            merged = merge_required_resource_access(
                payload.application.required_resource_access,
                catalog=payload.graph_scope_catalog,
                missing=missing,
            )
        except KeyError as error:
            raise DeploymentError(
                f"Microsoft Graph does not publish delegated scope {error}."
            ) from error
        redirect_uris: tuple[str, ...] | None = None
        if not readiness.desktop.localhost_redirect:
            redirect_uris = merge_redirect_uris(
                payload.application.public_client_redirect_uris
            )
        fallback: bool | None = None
        if payload.application.is_fallback_public_client is not True:
            fallback = True
        no_changes = (
            not missing
            and redirect_uris is None
            and fallback is None
        )
        return ConfigurePlan(
            application_object_id=payload.application.object_id,
            missing_scopes=missing,
            required_resource_access=merged,
            public_client_redirect_uris=redirect_uris,
            is_fallback_public_client=fallback,
            no_changes_required=no_changes,
        )

    def configure(
        self,
        deployment: DeploymentConfig,
        *,
        inspect_payload: BootstrapInspectPayload | None = None,
    ) -> DeploymentReadiness:
        payload = inspect_payload or self._runner.inspect(
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
        )
        readiness = readiness_from_inspect(payload, deployment)
        plan = self.plan_configure(readiness, payload)
        if plan.no_changes_required:
            return _with_message(readiness, NO_CHANGES_REQUIRED)
        write = self._runner.configure_permissions(
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
            application_object_id=plan.application_object_id,
            required_resource_access=serialize_resource_access(
                plan.required_resource_access
            ),
            public_client_redirect_uris=plan.public_client_redirect_uris,
            is_fallback_public_client=plan.is_fallback_public_client,
        )
        verified = verify_configure_readback(write, deployment, payload)
        return verified

    def plan_consent(
        self,
        readiness: DeploymentReadiness,
        payload: BootstrapInspectPayload,
    ) -> ConsentPlan:
        if readiness.state is ReadinessState.BLOCKED:
            raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
        if payload.application is None:
            raise DeploymentError(APP_NOT_FOUND_MESSAGE)
        if payload.graph_service_principal is None:
            raise DeploymentError("Microsoft Graph service principal was not found.")
        grant = all_principals_grant(
            payload.permission_grants,
            graph_service_principal_id=payload.graph_service_principal.object_id,
        )
        existing_scopes = split_grant_scopes(grant.scope if grant else "")
        merged = merge_consent_scope(existing_scopes, desired_delegated_scopes())
        missing = readiness.consent.missing
        return ConsentPlan(
            graph_service_principal_id=payload.graph_service_principal.object_id,
            existing_grant_id=grant.object_id if grant else None,
            merged_scope=merged,
            missing_scopes=missing,
            already_complete=not missing,
            service_principal_present=payload.service_principal is not None,
        )

    def grant_consent(
        self,
        deployment: DeploymentConfig,
        *,
        inspect_payload: BootstrapInspectPayload | None = None,
    ) -> DeploymentReadiness:
        payload = inspect_payload or self._runner.inspect(
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
        )
        readiness = readiness_from_inspect(payload, deployment)
        plan = self.plan_consent(readiness, payload)
        if plan.already_complete:
            return _with_message(readiness, ADMIN_CONSENT_ALREADY_COMPLETE)
        write = self._runner.grant_consent(
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
            graph_service_principal_id=plan.graph_service_principal_id,
            scope=plan.merged_scope,
            existing_grant_id=plan.existing_grant_id,
            create_service_principal=not plan.service_principal_present,
        )
        return verify_consent_readback(write, deployment, payload)


def readiness_from_inspect(
    payload: BootstrapInspectPayload,
    deployment: DeploymentConfig,
) -> DeploymentReadiness:
    authenticated = payload.authenticated_tenant_id
    tenant_matches = _same_guid(authenticated, deployment.tenant_id)
    if payload.blocked or not tenant_matches:
        desired = desired_delegated_scopes()
        empty_permissions = permission_diff(
            entries=(),
            catalog=payload.graph_scope_catalog,
            desired=desired,
        )
        empty_consent = consent_diff((), graph_service_principal_id=None, desired=desired)
        return DeploymentReadiness(
            state=ReadinessState.BLOCKED,
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
            authenticated_tenant_id=authenticated,
            account=payload.account,
            app_found=False,
            app_display_name=None,
            application_object_id=None,
            service_principal_present=False,
            service_principal_object_id=None,
            tenant_matches=False,
            desktop=DesktopAuthStatus(False, False, ()),
            permissions=empty_permissions,
            consent=empty_consent,
            operator_message=WRONG_TENANT_MESSAGE,
            details=("Authenticated tenant does not match deployment.tenant_id.",),
        )
    application = payload.application
    if application is None:
        desired = desired_delegated_scopes()
        return DeploymentReadiness(
            state=ReadinessState.MISSING,
            expected_tenant_id=deployment.tenant_id,
            client_id=deployment.client_id,
            authenticated_tenant_id=authenticated,
            account=payload.account,
            app_found=False,
            app_display_name=None,
            application_object_id=None,
            service_principal_present=payload.service_principal is not None,
            service_principal_object_id=(
                payload.service_principal.object_id if payload.service_principal else None
            ),
            tenant_matches=True,
            desktop=DesktopAuthStatus(False, False, ()),
            permissions=permission_diff(
                entries=(),
                catalog=payload.graph_scope_catalog,
                desired=desired,
            ),
            consent=consent_diff(
                payload.permission_grants,
                graph_service_principal_id=(
                    payload.graph_service_principal.object_id
                    if payload.graph_service_principal
                    else None
                ),
                desired=desired,
            ),
            operator_message=APP_NOT_FOUND_MESSAGE,
        )
    if not _same_guid(application.app_id, deployment.client_id):
        raise DeploymentError("App Registration client ID does not match deployment configuration.")
    permissions = permission_diff(
        entries=application.required_resource_access,
        catalog=payload.graph_scope_catalog,
        desired=desired_delegated_scopes(),
    )
    consent = consent_diff(
        payload.permission_grants,
        graph_service_principal_id=(
            payload.graph_service_principal.object_id
            if payload.graph_service_principal
            else None
        ),
        desired=desired_delegated_scopes(),
    )
    desktop = DesktopAuthStatus(
        localhost_redirect=has_localhost_redirect(application.public_client_redirect_uris),
        public_client=application.is_fallback_public_client is True,
        redirect_uris=application.public_client_redirect_uris,
    )
    details = _detail_lines(permissions, consent, desktop, payload)
    state = _classify(permissions, consent, desktop)
    message = _status_message(state, permissions, consent, desktop)
    return DeploymentReadiness(
        state=state,
        expected_tenant_id=deployment.tenant_id,
        client_id=deployment.client_id,
        authenticated_tenant_id=authenticated,
        account=payload.account,
        app_found=True,
        app_display_name=application.display_name,
        application_object_id=application.object_id,
        service_principal_present=payload.service_principal is not None,
        service_principal_object_id=(
            payload.service_principal.object_id if payload.service_principal else None
        ),
        tenant_matches=True,
        desktop=desktop,
        permissions=permissions,
        consent=consent,
        operator_message=message,
        details=details,
    )


def verify_configure_readback(
    write: BootstrapWritePayload,
    deployment: DeploymentConfig,
    inspect_payload: BootstrapInspectPayload,
) -> DeploymentReadiness:
    if write.blocked:
        raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
    if not write.write_acknowledged:
        raise DeploymentVerificationError(
            "App Registration update was not acknowledged. No success inferred."
        )
    if write.application is None:
        raise DeploymentVerificationError(
            "App Registration update was acknowledged but readback did not return the application."
        )
    catalog = inspect_payload.graph_scope_catalog
    diff = permission_diff(
        entries=write.application.required_resource_access,
        catalog=catalog,
        desired=desired_delegated_scopes(),
    )
    localhost = has_localhost_redirect(write.application.public_client_redirect_uris)
    public_client = write.application.is_fallback_public_client is True
    if write.application.is_fallback_public_client is None and inspect_payload.application is not None:
        public_client = inspect_payload.application.is_fallback_public_client is True
    if diff.missing or not localhost or not public_client:
        raise DeploymentVerificationError(
            "App Registration update was acknowledged but readback did not confirm "
            "every requested permission or desktop public-client setting."
        )
    reread = BootstrapInspectPayload(
        disconnected=write.disconnected,
        authenticated_tenant_id=write.authenticated_tenant_id,
        account=inspect_payload.account,
        application=write.application,
        graph_service_principal=inspect_payload.graph_service_principal,
        graph_scope_catalog=catalog,
        service_principal=inspect_payload.service_principal,
        permission_grants=inspect_payload.permission_grants,
    )
    readiness = readiness_from_inspect(reread, deployment)
    return _with_message(readiness, RECONNECT_MESSAGE, reconnect=True)


def verify_consent_readback(
    write: BootstrapWritePayload,
    deployment: DeploymentConfig,
    inspect_payload: BootstrapInspectPayload,
) -> DeploymentReadiness:
    if write.blocked:
        raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
    if not write.write_acknowledged:
        raise DeploymentVerificationError(
            "Admin consent update was not acknowledged. No success inferred."
        )
    graph_sp_id = (
        inspect_payload.graph_service_principal.object_id
        if inspect_payload.graph_service_principal
        else None
    )
    diff = consent_diff(
        write.permission_grants,
        graph_service_principal_id=graph_sp_id,
        desired=desired_delegated_scopes(),
    )
    if diff.missing:
        raise DeploymentVerificationError(
            "Admin consent was acknowledged but readback did not confirm every intended scope."
        )
    reread = BootstrapInspectPayload(
        disconnected=write.disconnected,
        authenticated_tenant_id=write.authenticated_tenant_id,
        account=inspect_payload.account,
        application=inspect_payload.application,
        graph_service_principal=inspect_payload.graph_service_principal,
        graph_scope_catalog=inspect_payload.graph_scope_catalog,
        service_principal=write.service_principal or inspect_payload.service_principal,
        permission_grants=write.permission_grants,
    )
    readiness = readiness_from_inspect(reread, deployment)
    return _with_message(
        readiness,
        f"{ADMIN_CONSENT_VERIFIED}. {RECONNECT_MESSAGE}",
        reconnect=True,
    )


def _classify(
    permissions,
    consent,
    desktop: DesktopAuthStatus,
) -> ReadinessState:
    if not desktop.localhost_redirect or not desktop.public_client:
        if not permissions.requested:
            return ReadinessState.MISSING
        return ReadinessState.PARTIAL
    if not permissions.requested:
        return ReadinessState.MISSING
    if permissions.missing:
        return ReadinessState.PARTIAL
    if consent.missing:
        return ReadinessState.PARTIAL
    return ReadinessState.READY


def _status_message(state: ReadinessState, permissions, consent, desktop: DesktopAuthStatus) -> str:
    if state is ReadinessState.READY:
        return "READY"
    parts: list[str] = []
    if not desktop.localhost_redirect:
        parts.append("Desktop redirect URI http://localhost is missing.")
    if not desktop.public_client:
        parts.append("Public client flow is not enabled.")
    if permissions.missing:
        parts.append(
            f"{len(permissions.missing)} Microsoft Graph delegated permission(s) missing."
        )
    if consent.missing:
        parts.append(f"{len(consent.missing)} admin consent scope(s) missing.")
    return " ".join(parts) or state.value.replace("_", " ").title()


def _detail_lines(permissions, consent, desktop: DesktopAuthStatus, payload: BootstrapInspectPayload) -> tuple[str, ...]:
    lines = [
        f"Application object ID: {payload.application.object_id if payload.application else '—'}",
        "Service principal object ID: "
        + (
            payload.service_principal.object_id
            if payload.service_principal
            else "not present"
        ),
    ]
    if permissions.missing:
        lines.append("Missing permissions: " + ", ".join(permissions.missing))
    if permissions.extra:
        lines.append(
            "Additional permission — existing, not managed by Mono365: "
            + ", ".join(permissions.extra)
        )
    if permissions.extra_resource_app_ids:
        lines.append(
            "Additional resource apps (preserved): "
            + ", ".join(permissions.extra_resource_app_ids)
        )
    if consent.missing:
        lines.append("Missing admin consent: " + ", ".join(consent.missing))
    if consent.extra:
        lines.append(
            "Additional consent scopes (preserved): " + ", ".join(consent.extra)
        )
    if not desktop.localhost_redirect:
        lines.append("Missing redirect URI: http://localhost")
    return tuple(lines)


def _with_message(
    readiness: DeploymentReadiness,
    message: str,
    *,
    reconnect: bool = False,
) -> DeploymentReadiness:
    return DeploymentReadiness(
        state=readiness.state,
        expected_tenant_id=readiness.expected_tenant_id,
        client_id=readiness.client_id,
        authenticated_tenant_id=readiness.authenticated_tenant_id,
        account=readiness.account,
        app_found=readiness.app_found,
        app_display_name=readiness.app_display_name,
        application_object_id=readiness.application_object_id,
        service_principal_present=readiness.service_principal_present,
        service_principal_object_id=readiness.service_principal_object_id,
        tenant_matches=readiness.tenant_matches,
        desktop=readiness.desktop,
        permissions=readiness.permissions,
        consent=readiness.consent,
        operator_message=message,
        reconnect_required=reconnect or readiness.reconnect_required,
        details=readiness.details,
    )


def _same_guid(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    try:
        return UUID(left) == UUID(right)
    except ValueError:
        return left.strip().casefold() == right.strip().casefold()

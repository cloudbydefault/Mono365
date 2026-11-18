"""Teams Chat Export readiness via the existing Deployment Assistant bootstrap."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    export_configuration_fingerprint,
    validate_teams_export_configuration,
)
from mono365.deployment.application_permissions import (
    TEAMS_EXPORT_APPLICATION_ACCESS_NOTE,
    application_app_role_diff,
    app_role_consent_diff,
    app_role_id_by_value,
    build_add_chat_read_all_resource_access,
    desired_teams_export_app_roles,
    is_chat_read_all_role_id,
)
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
    ReadinessState,
    TeamsExportAppConsentPlan,
    TeamsExportAppRolePlan,
    TeamsExportReadiness,
)
from mono365.deployment.service import WRONG_TENANT_MESSAGE, _same_guid


@dataclass(frozen=True, slots=True)
class TeamsExportConfigurePrepare:
    readiness: TeamsExportReadiness
    inspect_payload: BootstrapInspectPayload
    plan: TeamsExportAppRolePlan
    config_fingerprint: str


@dataclass(frozen=True, slots=True)
class TeamsExportConsentPrepare:
    readiness: TeamsExportReadiness
    inspect_payload: BootstrapInspectPayload
    plan: TeamsExportAppConsentPlan
    config_fingerprint: str


class TeamsExportAssistantService:
    def __init__(self, runner: DeploymentBootstrapRunner | None = None) -> None:
        self.runner = runner or DeploymentBootstrapRunner()

    def inspect(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
    ) -> TeamsExportReadiness:
        if not export_config.enabled:
            return _disabled_readiness(deployment)
        try:
            validate_teams_export_configuration(deployment, export_config)
        except ValueError as error:
            return _incomplete_readiness(deployment, export_config, message=str(error))
        client_id = export_config.application_client_id
        if not client_id:
            return _incomplete_readiness(
                deployment,
                export_config,
                message="Enter the Teams Export application client ID.",
            )
        payload = self._inspect_export_application(deployment, export_config)
        return readiness_from_inspect(payload, deployment, export_config)

    def prepare_configure(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
    ) -> TeamsExportConfigurePrepare:
        validate_teams_export_configuration(deployment, export_config)
        payload = self._inspect_export_application(deployment, export_config)
        readiness = readiness_from_inspect(payload, deployment, export_config)
        plan = self.plan_configure_app_role(readiness, payload, deployment)
        fingerprint = export_configuration_fingerprint(deployment, export_config)
        return TeamsExportConfigurePrepare(
            readiness=readiness,
            inspect_payload=payload,
            plan=plan,
            config_fingerprint=fingerprint,
        )

    def execute_configure(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
        *,
        prepare: TeamsExportConfigurePrepare,
    ) -> TeamsExportReadiness:
        fingerprint = export_configuration_fingerprint(deployment, export_config)
        if fingerprint != prepare.config_fingerprint:
            raise DeploymentError(
                "Teams Export configuration changed since inspection. Check again."
            )
        validate_teams_export_configuration(deployment, export_config)
        if prepare.plan.no_changes_required:
            return prepare.readiness
        payload = self._inspect_export_application(deployment, export_config)
        assert_export_administration_target(deployment, export_config, payload)
        readiness = readiness_from_inspect(payload, deployment, export_config)
        plan = self.plan_configure_app_role(readiness, payload, deployment)
        if plan.no_changes_required:
            return readiness
        if not is_chat_read_all_role_id(
            plan.app_role_id,
            catalog=payload.graph_app_role_catalog,
        ):
            raise DeploymentError(
                "Refusing to configure a permission other than Chat.Read.All."
            )
        application = payload.application
        if application is None:
            raise DeploymentError(
                "Teams Export application registration was not found."
            )
        public_uris = application.public_client_redirect_uris
        public_client = application.is_fallback_public_client
        write = self.runner.configure_permissions(
            expected_tenant_id=deployment.tenant_id,
            client_id=export_config.application_client_id or "",
            application_object_id=plan.application_object_id,
            required_resource_access=serialize_resource_access(
                plan.required_resource_access
            ),
            public_client_redirect_uris=public_uris or None,
            is_fallback_public_client=public_client,
        )
        return _verify_after_write(write, deployment, export_config, self.runner)

    def prepare_consent(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
    ) -> TeamsExportConsentPrepare:
        validate_teams_export_configuration(deployment, export_config)
        payload = self._inspect_export_application(deployment, export_config)
        readiness = readiness_from_inspect(payload, deployment, export_config)
        plan = self.plan_app_role_consent(readiness, payload)
        return TeamsExportConsentPrepare(
            readiness=readiness,
            inspect_payload=payload,
            plan=plan,
            config_fingerprint=export_configuration_fingerprint(
                deployment, export_config
            ),
        )

    def execute_consent(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
        *,
        prepare: TeamsExportConsentPrepare,
    ) -> TeamsExportReadiness:
        fingerprint = export_configuration_fingerprint(deployment, export_config)
        if fingerprint != prepare.config_fingerprint:
            raise DeploymentError(
                "Teams Export configuration changed since inspection. Check again."
            )
        validate_teams_export_configuration(deployment, export_config)
        if prepare.plan.already_complete:
            return prepare.readiness
        payload = self._inspect_export_application(deployment, export_config)
        assert_export_administration_target(deployment, export_config, payload)
        readiness = readiness_from_inspect(payload, deployment, export_config)
        plan = self.plan_app_role_consent(readiness, payload)
        if plan.already_complete:
            return readiness
        if not is_chat_read_all_role_id(
            plan.app_role_id,
            catalog=payload.graph_app_role_catalog,
        ):
            raise DeploymentError(
                "Refusing to grant application consent for a role other than Chat.Read.All."
            )
        client_id = export_config.application_client_id
        if client_id is None:
            raise DeploymentError("Teams Export application client ID is not configured.")
        write = self.runner.grant_app_role(
            expected_tenant_id=deployment.tenant_id,
            client_id=client_id,
            graph_service_principal_id=plan.graph_service_principal_id,
            app_role_id=plan.app_role_id,
            create_service_principal=not plan.service_principal_present,
        )
        return _verify_after_write(write, deployment, export_config, self.runner)

    def plan_configure_app_role(
        self,
        readiness: TeamsExportReadiness,
        inspect_payload: BootstrapInspectPayload,
        deployment: DeploymentConfig,
    ) -> TeamsExportAppRolePlan:
        if readiness.state is ReadinessState.BLOCKED:
            raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
        application = inspect_payload.application
        if application is None or readiness.application_object_id is None:
            raise DeploymentError(
                "Teams Export application registration was not found."
            )
        missing, _extra = application_app_role_diff(
            entries=application.required_resource_access,
            catalog=inspect_payload.graph_app_role_catalog,
        )
        merged = build_add_chat_read_all_resource_access(
            application,
            catalog=inspect_payload.graph_app_role_catalog,
        )
        return TeamsExportAppRolePlan(
            application_object_id=readiness.application_object_id,
            graph_service_principal_id=(
                inspect_payload.graph_service_principal.object_id
                if inspect_payload.graph_service_principal
                else ""
            ),
            service_principal_object_id=(
                inspect_payload.service_principal.object_id
                if inspect_payload.service_principal
                else None
            ),
            missing_roles=missing,
            required_resource_access=merged,
            app_role_id=_chat_read_all_role_id(inspect_payload),
            no_changes_required=not missing,
        )

    def configure_app_role(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
        *,
        inspect_payload: BootstrapInspectPayload,
    ) -> TeamsExportReadiness:
        prepare = TeamsExportConfigurePrepare(
            readiness=readiness_from_inspect(inspect_payload, deployment, export_config),
            inspect_payload=inspect_payload,
            plan=self.plan_configure_app_role(
                readiness_from_inspect(inspect_payload, deployment, export_config),
                inspect_payload,
                deployment,
            ),
            config_fingerprint=export_configuration_fingerprint(
                deployment, export_config
            ),
        )
        return self.execute_configure(deployment, export_config, prepare=prepare)

    def plan_app_role_consent(
        self,
        readiness: TeamsExportReadiness,
        inspect_payload: BootstrapInspectPayload,
    ) -> TeamsExportAppConsentPlan:
        if readiness.state is ReadinessState.BLOCKED:
            raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
        missing, _extra = app_role_consent_diff(
            assignments=inspect_payload.app_role_assignments,
            graph_service_principal_id=(
                inspect_payload.graph_service_principal.object_id
                if inspect_payload.graph_service_principal
                else None
            ),
            catalog=inspect_payload.graph_app_role_catalog,
        )
        return TeamsExportAppConsentPlan(
            graph_service_principal_id=(
                inspect_payload.graph_service_principal.object_id
                if inspect_payload.graph_service_principal
                else ""
            ),
            service_principal_object_id=(
                inspect_payload.service_principal.object_id
                if inspect_payload.service_principal
                else None
            ),
            app_role_id=_chat_read_all_role_id(inspect_payload),
            missing_roles=missing,
            already_complete=not missing,
            service_principal_present=inspect_payload.service_principal is not None,
        )

    def grant_app_role_consent(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
        *,
        inspect_payload: BootstrapInspectPayload,
    ) -> TeamsExportReadiness:
        prepare = TeamsExportConsentPrepare(
            readiness=readiness_from_inspect(inspect_payload, deployment, export_config),
            inspect_payload=inspect_payload,
            plan=self.plan_app_role_consent(
                readiness_from_inspect(inspect_payload, deployment, export_config),
                inspect_payload,
            ),
            config_fingerprint=export_configuration_fingerprint(
                deployment, export_config
            ),
        )
        return self.execute_consent(deployment, export_config, prepare=prepare)

    def _inspect_export_application(
        self,
        deployment: DeploymentConfig,
        export_config: TeamsExportDeploymentConfig,
    ) -> BootstrapInspectPayload:
        validate_teams_export_configuration(deployment, export_config)
        client_id = export_config.application_client_id
        if not client_id:
            raise DeploymentError(
                "Teams Export application client ID is not configured."
            )
        return self.runner.inspect(
            expected_tenant_id=deployment.tenant_id,
            client_id=client_id,
        )


def assert_export_administration_target(
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
    inspect_payload: BootstrapInspectPayload,
) -> None:
    validate_teams_export_configuration(deployment, export_config)
    client_id = export_config.application_client_id
    if not client_id:
        raise DeploymentError("Teams Export application client ID is not configured.")
    if inspect_payload.blocked:
        raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
    if not _same_guid(inspect_payload.authenticated_tenant_id, deployment.tenant_id):
        raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
    application = inspect_payload.application
    if application is None:
        raise DeploymentError(
            "Teams Export application registration was not found."
        )
    if not _same_guid(application.app_id, client_id):
        raise DeploymentError(
            "Teams Export application client ID does not match inspection."
        )
    if _same_guid(application.app_id, deployment.client_id):
        raise DeploymentError(
            "Teams Export cannot target the Mono365 desktop application."
        )
    service_principal = inspect_payload.service_principal
    if service_principal is not None and not _same_guid(
        service_principal.app_id, client_id
    ):
        raise DeploymentError(
            "Teams Export service principal does not match the configured application."
        )


def readiness_from_inspect(
    payload: BootstrapInspectPayload,
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
) -> TeamsExportReadiness:
    enabled = export_config.enabled
    client_id = export_config.application_client_id
    authenticated = payload.authenticated_tenant_id
    tenant_matches = _same_guid(authenticated, deployment.tenant_id)
    if payload.blocked or not tenant_matches:
        return TeamsExportReadiness(
            state=ReadinessState.BLOCKED,
            enabled=enabled,
            expected_tenant_id=deployment.tenant_id,
            export_client_id=client_id,
            authenticated_tenant_id=authenticated,
            account=payload.account,
            app_found=False,
            app_display_name=None,
            application_object_id=None,
            service_principal_present=False,
            tenant_matches=False,
            missing_app_roles=desired_teams_export_app_roles(),
            missing_app_role_consent=desired_teams_export_app_roles(),
            auth_test_status=None,
            operator_message=WRONG_TENANT_MESSAGE,
            details=(TEAMS_EXPORT_APPLICATION_ACCESS_NOTE,),
        )
    application = payload.application
    if application is None:
        return TeamsExportReadiness(
            state=ReadinessState.MISSING,
            enabled=enabled,
            expected_tenant_id=deployment.tenant_id,
            export_client_id=client_id,
            authenticated_tenant_id=authenticated,
            account=payload.account,
            app_found=False,
            app_display_name=None,
            application_object_id=None,
            service_principal_present=payload.service_principal is not None,
            tenant_matches=True,
            missing_app_roles=desired_teams_export_app_roles(),
            missing_app_role_consent=desired_teams_export_app_roles(),
            auth_test_status=None,
            operator_message="Teams Export application registration was not found.",
            details=(TEAMS_EXPORT_APPLICATION_ACCESS_NOTE,),
        )
    if client_id and not _same_guid(application.app_id, client_id):
        raise DeploymentError(
            "Teams Export App Registration client ID does not match configuration."
        )
    if client_id and _same_guid(client_id, deployment.client_id):
        return _incomplete_readiness(
            deployment,
            export_config,
            message="Teams Export cannot use the Mono365 desktop client ID.",
        )
    missing_roles, extra_roles = application_app_role_diff(
        entries=application.required_resource_access,
        catalog=payload.graph_app_role_catalog,
    )
    missing_consent, extra_consent = app_role_consent_diff(
        assignments=payload.app_role_assignments,
        graph_service_principal_id=(
            payload.graph_service_principal.object_id
            if payload.graph_service_principal
            else None
        ),
        catalog=payload.graph_app_role_catalog,
    )
    details = [TEAMS_EXPORT_APPLICATION_ACCESS_NOTE]
    if extra_roles:
        details.append(
            "Extra application roles on registration (live export blocked): "
            + ", ".join(extra_roles)
        )
    if extra_consent:
        details.append(
            "Extra consented application roles (live export blocked): "
            + ", ".join(extra_consent)
        )
    if application.sign_in_audience:
        details.append(f"Sign-in audience: {application.sign_in_audience}")
    if application.is_fallback_public_client is True:
        details.append(
            "Warning: Export app is marked as a public client; client credentials "
            "require a confidential client."
        )
    state = _classify_export(missing_roles, missing_consent, extra_roles, extra_consent)
    message = _status_message(state, missing_roles, missing_consent, extra_roles, extra_consent)
    return TeamsExportReadiness(
        state=state,
        enabled=enabled,
        expected_tenant_id=deployment.tenant_id,
        export_client_id=client_id,
        authenticated_tenant_id=authenticated,
        account=payload.account,
        app_found=True,
        app_display_name=application.display_name,
        application_object_id=application.object_id,
        service_principal_present=payload.service_principal is not None,
        tenant_matches=True,
        missing_app_roles=missing_roles,
        missing_app_role_consent=missing_consent,
        extra_app_roles=extra_roles,
        extra_app_role_consent=extra_consent,
        auth_test_status=None,
        operator_message=message,
        details=tuple(details),
    )


def _disabled_readiness(deployment: DeploymentConfig) -> TeamsExportReadiness:
    return TeamsExportReadiness(
        state=ReadinessState.READY,
        enabled=False,
        expected_tenant_id=deployment.tenant_id,
        export_client_id=None,
        authenticated_tenant_id=None,
        account=None,
        app_found=False,
        app_display_name=None,
        application_object_id=None,
        service_principal_present=False,
        tenant_matches=True,
        missing_app_roles=(),
        missing_app_role_consent=(),
        auth_test_status=None,
        operator_message="Teams Chat Export is disabled.",
        details=("Teams Chat Export is optional and disabled by default.",),
    )


def _incomplete_readiness(
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
    *,
    message: str,
) -> TeamsExportReadiness:
    return TeamsExportReadiness(
        state=ReadinessState.PARTIAL,
        enabled=export_config.enabled,
        expected_tenant_id=deployment.tenant_id,
        export_client_id=export_config.application_client_id,
        authenticated_tenant_id=None,
        account=None,
        app_found=False,
        app_display_name=None,
        application_object_id=None,
        service_principal_present=False,
        tenant_matches=True,
        missing_app_roles=desired_teams_export_app_roles(),
        missing_app_role_consent=desired_teams_export_app_roles(),
        auth_test_status=None,
        operator_message=message,
        details=(TEAMS_EXPORT_APPLICATION_ACCESS_NOTE,),
    )


def _classify_export(
    missing_roles: tuple[str, ...],
    missing_consent: tuple[str, ...],
    extra_roles: tuple[str, ...],
    extra_consent: tuple[str, ...],
) -> ReadinessState:
    if extra_roles or extra_consent:
        return ReadinessState.ERROR
    if missing_roles and missing_consent:
        return ReadinessState.MISSING
    if missing_roles or missing_consent:
        return ReadinessState.PARTIAL
    return ReadinessState.READY


def _status_message(
    state: ReadinessState,
    missing_roles: tuple[str, ...],
    missing_consent: tuple[str, ...],
    extra_roles: tuple[str, ...],
    extra_consent: tuple[str, ...],
) -> str:
    if extra_roles or extra_consent:
        return (
            "Teams Export application exceeds the approved Chat.Read.All scope. "
            "Remove extra application permissions before live export."
        )
    if state is ReadinessState.READY:
        return "Teams Export application is configured for Chat.Read.All."
    if missing_roles and missing_consent:
        return "Teams Export app is missing Chat.Read.All and admin consent."
    if missing_roles:
        return f"Teams Export app is missing application permission: {', '.join(missing_roles)}"
    return f"Teams Export app is missing admin consent for: {', '.join(missing_consent)}"


def _chat_read_all_role_id(payload: BootstrapInspectPayload) -> str:
    catalog = app_role_id_by_value(payload.graph_app_role_catalog)
    return catalog.get("chat.read.all", "7e243593-f859-4db4-b757-a76cb1d3fc6f")


def _verify_after_write(
    write: object,
    deployment: DeploymentConfig,
    export_config: TeamsExportDeploymentConfig,
    runner: DeploymentBootstrapRunner,
) -> TeamsExportReadiness:
    from mono365.deployment.models import BootstrapWritePayload

    if not isinstance(write, BootstrapWritePayload):
        raise DeploymentVerificationError("Unexpected bootstrap write payload.")
    if write.blocked:
        raise DeploymentBlockedError(WRONG_TENANT_MESSAGE)
    if not write.write_acknowledged:
        raise DeploymentVerificationError(
            "App Registration update was not acknowledged. No success inferred."
        )
    payload = runner.inspect(
        expected_tenant_id=deployment.tenant_id,
        client_id=export_config.application_client_id or "",
    )
    assert_export_administration_target(deployment, export_config, payload)
    return readiness_from_inspect(payload, deployment, export_config)


def canonical_export_client_id(value: str) -> str:
    return str(UUID(value.strip()))
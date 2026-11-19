"""Milestone B: Teams export deployment, auth, and binding tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    TeamsExportDeploymentConfigStore,
)
from mono365.deployment.models import (
    AppRoleAssignment,
    BootstrapInspectPayload,
    GraphAppRoleMapping,
    InspectedApplication,
    InspectedServicePrincipal,
    ReadinessState,
    ResourceAccessEntry,
    ResourceAccessItem,
)
from mono365.deployment.permission_catalog import MICROSOFT_GRAPH_APP_ID
from datetime import datetime, timezone

from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.export.auth.client_credentials import TeamsExportClientCredentialsProvider
from mono365.teams.export.auth.probe import probe_client_credentials
from mono365.teams.export.live_authorization import (
    LiveExportAuthorizationGrant,
    build_confirmed_snapshot,
    validate_live_export_prerequisites,
)
from mono365.teams.export.auth.client_credentials import TeamsExportProviderIdentity
from mono365.core.teams_export_deployment import validate_teams_export_configuration
from mono365.teams.export.deployment_service import (
    TeamsExportAssistantService,
    readiness_from_inspect,
)
from mono365.teams.export.errors import TeamsExportAuthError
from mono365.teams.export.models import TeamsExportAuthorization
from mono365.teams.export.paths import destroy_staging_dir
from mono365.teams.export.timezone_resolve import resolve_operator_timezone

TENANT = "11111111-1111-4111-8111-111111111111"
MONO_CLIENT = "22222222-2222-4222-8222-222222222222"
EXPORT_CLIENT = "33333333-3333-4333-8333-333333333333"
CHAT_ROLE = "7e243593-f859-4db4-b757-a76cb1d3fc6f"
GRAPH_SP = "44444444-4444-4444-8444-444444444444"
USER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _deployment() -> DeploymentConfig:
    return DeploymentConfig(tenant_id=TENANT, client_id=MONO_CLIENT)


def _export_config(*, enabled: bool = True) -> TeamsExportDeploymentConfig:
    return TeamsExportDeploymentConfig(enabled=enabled, application_client_id=EXPORT_CLIENT)


def _application(*, with_role: bool = True) -> InspectedApplication:
    access: tuple[ResourceAccessItem, ...] = ()
    if with_role:
        access = (ResourceAccessItem(id=CHAT_ROLE, type="Role"),)
    return InspectedApplication(
        object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        app_id=EXPORT_CLIENT,
        display_name="Teams Export",
        required_resource_access=(
            ResourceAccessEntry(
                resource_app_id=MICROSOFT_GRAPH_APP_ID,
                resource_access=access,
            ),
        ),
        public_client_redirect_uris=(),
        is_fallback_public_client=False,
        sign_in_audience="AzureADMyOrg",
    )


def _inspect_payload(
    *,
    with_role: bool = True,
    with_consent: bool = True,
) -> BootstrapInspectPayload:
    app_sp = InspectedServicePrincipal(
        object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        app_id=EXPORT_CLIENT,
        display_name="Teams Export SP",
    )
    assignments: tuple[AppRoleAssignment, ...] = ()
    if with_consent:
        assignments = (
            AppRoleAssignment(
                object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                principal_id=app_sp.object_id,
                resource_id=GRAPH_SP,
                app_role_id=CHAT_ROLE,
            ),
        )
    return BootstrapInspectPayload(
        disconnected=True,
        authenticated_tenant_id=TENANT,
        account="admin@example.test",
        application=_application(with_role=with_role),
        graph_service_principal=InspectedServicePrincipal(
            object_id=GRAPH_SP,
            app_id=MICROSOFT_GRAPH_APP_ID,
            display_name="Microsoft Graph",
        ),
        graph_scope_catalog=(),
        graph_app_role_catalog=(
            GraphAppRoleMapping(id=CHAT_ROLE, value="Chat.Read.All"),
        ),
        service_principal=app_sp,
        permission_grants=(),
        app_role_assignments=assignments,
    )


class _FakeRunner:
    def inspect(self, **kwargs: Any) -> BootstrapInspectPayload:
        return _inspect_payload()

    def configure_permissions(self, **kwargs: Any) -> Any:
        raise AssertionError("not expected")

    def grant_app_role(self, **kwargs: Any) -> Any:
        raise AssertionError("not expected")


def test_export_config_disabled_by_default(tmp_path: Path) -> None:
    store = TeamsExportDeploymentConfigStore(tmp_path / "teams_export.json")
    loaded = store.load()
    assert loaded.enabled is False
    assert loaded.application_client_id is None


def test_tenant_inherited_from_deployment() -> None:
    config = _export_config()
    deployment = _deployment()
    assert config.tenant_id(deployment) == TENANT


def test_readiness_ready_when_role_and_consent_present() -> None:
    readiness = readiness_from_inspect(
        _inspect_payload(),
        _deployment(),
        _export_config(),
    )
    assert readiness.state is ReadinessState.READY
    assert readiness.tenant_matches


def test_readiness_partial_when_role_missing() -> None:
    readiness = readiness_from_inspect(
        _inspect_payload(with_role=False),
        _deployment(),
        _export_config(),
    )
    assert readiness.state is ReadinessState.PARTIAL
    assert readiness.missing_app_roles == ("Chat.Read.All",)


def test_wrong_tenant_blocked() -> None:
    payload = _inspect_payload()
    blocked = BootstrapInspectPayload(
        disconnected=payload.disconnected,
        authenticated_tenant_id="99999999-9999-4999-8999-999999999999",
        account=payload.account,
        application=payload.application,
        graph_service_principal=payload.graph_service_principal,
        graph_scope_catalog=payload.graph_scope_catalog,
        graph_app_role_catalog=payload.graph_app_role_catalog,
        service_principal=payload.service_principal,
        permission_grants=payload.permission_grants,
        app_role_assignments=payload.app_role_assignments,
        blocked=True,
        block_reason="wrong_tenant",
    )
    readiness = readiness_from_inspect(blocked, _deployment(), _export_config())
    assert readiness.state is ReadinessState.BLOCKED


def test_client_credentials_provider_uses_msal_cache_only() -> None:
    app = MagicMock()
    app.acquire_token_for_client.return_value = {"access_token": "token-1"}
    app.token_cache = MagicMock()

    def factory(**kwargs: Any) -> MagicMock:
        return app

    provider = TeamsExportClientCredentialsProvider(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        app_factory=factory,
    )
    assert provider.acquire_token() == "token-1"
    provider.clear()
    assert provider.disposed


def test_invalid_client_secret_maps_to_error() -> None:
    app = MagicMock()
    app.acquire_token_for_client.return_value = {
        "error": "invalid_client",
        "error_description": "Bad secret",
    }
    provider = TeamsExportClientCredentialsProvider(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        app_factory=lambda **kwargs: app,
    )
    with pytest.raises(TeamsExportAuthError) as error:
        provider.acquire_token()
    assert error.value.code == "invalid_client_secret"


def test_probe_does_not_call_get_all_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = MagicMock()
    provider.acquire_token.return_value = "tok"
    provider.clear = MagicMock()
    monkeypatch.setattr(
        "mono365.teams.export.auth.probe.TeamsExportClientCredentialsProvider",
        lambda **kwargs: provider,
    )
    session = MagicMock()
    session.get.return_value.status_code = 200
    session.get.return_value.json.return_value = {"value": []}

    result = probe_client_credentials(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        expected_tenant_id=TENANT,
        session_factory=lambda: session,
    )
    assert result.token_acquired
    called_url = session.get.call_args.args[0]
    assert "getAllMessages" not in called_url
    assert called_url.endswith("/organization")


def test_same_client_id_rejected_in_configuration() -> None:
    deployment = _deployment()
    export_config = TeamsExportDeploymentConfig(
        enabled=True,
        application_client_id=MONO_CLIENT,
    )
    with pytest.raises(ValueError):
        validate_teams_export_configuration(deployment, export_config)


def test_authorization_invalidated_on_session_generation() -> None:
    from mono365.teams.export.models import (
        ExportDateRangeKind,
        ExportOutputFormat,
        TeamsExportDateSpec,
        TeamsExportRequest,
        VerifiedExportUser,
    )

    deployment = _deployment()
    export_config = _export_config()
    session = GraphSession(
        tenant_id=TENANT,
        account_name="admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.SIGN_IN}),
        connected_at=datetime.now(timezone.utc),
        operator=OperatorIdentity(
            object_id="op1",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
    )
    from mono365.teams.export.date_range import freeze_export_window

    date_spec = TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_30)
    request = TeamsExportRequest(
        user=VerifiedExportUser(
            object_id=USER_ID,
            user_principal_name="u@test",
            tenant_id=TENANT,
        ),
        authorization=TeamsExportAuthorization(tenant_id=TENANT, authorized=False),
        date_spec=date_spec,
        output_formats=frozenset({ExportOutputFormat.MESSAGES_CSV}),
        frozen_window=freeze_export_window(date_spec, local_tz="UTC"),
    )
    provider = TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT)
    snapshot = build_confirmed_snapshot(
        request,
        deployment=deployment,
        export_config=export_config,
        session=session,
        session_generation=1,
        provider_identity=provider,
    )
    grant = LiveExportAuthorizationGrant(snapshot=snapshot)
    with pytest.raises(Exception) as error:
        grant.consume_for_run(request, provider_identity=provider, session_generation=2)
    assert getattr(error.value, "code", "") == "not_authorized"


def test_config_store_never_persists_secret(tmp_path: Path) -> None:
    path = tmp_path / "teams_export.json"
    store = TeamsExportDeploymentConfigStore(path)
    store.save(_export_config())
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert "secret" not in json.dumps(payload).casefold()
    assert set(payload.keys()) <= {"application_client_id", "enabled"}


def test_timezone_explicit_required_when_unresolved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "mono365.teams.export.timezone_resolve._system_iana_timezone",
        lambda: None,
    )
    with pytest.raises(Exception) as error:
        resolve_operator_timezone(None, require_for_calendar=True)
    assert getattr(error.value, "code", "") == "unknown_local_timezone"


def test_staging_cleanup_reports_residual(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    sensitive = staging / "messages.raw.json"
    sensitive.write_text("[]", encoding="utf-8")
    result = destroy_staging_dir(staging)
    if result.residual_paths:
        assert str(sensitive) in result.residual_paths or staging.exists()
    else:
        assert not staging.exists()


def test_assistant_uses_dedicated_runner_client_id() -> None:
    runner = _FakeRunner()
    service = TeamsExportAssistantService(runner)  # type: ignore[arg-type]
    readiness = service.inspect(_deployment(), _export_config())
    assert readiness.export_client_id == EXPORT_CLIENT
    assert readiness.state is ReadinessState.READY
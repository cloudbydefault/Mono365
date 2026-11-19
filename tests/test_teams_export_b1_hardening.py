"""Milestone B.1 security and lifecycle hardening."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import (
    TeamsExportDeploymentConfig,
    validate_teams_export_configuration,
)
from mono365.deployment.models import ReadinessState
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.export.auth.client_credentials import TeamsExportClientCredentialsProvider
from mono365.teams.export.deployment_service import (
    TeamsExportAssistantService,
    readiness_from_inspect,
)
from mono365.teams.export.errors import TeamsExportAuthError, TeamsExportGraphError
from mono365.teams.export.graph_client import TeamsExportGraphClient
from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.live_authorization import (
    LiveExportAuthorizationGrant,
    build_confirmed_snapshot,
    require_effective_authorization,
    validate_live_export_prerequisites,
)
from mono365.teams.export.models import (
    ExportDateRangeKind,
    ExportOutputFormat,
    TeamsExportDateSpec,
    TeamsExportRequest,
    VerifiedExportUser,
)
from mono365.teams.export.errors import TeamsExportPathError
from mono365.teams.export.paths import finalize_staging_dir
from mono365.teams.export.auth.client_credentials import TeamsExportProviderIdentity
from tests.test_teams_export_deployment import (
    EXPORT_CLIENT,
    MONO_CLIENT,
    TENANT,
    _deployment,
    _export_config,
    _inspect_payload,
)

USER_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def test_grant_app_role_bootstrap_uses_app_role_assignment_scope() -> None:
    from mono365.deployment.permission_catalog import (
        BOOTSTRAP_SCOPE_APP_ROLE_ASSIGNMENT_READWRITE_ALL,
        bootstrap_scopes_for_operation,
    )

    scopes = bootstrap_scopes_for_operation("grant_app_role")
    assert BOOTSTRAP_SCOPE_APP_ROLE_ASSIGNMENT_READWRITE_ALL in scopes
    assert BOOTSTRAP_SCOPE_APP_ROLE_ASSIGNMENT_READWRITE_ALL not in bootstrap_scopes_for_operation(
        "inspect"
    )


def test_rejects_same_client_as_mono365_in_service() -> None:
    deployment = DeploymentConfig(tenant_id=TENANT, client_id=MONO_CLIENT)
    export_config = TeamsExportDeploymentConfig(
        enabled=True,
        application_client_id=MONO_CLIENT,
    )
    with pytest.raises(ValueError, match="dedicated"):
        validate_teams_export_configuration(deployment, export_config)
    readiness = TeamsExportAssistantService().inspect(deployment, export_config)
    assert readiness.state is ReadinessState.PARTIAL


def test_rejects_empty_client_id_string() -> None:
    with pytest.raises(ValueError, match="empty"):
        TeamsExportDeploymentConfig(enabled=True, application_client_id="   ")


def test_extra_application_role_blocks_live_export() -> None:
    from dataclasses import replace
    from mono365.deployment.models import (
        GraphAppRoleMapping,
        InspectedApplication,
        ResourceAccessEntry,
        ResourceAccessItem,
    )
    from mono365.deployment.permission_catalog import MICROSOFT_GRAPH_APP_ID

    chat_role = "7e243593-f859-4db4-b757-a76cb1d3fc6f"
    mail_role = "810c84a8-4a9e-49e6-bf7d-128f5040aa24"
    application = InspectedApplication(
        object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        app_id=EXPORT_CLIENT,
        display_name="Teams Export",
        required_resource_access=(
            ResourceAccessEntry(
                resource_app_id=MICROSOFT_GRAPH_APP_ID,
                resource_access=(
                    ResourceAccessItem(id=chat_role, type="Role"),
                    ResourceAccessItem(id=mail_role, type="Role"),
                ),
            ),
        ),
        public_client_redirect_uris=(),
        is_fallback_public_client=False,
        sign_in_audience="AzureADMyOrg",
    )
    payload = replace(
        _inspect_payload(),
        application=application,
        graph_app_role_catalog=(
            GraphAppRoleMapping(id=chat_role, value="Chat.Read.All"),
            GraphAppRoleMapping(id=mail_role, value="Mail.Read"),
        ),
    )
    readiness = readiness_from_inspect(payload, _deployment(), _export_config())
    assert readiness.state is ReadinessState.ERROR
    assert readiness.extra_app_roles == ("Mail.Read",)
    assert not readiness.live_export_allowed


def test_fail_closed_without_session() -> None:
    with pytest.raises(Exception) as error:
        validate_live_export_prerequisites(
            deployment=_deployment(),
            export_config=_export_config(),
            session=None,
            session_generation=1,
            provider_identity=TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT),
        )
    assert getattr(error.value, "code", "") == "not_authorized"


def test_fail_closed_when_feature_disabled() -> None:
    session = _session()
    with pytest.raises(Exception):
        validate_live_export_prerequisites(
            deployment=_deployment(),
            export_config=TeamsExportDeploymentConfig(enabled=False),
            session=session,
            session_generation=1,
            provider_identity=TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT),
        )


def test_fail_closed_wrong_provider_client() -> None:
    session = _session()
    with pytest.raises(Exception):
        validate_live_export_prerequisites(
            deployment=_deployment(),
            export_config=_export_config(),
            session=session,
            session_generation=1,
            provider_identity=TeamsExportProviderIdentity(
                TENANT, "88888888-8888-4888-8888-888888888888"
            ),
        )


def test_single_use_authorization_rejected_on_reuse() -> None:
    request = _request()
    provider = TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT)
    snapshot = build_confirmed_snapshot(
        request,
        deployment=_deployment(),
        export_config=_export_config(),
        session=_session(),
        session_generation=5,
        provider_identity=provider,
    )
    grant = LiveExportAuthorizationGrant(snapshot=snapshot)
    grant.consume_for_run(request, provider_identity=provider, session_generation=5)
    with pytest.raises(Exception) as error:
        grant.consume_for_run(request, provider_identity=provider, session_generation=5)
    assert getattr(error.value, "code", "") == "not_authorized"


def test_authorization_rejects_modified_destination() -> None:
    request = _request()
    provider = TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT)
    snapshot = build_confirmed_snapshot(
        request,
        deployment=_deployment(),
        export_config=_export_config(),
        session=_session(),
        session_generation=2,
        provider_identity=provider,
    )
    grant = LiveExportAuthorizationGrant(snapshot=snapshot)
    changed = TeamsExportRequest(
        user=request.user,
        authorization=request.authorization,
        date_spec=request.date_spec,
        output_formats=request.output_formats,
        output_root=Path("/other"),
        frozen_window=request.frozen_window,
    )
    with pytest.raises(Exception):
        grant.consume_for_run(changed, provider_identity=provider, session_generation=2)


def test_msal_force_refresh_and_provider_disposal() -> None:
    app = MagicMock()
    app.acquire_token_for_client.side_effect = [
        {"access_token": "one"},
        {"access_token": "two"},
    ]
    app.remove_tokens_for_client = MagicMock()
    provider = TeamsExportClientCredentialsProvider(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        app_factory=lambda **kwargs: app,
    )
    assert provider.acquire_token() == "one"
    assert provider.acquire_token(force_refresh=True) == "two"
    app.acquire_token_for_client.assert_called_with(
        scopes=["https://graph.microsoft.com/.default"],
    )
    app.remove_tokens_for_client.assert_called_with(EXPORT_CLIENT)
    provider.clear()
    assert provider.disposed
    with pytest.raises(TeamsExportAuthError, match="no longer active"):
        provider.acquire_token()


def test_malformed_next_link_fails() -> None:
    client = TeamsExportGraphClient(_FakeTokenProvider(), http=_BrokenHttp())
    with pytest.raises(TeamsExportGraphError, match="malformed pagination"):
        list(client.iter_message_pages(USER_ID, filter_expr=None))


def test_completion_marker_failure_surfaces_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "messages.raw.json").write_text("[]", encoding="utf-8")

    original = Path.write_text

    def selective_write(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name == ".export-complete":
            raise OSError("disk full")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", selective_write)
    destination = tmp_path / "final"
    with pytest.raises(TeamsExportPathError) as error:
        finalize_staging_dir(staging, tmp_path, final_name="final")
    message = str(error.value)
    assert "residual" in message.casefold()
    assert destination.exists()


class _FakeTokenProvider:
    def acquire_token(self, *, force_refresh: bool = False) -> str:
        return "token"


class _BrokenHttp:
    def get(self, url: str, **kwargs: object) -> MagicMock:
        response = MagicMock()
        response.status_code = 200
        response.headers = {}
        response.json.return_value = {
            "value": [{"id": "1"}],
            "@odata.nextLink": 42,
        }
        return response


def _session() -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset({GraphCapability.SIGN_IN}),
        connected_at=datetime.now(timezone.utc),
        operator=OperatorIdentity(
            object_id="op-1",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
    )


def _request() -> TeamsExportRequest:
    from mono365.teams.export.models import TeamsExportAuthorization

    date_spec = TeamsExportDateSpec(kind=ExportDateRangeKind.LAST_30)
    frozen = freeze_export_window(date_spec, local_tz="UTC")
    return TeamsExportRequest(
        user=VerifiedExportUser(
            object_id=USER_ID,
            user_principal_name="alex@example.test",
            tenant_id=TENANT,
        ),
        authorization=TeamsExportAuthorization(tenant_id=TENANT, authorized=False),
        date_spec=date_spec,
        output_formats=frozenset({ExportOutputFormat.MESSAGES_CSV}),
        output_root=Path("/tmp/out"),
        frozen_window=frozen,
    )


def test_in_flight_authorization_allows_page_checks() -> None:
    request = _request()
    provider = TeamsExportProviderIdentity(TENANT, EXPORT_CLIENT)
    snapshot = build_confirmed_snapshot(
        request,
        deployment=_deployment(),
        export_config=_export_config(),
        session=_session(),
        session_generation=5,
        provider_identity=provider,
    )
    grant = LiveExportAuthorizationGrant(snapshot=snapshot)
    auth = grant.consume_for_run(request, provider_identity=provider, session_generation=5)
    execution_id = grant.execution_id
    assert execution_id
    bound = TeamsExportRequest(
        user=request.user,
        authorization=auth,
        date_spec=request.date_spec,
        output_formats=request.output_formats,
        output_root=request.output_root,
        frozen_window=request.frozen_window,
    )
    auth2 = require_effective_authorization(
        grant,
        request=bound,
        deployment=_deployment(),
        export_config=_export_config(),
        session=_session(),
        session_generation=5,
        provider_identity=provider,
        execution_id=execution_id,
    )
    assert auth2.authorized
    with pytest.raises(Exception):
        require_effective_authorization(
            grant,
            request=bound,
            deployment=_deployment(),
            export_config=_export_config(),
            session=_session(),
            session_generation=5,
            provider_identity=provider,
            execution_id=None,
        )
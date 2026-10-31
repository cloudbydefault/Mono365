"""Deployment Assistant inspect / configure / consent (fully mocked Graph)."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from mono365.core.deployment import DeploymentConfig
from mono365.deployment.bootstrap_runner import (
    BOOTSTRAP_SCRIPT_PATH,
    BootstrapRequest,
    DeploymentBootstrapRunner,
    bootstrap_script_text,
    bootstrap_script_uses_process_scoped_connect,
)
from mono365.deployment.errors import (
    DeploymentBlockedError,
    DeploymentError,
    DeploymentVerificationError,
)
from mono365.deployment.models import (
    BootstrapInspectPayload,
    BootstrapWritePayload,
    GraphScopeMapping,
    InspectedApplication,
    InspectedServicePrincipal,
    PermissionGrant,
    ResourceAccessEntry,
    ResourceAccessItem,
    ReadinessState,
)
from mono365.deployment.permission_catalog import (
    BOOTSTRAP_MANAGEMENT_SCOPES,
    BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL,
    BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL,
    LOCALHOST_REDIRECT_URI,
    MICROSOFT_GRAPH_APP_ID,
    assert_runtime_excludes_bootstrap_scopes,
    bootstrap_scopes_for_operation,
    desired_delegated_scopes,
    has_localhost_redirect,
    merge_consent_scope,
    merge_redirect_uris,
    merge_required_resource_access,
    permission_diff,
)
from mono365.deployment.sanitization import (
    INSUFFICIENT_PRIVILEGE_MESSAGE,
    WRONG_TENANT_MESSAGE,
    payload_contains_token_fields,
)
from mono365.deployment.service import (
    ADMIN_CONSENT_ALREADY_COMPLETE,
    NO_CHANGES_REQUIRED,
    DeploymentAssistantService,
    readiness_from_inspect,
)
from mono365.graph.capabilities import GraphCapability, all_mono365_graph_scopes, deployment_graph_scopes


TENANT = "11111111-1111-4111-8111-111111111111"
OTHER_TENANT = "33333333-3333-4333-8333-333333333333"
CLIENT = "22222222-2222-4222-8222-222222222222"
APP_OBJECT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SP_OBJECT = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GRAPH_SP = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
OTHER_RESOURCE = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
GRANT_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
EXTRA_SCOPE_ID = "ffffffff-ffff-4fff-8fff-ffffffffffff"
ROLE_ID = "99999999-9999-4999-8999-999999999999"


def _deployment() -> DeploymentConfig:
    return DeploymentConfig(TENANT, CLIENT, organization_name="FLOA")


def _catalog() -> tuple[GraphScopeMapping, ...]:
    items = [
        GraphScopeMapping(id=str(uuid4()), value=scope)
        for scope in desired_delegated_scopes()
    ]
    items.append(GraphScopeMapping(id=EXTRA_SCOPE_ID, value="Files.Read.All"))
    return tuple(items)


CATALOG = _catalog()
SCOPE_IDS = {item.value: item.id for item in CATALOG}


def _graph_access(*scopes: str, extra_role: bool = False) -> ResourceAccessEntry:
    access = tuple(
        ResourceAccessItem(id=SCOPE_IDS[scope], type="Scope") for scope in scopes
    )
    if extra_role:
        access = access + (ResourceAccessItem(id=ROLE_ID, type="Role"),)
    return ResourceAccessEntry(
        resource_app_id=MICROSOFT_GRAPH_APP_ID,
        resource_access=access,
    )


def _other_resource() -> ResourceAccessEntry:
    return ResourceAccessEntry(
        resource_app_id=OTHER_RESOURCE,
        resource_access=(ResourceAccessItem(id="other-scope-id", type="Scope"),),
    )


def _application(
    *,
    scopes: tuple[str, ...] | None = None,
    extra_graph: tuple[str, ...] = (),
    extra_resources: bool = False,
    extra_role: bool = False,
    redirect_uris: tuple[str, ...] = (LOCALHOST_REDIRECT_URI,),
    public_client: bool = True,
) -> InspectedApplication:
    if scopes is None:
        scopes = desired_delegated_scopes()
    entries = [_graph_access(*scopes, *extra_graph, extra_role=extra_role)]
    if extra_resources:
        entries.append(_other_resource())
    return InspectedApplication(
        object_id=APP_OBJECT,
        app_id=CLIENT,
        display_name="Mono365",
        required_resource_access=tuple(entries),
        public_client_redirect_uris=redirect_uris,
        is_fallback_public_client=public_client,
        sign_in_audience="AzureADMyOrg",
    )


def _grant(scope: str) -> PermissionGrant:
    return PermissionGrant(
        object_id=GRANT_ID,
        client_id=SP_OBJECT,
        resource_id=GRAPH_SP,
        consent_type="AllPrincipals",
        scope=scope,
    )


def _inspect(
    *,
    application: InspectedApplication | None = None,
    service_principal: bool = True,
    grants: tuple[PermissionGrant, ...] = (),
    tenant: str = TENANT,
    blocked: bool = False,
) -> BootstrapInspectPayload:
    return BootstrapInspectPayload(
        disconnected=True,
        authenticated_tenant_id=tenant,
        account="admin@example.test",
        application=application,
        graph_service_principal=InspectedServicePrincipal(
            object_id=GRAPH_SP, app_id=MICROSOFT_GRAPH_APP_ID, display_name="Microsoft Graph"
        ),
        graph_scope_catalog=CATALOG,
        service_principal=(
            InspectedServicePrincipal(object_id=SP_OBJECT, app_id=CLIENT, display_name="Mono365")
            if service_principal
            else None
        ),
        permission_grants=grants,
        blocked=blocked,
        block_reason="wrong_tenant" if blocked else None,
    )


class FakeRunner:
    def __init__(self) -> None:
        self.operations: list[object] = []
        self.inspect_payload = _inspect(application=_application())
        self.write_payload: BootstrapWritePayload | None = None
        self.grant_payload: BootstrapWritePayload | None = None
        self.configure_kwargs: dict[str, object] | None = None
        self.grant_kwargs: dict[str, object] | None = None

    def inspect(self, *, expected_tenant_id: str, client_id: str) -> BootstrapInspectPayload:
        self.operations.append(("inspect", expected_tenant_id, client_id))
        return self.inspect_payload

    def configure_permissions(self, **kwargs: object) -> BootstrapWritePayload:
        self.operations.append("configure")
        self.configure_kwargs = kwargs
        assert self.write_payload is not None
        return self.write_payload

    def grant_consent(self, **kwargs: object) -> BootstrapWritePayload:
        self.operations.append("consent")
        self.grant_kwargs = kwargs
        assert self.grant_payload is not None
        return self.grant_payload


def _write_from_application(application: InspectedApplication) -> BootstrapWritePayload:
    return BootstrapWritePayload(
        disconnected=True,
        authenticated_tenant_id=TENANT,
        write_acknowledged=True,
        application=application,
        service_principal=InspectedServicePrincipal(object_id=SP_OBJECT, app_id=CLIENT),
        permission_grants=(),
    )


def test_desired_scopes_match_capability_registry() -> None:
    scopes = desired_delegated_scopes()
    assert scopes == deployment_graph_scopes()
    assert len(all_mono365_graph_scopes()) == len(list(GraphCapability))
    assert len(scopes) == 24
    assert "User.Read" in scopes
    assert "RoleEligibilitySchedule.ReadWrite.Directory" in scopes
    assert "ChatMessage.Send" not in scopes
    assert "Chat.ReadBasic" not in scopes
    assert "Chat.ReadWrite" not in scopes
    assert_runtime_excludes_bootstrap_scopes()
    for bootstrap in BOOTSTRAP_MANAGEMENT_SCOPES:
        assert bootstrap not in scopes


def test_bootstrap_wrong_tenant_blocked() -> None:
    runner = FakeRunner()
    runner.inspect_payload = _inspect(
        application=_application(), tenant=OTHER_TENANT, blocked=True
    )
    service = DeploymentAssistantService(runner)
    readiness = service.inspect(_deployment())
    assert readiness.state is ReadinessState.BLOCKED
    assert readiness.operator_message == WRONG_TENANT_MESSAGE
    with pytest.raises(DeploymentBlockedError, match="Wrong tenant"):
        service.configure(_deployment(), inspect_payload=runner.inspect_payload)
    assert "configure" not in runner.operations


def test_application_not_found() -> None:
    runner = FakeRunner()
    runner.inspect_payload = _inspect(application=None)
    readiness = DeploymentAssistantService(runner).inspect(_deployment())
    assert readiness.state is ReadinessState.MISSING
    assert not readiness.app_found
    with pytest.raises(DeploymentError, match="not found"):
        DeploymentAssistantService(runner).configure(
            _deployment(), inspect_payload=runner.inspect_payload
        )
    assert "configure" not in runner.operations


def test_all_permissions_present() -> None:
    payload = _inspect(application=_application())
    diff = permission_diff(
        entries=payload.application.required_resource_access,  # type: ignore[union-attr]
        catalog=CATALOG,
    )
    assert diff.missing == ()
    assert diff.requested == desired_delegated_scopes()
    readiness = readiness_from_inspect(payload, _deployment())
    assert readiness.permission_count == 24
    assert readiness.permission_total == 24


def test_missing_permission_detection() -> None:
    present = desired_delegated_scopes()[:-3]
    payload = _inspect(application=_application(scopes=present))
    readiness = readiness_from_inspect(payload, _deployment())
    assert readiness.state is ReadinessState.PARTIAL
    assert readiness.permissions.missing == desired_delegated_scopes()[-3:]


def test_existing_and_extra_permissions_preserved() -> None:
    present = desired_delegated_scopes()[:5]
    application = _application(
        scopes=present,
        extra_graph=("Files.Read.All",),
        extra_resources=True,
        extra_role=True,
    )
    merged = merge_required_resource_access(
        application.required_resource_access,
        catalog=CATALOG,
        missing=desired_delegated_scopes()[5:],
    )
    graph = next(
        entry
        for entry in merged
        if entry.resource_app_id == MICROSOFT_GRAPH_APP_ID
    )
    ids = {item.id for item in graph.resource_access}
    assert SCOPE_IDS[present[0]] in ids
    assert SCOPE_IDS["Files.Read.All"] == EXTRA_SCOPE_ID
    assert EXTRA_SCOPE_ID in ids
    assert ROLE_ID in ids
    assert any(entry.resource_app_id == OTHER_RESOURCE for entry in merged)
    diff = permission_diff(entries=application.required_resource_access, catalog=CATALOG)
    assert "Files.Read.All" in diff.extra
    assert OTHER_RESOURCE in diff.extra_resource_app_ids


def test_configure_missing_only_and_idempotent() -> None:
    present = desired_delegated_scopes()[:10]
    missing = desired_delegated_scopes()[10:]
    inspect_payload = _inspect(application=_application(scopes=present))
    runner = FakeRunner()
    runner.inspect_payload = inspect_payload
    runner.write_payload = _write_from_application(_application())
    service = DeploymentAssistantService(runner)
    plan = service.plan_configure(
        readiness_from_inspect(inspect_payload, _deployment()),
        inspect_payload,
    )
    assert plan.missing_scopes == missing
    assert not plan.no_changes_required
    graph = next(
        entry
        for entry in plan.required_resource_access
        if entry.resource_app_id == MICROSOFT_GRAPH_APP_ID
    )
    added_ids = [item.id for item in graph.resource_access[len(present) :]]
    assert [SCOPE_IDS[scope] for scope in missing] == added_ids
    readiness = service.configure(_deployment(), inspect_payload=inspect_payload)
    assert readiness.reconnect_required
    assert runner.configure_kwargs is not None
    complete = _inspect(application=_application())
    runner.inspect_payload = complete
    again = service.configure(_deployment(), inspect_payload=complete)
    assert again.operator_message == NO_CHANGES_REQUIRED
    assert runner.operations.count("configure") == 1


def test_permission_write_acknowledged_but_reread_missing_is_not_success() -> None:
    present = desired_delegated_scopes()[:10]
    inspect_payload = _inspect(application=_application(scopes=present))
    runner = FakeRunner()
    runner.inspect_payload = inspect_payload
    runner.write_payload = BootstrapWritePayload(
        disconnected=True,
        authenticated_tenant_id=TENANT,
        write_acknowledged=True,
        application=_application(scopes=present),
    )
    with pytest.raises(DeploymentVerificationError, match="readback"):
        DeploymentAssistantService(runner).configure(
            _deployment(), inspect_payload=inspect_payload
        )


def test_localhost_redirect_detection_and_preserve_others() -> None:
    existing = ("https://login.example.test/desktop", "ms-appx-web://Microsoft.AAD.BrokerPlugin")
    assert not has_localhost_redirect(existing)
    merged = merge_redirect_uris(existing)
    assert LOCALHOST_REDIRECT_URI in merged
    assert merged[0] == existing[0]
    assert has_localhost_redirect((LOCALHOST_REDIRECT_URI,))
    inspect_payload = _inspect(
        application=_application(redirect_uris=existing, public_client=True)
    )
    runner = FakeRunner()
    runner.inspect_payload = inspect_payload
    runner.write_payload = _write_from_application(
        _application(redirect_uris=existing + (LOCALHOST_REDIRECT_URI,))
    )
    DeploymentAssistantService(runner).configure(
        _deployment(), inspect_payload=inspect_payload
    )
    assert runner.configure_kwargs is not None
    uris = runner.configure_kwargs["public_client_redirect_uris"]
    assert uris[0] == existing[0]
    assert LOCALHOST_REDIRECT_URI in uris


def test_service_principal_absent_and_present() -> None:
    absent = _inspect(application=_application(), service_principal=False)
    readiness = readiness_from_inspect(absent, _deployment())
    assert not readiness.service_principal_present
    present = _inspect(
        application=_application(),
        service_principal=True,
        grants=(_grant(" ".join(desired_delegated_scopes())),),
    )
    ready = readiness_from_inspect(present, _deployment())
    assert ready.service_principal_present
    assert ready.consent.missing == ()


def test_consent_missing_detection_and_preserve_existing() -> None:
    inspect_payload = _inspect(
        application=_application(),
        grants=(_grant("User.Read Files.Read.All"),),
    )
    readiness = readiness_from_inspect(inspect_payload, _deployment())
    assert "User.Read" not in readiness.consent.missing
    assert "Files.Read.All" in readiness.consent.extra
    plan = DeploymentAssistantService(FakeRunner()).plan_consent(
        readiness, inspect_payload
    )
    merged = split_ok(plan.merged_scope)
    assert "User.Read" in merged
    assert "Files.Read.All" in merged
    assert all(scope in merged for scope in desired_delegated_scopes())


def split_ok(scope: str) -> list[str]:
    return scope.split()


def test_full_consent_idempotent() -> None:
    inspect_payload = _inspect(
        application=_application(),
        grants=(_grant(" ".join(desired_delegated_scopes())),),
    )
    runner = FakeRunner()
    runner.inspect_payload = inspect_payload
    result = DeploymentAssistantService(runner).grant_consent(
        _deployment(), inspect_payload=inspect_payload
    )
    assert result.operator_message == ADMIN_CONSENT_ALREADY_COMPLETE
    assert "consent" not in runner.operations


def test_consent_write_acknowledged_but_reread_missing_is_not_success() -> None:
    inspect_payload = _inspect(application=_application(), grants=())
    runner = FakeRunner()
    runner.inspect_payload = inspect_payload
    runner.grant_payload = BootstrapWritePayload(
        disconnected=True,
        authenticated_tenant_id=TENANT,
        write_acknowledged=True,
        service_principal=InspectedServicePrincipal(object_id=SP_OBJECT, app_id=CLIENT),
        permission_grants=(_grant("User.Read"),),
        created_service_principal=True,
    )
    with pytest.raises(DeploymentVerificationError, match="readback"):
        DeploymentAssistantService(runner).grant_consent(
            _deployment(), inspect_payload=inspect_payload
        )


def test_consent_creates_service_principal_when_absent() -> None:
    inspect_payload = _inspect(application=_application(), service_principal=False)
    runner = FakeRunner()
    runner.inspect_payload = inspect_payload
    runner.grant_payload = BootstrapWritePayload(
        disconnected=True,
        authenticated_tenant_id=TENANT,
        write_acknowledged=True,
        service_principal=InspectedServicePrincipal(object_id=SP_OBJECT, app_id=CLIENT),
        created_service_principal=True,
        permission_grants=(_grant(" ".join(desired_delegated_scopes())),),
    )
    readiness = DeploymentAssistantService(runner).grant_consent(
        _deployment(), inspect_payload=inspect_payload
    )
    assert runner.grant_kwargs is not None
    assert runner.grant_kwargs["existing_grant_id"] is None
    assert runner.grant_kwargs["create_service_principal"] is True
    assert readiness.consent.missing == ()
    assert "verified" in readiness.operator_message.casefold()


def test_bootstrap_token_never_persisted_or_logged(tmp_path: Path) -> None:
    payload = {
        "ok": True,
        "disconnected": True,
        "authenticated_tenant_id": TENANT,
        "access_token": "SECRET",
    }
    assert payload_contains_token_fields(payload)
    runner = _file_runner(tmp_path, json.dumps(payload))
    with pytest.raises(DeploymentError, match="must not include authentication tokens"):
        runner.inspect(expected_tenant_id=TENANT, client_id=CLIENT)
    assert runner.last_work_dir is not None
    assert not Path(runner.last_work_dir).exists()


def test_bootstrap_process_requires_disconnect(tmp_path: Path) -> None:
    payload = {
        "ok": True,
        "disconnected": False,
        "authenticated_tenant_id": TENANT,
        "application": None,
        "graph_scope_catalog": [],
        "permission_grants": [],
    }
    runner = _file_runner(tmp_path, json.dumps(payload))
    with pytest.raises(DeploymentError, match="not disconnected"):
        runner.inspect(expected_tenant_id=TENANT, client_id=CLIENT)


def test_bootstrap_script_is_process_scoped_and_cleans_up() -> None:
    text = bootstrap_script_text()
    assert bootstrap_script_uses_process_scoped_connect()
    assert "Disconnect-MgGraph" in text
    assert "ContextScope Process" in text
    assert "finally" in text
    assert "bootstrap_scopes" in text
    connect_block = text.split("Connect-MgGraph", 1)[1].split("Get-MgContext", 1)[0]
    assert "Application.ReadWrite.All" not in connect_block
    assert "DelegatedPermissionGrant.ReadWrite.All" not in connect_block
    assert "User.Read.All" not in connect_block


def test_bootstrap_scopes_inspect_requests_no_write_scope() -> None:
    scopes = bootstrap_scopes_for_operation("inspect")
    assert scopes == ("Application.Read.All", "Directory.Read.All")
    assert BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL not in scopes
    assert BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL not in scopes
    request = BootstrapRequest("inspect", TENANT, CLIENT).to_mapping()
    assert request["bootstrap_scopes"] == list(scopes)


def test_bootstrap_scopes_configure_excludes_consent_write() -> None:
    scopes = bootstrap_scopes_for_operation("configure_permissions")
    assert BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL in scopes
    assert "Directory.Read.All" in scopes
    assert BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL not in scopes
    request = BootstrapRequest(
        "configure_permissions",
        TENANT,
        CLIENT,
        extra={"application_object_id": APP_OBJECT},
    ).to_mapping()
    assert BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL not in request[
        "bootstrap_scopes"
    ]


def test_bootstrap_scopes_consent_existing_sp_no_app_readwrite() -> None:
    scopes = bootstrap_scopes_for_operation("grant_consent", create_service_principal=False)
    assert BOOTSTRAP_SCOPE_DELEGATED_PERMISSION_GRANT_READWRITE_ALL in scopes
    assert "Application.Read.All" in scopes
    assert BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL not in scopes
    request = BootstrapRequest(
        "grant_consent",
        TENANT,
        CLIENT,
        extra={"create_service_principal": False},
    ).to_mapping()
    assert BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL not in request["bootstrap_scopes"]


def test_bootstrap_scopes_consent_create_sp_includes_app_readwrite() -> None:
    scopes = bootstrap_scopes_for_operation("grant_consent", create_service_principal=True)
    assert BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL in scopes
    request = BootstrapRequest(
        "grant_consent",
        TENANT,
        CLIENT,
        extra={"create_service_principal": True},
    ).to_mapping()
    assert BOOTSTRAP_SCOPE_APPLICATION_READWRITE_ALL in request["bootstrap_scopes"]


def test_bootstrap_request_scopes_written_for_file_runner(tmp_path: Path) -> None:
    captured: list[dict[str, object]] = []

    def subprocess_runner(command: list[str], timeout: float | None = None) -> _Process:
        if command and "Get-Module" in command[-1]:
            return _Process(0)
        if "-File" in command:
            request_path = Path(command[command.index("-RequestPath") + 1])
            captured.append(json.loads(request_path.read_text(encoding="utf-8")))
            result_path = Path(command[command.index("-ResultPath") + 1])
            result_path.write_text(
                json.dumps(
                    {
                        "ok": True,
                        "disconnected": True,
                        "authenticated_tenant_id": TENANT,
                        "application": None,
                        "graph_scope_catalog": [],
                        "permission_grants": [],
                    }
                ),
                encoding="utf-8",
            )
            return _Process(0)
        return _Process(1)

    runner = DeploymentBootstrapRunner(
        pwsh_executable="pwsh",
        subprocess_runner=subprocess_runner,  # type: ignore[arg-type]
        script_path=BOOTSTRAP_SCRIPT_PATH,
    )
    runner.pwsh_available = lambda: True  # type: ignore[method-assign]
    runner.inspect(expected_tenant_id=TENANT, client_id=CLIENT)
    assert captured[0]["bootstrap_scopes"] == [
        "Application.Read.All",
        "Directory.Read.All",
    ]


def test_runtime_app_never_receives_bootstrap_permissions() -> None:
    assert_runtime_excludes_bootstrap_scopes()
    source = Path("mono365/graph/capabilities.py").read_text(encoding="utf-8")
    for scope in BOOTSTRAP_MANAGEMENT_SCOPES:
        assert scope not in source


def test_forbidden_maps_to_role_message_not_inferred_role(tmp_path: Path) -> None:
    payload = {
        "ok": False,
        "disconnected": True,
        "authenticated_tenant_id": TENANT,
        "http_status": 403,
        "error_code": "forbidden",
        "error_message": "Authorization_RequestDenied token=SECRET",
    }
    runner = _file_runner(tmp_path, json.dumps(payload))
    with pytest.raises(DeploymentError, match=INSUFFICIENT_PRIVILEGE_MESSAGE):
        runner.inspect(expected_tenant_id=TENANT, client_id=CLIENT)


class _Process:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.stdout = ""
        self.stderr = ""


def _file_runner(tmp_path: Path, result_json: str) -> DeploymentBootstrapRunner:
    def subprocess_runner(command: list[str], timeout: float | None = None) -> _Process:
        if command and "Get-Module" in command[-1]:
            return _Process(0)
        result_index = command.index("-ResultPath")
        Path(command[result_index + 1]).write_text(result_json, encoding="utf-8")
        return _Process(0)

    runner = DeploymentBootstrapRunner(
        pwsh_executable="pwsh",
        subprocess_runner=subprocess_runner,  # type: ignore[arg-type]
        script_path=BOOTSTRAP_SCRIPT_PATH,
    )
    runner.pwsh_available = lambda: True  # type: ignore[method-assign]
    return runner


def test_merge_consent_does_not_duplicate() -> None:
    merged = merge_consent_scope(("User.Read", "User.Read.All"), ("User.Read", "Device.Read.All"))
    assert merged.split().count("User.Read") == 1
    assert "Device.Read.All" in merged.split()

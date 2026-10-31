from datetime import datetime
from pathlib import Path

from mono365.graph.capabilities import GraphCapability, OPTIONAL_VALIDATION_CAPABILITIES
from mono365.graph.models import (
    GraphConfiguration,
    GraphConnectionState,
    LiveTargetResolution,
    ResolutionStatus,
)
from mono365.graph.session import (
    UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE,
    GraphSessionService,
)
from mono365.targets.models import TargetIdentity, TargetType


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
CLIENT_B = "44444444-4444-4444-8444-444444444444"
OTHER_TENANT = "33333333-3333-4333-8333-333333333333"


class FakeApp:
    def __init__(self, interactive, *, silent_scopes=()):
        self.interactive = interactive
        self.silent_scopes = set(silent_scopes)
        self.interactive_calls = []
        self.silent_calls = []
        self.client_id = None

    def get_accounts(self):
        return []

    def acquire_token_silent(self, scopes, account, **kwargs):
        self.silent_calls.append(list(scopes))
        if scopes and scopes[0] in self.silent_scopes:
            return {"access_token": "TOKEN", "scope": scopes[0]}
        if scopes == ["User.Read"] and self.interactive_calls:
            return {"access_token": "TOKEN", "scope": "User.Read"}
        return None

    def acquire_token_interactive(self, **kwargs):
        self.interactive_calls.append(kwargs)
        return self.interactive

    def remove_account(self, account):
        pass


class Response:
    status_code = 200
    headers = {}

    def json(self):
        return {
            "id": "operator-1",
            "displayName": "Example Admin",
            "userPrincipalName": "admin@example.test",
            "mail": "admin@example.test",
        }


class Http:
    def get(self, *_args, **_kwargs):
        return Response()


def _result(scopes: str = "User.Read", tenant: str = TENANT):
    return {
        "access_token": "TOKEN",
        "scope": scopes,
        "id_token_claims": {
            "tid": tenant,
            "preferred_username": "admin@example.test",
        },
        "account": {
            "home_account_id": "home",
            "username": "admin@example.test",
        },
    }


def _target() -> TargetIdentity:
    return TargetIdentity(
        TargetType.USER,
        "user-1",
        "User",
        "user@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        datetime(2026, 9, 24, 10, 0),
    )


def test_connect_uses_baseline_then_reports_partial_permissions() -> None:
    app = FakeApp(
        _result(),
        silent_scopes={"User.Read.All", "Device.Read.All"},
    )
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )

    connection = service.connect()

    call = app.interactive_calls[0]
    assert call["scopes"] == ["User.Read"]
    assert call["prompt"] == "select_account"
    assert "redirect_uri" not in call
    assert connection.state is GraphConnectionState.PERMISSION_LIMITED
    assert connection.session.operator.user_principal_name == "admin@example.test"
    assert connection.session.has(GraphCapability.USERS_READ)
    assert connection.session.has(GraphCapability.ENTRA_DEVICES_READ)
    assert not connection.session.has(GraphCapability.INTUNE_MANAGED_DEVICES_READ)
    assert not connection.session.has(GraphCapability.AUTOPILOT_DEVICES_READ)
    assert len(app.interactive_calls) == 1


def test_all_optional_capabilities_yield_connected() -> None:
    scopes = {
        "User.Read.All",
        "Device.Read.All",
        "DeviceManagementManagedDevices.Read.All",
        "DeviceManagementServiceConfig.Read.All",
    }
    app = FakeApp(_result(), silent_scopes=scopes)
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )

    connection = service.connect()

    assert connection.state is GraphConnectionState.CONNECTED
    assert OPTIONAL_VALIDATION_CAPABILITIES <= connection.session.granted_capabilities


def test_connect_discovers_delete_users_capabilities_when_scopes_granted() -> None:
    scopes = {
        "User.ReadWrite.All",
        "PrivilegedEligibilitySchedule.Read.AzureADGroup",
    }
    app = FakeApp(_result(), silent_scopes=scopes)
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )

    connection = service.connect()

    assert connection.session.has(GraphCapability.USER_DELETE)
    assert connection.session.has(GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ)


def test_connect_without_delete_scopes_does_not_grant_delete_capabilities() -> None:
    app = FakeApp(_result(), silent_scopes={"User.Read.All"})
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )

    connection = service.connect()

    assert connection.state is GraphConnectionState.PERMISSION_LIMITED
    assert not connection.session.has(GraphCapability.USER_DELETE)
    assert not connection.session.has(GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ)


def test_connect_surfaces_generic_message_on_unexpected_failure() -> None:
    class BrokenApp(FakeApp):
        def acquire_token_interactive(self, **kwargs):
            raise TypeError(
                "msal.oauth2cli.oidc.Client.obtain_token_by_browser() got "
                "multiple values for keyword argument 'redirect_uri'"
            )

    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: BrokenApp(_result()),
        http=Http(),
    )

    connection = service.connect()

    assert connection.state is GraphConnectionState.ERROR
    assert connection.safe_message == UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE
    assert "redirect_uri" not in (connection.safe_message or "")


def test_wrong_tenant_state_is_not_connected() -> None:
    app = FakeApp(_result(tenant=OTHER_TENANT))
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )

    connection = service.connect()

    assert connection.state is GraphConnectionState.WRONG_TENANT
    assert connection.session is None
    assert service.resolver is None
    assert app.silent_calls == []


def test_missing_configuration_and_signout() -> None:
    from mono365.graph.auth_mode import GraphAuthMode

    service = GraphSessionService(None)
    assert service.auth_mode is GraphAuthMode.POWERSHELL_TEST
    assert service.connection.state is GraphConnectionState.DISCONNECTED

    service.configure(GraphConfiguration(TENANT, CLIENT))
    assert service.connection.state is GraphConnectionState.DISCONNECTED
    assert service.sign_out().state is GraphConnectionState.DISCONNECTED


def test_tenant_change_resets_auth_resolver_and_store() -> None:
    app = FakeApp(_result(), silent_scopes={"User.Read.All"})
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )
    service.connect()
    service.resolutions.put(
        LiveTargetResolution(
            _target(),
            ResolutionStatus.VERIFIED,
            TENANT,
            datetime(2026, 9, 24, 10, 0),
        )
    )

    service.configure(GraphConfiguration(OTHER_TENANT, CLIENT))

    assert service.resolutions.snapshot() == ()
    assert service.resolver is None
    assert service.session is None
    assert service.connection.state is GraphConnectionState.DISCONNECTED
    assert service.connection.configured_tenant_id == OTHER_TENANT


def test_client_id_change_resets_auth_and_uses_new_client() -> None:
    apps: list[FakeApp] = []

    def factory(client_id, **_kwargs):
        app = FakeApp(_result(), silent_scopes={"User.Read.All"})
        app.client_id = client_id
        apps.append(app)
        return app

    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=factory,
        http=Http(),
    )
    first = service.connect()
    service.resolutions.put(
        LiveTargetResolution(
            _target(),
            ResolutionStatus.VERIFIED,
            TENANT,
            datetime(2026, 9, 24, 10, 0),
        )
    )

    service.configure(GraphConfiguration(TENANT, CLIENT_B))
    second = service.connect()

    assert first.state is GraphConnectionState.PERMISSION_LIMITED
    assert apps[0].client_id == CLIENT
    assert service.connection.configured_tenant_id == TENANT
    assert apps[-1].client_id == CLIENT_B
    assert second.session is not None
    assert len(apps) == 2


def test_identical_configuration_does_not_reset_session() -> None:
    app = FakeApp(_result(), silent_scopes={"User.Read.All"})
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=Http(),
    )
    service.connect()
    resolver = service.resolver
    session = service.session
    generation = service.generation

    service.configure(GraphConfiguration(TENANT, CLIENT))

    assert service.resolver is resolver
    assert service.session is session
    assert service.generation == generation

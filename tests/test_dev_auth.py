"""Development Azure Identity authentication (fully mocked)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from azure.identity import AuthenticationRequiredError

from mono365.graph.auth_mode import AuthProvider, GraphAuthMode
from mono365.graph.capabilities import GraphCapability
from mono365.graph.dev_auth import DevelopmentAuthSession
from mono365.graph.models import GraphConnectionState, GraphSession
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity, TargetType


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
NOW = datetime(2026, 9, 24, 12, 0)
BASELINE_SCOPE = "https://graph.microsoft.com/User.Read"
USERS_SCOPE = "https://graph.microsoft.com/User.Read.All"
INTUNE_SCOPE = "https://graph.microsoft.com/DeviceManagementManagedDevices.Read.All"


def _interaction_required(*scopes: str) -> AuthenticationRequiredError:
    return AuthenticationRequiredError(list(scopes), "interaction required")


@dataclass
class FakeRecord:
    tenant_id: str
    username: str
    home_account_id: str
    client_id: str


@dataclass
class FakeToken:
    token: str


class FakeCredential:
    instances: list[FakeCredential] = []

    def __init__(self) -> None:
        self.authenticate_calls: list[list[str]] = []
        self.get_token_calls: list[tuple[str, ...]] = []
        FakeCredential.instances.append(self)

    def authenticate(self, *, scopes: list[str]) -> FakeRecord:
        self.authenticate_calls.append(scopes)
        return FakeRecord(
            tenant_id=TENANT,
            username="admin@example.test",
            home_account_id="home-1",
            client_id="azure-dev-client",
        )

    def get_token(self, *scopes: str) -> FakeToken:
        self.get_token_calls.append(scopes)
        label = "|".join(scopes)
        return FakeToken(token=f"token-for-{label}")


class MeResponse:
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
        return MeResponse()


def _credential_factory() -> FakeCredential:
    return FakeCredential()


def test_no_deployment_uses_development_mode_and_enables_sign_in_path() -> None:
    service = GraphSessionService(None, development_credential_factory=_credential_factory)
    assert service.auth_mode is GraphAuthMode.DEVELOPMENT
    assert service.connection.state is GraphConnectionState.DISCONNECTED
    assert service.connection.auth_mode is GraphAuthMode.DEVELOPMENT


def test_default_interactive_credential_disables_automatic_authentication(
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}

    class StubCredential:
        def authenticate(self, *, scopes: list[str]) -> FakeRecord:
            return FakeRecord(TENANT, "admin@example.test", "home-1", "dev")

        def get_token(self, *scopes: str) -> FakeToken:
            return FakeToken(token="baseline")

    def factory(**kwargs: object) -> StubCredential:
        captured.update(kwargs)
        return StubCredential()

    monkeypatch.setattr(
        "mono365.graph.dev_auth.InteractiveBrowserCredential",
        factory,
    )
    DevelopmentAuthSession().connect()
    assert captured == {"disable_automatic_authentication": True}


def test_baseline_connect_calls_authenticate_exactly_once() -> None:
    FakeCredential.instances.clear()
    service = GraphSessionService(
        None,
        development_credential_factory=_credential_factory,
        http=Http(),
    )
    service.connect()
    credential = FakeCredential.instances[0]
    assert len(credential.authenticate_calls) == 1
    assert credential.authenticate_calls[0] == [BASELINE_SCOPE]


def test_development_connect_uses_authentication_record_and_me() -> None:
    FakeCredential.instances.clear()
    service = GraphSessionService(
        None,
        development_credential_factory=_credential_factory,
        http=Http(),
        clock=lambda: NOW,
    )
    connection = service.connect()

    credential = FakeCredential.instances[0]
    assert credential.authenticate_calls == [[BASELINE_SCOPE]]
    assert connection.state in {
        GraphConnectionState.CONNECTED,
        GraphConnectionState.PERMISSION_LIMITED,
    }
    session = connection.session
    assert session is not None
    assert session.tenant_id == TENANT
    assert session.username == "admin@example.test"
    assert session.home_account_id == "home-1"
    assert session.auth_provider is AuthProvider.DEVELOPMENT
    assert session.operator is not None
    assert session.operator.user_principal_name == "admin@example.test"
    assert "token-for-" not in repr(session)
    assert "token-for-" not in str(connection)


def test_optional_probe_auth_required_does_not_reauthenticate() -> None:
    class ProbeCredential(FakeCredential):
        def get_token(self, *scopes: str) -> FakeToken:
            self.get_token_calls.append(scopes)
            if scopes == (BASELINE_SCOPE,):
                return FakeToken(token="baseline")
            raise _interaction_required(*scopes)

    def factory() -> ProbeCredential:
        return ProbeCredential()

    FakeCredential.instances.clear()
    service = GraphSessionService(
        None,
        development_credential_factory=factory,
        http=Http(),
    )
    connection = service.connect()
    credential = FakeCredential.instances[0]
    assert len(credential.authenticate_calls) == 1
    assert connection.state is GraphConnectionState.PERMISSION_LIMITED
    assert connection.session is not None
    assert connection.session.has(GraphCapability.SIGN_IN)
    assert not connection.session.has(GraphCapability.USERS_READ)


def test_acquire_token_requests_exact_scopes_per_capability() -> None:
    from dataclasses import replace

    class ScopedCredential(FakeCredential):
        granted_optional: set[str] = set()

        def get_token(self, *scopes: str) -> FakeToken:
            self.get_token_calls.append(scopes)
            if scopes == (BASELINE_SCOPE,):
                return FakeToken(token="baseline")
            if scopes[0] in self.granted_optional:
                return FakeToken(token=f"token-for-{scopes[0]}")
            raise _interaction_required(*scopes)

    credential = ScopedCredential()
    credential.granted_optional = {INTUNE_SCOPE, USERS_SCOPE}
    session = DevelopmentAuthSession(credential_factory=lambda: credential)
    session.connect()
    session.probe_capabilities({GraphCapability.INTUNE_MANAGED_DEVICES_READ})
    assert session.public_session is not None
    assert session.public_session.has(GraphCapability.INTUNE_MANAGED_DEVICES_READ)
    session._session = replace(
        session.public_session,
        granted_capabilities=session.public_session.granted_capabilities
        | {GraphCapability.USERS_READ},
    )

    users_token = session.acquire_access_token(
        frozenset({GraphCapability.USERS_READ}),
    )
    assert users_token == f"token-for-{USERS_SCOPE}"
    assert credential.get_token_calls[-1] == (USERS_SCOPE,)
    assert users_token != f"token-for-{INTUNE_SCOPE}"


def test_multiple_capabilities_request_all_scopes_in_enum_order() -> None:
    from dataclasses import replace

    credential = FakeCredential()
    session = DevelopmentAuthSession(credential_factory=lambda: credential)
    session.connect()
    assert session.public_session is not None
    session._session = replace(
        session.public_session,
        granted_capabilities=frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.USERS_READ,
                GraphCapability.ENTRA_DEVICES_READ,
            }
        ),
    )
    token = session.acquire_access_token(
        frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.ENTRA_DEVICES_READ,
            }
        ),
    )
    assert credential.get_token_calls[-1] == (
        USERS_SCOPE,
        "https://graph.microsoft.com/Device.Read.All",
    )
    assert token.startswith("token-for-")


def test_force_refresh_reacquires_without_authenticate() -> None:
    credential = FakeCredential()
    session = DevelopmentAuthSession(credential_factory=lambda: credential)
    session.connect()
    session.acquire_access_token(frozenset({GraphCapability.SIGN_IN}))
    calls_before = len(credential.authenticate_calls)
    session.acquire_access_token(
        frozenset({GraphCapability.SIGN_IN}),
        force_refresh=True,
    )
    assert len(credential.authenticate_calls) == calls_before
    assert credential.get_token_calls[-1] == (BASELINE_SCOPE,)


def test_force_refresh_auth_required_surfaces_expiration() -> None:
    class RefreshCredential(FakeCredential):
        def get_token(self, *scopes: str) -> FakeToken:
            self.get_token_calls.append(scopes)
            if scopes == (BASELINE_SCOPE,) and len(self.get_token_calls) == 1:
                return FakeToken(token="baseline")
            raise _interaction_required(*scopes)

    credential = RefreshCredential()
    session = DevelopmentAuthSession(credential_factory=lambda: credential)
    session.connect()
    try:
        session.acquire_access_token(
            frozenset({GraphCapability.SIGN_IN}),
            force_refresh=True,
        )
        raised = False
    except Exception as error:
        raised = True
        assert "expired" in str(error).casefold()
    assert raised
    assert len(credential.authenticate_calls) == 1


def test_development_sign_out_clears_graph_state() -> None:
    service = GraphSessionService(
        None,
        development_credential_factory=_credential_factory,
        http=Http(),
    )
    service.connect()
    service.resolutions.set_tenant(TENANT)
    target = TargetIdentity(
        TargetType.USER,
        "user-1",
        "User",
        "user@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        NOW,
    )
    service.resolutions.put(_verified_resolution(target))
    assert service.session is not None
    connection = service.sign_out()
    assert connection.state is GraphConnectionState.DISCONNECTED
    assert service.session is None
    assert service.resolver is None
    assert service.resolutions.tenant_id is None
    assert service.resolutions.snapshot() == ()


def test_deployment_present_still_uses_msal_path() -> None:
    from mono365.graph.models import GraphConfiguration
    from tests.test_graph_session import FakeApp, Http as MsalHttp, _result

    app = FakeApp(_result())
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: app,
        http=MsalHttp(),
    )
    connection = service.connect()
    assert connection.session is not None
    assert connection.session.auth_provider is AuthProvider.DEPLOYMENT
    assert connection.auth_mode is GraphAuthMode.DEPLOYMENT
    assert app.interactive_calls


def test_development_session_not_production_action_eligible() -> None:
    session = GraphSession(
        TENANT,
        None,
        "admin@example.test",
        "home-1",
        frozenset({GraphCapability.SIGN_IN}),
        NOW,
        auth_provider=AuthProvider.DEVELOPMENT,
    )
    assert not session.allows_production_actions
    resolution = _verified_resolution(
        TargetIdentity(
            TargetType.USER,
            "user-1",
            "User",
            "user@example.test",
            "Entra_Users_Properties",
            Path("/reports/users.csv"),
            NOW,
        )
    )
    assert not resolution.eligible_for_future_action_with_session(session)
    deployment_session = GraphSession(
        TENANT,
        None,
        "admin@example.test",
        "home-1",
        frozenset({GraphCapability.SIGN_IN}),
        NOW,
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    assert resolution.eligible_for_future_action_with_session(deployment_session)


def _verified_resolution(target: TargetIdentity):
    from mono365.graph.models import LiveTargetResolution, ResolutionStatus

    return LiveTargetResolution(
        target=target,
        status=ResolutionStatus.VERIFIED,
        tenant_id=TENANT,
        resolved_at=NOW,
    )

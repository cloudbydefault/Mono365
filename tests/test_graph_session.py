from datetime import datetime
from pathlib import Path

from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import (
    GraphConfiguration,
    GraphConnectionState,
    LiveTargetResolution,
    ResolutionStatus,
)
from mono365.graph.session import GraphSessionService
from mono365.targets.models import TargetIdentity, TargetType


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"


class FakeApp:
    def __init__(self, result):
        self.result = result
        self.account = result.get("account")

    def get_accounts(self):
        return [self.account] if self.account else []

    def acquire_token_silent(self, scopes, account, **kwargs):
        return self.result

    def acquire_token_interactive(self, **kwargs):
        return self.result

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


def _result(scopes: str, tenant: str = TENANT):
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


def test_connect_fetches_operator_and_reports_partial_permissions() -> None:
    result = _result("User.Read User.Read.All Device.Read.All")
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: FakeApp(result),
        http=Http(),
    )

    connection = service.connect()

    assert connection.state is GraphConnectionState.PERMISSION_LIMITED
    assert connection.session.operator.user_principal_name == "admin@example.test"
    assert connection.session.has(GraphCapability.USERS_READ)
    assert not connection.session.has(GraphCapability.INTUNE_MANAGED_DEVICES_READ)


def test_wrong_tenant_state_is_not_connected() -> None:
    result = _result(
        "User.Read",
        tenant="33333333-3333-4333-8333-333333333333",
    )
    service = GraphSessionService(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: FakeApp(result),
        http=Http(),
    )

    connection = service.connect()

    assert connection.state is GraphConnectionState.WRONG_TENANT
    assert connection.session is None
    assert service.resolver is None


def test_missing_configuration_and_signout() -> None:
    service = GraphSessionService(None)
    assert service.connect().state is GraphConnectionState.NOT_CONFIGURED

    service.configure(GraphConfiguration(TENANT, CLIENT))
    assert service.connection.state is GraphConnectionState.DISCONNECTED
    assert service.sign_out().state is GraphConnectionState.DISCONNECTED


def test_tenant_change_clears_live_resolution_store() -> None:
    service = GraphSessionService(GraphConfiguration(TENANT, CLIENT))
    target = TargetIdentity(
        TargetType.USER,
        "user-1",
        "User",
        "user@example.test",
        "Entra_Users_Properties",
        Path("/reports/users.csv"),
        datetime(2026, 9, 24, 10, 0),
    )
    service.resolutions.put(
        LiveTargetResolution(
            target,
            ResolutionStatus.VERIFIED,
            TENANT,
            datetime(2026, 9, 24, 10, 0),
        )
    )

    service.configure(
        GraphConfiguration(
            "33333333-3333-4333-8333-333333333333",
            CLIENT,
        )
    )

    assert service.resolutions.snapshot() == ()
    assert service.resolver is None

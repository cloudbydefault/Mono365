from datetime import datetime

import pytest

from mono365.graph.auth import GraphAuthSession
from mono365.graph.capabilities import (
    GraphCapability,
    OPTIONAL_VALIDATION_CAPABILITIES,
    BASELINE_CAPABILITIES,
    capabilities_for_scopes,
    scope_for,
    scopes_for,
)
from mono365.graph.errors import GraphAuthError, GraphTenantMismatchError
from mono365.graph.models import GraphConfiguration


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
OTHER_TENANT = "33333333-3333-4333-8333-333333333333"


class FakeMsalApp:
    def __init__(
        self,
        interactive: dict[str, object],
        *,
        silent_tokens: dict[str, dict[str, object] | None] | None = None,
    ) -> None:
        self.interactive = interactive
        self.silent_tokens = silent_tokens or {}
        self.account = interactive.get("account") if isinstance(interactive.get("account"), dict) else {
            "home_account_id": "home-1",
            "username": "admin@example.test",
        }
        self.removed = False
        self.interactive_calls: list[dict[str, object]] = []
        self.silent_calls: list[list[str]] = []

    def get_accounts(self):
        return []

    def acquire_token_silent(self, scopes, account, **kwargs):
        self.silent_calls.append(list(scopes))
        if not scopes:
            return None
        return self.silent_tokens.get(scopes[0])

    def acquire_token_interactive(self, **kwargs):
        self.interactive_calls.append(kwargs)
        return self.interactive

    def remove_account(self, account):
        self.removed = True


class StrictMsalInteractiveApp(FakeMsalApp):
    """Rejects explicit redirect_uri like current MSAL Python."""

    def acquire_token_interactive(self, **kwargs):
        if "redirect_uri" in kwargs:
            raise TypeError(
                "msal.oauth2cli.oidc.Client.obtain_token_by_browser() got "
                "multiple values for keyword argument 'redirect_uri'"
            )
        return super().acquire_token_interactive(**kwargs)


def _result(*, tenant: str = TENANT, scopes: str = "User.Read"):
    return {
        "access_token": "SECRET_ACCESS_TOKEN",
        "scope": scopes,
        "id_token_claims": {
            "tid": tenant,
            "name": "Example Admin",
            "preferred_username": "admin@example.test",
            "oid": "operator-id",
        },
        "account": {
            "home_account_id": "home-1",
            "username": "admin@example.test",
        },
    }


def _auth(fake: FakeMsalApp) -> GraphAuthSession:
    return GraphAuthSession(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: fake,
        clock=lambda: datetime(2026, 9, 24, 10, 0),
    )


def test_graph_configuration_requires_valid_guids_and_tenant_authority() -> None:
    config = GraphConfiguration(TENANT.upper(), CLIENT)

    assert config.tenant_id == TENANT
    assert config.client_id == CLIENT
    assert config.authority == f"https://login.microsoftonline.com/{TENANT}"
    with pytest.raises(ValueError, match="tenant ID"):
        GraphConfiguration("common", CLIENT)
    with pytest.raises(ValueError, match="client ID"):
        GraphConfiguration(TENANT, "not-a-guid")


def test_interactive_sign_in_requests_only_user_read() -> None:
    fake = FakeMsalApp(_result())
    session = _auth(fake).connect()

    call = fake.interactive_calls[0]
    assert call["scopes"] == ["User.Read"]
    assert call["prompt"] == "select_account"
    assert "redirect_uri" not in call
    assert session.has(GraphCapability.SIGN_IN)
    assert not session.has(GraphCapability.USERS_READ)
    assert not hasattr(session, "access_token")
    assert "SECRET_ACCESS_TOKEN" not in repr(session)


def test_interactive_sign_in_compatible_with_msal_redirect_handling() -> None:
    fake = StrictMsalInteractiveApp(_result())
    session = _auth(fake).connect()

    assert fake.interactive_calls[0]["scopes"] == ["User.Read"]
    assert session.has(GraphCapability.SIGN_IN)


def test_baseline_sign_in_succeeds_when_optional_capabilities_unavailable() -> None:
    fake = FakeMsalApp(_result())
    auth = _auth(fake)

    session = auth.connect()
    granted = auth.probe_capabilities(OPTIONAL_VALIDATION_CAPABILITIES)

    assert session.has(GraphCapability.SIGN_IN)
    assert granted == BASELINE_CAPABILITIES
    assert len(fake.interactive_calls) == 1
    assert {tuple(call) for call in fake.silent_calls} == {
        ("User.Read.All",),
        ("Device.Read.All",),
        ("DeviceManagementManagedDevices.Read.All",),
        ("DeviceManagementServiceConfig.Read.All",),
    }


def test_optional_capability_silent_probe_success_and_unavailable() -> None:
    fake = FakeMsalApp(
        _result(),
        silent_tokens={
            "User.Read.All": {"access_token": "USER_TOKEN", "scope": "User.Read.All"},
            "Device.Read.All": {"access_token": "DEVICE_TOKEN", "scope": "Device.Read.All"},
        },
    )
    auth = _auth(fake)
    auth.connect()

    granted = auth.probe_capabilities(OPTIONAL_VALIDATION_CAPABILITIES)

    assert granted == frozenset(
        {
            GraphCapability.SIGN_IN,
            GraphCapability.USERS_READ,
            GraphCapability.ENTRA_DEVICES_READ,
        }
    )
    assert not granted & {
        GraphCapability.INTUNE_MANAGED_DEVICES_READ,
        GraphCapability.AUTOPILOT_DEVICES_READ,
    }
    assert len(fake.interactive_calls) == 1


def test_silent_access_token_without_id_token_claims_keeps_session() -> None:
    fake = FakeMsalApp(_result())
    auth = _auth(fake)
    auth.connect()
    fake.silent_tokens["User.Read"] = {"access_token": "SILENT_TOKEN", "scope": "User.Read"}

    token = auth.acquire_access_token(frozenset({GraphCapability.SIGN_IN}))

    assert token == "SILENT_TOKEN"
    assert auth.public_session is not None
    assert auth.public_session.tenant_id == TENANT
    assert "SILENT_TOKEN" not in repr(auth.public_session)


def test_silent_result_with_conflicting_tid_rejects() -> None:
    fake = FakeMsalApp(_result())
    auth = _auth(fake)
    auth.connect()
    fake.silent_tokens["User.Read"] = {
        "access_token": "SILENT_TOKEN",
        "scope": "User.Read",
        "id_token_claims": {"tid": OTHER_TENANT},
    }

    with pytest.raises(GraphTenantMismatchError, match="Wrong tenant"):
        auth.acquire_access_token(frozenset({GraphCapability.SIGN_IN}))

    assert auth.public_session is None


def test_tenant_mismatch_rejects_session() -> None:
    fake = FakeMsalApp(_result(tenant=OTHER_TENANT))
    auth = _auth(fake)

    with pytest.raises(GraphTenantMismatchError, match="Wrong tenant"):
        auth.connect()

    assert auth.public_session is None
    assert len(fake.interactive_calls) == 1


def test_failed_or_cancelled_sign_in_is_safe() -> None:
    fake = FakeMsalApp(
        {
            "error": "access_denied",
            "error_description": "User cancelled sign-in.",
        }
    )

    with pytest.raises(GraphAuthError, match="cancelled"):
        _auth(fake).connect()


def test_sign_out_clears_session_and_msal_account() -> None:
    fake = FakeMsalApp(_result())
    auth = _auth(fake)
    auth.connect()
    fake.get_accounts = lambda: [fake.account]

    auth.sign_out()

    assert auth.public_session is None
    assert fake.removed


def test_capability_registry_contains_only_read_scopes() -> None:
    from mono365.graph.capabilities import (
        OPTIONAL_ACTION_CAPABILITIES,
        OPTIONAL_ADVANCED_OFFBOARDING_CAPABILITIES,
        OPTIONAL_DELETE_USERS_CAPABILITIES,
        OPTIONAL_OFFBOARDING_CAPABILITIES,
        OPTIONAL_TEAMS_CAPABILITIES,
        OPTIONAL_TEAMS_CLEANUP_CAPABILITIES,
    )

    all_scopes = scopes_for(frozenset(GraphCapability))
    action_scopes = {scope_for(cap) for cap in OPTIONAL_ACTION_CAPABILITIES}
    offboarding_scopes = {scope_for(cap) for cap in OPTIONAL_OFFBOARDING_CAPABILITIES}
    advanced_scopes = {scope_for(cap) for cap in OPTIONAL_ADVANCED_OFFBOARDING_CAPABILITIES}
    delete_users_scopes = {scope_for(cap) for cap in OPTIONAL_DELETE_USERS_CAPABILITIES}
    teams_scopes = {
        scope_for(cap)
        for cap in OPTIONAL_TEAMS_CAPABILITIES | OPTIONAL_TEAMS_CLEANUP_CAPABILITIES
    }
    validation_scopes = tuple(
        scope
        for scope in all_scopes
        if scope not in action_scopes
        and scope not in offboarding_scopes
        and scope not in advanced_scopes
        and scope not in delete_users_scopes
        and scope not in teams_scopes
    )

    assert scope_for(GraphCapability.USERS_READ) == "User.Read.All"
    assert "Directory.Read.All" not in all_scopes
    assert all("ReadWrite" not in scope for scope in validation_scopes)
    assert capabilities_for_scopes("User.Read Device.Read.All") == frozenset(
        {GraphCapability.SIGN_IN, GraphCapability.ENTRA_DEVICES_READ}
    )

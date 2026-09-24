from datetime import datetime

import pytest

from mono365.graph.auth import GraphAuthSession
from mono365.graph.capabilities import (
    GraphCapability,
    capabilities_for_scopes,
    scope_for,
    scopes_for,
)
from mono365.graph.errors import GraphAuthError, GraphTenantMismatchError
from mono365.graph.models import GraphConfiguration


TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"


class FakeMsalApp:
    def __init__(self, result: dict[str, object], *, silent: dict[str, object] | None = None):
        self.result = result
        self.silent = silent
        self.account = {
            "home_account_id": "home-1",
            "username": "admin@example.test",
        }
        self.removed = False
        self.interactive_kwargs: dict[str, object] = {}

    def get_accounts(self):
        return [self.account] if self.silent is not None else []

    def acquire_token_silent(self, scopes, account, **kwargs):
        return self.silent

    def acquire_token_interactive(self, **kwargs):
        self.interactive_kwargs = kwargs
        return self.result

    def remove_account(self, account):
        self.removed = True


def _result(*, tenant: str = TENANT, scopes: str = "User.Read User.Read.All"):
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


def test_graph_configuration_requires_valid_guids_and_tenant_authority() -> None:
    config = GraphConfiguration(TENANT.upper(), CLIENT)

    assert config.tenant_id == TENANT
    assert config.client_id == CLIENT
    assert config.authority == f"https://login.microsoftonline.com/{TENANT}"
    with pytest.raises(ValueError, match="tenant ID"):
        GraphConfiguration("common", CLIENT)
    with pytest.raises(ValueError, match="client ID"):
        GraphConfiguration(TENANT, "not-a-guid")


def test_interactive_public_client_sign_in_and_session_redacts_token() -> None:
    fake = FakeMsalApp(_result())
    auth = GraphAuthSession(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: fake,
        clock=lambda: datetime(2026, 9, 24, 10, 0),
    )

    session = auth.connect(
        frozenset({GraphCapability.SIGN_IN, GraphCapability.USERS_READ})
    )

    assert session.tenant_id == TENANT
    assert session.username == "admin@example.test"
    assert session.has(GraphCapability.USERS_READ)
    assert not hasattr(session, "access_token")
    assert fake.interactive_kwargs["redirect_uri"] == "http://localhost"
    assert "SECRET_ACCESS_TOKEN" not in repr(session)


def test_tenant_mismatch_rejects_session() -> None:
    fake = FakeMsalApp(
        _result(tenant="33333333-3333-4333-8333-333333333333")
    )
    auth = GraphAuthSession(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: fake,
    )

    with pytest.raises(GraphTenantMismatchError, match="Wrong tenant"):
        auth.connect(frozenset({GraphCapability.SIGN_IN}))

    assert auth.public_session is None


def test_failed_or_cancelled_sign_in_is_safe() -> None:
    fake = FakeMsalApp(
        {
            "error": "access_denied",
            "error_description": "User cancelled sign-in.",
        }
    )
    auth = GraphAuthSession(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: fake,
    )

    with pytest.raises(GraphAuthError, match="cancelled"):
        auth.connect(frozenset({GraphCapability.SIGN_IN}))


def test_sign_out_clears_session_and_msal_account() -> None:
    result = _result()
    fake = FakeMsalApp(result, silent=result)
    auth = GraphAuthSession(
        GraphConfiguration(TENANT, CLIENT),
        app_factory=lambda *_args, **_kwargs: fake,
    )
    auth.connect(frozenset({GraphCapability.SIGN_IN}))

    auth.sign_out()

    assert auth.public_session is None
    assert fake.removed


def test_capability_registry_contains_only_read_scopes() -> None:
    all_scopes = scopes_for(frozenset(GraphCapability))

    assert scope_for(GraphCapability.USERS_READ) == "User.Read.All"
    assert "Directory.Read.All" not in all_scopes
    assert all("ReadWrite" not in scope for scope in all_scopes)
    assert capabilities_for_scopes("User.Read Device.Read.All") == frozenset(
        {GraphCapability.SIGN_IN, GraphCapability.ENTRA_DEVICES_READ}
    )

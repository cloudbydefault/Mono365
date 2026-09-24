"""MSAL public-client authentication with an in-memory session cache."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any, Protocol

from mono365.graph.capabilities import (
    GraphCapability,
    capabilities_for_scopes,
    scopes_for,
)
from mono365.graph.errors import (
    GraphAuthError,
    GraphNotConnectedError,
    GraphTenantMismatchError,
)
from mono365.graph.models import GraphConfiguration, GraphSession, OperatorIdentity


class PublicClientApplicationLike(Protocol):
    def get_accounts(self) -> list[dict[str, Any]]: ...
    def acquire_token_silent(
        self,
        scopes: list[str],
        account: dict[str, Any] | None,
        **kwargs: Any,
    ) -> dict[str, Any] | None: ...
    def acquire_token_interactive(self, **kwargs: Any) -> dict[str, Any]: ...
    def remove_account(self, account: dict[str, Any]) -> None: ...


AppFactory = Callable[..., PublicClientApplicationLike]


class GraphAuthSession:
    """Own MSAL and tokens privately; expose only non-secret session metadata."""

    def __init__(
        self,
        configuration: GraphConfiguration,
        *,
        app_factory: AppFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.configuration = configuration
        self._app_factory = app_factory or _default_app_factory
        self._clock = clock or datetime.now
        self._app: PublicClientApplicationLike | None = None
        self._account: dict[str, Any] | None = None
        self._access_token: str | None = None
        self._session: GraphSession | None = None

    @property
    def public_session(self) -> GraphSession | None:
        return self._session

    def connect(
        self,
        capabilities: frozenset[GraphCapability],
    ) -> GraphSession:
        app = self._application()
        requested_scopes = list(scopes_for(capabilities))
        accounts = app.get_accounts()
        account = accounts[0] if accounts else None
        result = (
            app.acquire_token_silent(requested_scopes, account)
            if account is not None
            else None
        )
        if not result or "access_token" not in result:
            result = app.acquire_token_interactive(
                scopes=requested_scopes,
                redirect_uri="http://localhost",
                prompt="select_account",
            )
        return self._accept_result(result)

    def acquire_access_token(
        self,
        capabilities: frozenset[GraphCapability],
        *,
        force_refresh: bool = False,
    ) -> str:
        if self._session is None or self._account is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        requested = list(scopes_for(capabilities))
        result = self._application().acquire_token_silent(
            requested,
            self._account,
            force_refresh=force_refresh,
        )
        if result and "access_token" in result:
            self._accept_result(result, preserve_account=True)
            assert self._access_token is not None
            return self._access_token
        if self._access_token is not None and not force_refresh:
            return self._access_token
        raise GraphNotConnectedError(
            "The Microsoft Graph session expired. Sign in again."
        )

    def sign_out(self) -> None:
        if self._app is not None:
            for account in self._app.get_accounts():
                self._app.remove_account(account)
        self._account = None
        self._access_token = None
        self._session = None

    def set_operator(self, operator: OperatorIdentity) -> GraphSession:
        if self._session is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        self._session = replace(self._session, operator=operator)
        return self._session

    def _application(self) -> PublicClientApplicationLike:
        if self._app is None:
            self._app = self._app_factory(
                self.configuration.client_id,
                authority=self.configuration.authority,
            )
        return self._app

    def _accept_result(
        self,
        result: dict[str, Any],
        *,
        preserve_account: bool = False,
    ) -> GraphSession:
        token = result.get("access_token")
        if not isinstance(token, str) or not token:
            safe_message = str(
                result.get("error_description")
                or result.get("error")
                or "Sign-in was cancelled or failed."
            )
            raise GraphAuthError(safe_message)

        claims = result.get("id_token_claims")
        if not isinstance(claims, dict):
            claims = {}
        tenant_id = str(claims.get("tid") or "").casefold()
        configured = self.configuration.tenant_id.casefold()
        if tenant_id != configured:
            self._access_token = None
            self._session = None
            raise GraphTenantMismatchError(
                "Wrong tenant: authenticated tenant does not match configuration."
            )

        account = result.get("account")
        if not isinstance(account, dict):
            accounts = self._application().get_accounts()
            account = accounts[0] if accounts else self._account
        if not preserve_account:
            self._account = account
        elif self._account is None:
            self._account = account

        capabilities = capabilities_for_scopes(result.get("scope"))
        if preserve_account and self._session is not None:
            capabilities = (
                capabilities | self._session.granted_capabilities
            )
        self._access_token = token
        self._session = GraphSession(
            tenant_id=self.configuration.tenant_id,
            account_name=_optional_text(claims.get("name")),
            username=_optional_text(
                claims.get("preferred_username")
                or (self._account or {}).get("username")
            ),
            home_account_id=_optional_text(
                (self._account or {}).get("home_account_id")
                or claims.get("oid")
            ),
            granted_capabilities=capabilities,
            connected_at=self._clock(),
        )
        return self._session


def _default_app_factory(*args: Any, **kwargs: Any) -> PublicClientApplicationLike:
    from msal import PublicClientApplication

    return PublicClientApplication(*args, **kwargs)


def _optional_text(value: object) -> str | None:
    return str(value) if value is not None and str(value).strip() else None

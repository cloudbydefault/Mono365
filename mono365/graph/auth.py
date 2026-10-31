"""MSAL public-client authentication with an in-memory session cache."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from typing import Any, Protocol

from mono365.graph.capabilities import (
    GraphCapability,
    BASELINE_CAPABILITIES,
    OPTIONAL_VALIDATION_CAPABILITIES,
    capabilities_for_scopes,
    scopes_for,
)
from mono365.graph.errors import (
    GraphAuthError,
    GraphNotConnectedError,
    GraphTenantMismatchError,
)
from mono365.graph.auth_mode import AuthProvider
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
        self._token_scopes: tuple[str, ...] | None = None
        self._session: GraphSession | None = None

    @property
    def public_session(self) -> GraphSession | None:
        return self._session

    def connect(self) -> GraphSession:
        app = self._application()
        requested_scopes = list(scopes_for(BASELINE_CAPABILITIES))
        accounts = app.get_accounts()
        account = accounts[0] if accounts else None
        result = (
            app.acquire_token_silent(requested_scopes, account)
            if account is not None
            else None
        )
        if not _has_tenant_evidence(result):
            result = app.acquire_token_interactive(
                scopes=requested_scopes,
                prompt="select_account",
            )
        return self._accept_result(result, establish_session=True)

    def probe_capabilities(
        self,
        capabilities: Iterable[GraphCapability] | None = None,
    ) -> frozenset[GraphCapability]:
        """Discover already-granted optional scopes without interactive consent."""

        if self._session is None or self._account is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        requested = frozenset(capabilities or OPTIONAL_VALIDATION_CAPABILITIES)
        granted = set(self._session.granted_capabilities)
        for capability in GraphCapability:
            if capability not in requested or capability is GraphCapability.SIGN_IN:
                continue
            result = self._application().acquire_token_silent(
                list(scopes_for(frozenset({capability}))),
                self._account,
            )
            if not _has_access_token(result):
                continue
            self._accept_result(result, establish_session=False)
            granted.add(capability)
        self._session = replace(
            self._session,
            granted_capabilities=frozenset(granted),
        )
        return self._session.granted_capabilities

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
        if _has_access_token(result):
            self._accept_result(result, establish_session=False)
            assert self._access_token is not None
            return self._access_token
        requested_scopes = tuple(requested)
        if (
            not force_refresh
            and self._access_token is not None
            and self._token_scopes == requested_scopes
        ):
            return self._access_token
        raise GraphNotConnectedError(
            "The Microsoft Graph session expired. Sign in again."
        )

    def request_capabilities_interactive(
        self,
        capabilities: Iterable[GraphCapability],
    ) -> GraphSession:
        """User-initiated consent for additional delegated permissions."""

        if self._session is None or self._account is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        requested = BASELINE_CAPABILITIES | frozenset(capabilities)
        result = self._application().acquire_token_interactive(
            scopes=list(scopes_for(requested)),
            account=self._account,
        )
        return self._accept_result(result, establish_session=False)

    def sign_out(self) -> None:
        if self._app is not None:
            for account in self._app.get_accounts():
                self._app.remove_account(account)
        self._account = None
        self._access_token = None
        self._token_scopes = None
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
        result: dict[str, Any] | None,
        *,
        establish_session: bool,
    ) -> GraphSession:
        if not _has_access_token(result):
            assert result is None or isinstance(result, dict)
            payload = result or {}
            safe_message = str(
                payload.get("error_description")
                or payload.get("error")
                or "Sign-in was cancelled or failed."
            )
            raise GraphAuthError(safe_message)
        assert result is not None
        token = str(result["access_token"])
        claims = result.get("id_token_claims")
        claims_dict = claims if isinstance(claims, dict) else {}
        self._reject_if_tenant_conflicts(
            claims_dict,
            require_tenant=establish_session,
        )

        account = result.get("account")
        if not isinstance(account, dict):
            accounts = self._application().get_accounts()
            account = accounts[0] if accounts else self._account
        if establish_session or self._account is None:
            self._account = account

        token_capabilities = capabilities_for_scopes(result.get("scope"))
        self._access_token = token
        self._token_scopes = tuple(scopes_for(token_capabilities or BASELINE_CAPABILITIES))
        if establish_session:
            self._session = GraphSession(
                tenant_id=self.configuration.tenant_id,
                account_name=_optional_text(claims_dict.get("name")),
                username=_optional_text(
                    claims_dict.get("preferred_username")
                    or (self._account or {}).get("username")
                ),
                home_account_id=_optional_text(
                    (self._account or {}).get("home_account_id")
                    or claims_dict.get("oid")
                ),
                granted_capabilities=token_capabilities or BASELINE_CAPABILITIES,
                connected_at=self._clock(),
                auth_provider=AuthProvider.DEPLOYMENT,
            )
        else:
            if self._session is None:
                raise GraphNotConnectedError("Not connected to Microsoft Graph.")
            self._session = replace(
                self._session,
                granted_capabilities=(
                    self._session.granted_capabilities | token_capabilities
                ),
            )
        return self._session

    def _reject_if_tenant_conflicts(
        self,
        claims: dict[str, Any],
        *,
        require_tenant: bool,
    ) -> None:
        configured = self.configuration.tenant_id.casefold()
        raw_tid = claims.get("tid")
        if raw_tid is None or str(raw_tid).strip() == "":
            if require_tenant:
                self._clear_secrets()
                raise GraphTenantMismatchError(
                    "Wrong tenant: authenticated tenant does not match configuration."
                )
            return
        if str(raw_tid).casefold() != configured:
            self._clear_secrets()
            raise GraphTenantMismatchError(
                "Wrong tenant: authenticated tenant does not match configuration."
            )

    def _clear_secrets(self) -> None:
        self._access_token = None
        self._token_scopes = None
        self._session = None


def _has_access_token(result: dict[str, Any] | None) -> bool:
    token = result.get("access_token") if isinstance(result, dict) else None
    return isinstance(token, str) and bool(token)


def _has_tenant_evidence(result: dict[str, Any] | None) -> bool:
    if not _has_access_token(result):
        return False
    assert result is not None
    claims = result.get("id_token_claims")
    if not isinstance(claims, dict):
        return False
    tid = claims.get("tid")
    return isinstance(tid, str) and bool(tid.strip())


def _default_app_factory(*args: Any, **kwargs: Any) -> PublicClientApplicationLike:
    from msal import PublicClientApplication

    return PublicClientApplication(*args, **kwargs)


def _optional_text(value: object) -> str | None:
    return str(value) if value is not None and str(value).strip() else None

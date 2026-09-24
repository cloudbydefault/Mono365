"""Azure Identity browser authentication for local development testing."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from typing import Any, Protocol

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import (
    GraphCapability,
    BASELINE_CAPABILITIES,
    OPTIONAL_VALIDATION_CAPABILITIES,
    scope_for,
)
from mono365.graph.errors import GraphAuthError, GraphNotConnectedError
from mono365.graph.models import GraphSession, OperatorIdentity


class AuthenticationRecordLike(Protocol):
    tenant_id: str
    username: str
    home_account_id: str
    client_id: str


class AccessTokenLike(Protocol):
    token: str


class InteractiveBrowserCredentialLike(Protocol):
    def authenticate(self, *, scopes: list[str]) -> AuthenticationRecordLike: ...
    def get_token(self, *scopes: str) -> AccessTokenLike: ...


CredentialFactory = Callable[[], InteractiveBrowserCredentialLike]


class DevelopmentAuthSession:
    """In-memory Azure Identity session for development-only Graph access."""

    def __init__(
        self,
        *,
        credential_factory: CredentialFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._credential_factory = credential_factory or _default_credential_factory
        self._clock = clock or datetime.now
        self._credential: InteractiveBrowserCredentialLike | None = None
        self._record: AuthenticationRecordLike | None = None
        self._access_token: str | None = None
        self._session: GraphSession | None = None

    @property
    def public_session(self) -> GraphSession | None:
        return self._session

    def connect(self) -> GraphSession:
        credential = self._credential_factory()
        self._credential = credential
        baseline_scope = _graph_scope(GraphCapability.SIGN_IN)
        try:
            record = credential.authenticate(scopes=[baseline_scope])
        except Exception as error:  # pragma: no cover - azure boundary
            raise GraphAuthError(f"Development sign-in failed: {error}") from error
        self._record = record
        token = credential.get_token(baseline_scope)
        self._access_token = token.token
        tenant_id = _canonical_tenant(record.tenant_id)
        self._session = GraphSession(
            tenant_id=tenant_id,
            account_name=None,
            username=_text(record.username),
            home_account_id=_text(record.home_account_id),
            granted_capabilities=BASELINE_CAPABILITIES,
            connected_at=self._clock(),
            auth_provider=AuthProvider.DEVELOPMENT,
        )
        return self._session

    def probe_capabilities(
        self,
        capabilities: Iterable[GraphCapability] | None = None,
    ) -> frozenset[GraphCapability]:
        if self._session is None or self._credential is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        granted = set(self._session.granted_capabilities)
        for capability in capabilities or OPTIONAL_VALIDATION_CAPABILITIES:
            if capability in granted or capability is GraphCapability.SIGN_IN:
                continue
            scope = _graph_scope(capability)
            try:
                token = self._credential.get_token(scope)
            except Exception:
                continue
            if token.token:
                self._access_token = token.token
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
        if self._session is None or self._credential is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        if not capabilities <= self._session.granted_capabilities:
            raise GraphNotConnectedError(
                "The app does not have permission for this Microsoft Graph request."
            )
        scope = _graph_scope(next(iter(capabilities)))
        if force_refresh or self._access_token is None:
            token = self._credential.get_token(scope)
            self._access_token = token.token
        assert self._access_token is not None
        return self._access_token

    def sign_out(self) -> None:
        self._credential = None
        self._record = None
        self._access_token = None
        self._session = None

    def set_operator(self, operator: OperatorIdentity) -> GraphSession:
        if self._session is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        self._session = replace(
            self._session,
            operator=operator,
            account_name=operator.display_name,
            username=operator.user_principal_name or self._session.username,
        )
        return self._session


def _default_credential_factory() -> InteractiveBrowserCredentialLike:
    from azure.identity import InteractiveBrowserCredential

    return InteractiveBrowserCredential()


def _graph_scope(capability: GraphCapability) -> str:
    return f"https://graph.microsoft.com/{scope_for(capability)}"


def _canonical_tenant(value: str) -> str:
    return str(value).strip()


def _text(value: object) -> str | None:
    return str(value) if value is not None and str(value).strip() else None

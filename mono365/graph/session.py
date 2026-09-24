"""High-level Graph connection, operator context, and resolver composition."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from mono365.graph.auth import AppFactory, GraphAuthSession
from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import (
    GraphCapability,
    OPTIONAL_VALIDATION_CAPABILITIES,
)
from mono365.graph.client import GraphClient, HttpSession
from mono365.graph.devices import GraphDevices
from mono365.graph.dev_auth import CredentialFactory, DevelopmentAuthSession
from mono365.graph.errors import GraphAuthError, GraphTenantMismatchError
from mono365.graph.models import (
    GraphConfiguration,
    GraphConnection,
    GraphConnectionState,
    GraphSession,
    OperatorIdentity,
)
from mono365.graph.resolver import LiveTargetResolver
from mono365.graph.store import LiveResolutionStore
from mono365.graph.users import GraphUsers


class GraphSessionService:
    """Own one Graph session for deployment MSAL or development Azure Identity."""

    def __init__(
        self,
        configuration: GraphConfiguration | None,
        *,
        app_factory: AppFactory | None = None,
        development_credential_factory: CredentialFactory | None = None,
        http: HttpSession | None = None,
        clock: Callable[[], datetime] | None = None,
        resolution_store: LiveResolutionStore | None = None,
    ) -> None:
        self._configuration = configuration
        self._app_factory = app_factory
        self._development_credential_factory = development_credential_factory
        self._http = http
        self._clock = clock or datetime.now
        self._generation = 0
        self._auth: GraphTokenProvider | None = None
        self._client: GraphClient | None = None
        self._resolver: LiveTargetResolver | None = None
        self.resolutions = resolution_store or LiveResolutionStore()
        self.connection = self._disconnected_connection()

    @property
    def configuration(self) -> GraphConfiguration | None:
        return self._configuration

    @property
    def auth_mode(self) -> GraphAuthMode:
        return (
            GraphAuthMode.DEPLOYMENT
            if self._configuration is not None
            else GraphAuthMode.DEVELOPMENT
        )

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def session(self) -> GraphSession | None:
        return self._auth.public_session if self._auth else None

    @property
    def resolver(self) -> LiveTargetResolver | None:
        return self._resolver

    def invalidate(self) -> int:
        self._generation += 1
        return self._generation

    def configure(self, configuration: GraphConfiguration | None) -> None:
        if configuration == self._configuration:
            return
        self.sign_out()
        self._configuration = configuration
        self.connection = self._disconnected_connection()

    def connect(self) -> GraphConnection:
        mode = self.auth_mode
        tenant_id = (
            self._configuration.tenant_id if self._configuration is not None else None
        )
        self.connection = GraphConnection(
            GraphConnectionState.CONNECTING,
            configured_tenant_id=tenant_id,
            auth_mode=mode,
        )
        self._auth = self._create_auth_session()
        self._client = GraphClient(self._auth, http=self._http)
        try:
            self._auth.connect()
            operator_payload = self._client.get(
                "/me",
                capability=GraphCapability.SIGN_IN,
                params={"$select": "id,displayName,userPrincipalName,mail"},
            )
            operator = _operator(operator_payload)
            self._auth.set_operator(operator)
            self._auth.probe_capabilities(OPTIONAL_VALIDATION_CAPABILITIES)
            session = self._auth.public_session
            if session is None:
                raise GraphAuthError("Not connected to Microsoft Graph.")
        except GraphTenantMismatchError as error:
            if self._auth is not None:
                self._auth.sign_out()
            self._auth = None
            self._client = None
            self._resolver = None
            self.resolutions.clear()
            self.connection = GraphConnection(
                GraphConnectionState.WRONG_TENANT,
                configured_tenant_id=tenant_id,
                safe_message=str(error),
                auth_mode=mode,
            )
            return self.connection
        except (GraphAuthError, RuntimeError, ValueError) as error:
            self.connection = GraphConnection(
                GraphConnectionState.ERROR,
                configured_tenant_id=tenant_id,
                safe_message=str(error),
                auth_mode=mode,
            )
            return self.connection

        missing = OPTIONAL_VALIDATION_CAPABILITIES - session.granted_capabilities
        state = (
            GraphConnectionState.PERMISSION_LIMITED
            if missing
            else GraphConnectionState.CONNECTED
        )
        self.resolutions.set_tenant(session.tenant_id)
        users = GraphUsers(self._client)
        devices = GraphDevices(self._client)
        self._resolver = LiveTargetResolver(
            users,
            devices,
            lambda: self.session,
            clock=self._clock,
        )
        self.connection = GraphConnection(
            state,
            configured_tenant_id=tenant_id,
            session=session,
            auth_mode=mode,
        )
        return self.connection

    def sign_out(self) -> GraphConnection:
        self.invalidate()
        if self._auth is not None:
            self._auth.sign_out()
        self._auth = None
        self._client = None
        self._resolver = None
        self.resolutions.clear()
        self.resolutions.set_tenant(None)
        self.connection = self._disconnected_connection()
        return self.connection

    def _create_auth_session(self) -> GraphTokenProvider:
        if self._configuration is not None:
            return GraphAuthSession(
                self._configuration,
                app_factory=self._app_factory,
                clock=self._clock,
            )
        return DevelopmentAuthSession(
            credential_factory=self._development_credential_factory,
            clock=self._clock,
        )

    def _disconnected_connection(self) -> GraphConnection:
        mode = self.auth_mode
        tenant_id = (
            self._configuration.tenant_id if self._configuration is not None else None
        )
        return GraphConnection(
            GraphConnectionState.DISCONNECTED,
            configured_tenant_id=tenant_id,
            auth_mode=mode,
        )


def _operator(payload: dict[str, object]) -> OperatorIdentity:
    object_id = payload.get("id")
    if not isinstance(object_id, str) or not object_id:
        raise ValueError("Graph /me response is missing id")
    return OperatorIdentity(
        object_id=object_id,
        display_name=_text(payload.get("displayName")),
        user_principal_name=_text(payload.get("userPrincipalName")),
        mail=_text(payload.get("mail")),
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None

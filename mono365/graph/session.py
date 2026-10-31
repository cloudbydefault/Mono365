"""High-level Graph connection, operator context, and resolver composition."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from mono365.graph.auth import AppFactory, GraphAuthSession
from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import (
    GraphCapability,
    OPTIONAL_ACTION_CAPABILITIES,
    OPTIONAL_ADVANCED_OFFBOARDING_CAPABILITIES,
    OPTIONAL_DELETE_USERS_CAPABILITIES,
    OPTIONAL_OFFBOARDING_CAPABILITIES,
    OPTIONAL_VALIDATION_CAPABILITIES,
)
from mono365.graph.client import GraphClient, HttpSession
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.devices import GraphDevices
from mono365.graph.errors import (
    GraphAuthError,
    GraphNotConnectedError,
    GraphTenantMismatchError,
)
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
from mono365.core.tls import safe_graph_sign_in_message_for_exception
from mono365.powershell.test_sign_in import PowerShellSignInRunner, session_from_sign_in_result

logger = logging.getLogger(__name__)

UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE = (
    "Microsoft sign-in failed unexpectedly. Check the application log."
)


class GraphSessionService:
    """Own one Graph session for deployment MSAL or PowerShell test sign-in."""

    def __init__(
        self,
        configuration: GraphConfiguration | None,
        *,
        app_factory: AppFactory | None = None,
        powershell_runner: PowerShellSignInRunner | None = None,
        http: HttpSession | None = None,
        clock: Callable[[], datetime] | None = None,
        resolution_store: LiveResolutionStore | None = None,
    ) -> None:
        self._configuration = configuration
        self._app_factory = app_factory
        self._powershell_runner = powershell_runner or PowerShellSignInRunner()
        self._http = http
        self._clock = clock or datetime.now
        self._generation = 0
        self._auth: GraphTokenProvider | None = None
        self._test_session: GraphSession | None = None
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
            else GraphAuthMode.POWERSHELL_TEST
        )

    @property
    def supports_live_validation(self) -> bool:
        return self.auth_mode is GraphAuthMode.DEPLOYMENT

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def session(self) -> GraphSession | None:
        if self._test_session is not None:
            return self._test_session
        return self._auth.public_session if self._auth else None

    @property
    def resolver(self) -> LiveTargetResolver | None:
        return self._resolver

    def graph_users(self) -> GraphUsers:
        if self._client is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        return GraphUsers(self._client)

    def graph_devices(self) -> GraphDevices:
        if self._client is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        return GraphDevices(self._client)

    def mutation_client(self) -> GraphMutationClient:
        if self._auth is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        return GraphMutationClient(self._auth, http=self._http)

    def graph_client(self) -> GraphClient:
        if self._client is None:
            raise GraphNotConnectedError("Not connected to Microsoft Graph.")
        return self._client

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
        if self.auth_mode is GraphAuthMode.POWERSHELL_TEST:
            return self._connect_powershell_test()
        return self._connect_deployment()

    def sign_out(self) -> GraphConnection:
        self.invalidate()
        if self._auth is not None:
            self._auth.sign_out()
        self._auth = None
        self._test_session = None
        self._client = None
        self._resolver = None
        self.resolutions.clear()
        self.resolutions.set_tenant(None)
        self.connection = self._disconnected_connection()
        return self.connection

    def _connect_powershell_test(self) -> GraphConnection:
        mode = GraphAuthMode.POWERSHELL_TEST
        self.connection = GraphConnection(
            GraphConnectionState.CONNECTING,
            auth_mode=mode,
        )
        self._auth = None
        self._client = None
        self._resolver = None
        prerequisite = self._powershell_runner.prerequisites_error()
        if prerequisite is not None:
            self.connection = GraphConnection(
                GraphConnectionState.ERROR,
                safe_message=prerequisite,
                auth_mode=mode,
            )
            return self.connection
        try:
            result = self._powershell_runner.sign_in()
            session = session_from_sign_in_result(result, clock=self._clock)
        except (GraphAuthError, RuntimeError, ValueError) as error:
            self.connection = GraphConnection(
                GraphConnectionState.ERROR,
                safe_message=str(error),
                auth_mode=mode,
            )
            return self.connection

        self._test_session = session
        self.connection = GraphConnection(
            GraphConnectionState.CONNECTED,
            session=session,
            auth_mode=mode,
        )
        return self.connection

    def _connect_deployment(self) -> GraphConnection:
        mode = GraphAuthMode.DEPLOYMENT
        tenant_id = (
            self._configuration.tenant_id if self._configuration is not None else None
        )
        self.connection = GraphConnection(
            GraphConnectionState.CONNECTING,
            configured_tenant_id=tenant_id,
            auth_mode=mode,
        )
        self._test_session = None
        self._auth = GraphAuthSession(
            self._configuration,
            app_factory=self._app_factory,
            clock=self._clock,
        )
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
            self._auth.probe_capabilities(OPTIONAL_ACTION_CAPABILITIES)
            self._auth.probe_capabilities(OPTIONAL_OFFBOARDING_CAPABILITIES)
            self._auth.probe_capabilities(OPTIONAL_ADVANCED_OFFBOARDING_CAPABILITIES)
            self._auth.probe_capabilities(OPTIONAL_DELETE_USERS_CAPABILITIES)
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
        except GraphAuthError as error:
            self.connection = GraphConnection(
                GraphConnectionState.ERROR,
                configured_tenant_id=tenant_id,
                safe_message=str(error),
                auth_mode=mode,
            )
            return self.connection
        except Exception as error:
            safe_message = safe_graph_sign_in_message_for_exception(error)
            if safe_message is None:
                logger.exception(
                    "Deployment Microsoft Graph sign-in failed unexpectedly"
                )
                safe_message = UNEXPECTED_DEPLOYMENT_SIGN_IN_MESSAGE
            else:
                logger.warning(
                    "Deployment Microsoft Graph sign-in TLS verification failed",
                    exc_info=True,
                )
            self.connection = GraphConnection(
                GraphConnectionState.ERROR,
                configured_tenant_id=tenant_id,
                safe_message=safe_message,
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

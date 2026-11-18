"""MSAL client-credentials token provider for Teams Chat Export."""

from __future__ import annotations

import logging
from typing import Any

from mono365.core.tls import configure_native_tls_trust
from mono365.teams.export.errors import TeamsExportAuthError

_logger = logging.getLogger(__name__)
logging.getLogger("msal").setLevel(logging.WARNING)

GRAPH_DEFAULT_SCOPE = "https://graph.microsoft.com/.default"
ACQUIRE_TIMEOUT_S = 60


class TeamsExportClientCredentialsProvider:
    """In-memory cached client credentials; never logs secrets or tokens."""

    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        app_factory: Any | None = None,
    ) -> None:
        self._tenant_id = tenant_id.strip()
        self._client_id = client_id.strip()
        self._client_secret = client_secret
        self._app_factory = app_factory
        self._application: Any | None = None
        self._cached_token: str | None = None

    def acquire_token(self, *, force_refresh: bool = False) -> str:
        if not force_refresh and self._cached_token:
            return self._cached_token
        configure_native_tls_trust()
        app = self._application_instance()
        result = app.acquire_token_for_client(
            scopes=[GRAPH_DEFAULT_SCOPE],
        )
        self._validate_result(result)
        token = result.get("access_token")
        if not isinstance(token, str) or not token:
            raise TeamsExportAuthError(
                "Client credentials authentication did not return an access token.",
                code="no_access_token",
            )
        self._cached_token = token
        return token

    def clear(self) -> None:
        self._cached_token = None
        self._client_secret = ""
        self._application = None

    def _application_instance(self) -> Any:
        if self._application is not None:
            return self._application
        factory = self._app_factory or _default_confidential_factory
        authority = f"https://login.microsoftonline.com/{self._tenant_id}"
        self._application = factory(
            client_id=self._client_id,
            client_credential=self._client_secret,
            authority=authority,
        )
        return self._application

    def _validate_result(self, result: dict[str, Any] | None) -> None:
        if not isinstance(result, dict):
            raise TeamsExportAuthError(
                "Authentication library returned an invalid response.",
                code="invalid_auth_response",
            )
        if "access_token" in result and result.get("access_token"):
            return
        error = result.get("error")
        description = result.get("error_description")
        if isinstance(error, str) and error.lower() == "invalid_client":
            raise TeamsExportAuthError(
                "Client secret is invalid or expired.",
                code="invalid_client_secret",
            )
        message = "Client credentials authentication failed."
        if isinstance(description, str) and description.strip():
            safe = _sanitize_auth_description(description)
            message = f"{message} {safe}"
        raise TeamsExportAuthError(message, code="authentication_failed")


def _default_confidential_factory(**kwargs: Any) -> Any:
    from msal import ConfidentialClientApplication

    return ConfidentialClientApplication(**kwargs)


def _sanitize_auth_description(description: str) -> str:
    lowered = description.casefold()
    if "secret" in lowered or "password" in lowered or "credential" in lowered:
        return "Check the application client secret."
    return "See Entra sign-in logs for details."
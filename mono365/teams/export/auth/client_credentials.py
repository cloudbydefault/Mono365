"""MSAL client-credentials token provider for Teams Chat Export."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable
from uuid import UUID

import requests

from mono365.core.tls import configure_native_tls_trust
from mono365.teams.export.errors import TeamsExportAuthError

_logger = logging.getLogger(__name__)

GRAPH_DEFAULT_SCOPE = "https://graph.microsoft.com/.default"
ACQUIRE_TIMEOUT_S = 60


@dataclass(frozen=True, slots=True)
class TeamsExportProviderIdentity:
    tenant_id: str
    client_id: str


AppFactory = Callable[..., Any]


class TimeoutRequestsSession(requests.Session):
    """Requests session that applies a default timeout to every call."""

    def __init__(self, timeout_s: float) -> None:
        super().__init__()
        self._default_timeout = timeout_s

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        if "timeout" not in kwargs:
            kwargs["timeout"] = self._default_timeout
        return super().request(method, url, **kwargs)


class TeamsExportClientCredentialsProvider:
    """MSAL client credentials with in-process token cache; never logs secrets."""

    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        app_factory: AppFactory | None = None,
        acquire_timeout_s: float = ACQUIRE_TIMEOUT_S,
    ) -> None:
        self._tenant_id = _require_guid(tenant_id, "tenant")
        self._client_id = _require_guid(client_id, "client")
        self._client_secret = client_secret
        self._app_factory = app_factory
        self._acquire_timeout_s = acquire_timeout_s
        self._application: Any | None = None
        self._http_client: TimeoutRequestsSession | None = None
        self._disposed = False
        _disable_msal_pii_logging()

    @property
    def identity(self) -> TeamsExportProviderIdentity:
        self._assert_active()
        return TeamsExportProviderIdentity(
            tenant_id=self._tenant_id,
            client_id=self._client_id,
        )

    @property
    def disposed(self) -> bool:
        return self._disposed

    def acquire_token(self, *, force_refresh: bool = False) -> str:
        self._assert_active()
        configure_native_tls_trust()
        _disable_msal_pii_logging()
        app = self._application_instance()
        if force_refresh:
            self._force_clear_client_tokens(app)
        try:
            result = app.acquire_token_for_client(scopes=[GRAPH_DEFAULT_SCOPE])
        except Exception as error:
            raise TeamsExportAuthError(
                _sanitize_exception_message(error),
                code="authentication_failed",
            ) from error
        self._validate_result(result)
        token = result.get("access_token")
        if not isinstance(token, str) or not token:
            raise TeamsExportAuthError(
                "Client credentials authentication did not return an access token.",
                code="no_access_token",
            )
        return token

    def clear(self) -> None:
        if self._disposed:
            return
        self._client_secret = ""
        self._clear_msal_cache()
        self._application = None
        if self._http_client is not None:
            try:
                self._http_client.close()
            except Exception:
                pass
        self._http_client = None
        self._disposed = True

    def _application_instance(self) -> Any:
        if self._disposed:
            raise TeamsExportAuthError(
                "Token provider is no longer active.",
                code="provider_disposed",
            )
        if self._application is not None:
            return self._application
        factory = self._app_factory or _default_confidential_factory
        authority = f"https://login.microsoftonline.com/{self._tenant_id}"
        self._http_client = TimeoutRequestsSession(self._acquire_timeout_s)
        self._application = factory(
            client_id=self._client_id,
            client_credential=self._client_secret,
            authority=authority,
            http_client=self._http_client,
            enable_pii_log=False,
        )
        return self._application

    def _force_clear_client_tokens(self, app: Any) -> None:
        remover = getattr(app, "remove_tokens_for_client", None)
        if not callable(remover):
            raise TeamsExportAuthError(
                "Token cache cannot be cleared for forced refresh.",
                code="token_refresh_failed",
            )
        try:
            remover()
        except TypeError:
            try:
                remover(self._client_id)
            except Exception as error:
                raise TeamsExportAuthError(
                    "Token cache could not be cleared for forced refresh.",
                    code="token_refresh_failed",
                ) from error
        except Exception as error:
            raise TeamsExportAuthError(
                "Token cache could not be cleared for forced refresh.",
                code="token_refresh_failed",
            ) from error

    def _clear_msal_cache(self) -> None:
        app = self._application
        if app is None:
            return
        cache = getattr(app, "token_cache", None)
        if cache is not None and hasattr(cache, "clear"):
            try:
                cache.clear()
            except Exception:
                pass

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

    def _assert_active(self) -> None:
        if self._disposed:
            raise TeamsExportAuthError(
                "Token provider is no longer active.",
                code="provider_disposed",
            )


def _default_confidential_factory(**kwargs: Any) -> Any:
    from msal import ConfidentialClientApplication

    _disable_msal_pii_logging()
    kwargs.setdefault("enable_pii_log", False)
    return ConfidentialClientApplication(**kwargs)


def _disable_msal_pii_logging() -> None:
    logging.getLogger("msal").setLevel(logging.WARNING)
    try:
        import msal

        if hasattr(msal, "enable_pii_log"):
            msal.enable_pii_log(False)
    except Exception:
        pass


def _require_guid(value: str, label: str) -> str:
    try:
        return str(UUID(value.strip()))
    except (ValueError, AttributeError) as error:
        raise TeamsExportAuthError(
            f"Teams Export {label} ID must be a GUID.",
            code="invalid_identity",
        ) from error


def _sanitize_auth_description(description: str) -> str:
    lowered = description.casefold()
    if "secret" in lowered or "password" in lowered or "credential" in lowered:
        return "Check the application client secret."
    return "See Entra sign-in logs for details."


def _sanitize_exception_message(error: Exception) -> str:
    text = str(error).strip()
    if not text:
        return "Client credentials authentication failed."
    lowered = text.casefold()
    if any(word in lowered for word in ("secret", "password", "credential", "token")):
        return "Client credentials authentication failed. Check the application secret."
    return "Client credentials authentication failed."
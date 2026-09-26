"""Read-only Microsoft Graph REST client with bounded retries."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import requests

from mono365.graph.auth_provider import GraphTokenProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphAuthenticationExpiredError,
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)


GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
_RETRY_STATUSES = {429, 502, 503, 504}


class HttpSession(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...


class GraphClient:
    """Expose GET only; mutation methods intentionally do not exist."""

    def __init__(
        self,
        auth: GraphTokenProvider,
        *,
        http: HttpSession | None = None,
        timeout: tuple[float, float] = (5.0, 30.0),
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._auth = auth
        self._http = http or requests.Session()
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep = sleep
        self._logger = logging.getLogger(__name__)

    def get(
        self,
        path: str,
        *,
        capability: GraphCapability,
        params: Mapping[str, str] | None = None,
        consistency_level_eventual: bool = False,
    ) -> dict[str, Any]:
        safe_path = "/" + path.lstrip("/")
        token = self._auth.acquire_access_token(frozenset({capability}))
        refreshed = False
        retries = 0

        while True:
            started = time.monotonic()
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if consistency_level_eventual:
                headers["ConsistencyLevel"] = "eventual"
            try:
                response = self._http.get(
                    f"{GRAPH_BASE_URL}{safe_path}",
                    headers=headers,
                    params=dict(params or {}),
                    timeout=self._timeout,
                )
            except requests.RequestException as error:
                raise GraphNetworkError(
                    GraphErrorDetails(
                        status=None,
                        code="network_error",
                        message=f"Microsoft Graph could not be reached: {type(error).__name__}",
                        retries=retries,
                    )
                ) from error

            duration_ms = int((time.monotonic() - started) * 1000)
            self._logger.info(
                "Graph GET %s status=%s duration_ms=%s retry=%s request_id=%s",
                _safe_log_path(safe_path),
                response.status_code,
                duration_ms,
                retries,
                response.headers.get("request-id"),
            )

            if 200 <= response.status_code < 300:
                try:
                    payload = response.json()
                except ValueError as error:
                    raise GraphRequestError(
                        GraphErrorDetails(
                            status=response.status_code,
                            code="invalid_json",
                            message="Microsoft Graph returned invalid JSON.",
                            request_id=response.headers.get("request-id"),
                            retries=retries,
                        )
                    ) from error
                if not isinstance(payload, dict):
                    raise GraphRequestError(
                        GraphErrorDetails(
                            status=response.status_code,
                            code="invalid_response",
                            message="Microsoft Graph returned an unexpected response.",
                            retries=retries,
                        )
                    )
                return payload

            if response.status_code == 401 and not refreshed:
                token = self._auth.acquire_access_token(
                    frozenset({capability}),
                    force_refresh=True,
                )
                refreshed = True
                continue

            retry_after = _retry_after(response.headers.get("Retry-After"))
            if response.status_code in _RETRY_STATUSES and retries < self._max_retries:
                retries += 1
                self._sleep(retry_after if retry_after is not None else float(retries))
                continue

            details = _error_details(response, retries, retry_after, token)
            if response.status_code == 403:
                raise GraphPermissionError(details)
            if response.status_code == 404:
                raise GraphNotFoundError(details)
            if response.status_code == 401:
                raise GraphAuthenticationExpiredError(details)
            raise GraphRequestError(details)


def _error_details(
    response: Any,
    retries: int,
    retry_after: float | None,
    access_token: str,
) -> GraphErrorDetails:
    code = "http_error"
    message = f"Microsoft Graph returned HTTP {response.status_code}."
    request_id = response.headers.get("request-id")
    client_request_id = response.headers.get("client-request-id")
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        code = str(error.get("code") or code)
        message = _safe_message(str(error.get("message") or message), access_token)
        inner = error.get("innerError") or error.get("innererror")
        if isinstance(inner, dict):
            request_id = str(inner.get("request-id") or request_id or "") or None
            client_request_id = (
                str(inner.get("client-request-id") or client_request_id or "") or None
            )
    return GraphErrorDetails(
        status=response.status_code,
        code=code,
        message=message,
        request_id=request_id,
        client_request_id=client_request_id,
        retry_after=retry_after,
        retries=retries,
    )


def _safe_message(message: str, access_token: str) -> str:
    redacted = message.replace(access_token, "[REDACTED]") if access_token else message
    return re.sub(
        r"(?i)\bbearer\s+\S+",
        "Bearer [REDACTED]",
        redacted,
    )


def _retry_after(value: object) -> float | None:
    try:
        return max(0.0, float(value)) if value is not None else None
    except (TypeError, ValueError):
        return None


def _safe_log_path(path: str) -> str:
    parts = path.strip("/").split("/")
    if len(parts) == 2 and parts[0] in {"users"}:
        return f"/{parts[0]}/{{identifier}}"
    if len(parts) == 3 and parts[:2] == ["deviceManagement", "managedDevices"]:
        return "/deviceManagement/managedDevices/{identifier}"
    if (
        len(parts) == 3
        and parts[:2]
        == ["deviceManagement", "windowsAutopilotDeviceIdentities"]
    ):
        return "/deviceManagement/windowsAutopilotDeviceIdentities/{identifier}"
    return path

"""Read-only polling for authentication long-running operations."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GRAPH_BASE_URL, GraphClient
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError

_PASSWORD_RESET_METHOD_ID = "28c10230-6103-485e-b985-444c60001490"
_GRAPH_HOSTS = frozenset({"graph.microsoft.com", "graph.microsoft.us"})


class AuthOperationStatus(str, Enum):
    NOT_STARTED = "notStarted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class AuthOperationPollResult:
    status: AuthOperationStatus
    safe_error: str | None = None


def validate_operation_location(location: str) -> str:
    parsed = urlparse(location.strip())
    if parsed.scheme != "https":
        raise ValueError("Operation location must use HTTPS.")
    if parsed.netloc.casefold() not in _GRAPH_HOSTS:
        raise ValueError("Operation location host is not trusted.")
    path = parsed.path or ""
    if not path.startswith("/v1.0/"):
        raise ValueError("Operation location path is not a supported Graph API path.")
    return path


def relative_graph_path(location: str) -> str:
    path = validate_operation_location(location)
    prefix = "/v1.0"
    if path.startswith(prefix):
        return path[len(prefix) :] or "/"
    return path


class GraphAuthOperations:
    def __init__(
        self,
        client: GraphClient,
        *,
        sleep: Callable[[float], None] = time.sleep,
        max_wait_seconds: float = 75.0,
    ) -> None:
        self._client = client
        self._sleep = sleep
        self._max_wait = max_wait_seconds

    def poll_until_terminal(self, location: str) -> AuthOperationPollResult:
        path = relative_graph_path(location)
        deadline = time.monotonic() + self._max_wait
        retry_after = 0.0
        while time.monotonic() < deadline:
            if retry_after > 0:
                self._sleep(min(retry_after, max(0.0, deadline - time.monotonic())))
            try:
                payload = self._client.get(
                    path,
                    capability=GraphCapability.USER_RESET_PASSWORD,
                )
            except GraphPermissionError as error:
                return AuthOperationPollResult(
                    AuthOperationStatus.FAILED,
                    error.details.message,
                )
            except GraphNetworkError:
                return AuthOperationPollResult(
                    AuthOperationStatus.UNKNOWN,
                    "Password reset status could not be verified.",
                )
            except GraphRequestError as error:
                return AuthOperationPollResult(
                    AuthOperationStatus.FAILED,
                    error.details.message,
                )
            status = _parse_status(payload)
            if status in {AuthOperationStatus.SUCCEEDED, AuthOperationStatus.FAILED}:
                if status is AuthOperationStatus.FAILED:
                    return AuthOperationPollResult(
                        status,
                        _safe_failure_message(payload),
                    )
                return AuthOperationPollResult(status, None)
            retry_after = 2.0
        return AuthOperationPollResult(
            AuthOperationStatus.RUNNING,
            "Password reset was accepted and is still processing.",
        )


def password_reset_path(object_id: str) -> str:
    from urllib.parse import quote

    escaped = quote(object_id, safe="")
    return (
        f"/users/{escaped}/authentication/methods/"
        f"{_PASSWORD_RESET_METHOD_ID}/resetPassword"
    )


def tap_create_path(object_id: str) -> str:
    from urllib.parse import quote

    escaped = quote(object_id, safe="")
    return f"/users/{escaped}/authentication/temporaryAccessPassMethods"


def _parse_status(payload: object) -> AuthOperationStatus:
    if not isinstance(payload, dict):
        return AuthOperationStatus.UNKNOWN
    raw = payload.get("status")
    if not isinstance(raw, str):
        return AuthOperationStatus.UNKNOWN
    normalized = raw.casefold()
    for item in AuthOperationStatus:
        if item.value.casefold() == normalized:
            return item
    return AuthOperationStatus.UNKNOWN


def _safe_failure_message(payload: dict[str, object]) -> str:
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            return message
    return "Password reset failed."

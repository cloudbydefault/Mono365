"""Read-only polling for authentication long-running operations."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GRAPH_BASE_URL, GraphClient
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError

_PASSWORD_RESET_METHOD_ID = "28c10230-6103-485e-b985-444c60001490"
_PASSWORD_RESET_OPERATION_PATH = re.compile(
    r"^/v1\.0/users/(?P<user>[^/]+)/authentication/operations/(?P<operation>[^/]+)$",
    re.IGNORECASE,
)
_DEFAULT_POLL_INTERVAL_SECONDS = 2.0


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


def allowed_password_reset_operation_hosts() -> frozenset[str]:
    host = urlparse(GRAPH_BASE_URL).netloc
    if not host:
        return frozenset({"graph.microsoft.com"})
    return frozenset({host.casefold()})


def relative_password_reset_operation_path(
    location: str,
    *,
    expected_user_object_id: str,
) -> str:
    """Validate a password-reset LRO Location URL and return a relative Graph path."""
    parsed = urlparse(location.strip())
    if parsed.scheme != "https":
        raise ValueError("Operation location must use HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("Operation location must not include userinfo.")
    if parsed.fragment:
        raise ValueError("Operation location must not include a fragment.")
    if parsed.port not in (None, 443):
        raise ValueError("Operation location must use the default HTTPS port.")
    host = parsed.netloc.casefold()
    if host not in allowed_password_reset_operation_hosts():
        raise ValueError("Operation location host is not trusted.")
    path = parsed.path or ""
    match = _PASSWORD_RESET_OPERATION_PATH.match(path)
    if match is None:
        raise ValueError("Operation location is not a password-reset operation URL.")
    user_segment = match.group("user")
    if user_segment.casefold() != expected_user_object_id.casefold():
        raise ValueError("Operation location user does not match the action target.")
    operation_id = match.group("operation")
    relative = (
        f"/users/{user_segment}/authentication/operations/{operation_id}"
    )
    if parsed.query:
        relative = f"{relative}?{parsed.query}"
    return relative


def validate_operation_location(location: str) -> str:
    """Backward-compatible validator; prefer relative_password_reset_operation_path."""
    parsed = urlparse(location.strip())
    if parsed.scheme != "https":
        raise ValueError("Operation location must use HTTPS.")
    if parsed.netloc.casefold() not in allowed_password_reset_operation_hosts():
        raise ValueError("Operation location host is not trusted.")
    path = parsed.path or ""
    if not path.startswith("/v1.0/"):
        raise ValueError("Operation location path is not a supported Graph API path.")
    if parsed.query:
        return f"{path}?{parsed.query}"
    return path


def relative_graph_path(location: str, *, expected_user_object_id: str) -> str:
    return relative_password_reset_operation_path(
        location,
        expected_user_object_id=expected_user_object_id,
    )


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

    def poll_until_terminal(
        self,
        location: str,
        *,
        expected_user_object_id: str,
        initial_retry_after: float | None = None,
    ) -> AuthOperationPollResult:
        path = relative_graph_path(
            location,
            expected_user_object_id=expected_user_object_id,
        )
        deadline = time.monotonic() + self._max_wait
        retry_after = max(0.0, initial_retry_after or 0.0)
        while time.monotonic() < deadline:
            if retry_after > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._sleep(min(retry_after, remaining))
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
            retry_after = _DEFAULT_POLL_INTERVAL_SECONDS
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

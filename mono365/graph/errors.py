"""Safe typed failures from authentication and Graph REST."""

from __future__ import annotations

from dataclasses import dataclass


class GraphAuthError(RuntimeError):
    pass


class GraphTenantMismatchError(GraphAuthError):
    pass


class GraphNotConnectedError(GraphAuthError):
    pass


@dataclass(frozen=True, slots=True)
class GraphErrorDetails:
    status: int | None
    code: str
    message: str
    request_id: str | None = None
    client_request_id: str | None = None
    retry_after: float | None = None
    retries: int = 0


class GraphRequestError(RuntimeError):
    def __init__(self, details: GraphErrorDetails) -> None:
        self.details = details
        super().__init__(
            f"Microsoft Graph request failed"
            f"{f' ({details.status})' if details.status is not None else ''}: "
            f"{details.code}: {details.message}"
        )


class GraphNotFoundError(GraphRequestError):
    pass


class GraphPermissionError(GraphRequestError):
    pass


class GraphAuthenticationExpiredError(GraphRequestError):
    pass


class GraphNetworkError(GraphRequestError):
    pass

import logging

import pytest
import requests

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)


class FakeAuth:
    def __init__(self) -> None:
        self.calls: list[bool] = []

    def acquire_access_token(self, _capabilities, *, force_refresh=False):
        self.calls.append(force_refresh)
        return "SUPER_SECRET_TOKEN"


class FakeResponse:
    def __init__(self, status: int, payload: object, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_successful_get_injects_bearer_and_returns_json() -> None:
    http = FakeHttp([FakeResponse(200, {"id": "1"})])
    client = GraphClient(FakeAuth(), http=http)

    payload = client.get("/me", capability=GraphCapability.SIGN_IN)

    assert payload == {"id": "1"}
    assert http.calls[0][1]["headers"]["Authorization"] == "Bearer SUPER_SECRET_TOKEN"
    assert http.calls[0][1]["headers"]["Accept"] == "application/json"


def test_log_path_redacts_user_identifier(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    GraphClient(
        FakeAuth(),
        http=FakeHttp([FakeResponse(200, {"id": "1"})]),
    ).get(
        "/users/admin@example.test",
        capability=GraphCapability.USERS_READ,
    )

    assert "admin@example.test" not in caplog.text
    assert "/users/{identifier}" in caplog.text


@pytest.mark.parametrize(
    ("status", "expected"),
    ((404, GraphNotFoundError), (403, GraphPermissionError)),
)
def test_non_retryable_errors_are_typed(status: int, expected: type[Exception]) -> None:
    response = FakeResponse(
        status,
        {"error": {"code": "Request_Error", "message": "Safe message"}},
        {"request-id": "request-1"},
    )

    with pytest.raises(expected) as caught:
        GraphClient(FakeAuth(), http=FakeHttp([response])).get(
            "/users/missing",
            capability=GraphCapability.USERS_READ,
        )

    assert caught.value.details.request_id == "request-1"
    assert caught.value.details.message == "Safe message"


def test_429_respects_retry_after_and_is_bounded() -> None:
    sleeps: list[float] = []
    http = FakeHttp(
        [
            FakeResponse(429, {"error": {"code": "TooManyRequests"}}, {"Retry-After": "2"}),
            FakeResponse(429, {"error": {"code": "TooManyRequests"}}, {"Retry-After": "3"}),
            FakeResponse(429, {"error": {"code": "TooManyRequests"}}, {"Retry-After": "4"}),
        ]
    )

    with pytest.raises(GraphRequestError) as caught:
        GraphClient(
            FakeAuth(),
            http=http,
            max_retries=2,
            sleep=sleeps.append,
        ).get("/users", capability=GraphCapability.USERS_READ)

    assert sleeps == [2.0, 3.0]
    assert len(http.calls) == 3
    assert caught.value.details.retries == 2


def test_503_retries_then_succeeds() -> None:
    http = FakeHttp(
        [
            FakeResponse(503, {"error": {"code": "Unavailable"}}),
            FakeResponse(200, {"value": []}),
        ]
    )

    result = GraphClient(
        FakeAuth(),
        http=http,
        sleep=lambda _seconds: None,
    ).get("/devices", capability=GraphCapability.ENTRA_DEVICES_READ)

    assert result == {"value": []}
    assert len(http.calls) == 2


def test_401_allows_one_forced_token_refresh() -> None:
    auth = FakeAuth()
    http = FakeHttp(
        [
            FakeResponse(401, {"error": {"code": "InvalidAuthenticationToken"}}),
            FakeResponse(200, {"id": "1"}),
        ]
    )

    GraphClient(auth, http=http).get("/me", capability=GraphCapability.SIGN_IN)

    assert auth.calls == [False, True]


def test_network_error_is_typed_and_token_not_leaked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    client = GraphClient(
        FakeAuth(),
        http=FakeHttp([requests.Timeout("SUPER_SECRET_TOKEN")]),
    )

    with pytest.raises(GraphNetworkError) as caught:
        client.get("/me", capability=GraphCapability.SIGN_IN)

    assert "SUPER_SECRET_TOKEN" not in str(caught.value)
    assert "SUPER_SECRET_TOKEN" not in caplog.text


def test_graph_error_message_redacts_access_token() -> None:
    response = FakeResponse(
        400,
        {
            "error": {
                "code": "BadRequest",
                "message": "Rejected Bearer SUPER_SECRET_TOKEN",
            }
        },
    )

    with pytest.raises(GraphRequestError) as caught:
        GraphClient(FakeAuth(), http=FakeHttp([response])).get(
            "/users",
            capability=GraphCapability.USERS_READ,
        )

    assert "SUPER_SECRET_TOKEN" not in str(caught.value)
    assert "[REDACTED]" in str(caught.value)


def test_client_exposes_no_mutation_methods() -> None:
    client = GraphClient(FakeAuth(), http=FakeHttp([]))

    assert not hasattr(client, "post")
    assert not hasattr(client, "patch")
    assert not hasattr(client, "delete")

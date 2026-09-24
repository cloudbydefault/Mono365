import pytest

from mono365.actions.resolution import resolve_manual_users
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveUser


class FakeUsers:
    def __init__(self) -> None:
        self.upn_error: Exception | None = None
        self.upn_matches: tuple[LiveUser, ...] = ()

    def get(self, identifier: str) -> LiveUser:
        raise GraphNotFoundError(GraphErrorDetails(404, "not_found", "missing"))

    def find_by_upn(self, upn: str) -> tuple[LiveUser, ...]:
        if self.upn_error is not None:
            raise self.upn_error
        return self.upn_matches


def _user() -> LiveUser:
    return LiveUser(
        id="11111111-1111-4111-8111-111111111111",
        display_name="User",
        user_principal_name="user@example.test",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def test_upn_resolution_success() -> None:
    users = FakeUsers()
    users.upn_matches = (_user(),)
    targets = resolve_manual_users(("user@example.test",), users)
    assert targets[0].object_id is not None


def test_upn_not_found() -> None:
    users = FakeUsers()
    targets = resolve_manual_users(("missing@example.test",), users)
    assert targets[0].resolution_error == "User was not found in the tenant."


def test_upn_permission_denied() -> None:
    users = FakeUsers()
    users.upn_error = GraphPermissionError(
        GraphErrorDetails(403, "denied", "Insufficient privileges")
    )
    targets = resolve_manual_users(("user@example.test",), users)
    assert "permission" in targets[0].resolution_error.casefold()


def test_upn_network_error() -> None:
    users = FakeUsers()
    users.upn_error = GraphNetworkError(
        GraphErrorDetails(None, "network_error", "unreachable")
    )
    targets = resolve_manual_users(("user@example.test",), users)
    assert "unreachable" in targets[0].resolution_error.casefold()


def test_upn_graph_request_error() -> None:
    users = FakeUsers()
    users.upn_error = GraphRequestError(
        GraphErrorDetails(500, "server_error", "Graph failed")
    )
    targets = resolve_manual_users(("user@example.test",), users)
    assert targets[0].resolution_error == "Graph failed"

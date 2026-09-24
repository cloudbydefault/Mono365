import pytest

from mono365.actions.resolution import parse_identifier_lines, resolve_manual_users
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
        self.get_result: LiveUser | None = None
        self.get_error: Exception | None = None
        self.mail_matches: tuple[LiveUser, ...] = ()
        self.mail_error: Exception | None = None
        self.get_calls: list[str] = []
        self.mail_calls: list[str] = []

    def get(self, identifier: str) -> LiveUser:
        self.get_calls.append(identifier)
        if self.get_error is not None:
            raise self.get_error
        if self.get_result is not None:
            return self.get_result
        raise GraphNotFoundError(GraphErrorDetails(404, "not_found", "missing"))

    def find_by_upn(self, upn: str) -> tuple[LiveUser, ...]:
        if self.upn_error is not None:
            raise self.upn_error
        return self.upn_matches

    def find_by_mail(self, mail: str) -> tuple[LiveUser, ...]:
        self.mail_calls.append(mail)
        if self.mail_error is not None:
            raise self.mail_error
        return self.mail_matches


def _user(
    *,
    upn: str = "user@example.test",
    mail: str | None = None,
) -> LiveUser:
    return LiveUser(
        id="11111111-1111-4111-8111-111111111111",
        display_name="User",
        user_principal_name=upn,
        mail=mail,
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


def test_direct_get_fallback_when_upn_filter_misses() -> None:
    users = FakeUsers()
    live = _user(upn="alias@example.test")
    users.get_result = live
    targets = resolve_manual_users(("alias@example.test",), users)
    assert targets[0].object_id == live.id
    assert users.get_calls == ["alias@example.test"]


def test_primary_mail_fallback_when_upn_differs() -> None:
    users = FakeUsers()
    live = _user(upn="user@example.test", mail="mailbox@example.test")
    users.mail_matches = (live,)
    targets = resolve_manual_users(("mailbox@example.test",), users)
    assert targets[0].object_id == live.id
    assert users.mail_calls == ["mailbox@example.test"]


def test_mail_ambiguous() -> None:
    users = FakeUsers()
    users.mail_matches = (_user(), _user(upn="other@example.test"))
    targets = resolve_manual_users(("shared@example.test",), users)
    assert targets[0].resolution_error == "Multiple users matched this email address."


def test_upn_ambiguous() -> None:
    users = FakeUsers()
    users.upn_matches = (_user(), _user(upn="other@example.test"))
    targets = resolve_manual_users(("user@example.test",), users)
    assert targets[0].resolution_error == "Multiple users matched this UPN."


@pytest.mark.parametrize(
    "text",
    (
        "a@example.com\nb@example.com",
        "a@example.com,b@example.com",
        "a@example.com;b@example.com",
        "a@example.com\tb@example.com",
    ),
)
def test_parse_identifier_lines_supports_common_separators(text: str) -> None:
    assert parse_identifier_lines(text) == ("a@example.com", "b@example.com")


def test_parse_identifier_lines_deduplicates_case_insensitively() -> None:
    assert parse_identifier_lines("User@Example.com\nuser@example.com") == (
        "User@Example.com",
    )

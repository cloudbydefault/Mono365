import pytest

from mono365.actions.resolution import (
    NOT_FOUND_MESSAGE,
    parse_identifier_lines,
    resolve_manual_users,
)
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveUser

GUID = "11111111-1111-4111-8111-111111111111"


class FakeUsers:
    def __init__(self) -> None:
        self.upn_error: Exception | None = None
        self.upn_matches: tuple[LiveUser, ...] = ()
        self.mail_matches: tuple[LiveUser, ...] = ()
        self.mail_error: Exception | None = None
        self.display_matches: tuple[LiveUser, ...] = ()
        self.display_error: Exception | None = None
        self.get_result: LiveUser | None = None
        self.get_error: Exception | None = None
        self.get_calls: list[str] = []
        self.mail_calls: list[str] = []
        self.display_calls: list[str] = []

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

    def find_by_display_name(self, name: str, *, limit: int = 10) -> tuple[LiveUser, ...]:
        self.display_calls.append(name)
        if self.display_error is not None:
            raise self.display_error
        return self.display_matches


def _user(
    *,
    upn: str = "user@example.test",
    mail: str | None = None,
    display_name: str = "User",
    object_id: str = GUID,
) -> LiveUser:
    return LiveUser(
        id=object_id,
        display_name=display_name,
        user_principal_name=upn,
        mail=mail,
        account_enabled=True,
        user_type="Member",
    )


def test_guid_resolution_success() -> None:
    users = FakeUsers()
    live = _user()
    users.get_result = live
    targets = resolve_manual_users((GUID,), users)
    assert targets[0].object_id == GUID
    assert users.get_calls == [GUID]


def test_upn_resolution_success() -> None:
    users = FakeUsers()
    users.upn_matches = (_user(),)
    targets = resolve_manual_users(("user@example.test",), users)
    assert targets[0].object_id is not None


def test_upn_not_found() -> None:
    users = FakeUsers()
    targets = resolve_manual_users(("missing@example.test",), users)
    assert targets[0].resolution_error == NOT_FOUND_MESSAGE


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


def test_display_name_exact_match_succeeds() -> None:
    users = FakeUsers()
    live = _user(
        display_name="Jonathan DUTHIL",
        upn="mono365.test.user@example.test",
    )
    users.display_matches = (live,)
    targets = resolve_manual_users(("Jonathan DUTHIL",), users)
    assert targets[0].object_id == live.id
    assert targets[0].user_principal_name == live.user_principal_name
    assert users.display_calls == ["Jonathan DUTHIL"]
    assert users.get_calls == []


def test_display_name_case_insensitive() -> None:
    users = FakeUsers()
    live = _user(display_name="Mono365 Test User", upn="test@example.test")
    users.display_matches = (live,)
    targets = resolve_manual_users(("mono365 test user",), users)
    assert targets[0].object_id == live.id


def test_display_name_ignores_surrounding_whitespace() -> None:
    users = FakeUsers()
    live = _user(display_name="Mono365 Test User", upn="test@example.test")
    users.display_matches = (live,)
    targets = resolve_manual_users(("  Mono365 Test User  ",), users)
    assert targets[0].object_id == live.id


def test_display_name_not_found_when_graph_returns_no_exact_match() -> None:
    users = FakeUsers()
    users.display_matches = (
        _user(display_name="Jonathan DUTHIL Jr.", upn="jr@example.test"),
    )
    targets = resolve_manual_users(("Jonathan DUTHIL",), users)
    assert targets[0].resolution_error == NOT_FOUND_MESSAGE


def test_display_name_not_found_when_empty_candidates() -> None:
    users = FakeUsers()
    targets = resolve_manual_users(("Jonathan DUTHIL",), users)
    assert targets[0].resolution_error == NOT_FOUND_MESSAGE


def test_display_name_ambiguous_lists_upns() -> None:
    users = FakeUsers()
    users.display_matches = (
        _user(display_name="John Smith", upn="a@contoso.com", object_id=GUID),
        _user(
            display_name="John Smith",
            upn="b@contoso.com",
            object_id="22222222-2222-4222-8222-222222222222",
        ),
    )
    targets = resolve_manual_users(("John Smith",), users)
    error = targets[0].resolution_error or ""
    assert "Multiple live users matched this display name" in error
    assert "a@contoso.com" in error
    assert "b@contoso.com" in error
    assert targets[0].object_id is None


def test_display_name_never_used_as_mutation_identifier() -> None:
    users = FakeUsers()
    live = _user(
        display_name="Mono365 Test User",
        upn="test@example.test",
        object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    )
    users.display_matches = (live,)
    targets = resolve_manual_users(("Mono365 Test User",), users)
    target = targets[0]
    assert target.input_token == "Mono365 Test User"
    assert target.object_id == live.id
    assert target.object_id != target.input_token


def test_plain_display_name_does_not_call_upn_lookup() -> None:
    users = FakeUsers()
    live = _user(display_name="Jonathan DUTHIL", upn="j@example.test")
    users.display_matches = (live,)
    resolve_manual_users(("Jonathan DUTHIL",), users)
    assert users.display_calls == ["Jonathan DUTHIL"]
    assert users.mail_calls == []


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

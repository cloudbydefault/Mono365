"""Resolve UPNs domain and batch resolution tests."""

from __future__ import annotations

import pytest

from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveUser
from mono365.tools.upn_resolver import (
    MAX_UPN_RESOLVER_ROWS,
    UpnResolutionStatus,
    UpnResolverInputError,
    apply_assisted_live_user,
    format_input_upn_mapping,
    format_selected_upns,
    parse_upn_resolver_input,
    resolve_upn_batch,
    row_is_copyable,
)
from tests.test_action_resolution import FakeUsers, GUID, _user


def test_parser_preserves_order() -> None:
    rows = parse_upn_resolver_input("Lee Gu\nAdele\nLee Gu")
    assert rows == ("Lee Gu", "Adele", "Lee Gu")


def test_parser_ignores_empty_lines() -> None:
    rows = parse_upn_resolver_input("  a  \n\nb\n")
    assert rows == ("a", "b")


def test_parser_preserves_commas_in_line() -> None:
    rows = parse_upn_resolver_input("Smith, John")
    assert rows == ("Smith, John",)


def test_parser_rejects_too_many_rows() -> None:
    text = "\n".join(f"user{i}" for i in range(MAX_UPN_RESOLVER_ROWS + 1))
    with pytest.raises(UpnResolverInputError):
        parse_upn_resolver_input(text)


def test_exact_display_name_resolves() -> None:
    users = FakeUsers()
    users.display_matches = (_user(display_name="Lee Gu"),)
    batch = resolve_upn_batch(("Lee Gu",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.EXACT
    assert batch.rows[0].user_principal_name == "user@example.test"


def test_exact_upn_resolves() -> None:
    users = FakeUsers()
    users.upn_matches = (_user(upn="a@x.com"),)
    batch = resolve_upn_batch(("a@x.com",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.EXACT


def test_exact_mail_resolves() -> None:
    users = FakeUsers()
    users.mail_matches = (_user(mail="mbox@x.com"),)
    batch = resolve_upn_batch(("mbox@x.com",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.EXACT


def test_object_id_resolves() -> None:
    users = FakeUsers()
    users.get_result = _user()
    batch = resolve_upn_batch((GUID,), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.EXACT
    assert batch.rows[0].object_id == GUID


def test_ambiguous_display_name_unresolved() -> None:
    users = FakeUsers()
    users.display_matches = (
        _user(display_name="John Smith", upn="a@x.com"),
        _user(display_name="John Smith", upn="b@x.com", object_id="222"),
    )
    batch = resolve_upn_batch(("John Smith",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.UNRESOLVED
    assert "multiple" in (batch.rows[0].message or "").casefold()


def test_not_found_unresolved() -> None:
    users = FakeUsers()
    batch = resolve_upn_batch(("missing",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.UNRESOLVED


def test_permission_error_status() -> None:
    users = FakeUsers()
    users.upn_error = GraphPermissionError(
        GraphErrorDetails(403, "accessDenied", "denied")
    )
    batch = resolve_upn_batch(("user@example.test",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.ERROR


def test_network_error_status() -> None:
    users = FakeUsers()
    users.upn_error = GraphNetworkError(GraphErrorDetails(None, "net", "down"))
    batch = resolve_upn_batch(("user@example.test",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.ERROR


def test_guest_upn_preserved() -> None:
    users = FakeUsers()
    users.upn_matches = (
        LiveUser(
            id=GUID,
            display_name="Guest",
            user_principal_name="guest_user#EXT#@tenant.onmicrosoft.com",
            mail=None,
            account_enabled=True,
            user_type="Guest",
        ),
    )
    batch = resolve_upn_batch(
        ("guest_user#EXT#@tenant.onmicrosoft.com",),
        users,
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.rows[0].user_principal_name == "guest_user#EXT#@tenant.onmicrosoft.com"


def test_disabled_user_still_resolved() -> None:
    users = FakeUsers()
    live = LiveUser(
        id=GUID,
        display_name="Off",
        user_principal_name="off@x.com",
        mail=None,
        account_enabled=False,
        user_type="Member",
    )
    users.upn_matches = (live,)
    batch = resolve_upn_batch(("off@x.com",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.EXACT
    assert batch.rows[0].account_enabled is False


def test_resolved_without_upn_not_copyable() -> None:
    users = FakeUsers()
    live = LiveUser(
        id=GUID,
        display_name="NoUpn",
        user_principal_name=None,
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    users.get_result = live
    batch = resolve_upn_batch((GUID,), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.EXACT
    assert not row_is_copyable(batch.rows[0])


def test_duplicate_inputs_separate_rows_shared_lookup() -> None:
    users = FakeUsers()
    users.display_matches = (_user(display_name="Lee Gu"),)
    batch = resolve_upn_batch(
        ("Lee Gu", "lee gu", "Lee Gu"),
        users,
        tenant_id="t",
        graph_generation=1,
    )
    assert len(batch.rows) == 3
    assert batch.rows[0].row_id != batch.rows[1].row_id
    assert len(users.display_calls) == 1


def test_format_selected_upns_order() -> None:
    users = _MultiDisplayUsers()
    batch = resolve_upn_batch(("A", "B"), users, tenant_id="t", graph_generation=1)
    ids = frozenset({batch.rows[0].row_id, batch.rows[1].row_id})
    text = format_selected_upns(batch.rows, ids)
    assert text.splitlines() == ["a@x.com", "b@x.com"]


class _MultiDisplayUsers(FakeUsers):
    def find_by_display_name(self, name: str, *, limit: int = 10):
        if name == "A":
            return (_user(display_name="A", upn="a@x.com"),)
        if name == "B":
            return (_user(display_name="B", upn="b@x.com"),)
        return ()


def test_format_mapping_tab_separated() -> None:
    users = FakeUsers()
    users.display_matches = (_user(display_name="Lee Gu", upn="lee@x.com"),)
    batch = resolve_upn_batch(("Lee Gu",), users, tenant_id="t", graph_generation=1)
    row_id = batch.rows[0].row_id
    text = format_input_upn_mapping(batch.rows, frozenset({row_id}))
    assert text == "Lee Gu\tlee@x.com"


def test_assisted_apply_updates_single_row() -> None:
    users = FakeUsers()
    batch = resolve_upn_batch(("x", "x"), users, tenant_id="t", graph_generation=1)
    live = _user(upn="assisted@x.com", display_name="Assisted")
    updated = apply_assisted_live_user(batch, batch.rows[0].row_id, live)
    assert updated.batch_id == batch.batch_id
    assert updated.rows[0].status is UpnResolutionStatus.ASSISTED
    assert updated.rows[1].status is UpnResolutionStatus.UNRESOLVED


def test_assisted_apply_unknown_row_raises() -> None:
    users = FakeUsers()
    batch = resolve_upn_batch(("x",), users, tenant_id="t", graph_generation=1)
    with pytest.raises(ValueError, match="no longer available"):
        apply_assisted_live_user(batch, "missing-row", _user())


def test_graph_request_error_classified_as_error() -> None:
    users = FakeUsers()
    users.upn_error = GraphRequestError(
        GraphErrorDetails(429, "TooManyRequests", "Too many requests")
    )
    batch = resolve_upn_batch(("user@example.test",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.ERROR


def test_graph_request_service_unavailable_is_error() -> None:
    users = FakeUsers()
    users.upn_error = GraphRequestError(
        GraphErrorDetails(503, "ServiceUnavailable", "Service unavailable")
    )
    batch = resolve_upn_batch(("user@example.test",), users, tenant_id="t", graph_generation=1)
    assert batch.rows[0].status is UpnResolutionStatus.ERROR


def test_resolve_batch_has_unique_batch_id() -> None:
    users = FakeUsers()
    users.display_matches = (_user(display_name="A"),)
    a = resolve_upn_batch(("A",), users, tenant_id="t", graph_generation=1)
    b = resolve_upn_batch(("A",), users, tenant_id="t", graph_generation=1)
    assert a.batch_id != b.batch_id

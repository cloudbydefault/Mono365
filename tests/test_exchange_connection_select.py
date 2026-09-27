"""Exchange connection row selection tests."""

from __future__ import annotations

from mono365.exchange.connection_select import select_active_connection


def test_non_connected_rows_ignored() -> None:
    rows = [{"state": "Connecting", "tenant_id": "t1"}]
    result = select_active_connection(rows, expected_tenant_id="t1")
    assert result.row is None
    assert not result.wrong_tenant_active


def test_wrong_tenant_single_active() -> None:
    rows = [
        {
            "state": "Connected",
            "tenant_id": "other-tenant",
            "user_principal_name": "a@x.com",
            "connection_id": "1",
        }
    ]
    result = select_active_connection(rows, expected_tenant_id="expected")
    assert result.row is None
    assert result.wrong_tenant_active


def test_picks_correct_tenant_when_wrong_first() -> None:
    rows = [
        {
            "state": "Connected",
            "tenant_id": "wrong",
            "connection_id": "a",
            "user_principal_name": "u@t.com",
        },
        {
            "state": "Connected",
            "tenant_id": "good",
            "connection_id": "b",
            "user_principal_name": "u@t.com",
        },
    ]
    result = select_active_connection(rows, expected_tenant_id="good")
    assert result.row is not None
    assert result.row["connection_id"] == "b"


def test_prefers_matching_upn() -> None:
    rows = [
        {
            "state": "Connected",
            "tenant_id": "t",
            "connection_id": "1",
            "user_principal_name": "other@t.com",
        },
        {
            "state": "Connected",
            "tenant_id": "t",
            "connection_id": "2",
            "user_principal_name": "wanted@t.com",
        },
    ]
    result = select_active_connection(
        rows,
        expected_tenant_id="t",
        expected_user_principal_name="wanted@t.com",
    )
    assert result.row["connection_id"] == "2"

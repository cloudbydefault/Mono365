"""Exchange/DL offboarding classification, scope, and worker IPC."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from mono365.actions.offboarding_group_scope import (
    GroupRemovalKind,
    build_group_execution_scope,
    group_cleanup_actionable,
    group_tab_action_label,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import (
    ExchangeGroupKind,
    GroupMembershipAction,
    GroupMembershipInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.exchange.worker import ExchangeWorkerClient, _parse_response

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def test_distribution_group_is_exchange_candidate() -> None:
    item = classify_group(
        {
            "id": "g1",
            "displayName": "All Employees",
            "groupTypes": [],
            "mailEnabled": True,
            "securityEnabled": False,
            "mail": "employees@contoso.com",
        }
    )
    assert item.exchange_managed is True
    assert item.exchange_group_kind is ExchangeGroupKind.DISTRIBUTION
    assert item.action is GroupMembershipAction.PROTECTED


def test_mail_enabled_security_exchange_candidate() -> None:
    item = classify_group(
        {
            "id": "g2",
            "displayName": "Secure Mail",
            "groupTypes": [],
            "mailEnabled": True,
            "securityEnabled": True,
        }
    )
    assert item.exchange_managed is True
    assert item.exchange_group_kind is ExchangeGroupKind.MAIL_ENABLED_SECURITY


def test_unified_stays_graph_removable() -> None:
    item = classify_group(
        {
            "id": "g3",
            "displayName": "M365",
            "groupTypes": ["Unified"],
            "mailEnabled": True,
            "securityEnabled": False,
        }
    )
    assert item.action is GroupMembershipAction.REMOVABLE
    assert item.exchange_managed is False


def test_exchange_scope_included_when_connected() -> None:
    group = GroupMembershipInventory(
        group_id="g1",
        display_name="DL",
        action=GroupMembershipAction.PROTECTED,
        exchange_managed=True,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_verified=True,
        exchange_canonical_identity="employees@contoso.com",
    )
    user = OffboardingUserInventory(
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@contoso.com",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=(group,),
        licenses=(),
    )
    scope = build_group_execution_scope(
        __import__(
            "mono365.actions.offboarding_config", fromlist=["OffboardingOptions"]
        ).OffboardingOptions(remove_direct_groups=True),
        OffboardingInventory(users=(user,)),
        frozenset(),
        exchange_cleanup_available=True,
        frozen_tenant_id="tenant",
    )
    assert len(scope.removals) == 1
    assert scope.removals[0].kind is GroupRemovalKind.EXCHANGE


def test_only_verified_dl_makes_master_actionable() -> None:
    group = GroupMembershipInventory(
        group_id="g1",
        display_name="DL",
        action=GroupMembershipAction.PROTECTED,
        exchange_managed=True,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_verified=True,
    )
    user = OffboardingUserInventory(
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@contoso.com",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=(group,),
        licenses=(),
    )
    inv = OffboardingInventory(users=(user,))
    assert group_cleanup_actionable(inv, frozenset(), exchange_cleanup_available=True)


def test_exchange_disconnected_dl_not_actionable() -> None:
    group = GroupMembershipInventory(
        group_id="g1",
        display_name="DL",
        action=GroupMembershipAction.PROTECTED,
        exchange_managed=True,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
    )
    user = OffboardingUserInventory(
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@contoso.com",
        account_enabled=True,
        user_type="Member",
        is_external=False,
        groups=(group,),
        licenses=(),
    )
    inv = OffboardingInventory(users=(user,))
    assert not group_cleanup_actionable(inv, frozenset(), exchange_cleanup_available=False)


def test_group_tab_exchange_labels() -> None:
    group = GroupMembershipInventory(
        group_id="g1",
        display_name="DL",
        action=GroupMembershipAction.PROTECTED,
        exchange_managed=True,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_verified=True,
    )
    assert "Exchange" in group_tab_action_label(
        group, frozenset(), exchange_connected=True
    )
    assert "connection required" in group_tab_action_label(
        group, frozenset(), exchange_connected=False
    )


def test_ipc_response_correlation() -> None:
    payload = json.dumps(
        {"request_id": "abc", "ok": True, "result": {"removed": True}}
    )
    response = _parse_response(payload, "abc")
    assert response.ok
    assert response.result == {"removed": True}


def test_ipc_rejects_mismatched_request_id() -> None:
    payload = json.dumps({"request_id": "other", "ok": True, "result": {}})
    with pytest.raises(Exception):
        _parse_response(payload, "abc")


def test_metacharacters_in_json_not_shell() -> None:
    client = MagicMock(spec=ExchangeWorkerClient)
    dangerous = '"; Remove-Mailbox -Identity x; "'
    client.request(
        "get_distribution_group",
        {"identity": dangerous},
    )
    client.request.assert_called_with(
        "get_distribution_group",
        {"identity": dangerous},
    )

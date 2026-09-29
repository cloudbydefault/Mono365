"""Exchange-backed group membership copy tests."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.group_membership_copy import (
    GroupMembershipCopyBackend,
    GroupMembershipCopyDirection,
    GroupMembershipCopyItem,
    GroupMembershipCopyScope,
    build_group_membership_copy_scope,
    capabilities_for_copy_scope,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.models import ExchangeGroupMemberSnapshot, ExchangeGroupSnapshot
from mono365.graph.capabilities import GraphCapability
from mono365.tools.group_compare import (
    GroupCopyEligibility,
    compare_group_memberships,
    membership_set_from_live,
)
from mono365.graph.models import LiveUser

TENANT = "11111111-1111-4111-8111-111111111111"
USER1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP_DG = "33333333-3333-4333-8333-333333333303"


def _live(user_id: str, name: str) -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _distribution_group(group_id: str, name: str, mail: str):
    return classify_group(
        {
            "id": group_id,
            "displayName": name,
            "groupTypes": [],
            "securityEnabled": False,
            "mailEnabled": True,
            "onPremisesSyncEnabled": False,
            "mail": mail,
        }
    )


def _scope_graph_only() -> GroupMembershipCopyScope:
    return GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id=GROUP_DG,
                display_name="G",
                status_label="Microsoft 365",
                copy_eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                backend=GroupMembershipCopyBackend.GRAPH,
            ),
        ),
    )


def _scope_exchange_only() -> GroupMembershipCopyScope:
    return GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER2_TO_USER1,
        source_object_id=USER2,
        source_display_name="B",
        source_user_principal_name="b@c.com",
        target_object_id=USER1,
        target_display_name="A",
        target_user_principal_name="a@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id=GROUP_DG,
                display_name="Northwind",
                status_label="Distribution",
                copy_eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
                backend=GroupMembershipCopyBackend.EXCHANGE,
                exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
                exchange_primary_smtp="northwind@contoso.com",
            ),
        ),
    )


def test_capabilities_graph_only_requires_write() -> None:
    caps = capabilities_for_copy_scope(_scope_graph_only())
    assert GraphCapability.GROUP_MEMBERS_READWRITE in caps
    assert GraphCapability.USERS_READ in caps


def test_capabilities_exchange_only_no_graph_write() -> None:
    caps = capabilities_for_copy_scope(_scope_exchange_only())
    assert GraphCapability.GROUP_MEMBERS_READWRITE not in caps
    assert GraphCapability.GROUPS_READ in caps


def test_capabilities_mixed_requires_graph_write() -> None:
    mixed = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(_scope_graph_only().groups[0], _scope_exchange_only().groups[0]),
    )
    caps = capabilities_for_copy_scope(mixed)
    assert GraphCapability.GROUP_MEMBERS_READWRITE in caps
    assert GraphCapability.GROUP_MEMBERS_READ in caps


def test_build_exchange_scope_from_comparison() -> None:
    dg = _distribution_group(GROUP_DG, "Northwind", "northwind@contoso.com")
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (dg,),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER2_TO_USER1,
        selected_group_ids=frozenset({GROUP_DG}),
    )
    assert scope.source_object_id == USER2
    assert scope.target_object_id == USER1
    assert scope.groups[0].backend is GroupMembershipCopyBackend.EXCHANGE


def test_exchange_disconnected_blocks_entire_mixed_scope() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    scope = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER1,
        source_display_name="A",
        source_user_principal_name="a@c.com",
        target_object_id=USER2,
        target_display_name="B",
        target_user_principal_name="b@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id="11111111-1111-4111-8111-111111111101",
                display_name="GraphG",
                status_label="Security",
                copy_eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                backend=GroupMembershipCopyBackend.GRAPH,
            ),
            GroupMembershipCopyItem(
                group_id=GROUP_DG,
                display_name="DG",
                status_label="Distribution",
                copy_eligibility=GroupCopyEligibility.EXCHANGE_MANAGED,
                backend=GroupMembershipCopyBackend.EXCHANGE,
                exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
                exchange_primary_smtp="dg@contoso.com",
            ),
        ),
    )
    target = ActionTarget(
        target_type="user",
        object_id=USER2,
        display_name="B",
        user_principal_name="b@c.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )
    mutation = MagicMock()
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = False
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    results = execute_copy_group_memberships(
        target,
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
        exchange=exchange,
    )
    assert len(results) == 2
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_exchange_add_verified_success() -> None:
    from mono365.actions.operations_group_copy_exchange import execute_add_exchange_group_membership

    item = _scope_exchange_only().groups[0]
    target = ActionTarget(
        target_type="user",
        object_id=USER1,
        display_name="A",
        user_principal_name="a@c.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    worker = MagicMock()
    exchange.worker_client.return_value = worker
    snapshot = ExchangeGroupSnapshot(
        identity="northwind@contoso.com",
        display_name="Northwind",
        primary_smtp_address="northwind@contoso.com",
        recipient_type_details="MailUniversalDistributionGroup",
        is_dynamic=False,
        external_directory_object_id=GROUP_DG,
        is_dir_synced=False,
    )
    with patch(
        "mono365.actions.operations_group_copy_exchange.fetch_distribution_group",
        return_value=snapshot,
    ), patch(
        "mono365.actions.operations_group_copy_exchange.fetch_distribution_group_members",
        side_effect=[
            (
                ExchangeGroupMemberSnapshot(
                    external_directory_object_id=USER2,
                    primary_smtp_address=None,
                    display_name=None,
                ),
            ),
            (
                ExchangeGroupMemberSnapshot(
                    external_directory_object_id=USER1,
                    primary_smtp_address=None,
                    display_name=None,
                ),
            ),
        ],
    ), patch(
        "mono365.actions.operations_group_copy_exchange.add_distribution_group_member",
    ), patch(
        "mono365.actions.operations_group_copy_exchange.poll_until",
        return_value=True,
    ):
        result = execute_add_exchange_group_membership(
            target,
            item,
            exchange,
            frozen_tenant_id=TENANT,
            source_object_id=USER2,
            source_upn="b@c.com",
            target_upn="a@c.com",
        )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_worker_ps1_lists_add_distribution_group_member() -> None:
    from pathlib import Path

    text = Path("mono365/exchange/worker.ps1").read_text(encoding="utf-8")
    assert "add_distribution_group_member" in text
    assert "Add-DistributionGroupMember" in text
    assert "Invoke-Expression" not in text

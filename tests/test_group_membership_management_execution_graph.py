"""Manage group memberships Graph execution (minimal)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
)
from mono365.actions.group_membership_management_execution import execute_manage_group_memberships
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.offboarding_groups import classify_group
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.group_membership_read import DirectGroupMembershipIdsResult
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity

TENANT = "11111111-1111-4111-8111-111111111111"
USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
GROUP = "22222222-2222-4222-8222-222222222202"
NOW = datetime(2026, 9, 28, 12, 0)


def _session() -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id="op",
            display_name="Operator",
            user_principal_name="op@contoso.com",
        ),
        granted_capabilities=frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            }
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
        allows_production_actions=True,
        connected_at=NOW,
    )


def test_graph_add_no_change_when_already_member(monkeypatch) -> None:
    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(
            GroupMembershipManagementTarget(USER, "Alex", "alex@contoso.com"),
        ),
        add_items=(
            GroupMembershipManagementItem(
                change_kind=GroupMembershipChangeKind.ADD,
                group_id=GROUP,
                display_name="Team",
                status_label="Static security",
                backend=GroupMembershipBackend.GRAPH,
            ),
        ),
        remove_items=(),
    )
    target = ActionTarget(
        target_type="user",
        object_id=USER,
        display_name="Alex",
        user_principal_name="alex@contoso.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
        live_user=LiveUser(
            id=USER,
            display_name="Alex",
            user_principal_name="alex@contoso.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
    )
    users = MagicMock()
    users.get.return_value = target.live_user
    client = MagicMock()
    mutation = MagicMock()

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.read_classified_group_metadata",
        lambda _client, _gid: classify_group(
            {
                "id": GROUP,
                "displayName": "Team",
                "groupTypes": [],
                "securityEnabled": True,
                "mailEnabled": False,
                "onPremisesSyncEnabled": False,
            }
        ),
    )
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _client, _uid: DirectGroupMembershipIdsResult(
            group_ids=(GROUP,),
            complete=True,
        ),
    )

    results = execute_manage_group_memberships(
        target,
        scope,
        mutation,
        users,
        client,
        session_tenant_id=TENANT,
    )
    assert len(results) == 1
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    mutation.add_group_member_reference.assert_not_called()

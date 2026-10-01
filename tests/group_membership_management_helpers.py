"""Shared helpers for manage group memberships tests."""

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
from mono365.actions.offboarding_inventory import GroupMembershipInventory
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.group_membership_read import DirectGroupMembershipIdsResult
from mono365.graph.models import LiveUser
from mono365.graph.errors import GraphErrorDetails
from mono365.graph.mutation import GraphMutationResult


def graph_error(
    message: str,
    *,
    request_id: str | None = None,
    status: int = 400,
    code: str = "error",
) -> GraphErrorDetails:
    return GraphErrorDetails(
        status=status,
        code=code,
        message=message,
        request_id=request_id,
    )

TENANT = "11111111-1111-4111-8111-111111111111"
USER1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP_A = "22222222-2222-4222-8222-222222222202"
GROUP_B = "33333333-3333-4333-8333-333333333303"
GROUP_C = "44444444-4444-4444-8444-444444444404"
GROUP_D = "55555555-5555-4555-8555-555555555505"
NOW = datetime(2026, 9, 28, 12, 0)


def live_user(user_id: str, name: str = "User") -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name.lower()}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def action_target(user_id: str, name: str = "User") -> ActionTarget:
    live = live_user(user_id, name)
    return ActionTarget(
        target_type="user",
        object_id=user_id,
        display_name=name,
        user_principal_name=live.user_principal_name,
        origin=ActionTargetOrigin.TOOL_LIVE,
        live_user=live,
    )


def static_group(group_id: str, name: str) -> GroupMembershipInventory:
    from mono365.actions.offboarding_groups import classify_group

    return classify_group(
        {
            "id": group_id,
            "displayName": name,
            "groupTypes": [],
            "securityEnabled": True,
            "mailEnabled": False,
            "onPremisesSyncEnabled": False,
        }
    )


def graph_item(
    group_id: str,
    name: str,
    *,
    change: GroupMembershipChangeKind,
) -> GroupMembershipManagementItem:
    return GroupMembershipManagementItem(
        change_kind=change,
        group_id=group_id,
        display_name=name,
        status_label="Static security",
        backend=GroupMembershipBackend.GRAPH,
    )


def scope_two_users_add_ab_remove_cd() -> GroupMembershipManagementScope:
    return GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(
            GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),
            GroupMembershipManagementTarget(USER2, "U2", "u2@contoso.com"),
        ),
        add_items=(
            graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD),
            graph_item(GROUP_B, "B", change=GroupMembershipChangeKind.ADD),
        ),
        remove_items=(
            graph_item(GROUP_C, "C", change=GroupMembershipChangeKind.REMOVE),
            graph_item(GROUP_D, "D", change=GroupMembershipChangeKind.REMOVE),
        ),
    )


def membership_ids(*group_ids: str, complete: bool = True) -> DirectGroupMembershipIdsResult:
    return DirectGroupMembershipIdsResult(group_ids=group_ids, complete=complete)


def users_for(*user_ids: str) -> MagicMock:
    users = MagicMock()
    users.get.side_effect = lambda oid: live_user(oid, oid[:4])
    return users


def mutation_ok() -> MagicMock:
    mutation = MagicMock()
    mutation.add_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-add",
        payload=None,
    )
    mutation.remove_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-rm",
        payload=None,
    )
    return mutation


def bypass_global_gate(monkeypatch) -> None:
    from mono365.actions.group_membership_management_gate import GlobalExecutionGateResult

    def _gate(scope, targets, users, client, **kwargs):
        by_id = {
            target.object_id.casefold(): target
            for target in targets
            if target.object_id is not None
        }
        ordered = tuple(by_id[frozen.object_id.casefold()] for frozen in scope.targets)
        upns: list[tuple[str, str | None]] = []
        for frozen in scope.targets:
            upn = frozen.user_principal_name
            try:
                live = users.get(frozen.object_id)
                upn = live.user_principal_name or live.mail or upn
            except Exception:
                pass
            upns.append((frozen.object_id.casefold(), upn))
        return GlobalExecutionGateResult(None, ordered, tuple(upns))

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.run_global_execution_gate",
        _gate,
    )


def patch_graph_metadata(monkeypatch, group: GroupMembershipInventory) -> None:
    for module in (
        "mono365.actions.group_membership_management_execution",
        "mono365.actions.group_membership_management_gate",
    ):
        monkeypatch.setattr(
            f"{module}.read_classified_group_metadata",
            lambda _client, _gid: group,
        )

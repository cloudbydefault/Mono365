"""Delete users safety tests for Checkpoint F.1.2."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.actions.definitions import ACTION_DELETE_USERS, build_default_registry, capabilities_for_action
from mono365.actions.engine import ActionEngine
from mono365.actions.offboarding_inventory import GroupMembershipAction, GroupMembershipInventory
from mono365.actions.operations_delete_users import execute_delete_user
from mono365.actions.plan import ActionPlanTarget, ActionStatus, TargetEligibility, TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_delete_execution import prepare_delete_user_for_execution
from mono365.actions.user_delete_policy import UserDeleteBlockCode, assess_user_delete_protection
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.group_membership_read import DirectGroupMembershipReadResult
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.graph.user_delete_pim_groups_read import PimGroupEligibilityScheduleInventory

OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP_ID = "gggggggg-gggg-4ggg-8ggg-gggggggggggg"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)


def _session() -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="Operator",
        username="operator@contoso.com",
        home_account_id="home",
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR_ID,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _live_user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET_ID,
        "display_name": "Target User",
        "user_principal_name": "target@contoso.com",
        "mail": None,
        "account_enabled": True,
        "user_type": "Member",
        "external_user_state": None,
        "on_premises_sync_enabled": False,
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _confirmed(**kwargs) -> ActionTarget:
    defaults = {
        "target_type": "user",
        "object_id": TARGET_ID,
        "display_name": "Target User",
        "user_principal_name": "target@contoso.com",
        "origin": ActionTargetOrigin.MANUAL_LIVE,
        "live_user": _live_user(),
    }
    defaults.update(kwargs)
    return ActionTarget(**defaults)


def _patch_role_and_pim_clean(monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        lambda *_a, **_k: ((), True, None),
    )


def _dynamic_group() -> GroupMembershipInventory:
    return GroupMembershipInventory(
        group_id=GROUP_ID,
        display_name="Dynamic DL",
        action=GroupMembershipAction.PROTECTED,
        protection_reason="Dynamic membership",
        status_label="Dynamic",
        is_role_assignable=False,
    )


def test_ordinary_dynamic_group_member_remains_eligible(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((_dynamic_group(),), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda *_a, **_k: False,
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.allows_delete


def test_distribution_group_member_remains_eligible(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    distribution = GroupMembershipInventory(
        group_id=GROUP_ID,
        display_name="All Staff",
        action=GroupMembershipAction.PROTECTED,
        protection_reason="Exchange-managed group membership",
        status_label="Distribution",
        is_role_assignable=False,
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((distribution,), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda *_a, **_k: False,
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.allows_delete


def test_synced_on_premises_group_member_not_blocked_by_group_check(qapp, monkeypatch) -> None:
    """On-prem group membership is PROTECTED in offboarding but not role-assignable."""
    _patch_role_and_pim_clean(monkeypatch)
    on_prem = GroupMembershipInventory(
        group_id=GROUP_ID,
        display_name="Synced",
        action=GroupMembershipAction.PROTECTED,
        protection_reason="Managed from on-premises",
        status_label="On-premises",
        is_role_assignable=False,
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((on_prem,), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda *_a, **_k: False,
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.allows_delete


def test_role_assignable_direct_member_blocked(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    tier0 = GroupMembershipInventory(
        group_id=GROUP_ID,
        display_name="Tier0",
        action=GroupMembershipAction.PROTECTED,
        status_label="Role-assignable",
        is_role_assignable=True,
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((tier0,), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda *_a, **_k: True,
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.ROLE_ASSIGNABLE_GROUP


def test_missing_is_assignable_metadata_blocks(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((_dynamic_group(),), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda *_a, **_k: None,
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.DISCOVERY_INCOMPLETE


def test_pim_eligible_role_assignable_group_without_membership_blocked(
    qapp, monkeypatch
) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    schedule = PimGroupEligibilityScheduleInventory("sched-1", GROUP_ID)

    def pim(_client, _oid):
        return ((schedule,), True, None)

    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        pim,
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda _c, gid: True if gid == GROUP_ID else False,
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.PIM_ELIGIBLE_ROLE_ASSIGNABLE_GROUP


def test_incomplete_pim_group_discovery_blocks(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        lambda *_a, **_k: ((), False, "permission denied"),
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.DISCOVERY_INCOMPLETE


def test_missing_confirmed_upn_blocks_execution(qapp, monkeypatch) -> None:
    from mono365.actions.plan import ActionTargetResult

    _patch_role_and_pim_clean(monkeypatch)
    users = MagicMock()
    users.get.return_value = _live_user()
    prepared = prepare_delete_user_for_execution(
        _confirmed(user_principal_name=""),
        users=users,
        client=MagicMock(),
        operator_object_id=OPERATOR_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert isinstance(prepared, ActionTargetResult)
    assert prepared.outcome is TargetOutcome.BLOCKED
    assert "upn" in (prepared.safe_error or "").casefold()


def test_valid_cloud_only_user_can_execute_delete(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=_confirmed(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved · Member",
                current_state="Member · Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    plan = plan.with_status(ActionStatus.PREVIEW_READY)
    plan = engine.mark_confirmed(plan)
    from mono365.graph.errors import GraphNotFoundError

    live = _live_user()
    users = MagicMock()
    users.get.side_effect = [
        live,
        GraphNotFoundError(
            MagicMock(
                status=404,
                code="Request_ResourceNotFound",
                message="gone",
                request_id=None,
            )
        ),
    ]
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.delete_user.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-1",
        payload=None,
        location=None,
        retry_after=None,
    )
    auth_ops = MagicMock()
    _finished, execution, _ = engine.execute(
        plan,
        session,
        mutation,
        users,
        auth_ops=auth_ops,
        graph_client=MagicMock(),
    )
    mutation.delete_user.assert_called_once_with(TARGET_ID)
    assert execution.target_results[0].outcome is TargetOutcome.SUCCEEDED


def test_blocked_role_assignable_never_calls_delete(qapp, monkeypatch) -> None:
    _patch_role_and_pim_clean(monkeypatch)
    tier0 = GroupMembershipInventory(
        group_id=GROUP_ID,
        display_name="Tier0",
        action=GroupMembershipAction.PROTECTED,
        status_label="Role-assignable",
        is_role_assignable=True,
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((tier0,), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_group_is_role_assignable",
        lambda *_a, **_k: True,
    )
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=_confirmed(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved · Member",
                current_state="Member · Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    plan = plan.with_status(ActionStatus.PREVIEW_READY)
    plan = engine.mark_confirmed(plan)
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.return_value = _live_user()
    auth_ops = MagicMock()
    _finished, execution, _ = engine.execute(
        plan,
        session,
        mutation,
        users,
        auth_ops=auth_ops,
        graph_client=MagicMock(),
    )
    mutation.delete_user.assert_not_called()
    assert execution.target_results[0].outcome is TargetOutcome.BLOCKED

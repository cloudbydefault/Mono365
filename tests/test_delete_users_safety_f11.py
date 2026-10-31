"""Safety regression tests for delete users (Checkpoint F.1.1)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.actions.definitions import ACTION_DELETE_USERS, build_default_registry, capabilities_for_action
from mono365.actions.engine import ActionEngine
from mono365.actions.offboarding_advanced_inventory import DirectoryRoleAssignmentInventory
from mono365.actions.offboarding_inventory import GroupMembershipAction, GroupMembershipInventory
from mono365.actions.plan import ActionPlanTarget, ActionStatus, TargetEligibility, ActionTargetResult, TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.user_delete_execution import prepare_delete_user_for_execution
from mono365.actions.user_delete_policy import UserDeleteBlockCode, assess_user_delete_protection
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.group_membership_read import DirectGroupMembershipReadResult
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient

OPERATOR_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)


def _session(*, operator: OperatorIdentity | None = None) -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="Operator",
        username="operator@contoso.com",
        home_account_id="home",
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
        connected_at=NOW,
        operator=operator
        or OperatorIdentity(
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


def _confirmed_target(**kwargs) -> ActionTarget:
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


def _patch_clean_protection(monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        lambda *_a, **_k: ((), True, None),
    )


def _execute_plan(engine, plan, session, users, mutation, graph_client):
    plan = plan.with_status(ActionStatus.PREVIEW_READY)
    plan = engine.mark_confirmed(plan)
    auth_ops = MagicMock()
    _finished, execution, _ = engine.execute(
        plan,
        session,
        mutation,
        users,
        auth_ops=auth_ops,
        graph_client=graph_client,
    )
    return execution


def test_user_becomes_synced_at_execution_blocks_without_delete(qapp, monkeypatch) -> None:
    _patch_clean_protection(monkeypatch)
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=_confirmed_target(
                    live_user=_live_user(on_premises_sync_enabled=False),
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved · Member",
                current_state="Member · Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user(on_premises_sync_enabled=True)
    mutation = MagicMock(spec=GraphMutationClient)
    execution = _execute_plan(engine, plan, session, users, mutation, MagicMock())
    mutation.delete_user.assert_not_called()
    assert execution.target_results[0].outcome is TargetOutcome.BLOCKED
    assert "synchronized" in (execution.target_results[0].safe_error or "").casefold()


def test_user_gains_direct_role_at_execution_blocks_without_delete(qapp, monkeypatch) -> None:
    assignment = DirectoryRoleAssignmentInventory(
        assignment_id="a1",
        role_definition_id="r1",
        display_name="Global Administrator",
    )

    def roles(client, object_id):
        return (assignment,), True, None

    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        roles,
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        lambda *_a, **_k: ((), True, None),
    )
    engine = ActionEngine(build_default_registry())
    session = _session()
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=_confirmed_target(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved · Member",
                current_state="Member · Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user()
    mutation = MagicMock(spec=GraphMutationClient)
    execution = _execute_plan(engine, plan, session, users, mutation, MagicMock())
    mutation.delete_user.assert_not_called()
    assert execution.target_results[0].outcome is TargetOutcome.BLOCKED


def test_role_assignable_group_member_blocked(qapp, monkeypatch) -> None:
    group = GroupMembershipInventory(
        group_id="gggg",
        display_name="Tier0",
        action=GroupMembershipAction.PROTECTED,
        status_label="Role-assignable",
        is_role_assignable=True,
    )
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
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((group,), True, True),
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
    assert assessment.block_reason is not None


def test_pim_eligible_user_blocked(qapp, monkeypatch) -> None:
    from mono365.actions.offboarding_advanced_inventory import EligibleRoleAssignmentInventory

    schedule = EligibleRoleAssignmentInventory(
        schedule_id="s1",
        role_definition_id="r1",
        display_name="Privileged Role Administrator",
        directory_scope_id="/",
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((schedule,), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.PIM_ELIGIBLE_ROLE


def test_incomplete_group_discovery_blocks(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, False),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_pim_group_eligibility_schedule_instances",
        lambda *_a, **_k: ((), True, None),
    )
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.DISCOVERY_INCOMPLETE


def test_changed_upn_at_execution_blocks_without_delete(qapp, monkeypatch) -> None:
    _patch_clean_protection(monkeypatch)
    confirmed = _confirmed_target(user_principal_name="old@contoso.com")
    users = MagicMock()
    users.get.return_value = _live_user(user_principal_name="new@contoso.com")
    prepared = prepare_delete_user_for_execution(
        confirmed,
        users=users,
        client=MagicMock(),
        operator_object_id=OPERATOR_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert isinstance(prepared, ActionTargetResult)
    assert prepared.outcome is TargetOutcome.BLOCKED
    assert "identity changed" in (prepared.safe_error or "").casefold()


def test_missing_operator_blocks_delete(qapp, monkeypatch) -> None:
    _patch_clean_protection(monkeypatch)
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=None,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.code is UserDeleteBlockCode.OPERATOR_UNVERIFIED


def test_cloud_only_user_passes_protection_when_discovery_clean(qapp, monkeypatch) -> None:
    _patch_clean_protection(monkeypatch)
    assessment = assess_user_delete_protection(
        MagicMock(),
        _live_user(),
        operator_object_id=OPERATOR_ID,
        target_object_id=TARGET_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert assessment.allows_delete


def test_missing_operator_at_execution_blocks_without_delete(qapp, monkeypatch) -> None:
    _patch_clean_protection(monkeypatch)
    engine = ActionEngine(build_default_registry())
    session = _session()
    session = GraphSession(
        tenant_id=session.tenant_id,
        account_name=session.account_name,
        username=session.username,
        home_account_id=session.home_account_id,
        granted_capabilities=session.granted_capabilities,
        connected_at=session.connected_at,
        operator=OperatorIdentity(
            object_id="",
            display_name="Op",
            user_principal_name="op@x.com",
            mail=None,
        ),
        auth_provider=session.auth_provider,
    )
    plan = engine.create_plan(ACTION_DELETE_USERS, session)
    plan = plan.with_targets(
        (
            ActionPlanTarget(
                target=_confirmed_target(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved · Member",
                current_state="Member · Enabled",
                planned_change="Delete user (recoverable)",
            ),
        )
    )
    users = MagicMock()
    users.get.return_value = _live_user()
    mutation = MagicMock(spec=GraphMutationClient)
    execution = _execute_plan(engine, plan, session, users, mutation, MagicMock())
    mutation.delete_user.assert_not_called()
    assert execution.target_results[0].outcome is TargetOutcome.BLOCKED


def test_execution_fetches_live_before_policy(qapp, monkeypatch) -> None:
    calls: list[str] = []

    def get_user(_oid):
        calls.append("get")
        return _live_user(on_premises_sync_enabled=True)

    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_direct_directory_roles",
        lambda *_a, **_k: (calls.append("roles") or ((), True, None)),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.discover_eligible_directory_roles",
        lambda *_a, **_k: ((), True, None),
    )
    monkeypatch.setattr(
        "mono365.actions.user_delete_policy.read_direct_group_memberships",
        lambda *_a, **_k: DirectGroupMembershipReadResult((), True, True),
    )
    users = MagicMock()
    users.get.side_effect = get_user
    prepared = prepare_delete_user_for_execution(
        _confirmed_target(),
        users=users,
        client=MagicMock(),
        operator_object_id=OPERATOR_ID,
        granted_capabilities=capabilities_for_action(ACTION_DELETE_USERS),
    )
    assert calls == ["get"]
    assert isinstance(prepared, ActionTargetResult)

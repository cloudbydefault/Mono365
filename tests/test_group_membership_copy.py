"""Group membership copy scope, execution, and action integration tests."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    capabilities_for_action,
    build_default_registry,
)
from mono365.actions.engine import ActionEngine
from mono365.actions.group_membership_copy import (
    GroupMembershipCopyDirection,
    GroupMembershipCopyItem,
    GroupMembershipCopyScope,
    build_group_membership_copy_scope,
)
from mono365.actions.offboarding_groups import classify_group
from mono365.actions.offboarding_inventory import GroupMembershipAction, GroupMembershipInventory
from mono365.actions.plan import ActionStatus, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.group_membership_read import (
    DirectGroupMembershipIdsResult,
    DirectGroupMembershipReadResult,
)
from mono365.graph.models import GraphSession, LiveUser, OperatorIdentity
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult
from mono365.tools.group_compare import (
    GroupCopyEligibility,
    GroupPresence,
    compare_group_memberships,
    membership_set_from_live,
)

TENANT = "11111111-1111-4111-8111-111111111111"
USER1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
USER2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
GROUP_A = "11111111-1111-4111-8111-111111111101"
GROUP_B = "22222222-2222-4222-8222-222222222202"
NOW = datetime(2026, 9, 28, 12, 0)


def _live(user_id: str, name: str) -> LiveUser:
    return LiveUser(
        id=user_id,
        display_name=name,
        user_principal_name=f"{name}@contoso.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _static_group(group_id: str, name: str) -> GroupMembershipInventory:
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


def _session(*, capabilities: frozenset[GraphCapability], provider=AuthProvider.DEPLOYMENT):
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@contoso.com",
        home_account_id="home",
        granted_capabilities=capabilities,
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            display_name="Admin",
            user_principal_name="admin@contoso.com",
            mail=None,
        ),
        auth_provider=provider,
    )


def _target(object_id: str = USER2) -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=object_id,
        display_name="Alex",
        user_principal_name="Alex@contoso.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )


def _membership_ids(
    *group_ids: str,
    complete: bool = True,
) -> DirectGroupMembershipIdsResult:
    return DirectGroupMembershipIdsResult(frozenset(group_ids), complete)


def _classified_read(
    *groups: GroupMembershipInventory,
    membership_complete: bool = True,
    metadata_complete: bool = True,
) -> DirectGroupMembershipReadResult:
    return DirectGroupMembershipReadResult(
        tuple(groups),
        membership_complete,
        metadata_complete,
    )


def _comparison_user1_has_group() -> object:
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (_static_group(GROUP_A, "Communications"),),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    return compare_group_memberships(u1, u2)


def test_capabilities_for_copy_action() -> None:
    caps = capabilities_for_action(ACTION_COPY_GROUP_MEMBERSHIPS)
    assert GraphCapability.GROUP_MEMBERS_READWRITE in caps
    assert GraphCapability.USERS_READ in caps


def test_build_scope_user1_to_user2_frozen_ids() -> None:
    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    assert scope.source_object_id == USER1
    assert scope.target_object_id == USER2
    assert scope.groups[0].group_id == GROUP_A
    assert scope.direction is GroupMembershipCopyDirection.USER1_TO_USER2


def test_build_scope_user2_to_user1_direction() -> None:
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (_static_group(GROUP_A, "Communications"),),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER2_TO_USER1,
        selected_group_ids=frozenset({GROUP_A}),
    )
    assert scope.source_object_id == USER2
    assert scope.target_object_id == USER1


def test_mixed_direction_selection_blocked() -> None:
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (_static_group(GROUP_A, "A"),),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (_static_group(GROUP_B, "B"),),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    with pytest.raises(ValueError, match="selected groups must"):
        build_group_membership_copy_scope(
            comparison,
            tenant_id=TENANT,
            direction=GroupMembershipCopyDirection.USER1_TO_USER2,
            selected_group_ids=frozenset({GROUP_A, GROUP_B}),
        )


def test_incomplete_comparison_blocked() -> None:
    u1 = membership_set_from_live(
        _live(USER1, "A"),
        (),
        membership_complete=False,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "B"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    assert not comparison.complete
    with pytest.raises(ValueError, match="incomplete"):
        build_group_membership_copy_scope(
            comparison,
            tenant_id=TENANT,
            direction=GroupMembershipCopyDirection.USER1_TO_USER2,
            selected_group_ids=frozenset({GROUP_A}),
        )


def test_create_group_copy_plan_no_graph_post() -> None:
    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=capabilities_for_action(ACTION_COPY_GROUP_MEMBERSHIPS)
    )
    target_live = _live(USER2, "Alex")
    plan = engine.create_group_copy_plan(session, scope, target_live)
    mutation = MagicMock(spec=GraphMutationClient)
    plan, preflight = engine.run_preflight(
        plan,
        session,
        users=MagicMock(),
    )
    assert preflight.ready_for_preview
    assert plan.action_id == ACTION_COPY_GROUP_MEMBERSHIPS
    mutation.add_group_member_reference.assert_not_called()


def test_powershell_session_blocks_copy_plan() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=capabilities_for_action(ACTION_COPY_GROUP_MEMBERSHIPS),
        provider=AuthProvider.POWERSHELL_TEST,
    )
    with pytest.raises(ValueError, match="Production actions"):
        engine.create_plan(ACTION_COPY_GROUP_MEMBERSHIPS, session)


def test_tenant_mismatch_blocks_execution() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    target = ActionTarget(
        target_type="user",
        object_id=USER2,
        display_name="Alex",
        user_principal_name="Alex@contoso.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "User")
    client = MagicMock()
    results = execute_copy_group_memberships(
        target,
        scope,
        mutation,
        users,
        client,
        session_tenant_id="other-tenant",
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_source_user_missing_zero_mutations() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    target = ActionTarget(
        target_type="user",
        object_id=USER2,
        display_name="Alex",
        user_principal_name="Alex@contoso.com",
        origin=ActionTargetOrigin.TOOL_LIVE,
    )
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(status=404, code="NotFound", message="missing")
    )
    results = execute_copy_group_memberships(
        target,
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert len(results) == 1
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()


def test_verified_success_after_post() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    target = _target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-1",
        payload=None,
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    group = _static_group(GROUP_A, "Communications")
    discovery_source = _classified_read(group)
    discovery_target = _classified_read()

    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[discovery_source, discovery_target],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        return_value=group,
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[
            _membership_ids(GROUP_A),
            _membership_ids(),
            _membership_ids(GROUP_A),
        ],
    ):
        results = execute_copy_group_memberships(
            target,
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    mutation.add_group_member_reference.assert_called_once_with(GROUP_A, USER2)


def test_target_already_member_no_post() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    target = _target()
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    group = _static_group(GROUP_A, "Communications")
    discovery = _classified_read(group)
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[discovery, discovery],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        return_value=group,
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[_membership_ids(GROUP_A), _membership_ids(GROUP_A)],
    ):
        results = execute_copy_group_memberships(
            target,
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    mutation.add_group_member_reference.assert_not_called()


def test_network_ambiguity_verified_when_present() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    target = _target()
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.side_effect = GraphNetworkError(
        GraphErrorDetails(status=None, code="NetworkError", message="timeout")
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    group = _static_group(GROUP_A, "Communications")
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[_classified_read(group), _classified_read()],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        return_value=group,
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[
            _membership_ids(GROUP_A),
            _membership_ids(),
            _membership_ids(GROUP_A),
        ],
    ):
        results = execute_copy_group_memberships(
            target,
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    assert mutation.add_group_member_reference.call_count == 1


def test_duplicate_display_names_keep_distinct_group_ids() -> None:
    g1 = _static_group(GROUP_A, "Team")
    g2 = _static_group(GROUP_B, "Team")
    u1 = membership_set_from_live(
        _live(USER1, "A"),
        (g1, g2),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "B"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A, GROUP_B}),
    )
    ids = {item.group_id for item in scope.groups}
    assert ids == {GROUP_A, GROUP_B}
    labels = {item.display_name for item in scope.groups}
    assert labels == {"Team"}


def test_action_cannot_execute_twice() -> None:
    from mono365.actions.plan import ActionTargetResult

    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=capabilities_for_action(ACTION_COPY_GROUP_MEMBERSHIPS)
    )
    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    plan = engine.create_group_copy_plan(session, scope, _live(USER2, "Alex"))
    plan, _ = engine.run_preflight(plan, session, users=MagicMock())
    plan = engine.mark_confirmed(plan)
    target = plan.targets[0].target
    stub_result = ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        requested_change="Add group: Communications [x]",
    )
    with patch(
        "mono365.actions.engine.execute_copy_group_memberships",
        return_value=(stub_result,),
    ):
        finished, _, _ = engine.execute(
            plan,
            session,
            MagicMock(spec=GraphMutationClient),
            MagicMock(),
            auth_ops=MagicMock(),
            graph_client=MagicMock(),
            group_copy_scope=scope,
        )
    with pytest.raises(ValueError, match="already"):
        engine.execute(
            finished,
            session,
            MagicMock(spec=GraphMutationClient),
            MagicMock(),
            auth_ops=MagicMock(),
            graph_client=MagicMock(),
            group_copy_scope=scope,
        )


def test_target_scope_mismatch_zero_posts() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid, "U")
    results = execute_copy_group_memberships(
        _target(object_id="wrong-target-id"),
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_scope_source_equals_target_zero_posts() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    scope = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=USER2,
        source_display_name="Alex",
        source_user_principal_name="alex@c.com",
        target_object_id=USER2,
        target_display_name="Alex",
        target_user_principal_name="alex@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id=GROUP_A,
                display_name="G",
                status_label="Security",
                copy_eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                backend=__import__(
                    "mono365.actions.group_membership_copy",
                    fromlist=["GroupMembershipCopyBackend"],
                ).GroupMembershipCopyBackend.GRAPH,
            ),
        ),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    results = execute_copy_group_memberships(
        _target(),
        scope,
        mutation,
        MagicMock(),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_incomplete_fresh_source_read_blocks_post() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    group = _static_group(GROUP_A, "Communications")
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[_classified_read(group), _classified_read()],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        return_value=group,
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[_membership_ids(GROUP_A, complete=False), _membership_ids()],
    ):
        results = execute_copy_group_memberships(
            _target(),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()


def test_incomplete_fresh_target_read_blocks_post() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    group = _static_group(GROUP_A, "Communications")
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[_classified_read(group), _classified_read()],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        return_value=group,
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[_membership_ids(GROUP_A), _membership_ids(complete=False)],
    ):
        results = execute_copy_group_memberships(
            _target(),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()


def test_verification_uses_ids_only_despite_metadata_incomplete() -> None:
    from mono365.actions.group_membership_copy_execution import _verify_membership

    bad_metadata = _classified_read(
        _static_group(GROUP_A, "A"),
        metadata_complete=False,
    )
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        return_value=_membership_ids(GROUP_A),
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        return_value=bad_metadata,
    ):
        result = _verify_membership(
            _target(),
            "step",
            MagicMock(),
            USER2,
            GROUP_A,
            request_id="req-9",
        )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_multi_group_second_blocked_when_source_loses_membership() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    g1 = _static_group(GROUP_A, "A")
    g2 = _static_group(GROUP_B, "B")
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (g1, g2),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A, GROUP_B}),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-a",
        payload=None,
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[_classified_read(g1, g2), _classified_read()],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        side_effect=[g1, g2],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[
            _membership_ids(GROUP_A, GROUP_B),
            _membership_ids(),
            _membership_ids(GROUP_A),
            _membership_ids(GROUP_A),
            _membership_ids(),
        ],
    ):
        results = execute_copy_group_memberships(
            _target(),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_called_once_with(GROUP_A, USER2)


def test_multi_group_second_no_change_when_target_already_has_group() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    g1 = _static_group(GROUP_A, "A")
    g2 = _static_group(GROUP_B, "B")
    u1 = membership_set_from_live(
        _live(USER1, "Allan"),
        (g1, g2),
        membership_complete=True,
        metadata_complete=True,
    )
    u2 = membership_set_from_live(
        _live(USER2, "Alex"),
        (),
        membership_complete=True,
        metadata_complete=True,
    )
    comparison = compare_group_memberships(u1, u2)
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A, GROUP_B}),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-a",
        payload=None,
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[_classified_read(g1, g2), _classified_read()],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        side_effect=[g1, g2],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[
            _membership_ids(GROUP_A, GROUP_B),
            _membership_ids(),
            _membership_ids(GROUP_A),
            _membership_ids(GROUP_A, GROUP_B),
            _membership_ids(GROUP_B),
        ],
    ):
        results = execute_copy_group_memberships(
            _target(),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.NO_CHANGE
    mutation.add_group_member_reference.assert_called_once_with(GROUP_A, USER2)


def test_pre_mutation_user_network_error_blocked_scope() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    users = MagicMock()
    users.get.side_effect = GraphNetworkError(
        GraphErrorDetails(status=None, code="network_error", message="offline")
    )
    mutation = MagicMock(spec=GraphMutationClient)
    results = execute_copy_group_memberships(
        _target(),
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_post_permission_failure_retains_request_id() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    mutation = MagicMock(spec=GraphMutationClient)
    mutation.add_group_member_reference.side_effect = GraphPermissionError(
        GraphErrorDetails(
            status=403,
            code="Authorization_RequestDenied",
            message="denied",
            request_id="req-denied",
        )
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(USER1 if oid == USER1 else USER2, "U")
    group = _static_group(GROUP_A, "Communications")
    with patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_memberships",
        side_effect=[_classified_read(group), _classified_read()],
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_classified_group_metadata",
        return_value=group,
    ), patch(
        "mono365.actions.group_membership_copy_execution.read_direct_group_membership_ids",
        side_effect=[_membership_ids(GROUP_A), _membership_ids()],
    ):
        results = execute_copy_group_memberships(
            _target(),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
        )
    assert results[0].outcome is TargetOutcome.FAILED
    assert results[0].request_id == "req-denied"


def test_pre_mutation_user_request_error_failed_with_request_id() -> None:
    from mono365.actions.group_membership_copy_execution import execute_copy_group_memberships

    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    users = MagicMock()
    users.get.side_effect = GraphRequestError(
        GraphErrorDetails(
            status=503,
            code="ServiceUnavailable",
            message="busy",
            request_id="req-user",
        )
    )
    mutation = MagicMock(spec=GraphMutationClient)
    results = execute_copy_group_memberships(
        _target(),
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.FAILED for r in results)
    assert results[0].request_id == "req-user"
    mutation.add_group_member_reference.assert_not_called()


def test_execute_without_copy_scope_raises_before_executing(qapp) -> None:
    from mono365.actions.audit import ActionAuditStore
    from mono365.actions.plan import ActionStatus
    from mono365.ui.action_state import ActionFlowController

    graph = MagicMock()
    graph.session = _session(
        capabilities=capabilities_for_action(ACTION_COPY_GROUP_MEMBERSHIPS)
    )
    graph.generation = 1
    flow = ActionFlowController(graph, ActionAuditStore(MagicMock()))
    comparison = _comparison_user1_has_group()
    scope = build_group_membership_copy_scope(
        comparison,
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        selected_group_ids=frozenset({GROUP_A}),
    )
    engine = flow._engine
    plan = engine.create_group_copy_plan(
        graph.session,
        scope,
        _live(USER2, "Alex"),
    )
    plan, _ = engine.run_preflight(plan, graph.session, users=MagicMock())
    plan = engine.mark_confirmed(plan)
    flow._plan = plan
    flow._group_copy_scope = None
    with pytest.raises(ValueError, match="scope is missing"):
        flow.execute()
    assert flow._plan.status is not ActionStatus.EXECUTING


def test_action_center_execute_disabled_without_copy_scope(qapp) -> None:
    from mono365.ui.views.action_center import ActionCenterView

    view = ActionCenterView()
    plan = ActionEngine(build_default_registry(), clock=lambda: NOW).create_group_copy_plan(
        _session(capabilities=capabilities_for_action(ACTION_COPY_GROUP_MEMBERSHIPS)),
        build_group_membership_copy_scope(
            _comparison_user1_has_group(),
            tenant_id=TENANT,
            direction=GroupMembershipCopyDirection.USER1_TO_USER2,
            selected_group_ids=frozenset({GROUP_A}),
        ),
        _live(USER2, "Alex"),
    )
    from mono365.actions.plan import ActionPreflight

    view.show_plan(
        plan.with_status(ActionStatus.PREVIEW_READY).with_confirmed(),
        ActionPreflight(True, None, frozenset()),
        group_copy_summary="preview",
        group_copy_ready=False,
    )
    assert not view._execute.isEnabled()

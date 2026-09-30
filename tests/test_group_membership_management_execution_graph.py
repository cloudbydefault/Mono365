"""Manage group memberships Graph execution matrix."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.group_membership_management import (
    GroupMembershipChangeKind,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
)
from mono365.actions.group_membership_management_execution import (
    execute_manage_group_memberships_scope,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationResult
from tests.group_membership_management_helpers import (
    GROUP_A,
    TENANT,
    USER1,
    action_target,
    bypass_global_gate,
    graph_error,
    graph_item,
    membership_ids,
    mutation_ok,
    patch_graph_metadata,
    static_group,
    users_for,
)


@pytest.fixture(autouse=True)
def _bypass_gate(monkeypatch) -> None:
    bypass_global_gate(monkeypatch)


def _minimal_scope(**kwargs) -> GroupMembershipManagementScope:
    defaults = {
        "tenant_id": TENANT,
        "targets": (GroupMembershipManagementTarget(USER1, "Alex", "alex@contoso.com"),),
        "add_items": (graph_item(GROUP_A, "Team", change=GroupMembershipChangeKind.ADD),),
        "remove_items": (),
    }
    defaults.update(kwargs)
    return GroupMembershipManagementScope(**defaults)


def test_graph_add_no_change_when_already_member(monkeypatch) -> None:
    scope = _minimal_scope()
    target = action_target(USER1, "Alex")
    group = static_group(GROUP_A, "Team")
    patch_graph_metadata(monkeypatch, group)
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _client, _uid: membership_ids(GROUP_A),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (target,),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    mutation.add_group_member_reference.assert_not_called()


def test_graph_add_missing_posts_verified_success(monkeypatch) -> None:
    scope = _minimal_scope()
    target = action_target(USER1)
    group = static_group(GROUP_A, "Team")
    patch_graph_metadata(monkeypatch, group)
    reads = [membership_ids(), membership_ids(GROUP_A)]
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: reads.pop(0),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (target,),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS
    mutation.add_group_member_reference.assert_called_once_with(GROUP_A, USER1)


def test_graph_add_membership_read_incomplete_blocked(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: membership_ids(complete=False),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()


def test_graph_add_metadata_changed_blocked(monkeypatch) -> None:
    scope = _minimal_scope()
    protected = static_group(GROUP_A, "Team")
    patch_graph_metadata(monkeypatch, protected)
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.frozen_backend_matches_classification",
        lambda _item, _classified: False,
    )
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: membership_ids(),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()


def test_graph_add_permission_failed(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: membership_ids(),
    )
    mutation = mutation_ok()
    mutation.add_group_member_reference.side_effect = GraphPermissionError(
        graph_error("Denied", request_id="rid-1", status=403, code="Forbidden")
    )
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.FAILED
    assert results[0].request_id == "rid-1"


def test_graph_add_network_ambiguous_present_verified(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    reads = [membership_ids(), membership_ids(GROUP_A)]
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: reads.pop(0),
    )
    mutation = mutation_ok()
    mutation.add_group_member_reference.side_effect = GraphNetworkError(
        graph_error("timeout", code="network")
    )
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[0].verification is VerificationState.VERIFIED_SUCCESS


def test_graph_add_network_ambiguous_absent_uncertain(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    reads = [membership_ids(), membership_ids()]
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: reads.pop(0),
    )
    mutation = mutation_ok()
    mutation.add_group_member_reference.side_effect = GraphNetworkError(
        graph_error("timeout", code="network")
    )
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].verification is VerificationState.VERIFICATION_FAILED


def test_graph_add_request_error_failed(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: membership_ids(),
    )
    mutation = mutation_ok()
    mutation.add_group_member_reference.side_effect = GraphRequestError(
        graph_error("Bad request", request_id="rid-2", status=400, code="BadRequest")
    )
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.FAILED


def test_graph_add_verification_read_incomplete_uncertain(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    reads = [membership_ids(), membership_ids(complete=False)]
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: reads.pop(0),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.UNCERTAIN


def test_graph_add_verification_failed_when_still_missing(monkeypatch) -> None:
    scope = _minimal_scope()
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    reads = [membership_ids(), membership_ids()]
    monkeypatch.setattr(
        "mono365.actions.operations_group_membership.read_direct_group_membership_ids",
        lambda _c, _u: reads.pop(0),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].verification is VerificationState.VERIFICATION_FAILED


def test_graph_remove_present_deletes_verified(monkeypatch) -> None:
    scope = _minimal_scope(
        add_items=(),
        remove_items=(graph_item(GROUP_A, "Team", change=GroupMembershipChangeKind.REMOVE),),
    )
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    member_checks = iter([True, False])
    monkeypatch.setattr(
        "mono365.actions.operations_offboarding._is_member",
        lambda *_a, **_k: next(member_checks),
    )
    mutation = mutation_ok()
    mutation.delete_reference.return_value = GraphMutationResult(
        success=True,
        status=204,
        request_id="req-rm",
        payload=None,
    )
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    mutation.delete_reference.assert_called_once()


def test_graph_remove_already_absent_no_change(monkeypatch) -> None:
    scope = _minimal_scope(
        add_items=(),
        remove_items=(graph_item(GROUP_A, "Team", change=GroupMembershipChangeKind.REMOVE),),
    )
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    monkeypatch.setattr(
        "mono365.actions.operations_offboarding._is_member",
        lambda *_a, **_k: False,
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    mutation.delete_reference.assert_not_called()


def test_graph_remove_read_incomplete_blocked(monkeypatch) -> None:
    scope = _minimal_scope(
        add_items=(),
        remove_items=(graph_item(GROUP_A, "Team", change=GroupMembershipChangeKind.REMOVE),),
    )
    patch_graph_metadata(monkeypatch, static_group(GROUP_A, "Team"))
    monkeypatch.setattr(
        "mono365.actions.operations_offboarding._is_member",
        lambda *_a, **_k: None,
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.UNCERTAIN
    mutation.delete_reference.assert_not_called()

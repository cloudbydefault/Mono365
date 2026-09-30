"""Global gate and execution ordering for manage memberships."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
)
from mono365.actions.group_membership_management_execution import (
    execute_manage_group_memberships_scope,
)
from mono365.actions.offboarding_inventory import ExchangeGroupKind
from mono365.actions.plan import TargetOutcome
from mono365.actions.engine import ActionEngine
from mono365.actions.definitions import ACTION_MANAGE_GROUP_MEMBERSHIPS, build_default_registry
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.graph.auth_mode import AuthProvider
from tests.group_membership_management_helpers import (
    GROUP_A,
    GROUP_B,
    GROUP_C,
    GROUP_D,
    TENANT,
    USER1,
    USER2,
    action_target,
    graph_item,
    membership_ids,
    mutation_ok,
    scope_two_users_add_ab_remove_cd,
    static_group,
    users_for,
    NOW,
)


def _session():
    return GraphSession(
        tenant_id=TENANT,
        account_name="Op",
        username="op@contoso.com",
        home_account_id="home",
        granted_capabilities=frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            }
        ),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id="op",
            display_name="Op",
            user_principal_name="op@contoso.com",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def test_global_gate_blocks_all_mutations_on_exchange_identity_mismatch(monkeypatch) -> None:
    graph_add = graph_item(GROUP_A, "Graph", change=GroupMembershipChangeKind.ADD)
    exchange_remove = GroupMembershipManagementItem(
        change_kind=GroupMembershipChangeKind.REMOVE,
        group_id=GROUP_B,
        display_name="DL",
        status_label="Distribution",
        backend=GroupMembershipBackend.EXCHANGE,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_primary_smtp="dl@contoso.com",
        exchange_canonical_identity="dl@contoso.com",
    )
    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),),
        add_items=(graph_add,),
        remove_items=(exchange_remove,),
    )
    exchange = MagicMock()
    exchange.verify_connection_active.return_value = True
    exchange.ensure_connected_for_tenant.return_value = True
    exchange.worker_client.return_value = MagicMock()
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.fetch_distribution_group",
        lambda *_a, **_k: __import__(
            "mono365.exchange.models", fromlist=["ExchangeGroupSnapshot"]
        ).ExchangeGroupSnapshot(
            identity="dl@contoso.com",
            display_name="DL",
            primary_smtp_address="dl@contoso.com",
            recipient_type_details="MailUniversalDistributionGroup",
            is_dynamic=False,
            external_directory_object_id="wrong-id",
            is_dir_synced=False,
        ),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
        exchange=exchange,
    )
    assert len(results) == 2
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()
    mutation.remove_group_member_reference.assert_not_called()


def test_global_gate_blocks_when_target_user_missing(monkeypatch) -> None:
    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),),
        add_items=(graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD),),
        remove_items=(),
    )
    users = MagicMock()
    from mono365.graph.errors import GraphNotFoundError

    users.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(status=404, code="NotFound", message="gone")
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1),),
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert results[0].outcome is TargetOutcome.BLOCKED
    mutation.add_group_member_reference.assert_not_called()


def test_global_execution_order_adds_then_removes_all_users(monkeypatch) -> None:
    from mono365.actions.plan import ActionTargetResult, VerificationState

    scope = scope_two_users_add_ab_remove_cd()
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.run_global_execution_gate",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    calls: list[tuple[str, str, str]] = []

    def record_add(target, item, mutation, client):
        calls.append(("add", item.group_id, target.object_id or ""))
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="add",
        )

    def record_remove(target, item, mutation, client):
        calls.append(("remove", item.group_id, target.object_id or ""))
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="remove",
        )

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_add_graph_group_membership",
        record_add,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_remove_graph_group_membership",
        record_remove,
    )

    execute_manage_group_memberships_scope(
        (action_target(USER1, "U1"), action_target(USER2, "U2")),
        scope,
        mutation_ok(),
        users_for(USER1, USER2),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    add_calls = [c for c in calls if c[0] == "add"]
    remove_calls = [c for c in calls if c[0] == "remove"]
    assert add_calls == [
        ("add", GROUP_A, USER1),
        ("add", GROUP_A, USER2),
        ("add", GROUP_B, USER1),
        ("add", GROUP_B, USER2),
    ]
    assert remove_calls == [
        ("remove", GROUP_C, USER1),
        ("remove", GROUP_C, USER2),
        ("remove", GROUP_D, USER1),
        ("remove", GROUP_D, USER2),
    ]


def test_engine_rejects_missing_scope_before_execution() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session()
    plan = engine.create_plan(ACTION_MANAGE_GROUP_MEMBERSHIPS, session)
    from mono365.actions.plan import ActionStatus

    plan = (
        plan.with_targets(
            (
                ActionPlanTarget(
                    target=action_target(USER1),
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state="Resolved",
                    current_state="",
                    planned_change="",
                ),
            )
        )
        .with_status(ActionStatus.PREVIEW_READY)
        .with_confirmed()
    )
    with pytest.raises(ValueError, match="scope is missing"):
        engine.execute(
            plan,
            session,
            MagicMock(),
            MagicMock(),
            auth_ops=MagicMock(),
            graph_client=MagicMock(),
            group_management_scope=None,
        )


from mono365.graph.errors import GraphErrorDetails  # noqa: E402

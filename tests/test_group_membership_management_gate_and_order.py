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
    from tests.group_membership_management_helpers import bypass_global_gate

    bypass_global_gate(monkeypatch)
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
        (action_target(USER2, "U2"), action_target(USER1, "U1")),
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


from mono365.graph.errors import GraphErrorDetails, GraphNetworkError  # noqa: E402
from tests.group_membership_management_helpers import graph_error, bypass_global_gate


def _scope_two_users_one_add() -> GroupMembershipManagementScope:
    return GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(
            GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),
            GroupMembershipManagementTarget(USER2, "U2", "u2@contoso.com"),
        ),
        add_items=(graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD),),
        remove_items=(),
    )


def test_target_set_missing_frozen_user_blocks_zero_mutation(monkeypatch) -> None:
    scope = _scope_two_users_one_add()
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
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
    assert results
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    assert "frozen membership scope" in (results[0].safe_error or "").casefold()
    mutation.add_group_member_reference.assert_not_called()


def test_target_set_extra_user_blocks_zero_mutation(monkeypatch) -> None:
    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),),
        add_items=(graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD),),
        remove_items=(),
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER2)),
        scope,
        mutation,
        users_for(USER1, USER2),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_target_set_duplicate_execution_user_blocks(monkeypatch) -> None:
    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),),
        add_items=(graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD),),
        remove_items=(),
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER1)),
        scope,
        mutation,
        users_for(USER1),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_execution_does_not_call_users_get_after_gate(monkeypatch) -> None:
    scope = _scope_two_users_one_add()
    users = users_for(USER1, USER2)
    calls = {"count": 0}
    original_get = users.get

    def counted_get(oid):
        calls["count"] += 1
        return original_get(oid)

    users.get = counted_get  # type: ignore[method-assign]
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_add_graph_group_membership",
        lambda *a, **k: __import__(
            "mono365.actions.plan", fromlist=["ActionTargetResult"]
        ).ActionTargetResult(
            target=a[0],
            outcome=TargetOutcome.NO_CHANGE,
            verification=__import__(
                "mono365.actions.plan", fromlist=["VerificationState"]
            ).VerificationState.NOT_APPLICABLE,
            requested_change="add",
        ),
    )
    execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER2)),
        scope,
        mutation_ok(),
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert calls["count"] == 2


def test_target_set_exact_match_allows_execution(monkeypatch) -> None:
    from mono365.actions.plan import ActionTargetResult, VerificationState

    scope = _scope_two_users_one_add()
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    attempts: list[str] = []

    def record_add(target, item, mutation, client):
        attempts.append(target.object_id or "")
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="add",
        )

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_add_graph_group_membership",
        record_add,
    )
    execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER2)),
        scope,
        mutation_ok(),
        users_for(USER1, USER2),
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert attempts == [USER1, USER2]


def test_global_gate_blocks_all_users_when_second_user_missing(monkeypatch) -> None:
    scope = _scope_two_users_one_add()
    users = MagicMock()
    from mono365.graph.errors import GraphNotFoundError

    def get_user(oid):
        if oid == USER2:
            raise GraphNotFoundError(
                GraphErrorDetails(status=404, code="NotFound", message="gone")
            )
        return users_for(USER1).get(oid)

    users.get.side_effect = get_user
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER2)),
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_global_gate_blocks_on_network_error_for_second_user(monkeypatch) -> None:
    scope = _scope_two_users_one_add()
    users = MagicMock()

    def get_user(oid):
        if oid == USER2:
            raise GraphNetworkError(graph_error("network down", code="timeout"))
        return users_for(USER1).get(oid)

    users.get.side_effect = get_user
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        lambda _c, gid: static_group(gid, "G"),
    )
    mutation = mutation_ok()
    results = execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER2)),
        scope,
        mutation,
        users,
        MagicMock(),
        session_tenant_id=TENANT,
    )
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_global_gate_blocks_late_dynamic_group_before_any_mutation(monkeypatch) -> None:
    from mono365.actions.offboarding_groups import classify_group

    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),),
        add_items=(
            graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD),
            graph_item(GROUP_B, "B", change=GroupMembershipChangeKind.ADD),
        ),
        remove_items=(),
    )

    def meta(_client, gid):
        if gid == GROUP_A:
            return static_group(GROUP_A, "A")
        return classify_group(
            {
                "id": GROUP_B,
                "displayName": "Dynamic",
                "groupTypes": ["DynamicMembership"],
                "securityEnabled": True,
                "mailEnabled": False,
                "onPremisesSyncEnabled": False,
            }
        )

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_gate.read_classified_group_metadata",
        meta,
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
    assert all(r.outcome is TargetOutcome.BLOCKED for r in results)
    mutation.add_group_member_reference.assert_not_called()


def test_mixed_backend_execution_order(monkeypatch) -> None:
    from mono365.actions.offboarding_groups import classify_group
    from mono365.actions.plan import ActionTargetResult, VerificationState

    graph_a = graph_item(GROUP_A, "A", change=GroupMembershipChangeKind.ADD)
    exchange_b = GroupMembershipManagementItem(
        change_kind=GroupMembershipChangeKind.ADD,
        group_id=GROUP_B,
        display_name="DL",
        status_label="Distribution",
        backend=GroupMembershipBackend.EXCHANGE,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_primary_smtp="b@contoso.com",
        exchange_canonical_identity="b@contoso.com",
    )
    graph_c = graph_item(GROUP_C, "C", change=GroupMembershipChangeKind.REMOVE)
    exchange_d = GroupMembershipManagementItem(
        change_kind=GroupMembershipChangeKind.REMOVE,
        group_id=GROUP_D,
        display_name="DL2",
        status_label="Distribution",
        backend=GroupMembershipBackend.EXCHANGE,
        exchange_group_kind=ExchangeGroupKind.DISTRIBUTION,
        exchange_primary_smtp="d@contoso.com",
        exchange_canonical_identity="d@contoso.com",
    )
    scope = GroupMembershipManagementScope(
        tenant_id=TENANT,
        targets=(
            GroupMembershipManagementTarget(USER1, "U1", "u1@contoso.com"),
            GroupMembershipManagementTarget(USER2, "U2", "u2@contoso.com"),
        ),
        add_items=(graph_a, exchange_b),
        remove_items=(graph_c, exchange_d),
    )

    def meta(_client, gid):
        if gid in {GROUP_B, GROUP_D}:
            return classify_group(
                {
                    "id": gid,
                    "displayName": "DL",
                    "groupTypes": [],
                    "securityEnabled": False,
                    "mailEnabled": True,
                    "onPremisesSyncEnabled": False,
                    "mail": f"{gid}@contoso.com",
                }
            )
        return static_group(gid, "G")

    bypass_global_gate(monkeypatch)
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.read_classified_group_metadata",
        meta,
    )
    calls: list[tuple[str, str, str]] = []

    def graph_add(target, item, mutation, client):
        calls.append(("graph-add", item.group_id, target.object_id or ""))
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="ga",
        )

    def graph_remove(target, item, mutation, client):
        calls.append(("graph-rm", item.group_id, target.object_id or ""))
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="gr",
        )

    def ex_add(target, item, exchange, **kwargs):
        calls.append(("ex-add", item.group_id, target.object_id or ""))
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="ea",
        )

    def ex_remove(target, exchange, **kwargs):
        calls.append(("ex-rm", kwargs["frozen_graph_group_id"], target.object_id or ""))
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="er",
        )

    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_add_graph_group_membership",
        graph_add,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_remove_graph_group_membership",
        graph_remove,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_manage_exchange_add_group_membership",
        ex_add,
    )
    monkeypatch.setattr(
        "mono365.actions.group_membership_management_execution.execute_remove_exchange_group_membership",
        ex_remove,
    )
    execute_manage_group_memberships_scope(
        (action_target(USER1), action_target(USER2)),
        scope,
        mutation_ok(),
        users_for(USER1, USER2),
        MagicMock(),
        session_tenant_id=TENANT,
        exchange=MagicMock(),
    )
    assert calls == [
        ("graph-add", GROUP_A, USER1),
        ("graph-add", GROUP_A, USER2),
        ("ex-add", GROUP_B, USER1),
        ("ex-add", GROUP_B, USER2),
        ("graph-rm", GROUP_C, USER1),
        ("graph-rm", GROUP_C, USER2),
        ("ex-rm", GROUP_D, USER1),
        ("ex-rm", GROUP_D, USER2),
    ]

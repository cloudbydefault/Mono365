"""Manage access packages execution ordering and failure continuation."""

from unittest.mock import MagicMock, patch

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
    AccessPackagePolicyKind,
    AccessPackageRemoveAssignment,
    AccessPackageRemoveItem,
    AccessPackageTargetAssignments,
    AccessPackageTargetPreview,
)
from mono365.actions.access_package_management_execution import (
    execute_manage_access_packages_scope,
)
from mono365.actions.definitions import build_default_registry
from mono365.actions.engine import ActionEngine
from mono365.actions.plan import (
    ActionStatus,
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability

from tests.test_action_engine import (
    NOW,
    TARGET,
    FakeUsers,
    _live_user,
    _session,
)

U1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
U2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PKG_A = "package-a"
PKG_B = "package-b"
POLICY_A = "policy-a"
POLICY_B = "policy-b"


def _scope() -> AccessPackageManagementScope:
    return AccessPackageManagementScope(
        tenant_id="tenant-1",
        targets=(
            AccessPackageManagementTarget(U1, "U1", "u1@test"),
            AccessPackageManagementTarget(U2, "U2", "u2@test"),
        ),
        assign_items=(
            AccessPackageAssignItem(
                PKG_A,
                "Package A",
                POLICY_A,
                "Direct A",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
            AccessPackageAssignItem(
                PKG_B,
                "Package B",
                POLICY_B,
                "Direct B",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
        ),
        remove_items=(AccessPackageRemoveItem(PKG_A, "Package A"),),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(
                U1,
                (
                    AccessPackageRemoveAssignment(
                        object_id=U1,
                        access_package_id=PKG_A,
                        package_display_name="Package A",
                        assignment_id="frozen-u1",
                        policy_id=None,
                        policy_display_name=None,
                    ),
                ),
            ),
            AccessPackageTargetAssignments(U2, ()),
        ),
        target_previews=(
            AccessPackageTargetPreview(U1, "U1", 2, 0, 1, 0),
            AccessPackageTargetPreview(U2, "U2", 2, 0, 0, 0),
        ),
    )


def _targets() -> tuple[ActionTarget, ...]:
    return (
        ActionTarget(
            target_type="user",
            object_id=U1,
            display_name="U1",
            user_principal_name="u1@test",
            origin=ActionTargetOrigin.SNAPSHOT,
        ),
        ActionTarget(
            target_type="user",
            object_id=U2,
            display_name="U2",
            user_principal_name="u2@test",
            origin=ActionTargetOrigin.SNAPSHOT,
        ),
    )


def _ok(target, requested_change: str) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        requested_change=requested_change,
    )


def _failed(target, requested_change: str) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=requested_change,
        safe_error="failed",
    )


def test_execution_order_assign_before_remove() -> None:
    scope = _scope()
    calls: list[str] = []

    def fake_assign(target, item, _m, _c, **kwargs):
        calls.append(f"add:{item.access_package_id}:{target.object_id}")
        return _ok(target, "assign")

    def fake_remove(target, frozen, _name, _pkg, _m, _c, **kwargs):
        calls.append(f"remove:{_pkg}:{target.object_id}")
        return _ok(target, "remove")

    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = None
        gate.return_value.ordered_targets = _targets()
        with patch(
            "mono365.actions.access_package_management_execution.execute_assign_access_package",
            side_effect=fake_assign,
        ), patch(
            "mono365.actions.access_package_management_execution.execute_remove_frozen_access_package",
            side_effect=fake_remove,
        ):
            execute_manage_access_packages_scope(
                _targets(),
                scope,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                session_tenant_id="tenant-1",
                granted_capabilities=frozenset(
                    {
                        GraphCapability.USERS_READ,
                        GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
                    }
                ),
            )
    assert calls == [
        f"add:{PKG_A}:{U1}",
        f"add:{PKG_A}:{U2}",
        f"add:{PKG_B}:{U1}",
        f"add:{PKG_B}:{U2}",
        f"remove:{PKG_A}:{U1}",
        f"remove:{PKG_A}:{U2}",
    ]


def test_reversed_action_targets_still_use_frozen_order() -> None:
    scope = _scope()
    calls: list[str] = []

    def fake_assign(target, item, _m, _c, **kwargs):
        calls.append(f"add:{item.access_package_id}:{target.object_id}")
        return _ok(target, "assign")

    def fake_remove(target, frozen, _name, _pkg, _m, _c, **kwargs):
        calls.append(f"remove:{_pkg}:{target.object_id}")
        return _ok(target, "remove")

    reversed_targets = tuple(reversed(_targets()))
    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = None
        gate.return_value.ordered_targets = _targets()
        with patch(
            "mono365.actions.access_package_management_execution.execute_assign_access_package",
            side_effect=fake_assign,
        ), patch(
            "mono365.actions.access_package_management_execution.execute_remove_frozen_access_package",
            side_effect=fake_remove,
        ):
            execute_manage_access_packages_scope(
                reversed_targets,
                scope,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                session_tenant_id="tenant-1",
                granted_capabilities=frozenset(
                    {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
                ),
            )
    assert calls[:4] == [
        f"add:{PKG_A}:{U1}",
        f"add:{PKG_A}:{U2}",
        f"add:{PKG_B}:{U1}",
        f"add:{PKG_B}:{U2}",
    ]


def test_gate_failure_prevents_all_mutation_calls() -> None:
    mutation = MagicMock()
    results = execute_manage_access_packages_scope(
        (*_targets(), ActionTarget(
            target_type="user",
            object_id="extra",
            display_name="X",
            user_principal_name="x@test",
            origin=ActionTargetOrigin.SNAPSHOT,
        )),
        _scope(),
        mutation,
        MagicMock(),
        MagicMock(),
        session_tenant_id="tenant-1",
        granted_capabilities=frozenset(
            {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
        ),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()
    assert results
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_one_assign_failure_does_not_prevent_later_operations() -> None:
    scope = _scope()
    calls: list[str] = []

    def fake_assign(target, item, _m, _c, **kwargs):
        key = f"add:{item.access_package_id}:{target.object_id}"
        calls.append(key)
        if key == f"add:{PKG_A}:{U1}":
            return _failed(target, "assign")
        return _ok(target, "assign")

    def fake_remove(target, frozen, _name, _pkg, _m, _c, **kwargs):
        calls.append(f"remove:{_pkg}:{target.object_id}")
        return _ok(target, "remove")

    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = None
        gate.return_value.ordered_targets = _targets()
        with patch(
            "mono365.actions.access_package_management_execution.execute_assign_access_package",
            side_effect=fake_assign,
        ), patch(
            "mono365.actions.access_package_management_execution.execute_remove_frozen_access_package",
            side_effect=fake_remove,
        ):
            results = execute_manage_access_packages_scope(
                _targets(),
                scope,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                session_tenant_id="tenant-1",
                granted_capabilities=frozenset(
                    {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
                ),
            )
    assert calls == [
        f"add:{PKG_A}:{U1}",
        f"add:{PKG_A}:{U2}",
        f"add:{PKG_B}:{U1}",
        f"add:{PKG_B}:{U2}",
        f"remove:{PKG_A}:{U1}",
        f"remove:{PKG_A}:{U2}",
    ]
    assert results[0].outcome is TargetOutcome.FAILED
    assert results[1].outcome is TargetOutcome.SUCCEEDED
    assert results[-1].outcome is TargetOutcome.SUCCEEDED


def test_one_remove_failure_does_not_change_completed_adds() -> None:
    scope = _scope()
    calls: list[str] = []

    def fake_assign(target, item, _m, _c, **kwargs):
        calls.append(f"add:{item.access_package_id}:{target.object_id}")
        return _ok(target, "assign")

    def fake_remove(target, frozen, _name, _pkg, _m, _c, **kwargs):
        calls.append(f"remove:{_pkg}:{target.object_id}")
        if target.object_id == U1:
            return _failed(target, "remove")
        return _ok(target, "remove")

    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = None
        gate.return_value.ordered_targets = _targets()
        with patch(
            "mono365.actions.access_package_management_execution.execute_assign_access_package",
            side_effect=fake_assign,
        ), patch(
            "mono365.actions.access_package_management_execution.execute_remove_frozen_access_package",
            side_effect=fake_remove,
        ):
            results = execute_manage_access_packages_scope(
                _targets(),
                scope,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                session_tenant_id="tenant-1",
                granted_capabilities=frozenset(
                    {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
                ),
            )
    assert all(row.outcome is TargetOutcome.SUCCEEDED for row in results[:4])
    assert results[4].outcome is TargetOutcome.FAILED
    assert results[5].outcome is TargetOutcome.SUCCEEDED
    assert "add:" in calls[0]
    assert calls.count(f"remove:{PKG_A}:{U2}") == 1


def test_engine_mixed_results_aggregate_partial_without_rollback() -> None:
    from mono365.actions.access_package_management import AccessPackageManagementScope

    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(
        capabilities=frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            }
        )
    )
    scope = AccessPackageManagementScope(
        tenant_id=session.tenant_id,
        targets=(
            AccessPackageManagementTarget(TARGET, "User", "user@example.test"),
        ),
        assign_items=(
            AccessPackageAssignItem(
                "pkg",
                "Package",
                "pol",
                "Direct",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
        ),
        remove_items=(),
        remove_assignments_by_target=(AccessPackageTargetAssignments(TARGET, ()),),
        target_previews=(AccessPackageTargetPreview(TARGET, "User", 1, 0, 0, 0),),
    )
    plan = engine.create_manage_access_packages_plan(
        session,
        scope,
        {TARGET.casefold(): _live_user()},
    )
    plan, _ = engine.run_preflight(plan, session, users=FakeUsers({TARGET: _live_user()}))
    plan = engine.mark_confirmed(plan)
    mixed = (
        ActionTargetResult(
            target=plan.targets[0].target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change="Assign Access Package: Package [pkg] via Direct [pol]",
        ),
        ActionTargetResult(
            target=plan.targets[0].target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="Assign Access Package: Other [other] via Direct [pol]",
            safe_error="failed",
        ),
    )
    with patch(
        "mono365.actions.engine.execute_manage_access_packages_scope",
        return_value=mixed,
    ) as executor:
        finished, execution, _credentials = engine.execute(
            plan,
            session,
            MagicMock(),
            FakeUsers({TARGET: _live_user()}),
            auth_ops=MagicMock(),
            graph_client=MagicMock(),
            access_package_management_scope=scope,
        )
    assert executor.call_count == 1
    assert finished.status is ActionStatus.PARTIAL
    assert execution.status is ActionStatus.PARTIAL
    assert [row.outcome for row in execution.target_results] == [
        TargetOutcome.SUCCEEDED,
        TargetOutcome.FAILED,
    ]


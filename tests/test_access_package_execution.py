"""Manage access packages execution ordering and failure continuation."""

from unittest.mock import MagicMock, patch

import pytest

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
    ActionPlanTarget,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability

from tests.test_action_engine import (
    NOW,
    TARGET,
    TENANT,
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


def _caps():
    return frozenset(
        {
            GraphCapability.USERS_READ,
            GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
        }
    )


def _mixed_assign_scope() -> AccessPackageManagementScope:
    return AccessPackageManagementScope(
        tenant_id=TENANT,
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
        ),
        remove_items=(),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(U1, ()),
            AccessPackageTargetAssignments(U2, ()),
        ),
        target_previews=(
            AccessPackageTargetPreview(U1, "U1", 0, 1, 0, 0),
            AccessPackageTargetPreview(U2, "U2", 1, 0, 0, 0),
        ),
    )


def _confirmed_mixed_assign_plan(engine: ActionEngine, session, scope):
    lives = {U1.casefold(): _live_user(U1), U2.casefold(): _live_user(U2)}
    plan = engine.create_manage_access_packages_plan(session, scope, lives)
    plan, _ = engine.run_preflight(
        plan,
        session,
        users=FakeUsers({U1: _live_user(U1), U2: _live_user(U2)}),
    )
    return engine.mark_confirmed(plan)


def test_engine_passes_full_frozen_target_set_including_no_change() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(capabilities=_caps())
    scope = _mixed_assign_scope()
    plan = _confirmed_mixed_assign_plan(engine, session, scope)
    assert [item.eligibility for item in plan.targets] == [
        TargetEligibility.NO_CHANGE,
        TargetEligibility.ELIGIBLE,
    ]
    captured: dict[str, tuple] = {}

    def _capture(targets, *_args, **_kwargs):
        captured["ids"] = tuple((t.object_id or "").casefold() for t in targets)
        return (
            ActionTargetResult(
                target=targets[0],
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change="assign",
            ),
            ActionTargetResult(
                target=targets[1],
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="assign",
            ),
        )

    with patch(
        "mono365.actions.engine.execute_manage_access_packages_scope",
        side_effect=_capture,
    ) as executor:
        finished, execution, _credentials = engine.execute(
            plan,
            session,
            MagicMock(),
            FakeUsers({U1: _live_user(U1), U2: _live_user(U2)}),
            auth_ops=MagicMock(),
            graph_client=MagicMock(),
            access_package_management_scope=scope,
        )
    assert executor.call_count == 1
    assert captured["ids"] == (U1.casefold(), U2.casefold())
    assert len(execution.target_results) == 2
    assert execution.target_results[0].outcome is TargetOutcome.NO_CHANGE
    assert execution.target_results[1].outcome is TargetOutcome.SUCCEEDED
    assert finished.status is ActionStatus.SUCCEEDED


def test_mixed_assign_real_executor_no_post_for_already_assigned() -> None:
    from mono365.graph.access_packages import (
        AccessPackageAssignmentInfo,
        AccessPackageCatalogRow,
        AccessPackageInfo,
        AccessPackageParsedPolicy,
    )
    from mono365.graph.mutation import GraphMutationResult

    scope = _mixed_assign_scope()
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = GraphMutationResult(
        success=True,
        status=201,
        request_id="http-rid",
        payload={"id": "svc-1"},
        retry_after=1.0,
    )
    users = MagicMock()
    users.get.side_effect = lambda oid: _live_user(oid)
    policy = AccessPackageParsedPolicy(
        policy_id=POLICY_A,
        display_name="Direct A",
        access_package_id=PKG_A,
        policy_record={
            "id": POLICY_A,
            "displayName": "Direct A",
            "allowedTargetScope": "notSpecified",
            "specificAllowedTargets": [],
            "requestorSettings": {
                "enableTargetsToSelfAddAccess": False,
                "enableOnBehalfRequestorsToAddAccess": False,
            },
            "requestApprovalSettings": {"isApprovalRequiredForAdd": False},
            "questions": [],
        },
        expiration_summary=None,
    )
    catalog = (
        AccessPackageCatalogRow(
            package=AccessPackageInfo(PKG_A, "Package A", False),
            policies=(policy,),
        ),
    )
    delivered_u1 = (
        AccessPackageAssignmentInfo(
            assignment_id="a-u1",
            access_package_id=PKG_A,
            package_display_name="Package A",
            policy_id=POLICY_A,
            policy_display_name="Direct A",
            state="delivered",
        ),
    )
    delivered_u2 = (
        AccessPackageAssignmentInfo(
            assignment_id="a-u2",
            access_package_id=PKG_A,
            package_display_name="Package A",
            policy_id=POLICY_A,
            policy_display_name="Direct A",
            state="delivered",
        ),
    )
    u2_reads = {"n": 0}

    def _delivered(_client, user_id):
        if user_id.casefold() == U1.casefold():
            return (delivered_u1, True, None)
        u2_reads["n"] += 1
        if u2_reads["n"] == 1:
            return ((), True, None)
        return (delivered_u2, True, None)

    with patch(
        "mono365.actions.access_package_management_gate.fetch_all_access_package_catalog_rows",
        return_value=(catalog, True),
    ), patch(
        "mono365.actions.operations_access_package_management.discover_delivered_assignments_for_user",
        side_effect=_delivered,
    ), patch(
        "mono365.actions.operations_access_package_management.discover_matching_assignment_requests",
        return_value=((), True, None),
    ), patch(
        "mono365.actions.operations_access_package_management.time.sleep",
    ):
        results = execute_manage_access_packages_scope(
            _targets(),
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            granted_capabilities=_caps(),
        )
    assert mutation.admin_add_access_package.call_count == 1
    assert mutation.admin_add_access_package.call_args.kwargs["target_id"] == U2
    mutation.admin_remove_access_package.assert_not_called()
    assert len(results) == 2
    assert results[0].target.object_id == U1
    assert results[0].outcome is TargetOutcome.NO_CHANGE
    assert results[1].target.object_id == U2
    assert results[1].outcome is TargetOutcome.SUCCEEDED
    assert results[1].verification is VerificationState.VERIFIED_SUCCESS


def test_mixed_remove_both_users_stay_in_target_set() -> None:
    scope = AccessPackageManagementScope(
        tenant_id=TENANT,
        targets=(
            AccessPackageManagementTarget(U1, "U1", "u1@test"),
            AccessPackageManagementTarget(U2, "U2", "u2@test"),
        ),
        assign_items=(),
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
            AccessPackageTargetPreview(U1, "U1", 0, 0, 1, 0),
            AccessPackageTargetPreview(U2, "U2", 0, 0, 0, 1),
        ),
    )
    calls: list[str] = []

    def fake_remove(target, frozen, _name, _pkg, _m, _c, **kwargs):
        calls.append(f"remove:{_pkg}:{target.object_id}:{frozen is not None}")
        if frozen is None:
            return ActionTargetResult(
                target=target,
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change="remove",
            )
        return _ok(target, "remove")

    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = None
        gate.return_value.ordered_targets = _targets()
        with patch(
            "mono365.actions.access_package_management_execution.execute_remove_frozen_access_package",
            side_effect=fake_remove,
        ):
            results = execute_manage_access_packages_scope(
                _targets(),
                scope,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                session_tenant_id=TENANT,
                granted_capabilities=_caps(),
            )
    assert calls == [
        f"remove:{PKG_A}:{U1}:True",
        f"remove:{PKG_A}:{U2}:False",
    ]
    assert len(results) == 2
    assert results[0].outcome is TargetOutcome.SUCCEEDED
    assert results[1].outcome is TargetOutcome.NO_CHANGE


def test_two_packages_two_users_exactly_four_assign_results() -> None:
    scope = _scope()
    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = None
        gate.return_value.ordered_targets = _targets()
        with patch(
            "mono365.actions.access_package_management_execution.execute_assign_access_package",
            side_effect=lambda target, item, *_a, **_k: _ok(target, item.access_package_id),
        ), patch(
            "mono365.actions.access_package_management_execution.execute_remove_frozen_access_package",
            side_effect=lambda target, frozen, *_a, **_k: _ok(target, "remove"),
        ):
            results = execute_manage_access_packages_scope(
                _targets(),
                scope,
                MagicMock(),
                MagicMock(),
                MagicMock(),
                session_tenant_id="tenant-1",
                granted_capabilities=_caps(),
            )
    assign_results = results[:4]
    remove_results = results[4:]
    assert len(assign_results) == 4
    assert len(remove_results) == 2
    assert len(results) == 6


def test_engine_blocked_permission_does_not_post() -> None:
    engine = ActionEngine(build_default_registry(), clock=lambda: NOW)
    session = _session(capabilities=_caps())
    scope = _mixed_assign_scope()
    plan = engine.create_manage_access_packages_plan(
        session,
        scope,
        {U1.casefold(): _live_user(U1), U2.casefold(): _live_user(U2)},
    )
    blocked_targets = tuple(
        ActionPlanTarget(
            target=item.target,
            eligibility=TargetEligibility.BLOCKED_PERMISSION,
            live_state=item.live_state,
            current_state=item.current_state,
            planned_change=item.planned_change,
            block_reason="Required action permissions are not available.",
        )
        for item in plan.targets
    )
    plan = (
        plan.with_targets(blocked_targets)
        .with_status(ActionStatus.PREVIEW_READY)
        .with_confirmed()
    )
    mutation = MagicMock()
    with pytest.raises(ValueError, match="not eligible"):
        engine.execute(
            plan,
            session,
            mutation,
            FakeUsers({U1: _live_user(U1), U2: _live_user(U2)}),
            auth_ops=MagicMock(),
            graph_client=MagicMock(),
            access_package_management_scope=scope,
        )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


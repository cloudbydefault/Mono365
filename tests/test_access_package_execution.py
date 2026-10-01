"""Manage access packages execution ordering and guards."""

from unittest.mock import MagicMock, patch

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackageManagementScope,
    AccessPackageManagementTarget,
    AccessPackagePolicyKind,
    AccessPackageRemoveItem,
    AccessPackageTargetAssignments,
    AccessPackageTargetPreview,
)
from mono365.actions.access_package_management_execution import (
    execute_manage_access_packages_scope,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability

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
        remove_items=(
            AccessPackageRemoveItem(PKG_A, "Package A"),
        ),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(U1, ()),
            AccessPackageTargetAssignments(U2, ()),
        ),
        target_previews=(
            AccessPackageTargetPreview(U1, "U1", 2, 0, 0, 0),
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


def test_global_gate_blocks_extra_target_zero_posts() -> None:
    scope = _scope()
    mutation = MagicMock()
    users = MagicMock()
    client = MagicMock()
    extra = ActionTarget(
        target_type="user",
        object_id="extra",
        display_name="X",
        user_principal_name="x@test",
        origin=ActionTargetOrigin.SNAPSHOT,
    )
    with patch(
        "mono365.actions.access_package_management_execution.run_access_package_global_gate"
    ) as gate:
        gate.return_value.block_message = "mismatch"
        gate.return_value.ordered_targets = _targets()
        results = execute_manage_access_packages_scope(
            (*_targets(), extra),
            scope,
            mutation,
            users,
            client,
            session_tenant_id="tenant-1",
            granted_capabilities=frozenset(
                {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
            ),
        )
    mutation.admin_add_access_package.assert_not_called()
    assert results
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_execution_order_assign_before_remove() -> None:
    scope = _scope()
    mutation = MagicMock()
    users = MagicMock()
    client = MagicMock()
    calls: list[str] = []

    def fake_assign(target, item, _m, _c, **kwargs):
        calls.append(f"add:{item.access_package_id}:{target.object_id}")
        from mono365.actions.plan import ActionTargetResult, VerificationState

        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="x",
        )

    def fake_remove(target, frozen, _name, _pkg, _m, _c, **kwargs):
        calls.append(f"remove:{_pkg}:{target.object_id}")
        from mono365.actions.plan import ActionTargetResult, VerificationState

        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change="x",
        )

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
                mutation,
                users,
                client,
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

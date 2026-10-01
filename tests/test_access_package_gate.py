"""Global gate matrix for manage access packages execution."""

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
from mono365.actions.access_package_management_gate import (
    run_access_package_global_gate,
)
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.access_packages import (
    AccessPackageAssignmentInfo,
    AccessPackageCatalogRow,
    AccessPackageInfo,
    AccessPackageParsedPolicy,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphNotFoundError
from mono365.graph.models import LiveUser

U1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
U2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PKG = "package-a"
POLICY = "policy-a"
FROZEN_ASSIGN = "frozen-assign-1"
TENANT = "tenant-1"
WRITE = frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE})


def _live(object_id: str) -> LiveUser:
    return LiveUser(
        id=object_id,
        display_name="n",
        user_principal_name="u@test",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _direct_policy_record(*, policy_id: str = POLICY) -> dict[str, object]:
    return {
        "id": policy_id,
        "displayName": "Direct",
        "allowedTargetScope": "notSpecified",
        "specificAllowedTargets": [],
        "requestorSettings": {
            "enableTargetsToSelfAddAccess": False,
            "enableOnBehalfRequestorsToAddAccess": False,
        },
        "requestApprovalSettings": {"isApprovalRequiredForAdd": False},
        "questions": [],
    }


def _approval_policy_record() -> dict[str, object]:
    record = _direct_policy_record()
    record["requestApprovalSettings"] = {"isApprovalRequiredForAdd": True}
    return record


def _catalog(
    *,
    package_id: str = PKG,
    policy_id: str = POLICY,
    policy_package_id: str | None = None,
    policy_record: dict[str, object] | None = None,
) -> tuple[AccessPackageCatalogRow, ...]:
    policy = AccessPackageParsedPolicy(
        policy_id=policy_id,
        display_name="Direct",
        access_package_id=policy_package_id or package_id,
        policy_record=policy_record or _direct_policy_record(policy_id=policy_id),
        expiration_summary=None,
    )
    return (
        AccessPackageCatalogRow(
            package=AccessPackageInfo(package_id, "Package A", False),
            policies=(policy,),
        ),
    )


def _frozen_remove(
    object_id: str = U1,
    *,
    assignment_id: str = FROZEN_ASSIGN,
    package_id: str = PKG,
) -> AccessPackageRemoveAssignment:
    return AccessPackageRemoveAssignment(
        object_id=object_id,
        access_package_id=package_id,
        package_display_name="Package A",
        assignment_id=assignment_id,
        policy_id=None,
        policy_display_name=None,
    )


def _scope(
    *,
    removes_u1: tuple[AccessPackageRemoveAssignment, ...] = (),
    removes_u2: tuple[AccessPackageRemoveAssignment, ...] = (),
    include_remove_item: bool = True,
) -> AccessPackageManagementScope:
    if not removes_u1:
        removes_u1 = (_frozen_remove(),)
    return AccessPackageManagementScope(
        tenant_id=TENANT,
        targets=(
            AccessPackageManagementTarget(U1, "U1", "u1@test"),
            AccessPackageManagementTarget(U2, "U2", "u2@test"),
        ),
        assign_items=(
            AccessPackageAssignItem(
                PKG,
                "Package A",
                POLICY,
                "Direct",
                AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
            ),
        ),
        remove_items=(AccessPackageRemoveItem(PKG, "Package A"),)
        if include_remove_item
        else (),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(U1, removes_u1),
            AccessPackageTargetAssignments(U2, removes_u2),
        ),
        target_previews=(
            AccessPackageTargetPreview(U1, "U1", 1, 0, 1, 0),
            AccessPackageTargetPreview(U2, "U2", 1, 0, 0, 0),
        ),
    )


def _action_targets(*, include_u2: bool = True, extra: ActionTarget | None = None) -> tuple[ActionTarget, ...]:
    rows = [
        ActionTarget(
            target_type="user",
            object_id=U1,
            display_name="U1",
            user_principal_name="u1@test",
            origin=ActionTargetOrigin.SNAPSHOT,
        )
    ]
    if include_u2:
        rows.append(
            ActionTarget(
                target_type="user",
                object_id=U2,
                display_name="U2",
                user_principal_name="u2@test",
                origin=ActionTargetOrigin.SNAPSHOT,
            )
        )
    if extra is not None:
        rows.append(extra)
    return tuple(rows)


def _users_ok() -> MagicMock:
    users = MagicMock()
    users.get.side_effect = lambda oid: _live(oid)
    return users


def _delivered(assignment_id: str = FROZEN_ASSIGN, package_id: str = PKG) -> tuple[AccessPackageAssignmentInfo, ...]:
    return (
        AccessPackageAssignmentInfo(
            assignment_id=assignment_id,
            access_package_id=package_id,
            package_display_name="Package A",
            policy_id=None,
            policy_display_name=None,
            state="delivered",
        ),
    )


def _run_gate(
    scope: AccessPackageManagementScope,
    targets: tuple[ActionTarget, ...],
    users: MagicMock,
    *,
    catalog=_catalog(),
    catalog_complete: bool = True,
    delivered=_delivered(),
    delivered_complete: bool = True,
):
    with patch(
        "mono365.actions.access_package_management_gate.fetch_all_access_package_catalog_rows",
        return_value=(catalog, catalog_complete),
    ), patch(
        "mono365.actions.access_package_management_gate.discover_delivered_assignments_for_user",
        return_value=(delivered, delivered_complete, None if delivered_complete else "err"),
    ) as discover:
        result = run_access_package_global_gate(
            scope,
            targets,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            granted_capabilities=WRITE,
        )
    return result, discover


def _run_executor(
    scope: AccessPackageManagementScope,
    targets: tuple[ActionTarget, ...],
    users: MagicMock,
    *,
    catalog=_catalog(),
    catalog_complete: bool = True,
    delivered=_delivered(),
    delivered_complete: bool = True,
):
    mutation = MagicMock()
    with patch(
        "mono365.actions.access_package_management_gate.fetch_all_access_package_catalog_rows",
        return_value=(catalog, catalog_complete),
    ), patch(
        "mono365.actions.access_package_management_gate.discover_delivered_assignments_for_user",
        return_value=(delivered, delivered_complete, None if delivered_complete else "err"),
    ):
        results = execute_manage_access_packages_scope(
            targets,
            scope,
            mutation,
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            granted_capabilities=WRITE,
        )
    return results, mutation


def test_gate_exact_target_set_succeeds() -> None:
    result, _discover = _run_gate(_scope(), _action_targets(), _users_ok())
    assert result.block_message is None


def test_gate_missing_target_blocks_zero_mutations() -> None:
    results, mutation = _run_executor(_scope(), _action_targets(include_u2=False), _users_ok())
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()
    assert results and all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_gate_extra_target_blocks_zero_mutations() -> None:
    extra = ActionTarget(
        target_type="user",
        object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        display_name="X",
        user_principal_name="x@test",
        origin=ActionTargetOrigin.SNAPSHOT,
    )
    results, mutation = _run_executor(_scope(), _action_targets(extra=extra), _users_ok())
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()
    assert all(row.outcome is TargetOutcome.BLOCKED for row in results)


def test_gate_duplicate_target_blocks_zero_mutations() -> None:
    targets = (_action_targets()[0], _action_targets()[0])
    results, mutation = _run_executor(_scope(), targets, _users_ok())
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_unresolved_target_blocks_zero_mutations() -> None:
    unresolved = ActionTarget(
        target_type="user",
        object_id=None,
        display_name="X",
        user_principal_name="x@test",
        origin=ActionTargetOrigin.SNAPSHOT,
    )
    results, mutation = _run_executor(
        _scope(),
        (unresolved, _action_targets()[1]),
        _users_ok(),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_second_user_not_found_blocks() -> None:
    users = MagicMock()
    users.get.side_effect = [_live(U1), GraphNotFoundError(GraphErrorDetails(404, "NotFound", "gone"))]
    results, mutation = _run_executor(_scope(), _action_targets(), users)
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()
    assert users.get.call_count == 2


def test_gate_second_user_network_failure_blocks() -> None:
    users = MagicMock()
    users.get.side_effect = [
        _live(U1),
        GraphNetworkError(GraphErrorDetails(None, "network", "timeout")),
    ]
    results, mutation = _run_executor(_scope(), _action_targets(), users)
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_package_missing_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        catalog=(),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_policy_missing_blocks() -> None:
    catalog = (
        AccessPackageCatalogRow(
            package=AccessPackageInfo(PKG, "Package A", False),
            policies=(),
        ),
    )
    results, mutation = _run_executor(_scope(), _action_targets(), _users_ok(), catalog=catalog)
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_policy_no_longer_direct_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        catalog=_catalog(policy_record=_approval_policy_record()),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_policy_package_mismatch_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        catalog=_catalog(policy_package_id="other-package"),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_frozen_remove_missing_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        delivered=(),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_frozen_assignment_replaced_by_different_id_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        delivered=_delivered("replacement-id"),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_frozen_assignment_package_mismatch_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        delivered=_delivered(FROZEN_ASSIGN, "other-package"),
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_frozen_assignment_target_mismatch_blocks() -> None:
    scope = _scope(removes_u1=(_frozen_remove(object_id=U2),))
    results, mutation = _run_executor(scope, _action_targets(), _users_ok())
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_incomplete_catalog_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        catalog_complete=False,
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_incomplete_delivered_inventory_blocks() -> None:
    results, mutation = _run_executor(
        _scope(),
        _action_targets(),
        _users_ok(),
        delivered_complete=False,
    )
    mutation.admin_add_access_package.assert_not_called()
    mutation.admin_remove_access_package.assert_not_called()


def test_gate_users_get_once_per_frozen_target() -> None:
    users = _users_ok()
    result, _discover = _run_gate(_scope(), _action_targets(), users)
    assert result.block_message is None
    assert users.get.call_count == 2


def test_gate_delivered_inventory_once_per_frozen_user() -> None:
    many = tuple(
        _frozen_remove(assignment_id=f"assign-{index}")
        for index in range(5)
    )
    u2_remove = (_frozen_remove(object_id=U2, assignment_id="u2-assign"),)
    scope = _scope(removes_u1=many, removes_u2=u2_remove)
    delivered_u1 = tuple(
        AccessPackageAssignmentInfo(
            assignment_id=f"assign-{index}",
            access_package_id=PKG,
            package_display_name="Package A",
            policy_id=None,
            policy_display_name=None,
            state="delivered",
        )
        for index in range(5)
    )
    delivered_u2 = _delivered("u2-assign")
    users = _users_ok()
    with patch(
        "mono365.actions.access_package_management_gate.fetch_all_access_package_catalog_rows",
        return_value=(_catalog(), True),
    ), patch(
        "mono365.actions.access_package_management_gate.discover_delivered_assignments_for_user",
        side_effect=[(delivered_u1, True, None), (delivered_u2, True, None)],
    ) as discover:
        result = run_access_package_global_gate(
            scope,
            _action_targets(),
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            granted_capabilities=WRITE,
        )
    assert result.block_message is None
    assert discover.call_count == 2
    assert [call.args[1] for call in discover.call_args_list] == [U1, U2]

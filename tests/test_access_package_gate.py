"""Global gate for manage access packages execution."""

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
from mono365.actions.access_package_management_gate import (
    run_access_package_global_gate,
    validate_execution_target_set,
)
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


def _direct_policy_record() -> dict[str, object]:
    return {
        "id": POLICY,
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


def _catalog() -> tuple[AccessPackageCatalogRow, ...]:
    policy = AccessPackageParsedPolicy(
        policy_id=POLICY,
        display_name="Direct",
        access_package_id=PKG,
        policy_record=_direct_policy_record(),
        expiration_summary=None,
    )
    return (
        AccessPackageCatalogRow(
            package=AccessPackageInfo(PKG, "Package A", False),
            policies=(policy,),
        ),
    )


def _scope_with_frozen_remove() -> AccessPackageManagementScope:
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
        remove_items=(AccessPackageRemoveItem(PKG, "Package A"),),
        remove_assignments_by_target=(
            AccessPackageTargetAssignments(
                U1,
                (
                    AccessPackageRemoveAssignment(
                        object_id=U1,
                        access_package_id=PKG,
                        package_display_name="Package A",
                        assignment_id=FROZEN_ASSIGN,
                        policy_id=None,
                        policy_display_name=None,
                    ),
                ),
            ),
            AccessPackageTargetAssignments(U2, ()),
        ),
        target_previews=(
            AccessPackageTargetPreview(U1, "U1", 1, 0, 1, 0),
            AccessPackageTargetPreview(U2, "U2", 1, 0, 0, 0),
        ),
    )


def _action_targets() -> tuple[ActionTarget, ...]:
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


def test_validate_target_set_exact_match() -> None:
    scope = _scope_with_frozen_remove()
    assert validate_execution_target_set(scope, _action_targets()) is None


def test_validate_target_set_missing_target() -> None:
    scope = _scope_with_frozen_remove()
    only_u1 = (_action_targets()[0],)
    assert validate_execution_target_set(scope, only_u1) is not None


def test_validate_target_set_extra_target() -> None:
    scope = _scope_with_frozen_remove()
    extra = ActionTarget(
        target_type="user",
        object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        display_name="X",
        user_principal_name="x@test",
        origin=ActionTargetOrigin.SNAPSHOT,
    )
    assert validate_execution_target_set(scope, (*_action_targets(), extra)) is not None


def test_validate_target_set_duplicate() -> None:
    scope = _scope_with_frozen_remove()
    dup = _action_targets()[0]
    assert validate_execution_target_set(scope, (dup, dup)) is not None


def test_gate_users_get_once_per_target() -> None:
    scope = _scope_with_frozen_remove()
    users = MagicMock()
    users.get.side_effect = lambda oid: LiveUser(
        id=oid,
        display_name="n",
        user_principal_name="u@test",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    client = MagicMock()
    delivered = (
        AccessPackageAssignmentInfo(
            assignment_id=FROZEN_ASSIGN,
            access_package_id=PKG,
            package_display_name="Package A",
            policy_id=None,
            policy_display_name=None,
            state="delivered",
        ),
    )
    with patch(
        "mono365.actions.access_package_management_gate.fetch_all_access_package_catalog_rows",
        return_value=(_catalog(), True),
    ), patch(
        "mono365.actions.access_package_management_gate.discover_delivered_assignments_for_user",
        return_value=(delivered, True, None),
    ):
        result = run_access_package_global_gate(
            scope,
            _action_targets(),
            users,
            client,
            session_tenant_id=TENANT,
            granted_capabilities=frozenset(
                {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
            ),
        )
    assert result.block_message is None
    assert users.get.call_count == 2


def test_gate_user_not_found_zero_mutations_path() -> None:
    scope = _scope_with_frozen_remove()
    users = MagicMock()
    users.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(404, "NotFound", "gone")
    )
    result = run_access_package_global_gate(
        scope,
        _action_targets(),
        users,
        MagicMock(),
        session_tenant_id=TENANT,
        granted_capabilities=frozenset(
            {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
        ),
    )
    assert result.block_message is not None
    assert users.get.call_count == 1


def test_gate_frozen_remove_assignment_missing_blocks() -> None:
    scope = _scope_with_frozen_remove()
    users = MagicMock()
    users.get.side_effect = lambda oid: LiveUser(
        id=oid,
        display_name="n",
        user_principal_name="u@test",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    with patch(
        "mono365.actions.access_package_management_gate.fetch_all_access_package_catalog_rows",
        return_value=(_catalog(), True),
    ), patch(
        "mono365.actions.access_package_management_gate.discover_delivered_assignments_for_user",
        return_value=([], True, None),
    ):
        result = run_access_package_global_gate(
            scope,
            _action_targets(),
            users,
            MagicMock(),
            session_tenant_id=TENANT,
            granted_capabilities=frozenset(
                {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
            ),
        )
    assert result.block_message is not None
    assert "frozen" in result.block_message.lower() or "no longer matches" in result.block_message.lower()


def test_gate_user_network_failure_blocks() -> None:
    scope = _scope_with_frozen_remove()
    users = MagicMock()
    users.get.side_effect = [
        LiveUser(
            id=U1,
            display_name="n",
            user_principal_name="u@test",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
        GraphNetworkError(GraphErrorDetails(None, "network", "timeout")),
    ]
    result = run_access_package_global_gate(
        scope,
        _action_targets(),
        users,
        MagicMock(),
        session_tenant_id=TENANT,
        granted_capabilities=frozenset(
            {GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}
        ),
    )
    assert result.block_message is not None
    assert users.get.call_count == 2

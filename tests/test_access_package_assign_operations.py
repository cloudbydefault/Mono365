"""adminAdd operation prechecks and outcomes."""

from unittest.mock import MagicMock, patch

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackagePolicyKind,
)
from mono365.actions.operations_access_package_management import execute_assign_access_package
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.access_packages import AccessPackageAssignmentInfo

USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PKG = "package-1"
POLICY = "policy-1"


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=USER,
        display_name="User",
        user_principal_name="u@test",
        origin=ActionTargetOrigin.SNAPSHOT,
    )


def _item() -> AccessPackageAssignItem:
    return AccessPackageAssignItem(
        PKG,
        "Package",
        POLICY,
        "Direct",
        AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
    )


def test_assign_already_delivered_no_post() -> None:
    mutation = MagicMock()
    client = MagicMock()
    delivered = (
        AccessPackageAssignmentInfo(
            assignment_id="a1",
            access_package_id=PKG,
            package_display_name="Package",
            policy_id=POLICY,
            policy_display_name="Direct",
            state="delivered",
        ),
    )
    with patch(
        "mono365.actions.operations_access_package_management.discover_delivered_assignments_for_user",
        return_value=(delivered, True, None),
    ):
        result = execute_assign_access_package(_target(), _item(), mutation, client)
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE
    assert result.verification is VerificationState.NOT_APPLICABLE


def test_assign_request_discovery_incomplete_blocked() -> None:
    mutation = MagicMock()
    with patch(
        "mono365.actions.operations_access_package_management.discover_delivered_assignments_for_user",
        return_value=([], True, None),
    ), patch(
        "mono365.actions.operations_access_package_management.discover_matching_assignment_requests",
        return_value=([], False, "err"),
    ):
        result = execute_assign_access_package(_target(), _item(), mutation, MagicMock())
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED

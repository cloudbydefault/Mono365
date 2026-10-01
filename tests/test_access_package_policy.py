"""Access Package policy classification."""

from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
)


def test_direct_assignment_policy() -> None:
    policy = {
        "allowedTargetScope": "notSpecified",
        "specificAllowedTargets": [],
    }
    assert classify_assignment_policy(policy) is AccessPackagePolicyKind.DIRECT_ASSIGNMENT


def test_approval_required_policy() -> None:
    policy = {
        "allowedTargetScope": "notSpecified",
        "requestApprovalSettings": {"isApprovalRequiredForAdd": True},
    }
    assert classify_assignment_policy(policy) is AccessPackagePolicyKind.APPROVAL_REQUIRED


def test_automatic_policy() -> None:
    policy = {
        "allowedTargetScope": "notSpecified",
        "automaticRequestSettings": {},
    }
    assert classify_assignment_policy(policy) is AccessPackagePolicyKind.AUTOMATIC


def test_unknown_scope_not_direct() -> None:
    policy = {"allowedTargetScope": "specificDirectoryUsers"}
    assert classify_assignment_policy(policy) is AccessPackagePolicyKind.UNSUPPORTED

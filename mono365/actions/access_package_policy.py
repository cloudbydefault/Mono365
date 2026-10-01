"""Access Package assignment policy classification for admin direct assign."""

from __future__ import annotations

from enum import Enum


class AccessPackagePolicyKind(str, Enum):
    DIRECT_ASSIGNMENT = "direct_assignment"
    REQUEST_POLICY = "request_policy"
    APPROVAL_REQUIRED = "approval_required"
    AUTOMATIC = "automatic"
    UNSUPPORTED = "unsupported"


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def classify_assignment_policy(policy: dict[str, object]) -> AccessPackagePolicyKind:
    if not policy:
        return AccessPackagePolicyKind.UNSUPPORTED

    allowed_scope = _text(policy.get("allowedTargetScope")).casefold()
    if allowed_scope and allowed_scope not in {"notspecified", "not_specified"}:
        return AccessPackagePolicyKind.UNSUPPORTED

    specific = policy.get("specificAllowedTargets")
    if isinstance(specific, list) and specific:
        return AccessPackagePolicyKind.UNSUPPORTED

    if policy.get("automaticRequestSettings") is not None:
        return AccessPackagePolicyKind.AUTOMATIC

    requestor = policy.get("requestorSettings")
    if isinstance(requestor, dict):
        if requestor.get("allowCustomAssignmentSchedule"):
            return AccessPackagePolicyKind.REQUEST_POLICY
        if requestor.get("enableTargetsSelfRequest") or requestor.get(
            "enableTargetsToRequestOnBehalf"
        ):
            return AccessPackagePolicyKind.REQUEST_POLICY

    approval = policy.get("requestApprovalSettings")
    if isinstance(approval, dict):
        if approval.get("isApprovalRequiredForAdd"):
            return AccessPackagePolicyKind.APPROVAL_REQUIRED
        if approval.get("isApprovalRequiredForUpdate"):
            return AccessPackagePolicyKind.APPROVAL_REQUIRED

    questions = policy.get("questions")
    if isinstance(questions, list) and questions:
        return AccessPackagePolicyKind.UNSUPPORTED

    expiration = policy.get("expiration")
    if expiration is not None and not isinstance(expiration, dict):
        return AccessPackagePolicyKind.UNSUPPORTED

    if allowed_scope in {"notspecified", "not_specified", ""}:
        return AccessPackagePolicyKind.DIRECT_ASSIGNMENT

    return AccessPackagePolicyKind.UNSUPPORTED


def policy_status_label(kind: AccessPackagePolicyKind) -> str:
    return {
        AccessPackagePolicyKind.DIRECT_ASSIGNMENT: "Direct assignment",
        AccessPackagePolicyKind.REQUEST_POLICY: "Request policy",
        AccessPackagePolicyKind.APPROVAL_REQUIRED: "Approval required",
        AccessPackagePolicyKind.AUTOMATIC: "Automatic",
        AccessPackagePolicyKind.UNSUPPORTED: "Unsupported",
    }[kind]

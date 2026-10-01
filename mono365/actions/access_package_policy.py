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


def policy_expiration_summary(policy: dict[str, object]) -> str | None:
    expiration = policy.get("expiration")
    if expiration is None:
        return None
    if not isinstance(expiration, dict):
        return None
    typ = _text(expiration.get("type"))
    if not typ:
        return "Expiration configured"
    typ_key = typ.casefold()
    if typ_key == "noexpiration":
        return "No expiration"
    end = expiration.get("endDateTime")
    if typ_key == "afterdatetime" and isinstance(end, str) and end:
        return f"Ends {end}"
    duration = expiration.get("duration")
    if typ_key == "afterduration" and duration is not None:
        return f"Duration {duration}"
    if isinstance(end, str) and end:
        return f"{typ} · ends {end}"
    if duration is not None:
        return f"{typ} · duration {duration}"
    return typ


def classify_assignment_policy(policy: dict[str, object]) -> AccessPackagePolicyKind:
    if not policy:
        return AccessPackagePolicyKind.UNSUPPORTED

    if policy.get("automaticRequestSettings") is not None:
        return AccessPackagePolicyKind.AUTOMATIC

    if "questions" not in policy:
        return AccessPackagePolicyKind.UNSUPPORTED
    questions = policy.get("questions")
    if not isinstance(questions, list):
        return AccessPackagePolicyKind.UNSUPPORTED
    if questions:
        return AccessPackagePolicyKind.UNSUPPORTED

    requestor = policy.get("requestorSettings")
    if not isinstance(requestor, dict):
        return AccessPackagePolicyKind.UNSUPPORTED
    if requestor.get("allowCustomAssignmentSchedule"):
        return AccessPackagePolicyKind.REQUEST_POLICY
    if requestor.get("enableTargetsToSelfAddAccess"):
        return AccessPackagePolicyKind.REQUEST_POLICY
    if requestor.get("enableOnBehalfRequestorsToAddAccess"):
        return AccessPackagePolicyKind.REQUEST_POLICY

    approval = policy.get("requestApprovalSettings")
    if not isinstance(approval, dict):
        return AccessPackagePolicyKind.UNSUPPORTED
    if approval.get("isApprovalRequiredForAdd"):
        return AccessPackagePolicyKind.APPROVAL_REQUIRED

    expiration = policy.get("expiration")
    if expiration is not None and not isinstance(expiration, dict):
        return AccessPackagePolicyKind.UNSUPPORTED

    scope = _text(policy.get("allowedTargetScope"))
    if scope.casefold() != "notspecified":
        return AccessPackagePolicyKind.UNSUPPORTED

    if "specificAllowedTargets" not in policy:
        return AccessPackagePolicyKind.UNSUPPORTED
    specific = policy.get("specificAllowedTargets")
    if not isinstance(specific, list):
        return AccessPackagePolicyKind.UNSUPPORTED
    if specific:
        return AccessPackagePolicyKind.UNSUPPORTED

    return AccessPackagePolicyKind.DIRECT_ASSIGNMENT


def policy_status_label(kind: AccessPackagePolicyKind) -> str:
    return {
        AccessPackagePolicyKind.DIRECT_ASSIGNMENT: "Direct assignment",
        AccessPackagePolicyKind.REQUEST_POLICY: "Request policy",
        AccessPackagePolicyKind.APPROVAL_REQUIRED: "Approval required",
        AccessPackagePolicyKind.AUTOMATIC: "Automatic",
        AccessPackagePolicyKind.UNSUPPORTED: "Unsupported",
    }[kind]

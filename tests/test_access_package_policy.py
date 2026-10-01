"""Access Package policy classification."""

from mono365.actions.access_package_policy import (
    AccessPackagePolicyKind,
    classify_assignment_policy,
    policy_expiration_summary,
)


def _direct_policy(**overrides: object) -> dict[str, object]:
    policy: dict[str, object] = {
        "allowedTargetScope": "notSpecified",
        "specificAllowedTargets": [],
        "requestorSettings": {
            "enableTargetsToSelfAddAccess": False,
            "enableOnBehalfRequestorsToAddAccess": False,
        },
        "requestApprovalSettings": {"isApprovalRequiredForAdd": False},
        "questions": [],
    }
    policy.update(overrides)
    return policy


def test_documented_direct_policy_shape() -> None:
    assert classify_assignment_policy(_direct_policy()) is AccessPackagePolicyKind.DIRECT_ASSIGNMENT


def test_missing_allowed_target_scope() -> None:
    policy = _direct_policy()
    del policy["allowedTargetScope"]
    assert classify_assignment_policy(policy) is AccessPackagePolicyKind.UNSUPPORTED


def test_empty_allowed_target_scope() -> None:
    assert (
        classify_assignment_policy(_direct_policy(allowedTargetScope=""))
        is AccessPackagePolicyKind.UNSUPPORTED
    )


def test_specific_allowed_targets_missing() -> None:
    policy = _direct_policy()
    del policy["specificAllowedTargets"]
    assert classify_assignment_policy(policy) is AccessPackagePolicyKind.UNSUPPORTED


def test_specific_allowed_targets_non_empty() -> None:
    assert (
        classify_assignment_policy(
            _direct_policy(specificAllowedTargets=[{"id": "x"}])
        )
        is AccessPackagePolicyKind.UNSUPPORTED
    )


def test_self_add_enabled() -> None:
    assert (
        classify_assignment_policy(
            _direct_policy(
                requestorSettings={
                    "enableTargetsToSelfAddAccess": True,
                    "enableOnBehalfRequestorsToAddAccess": False,
                }
            )
        )
        is AccessPackagePolicyKind.REQUEST_POLICY
    )


def test_on_behalf_add_enabled() -> None:
    assert (
        classify_assignment_policy(
            _direct_policy(
                requestorSettings={
                    "enableTargetsToSelfAddAccess": False,
                    "enableOnBehalfRequestorsToAddAccess": True,
                }
            )
        )
        is AccessPackagePolicyKind.REQUEST_POLICY
    )


def test_approval_required_for_add() -> None:
    assert (
        classify_assignment_policy(
            _direct_policy(
                requestApprovalSettings={"isApprovalRequiredForAdd": True}
            )
        )
        is AccessPackagePolicyKind.APPROVAL_REQUIRED
    )


def test_automatic_request_settings() -> None:
    assert (
        classify_assignment_policy(
            _direct_policy(automaticRequestSettings={})
        )
        is AccessPackagePolicyKind.AUTOMATIC
    )


def test_questions_non_empty() -> None:
    assert (
        classify_assignment_policy(_direct_policy(questions=[{"id": "q1"}]))
        is AccessPackagePolicyKind.UNSUPPORTED
    )


def test_malformed_requestor_settings() -> None:
    assert (
        classify_assignment_policy(_direct_policy(requestorSettings="bad"))
        is AccessPackagePolicyKind.UNSUPPORTED
    )


def test_malformed_approval_settings() -> None:
    assert (
        classify_assignment_policy(_direct_policy(requestApprovalSettings="bad"))
        is AccessPackagePolicyKind.UNSUPPORTED
    )


def test_malformed_expiration() -> None:
    assert (
        classify_assignment_policy(_direct_policy(expiration="bad"))
        is AccessPackagePolicyKind.UNSUPPORTED
    )


def test_expiration_summary_preserved() -> None:
    summary = policy_expiration_summary(
        {"expiration": {"type": "afterDuration", "duration": "P365D"}}
    )
    assert summary == "Duration P365D"


def test_no_expiration_renders_human_readable() -> None:
    summary = policy_expiration_summary(
        {"expiration": {"type": "noExpiration"}}
    )
    assert summary == "No expiration"


def test_after_datetime_renders_human_readable() -> None:
    summary = policy_expiration_summary(
        {
            "expiration": {
                "type": "afterDateTime",
                "endDateTime": "2026-12-31T00:00:00Z",
            }
        }
    )
    assert summary == "Ends 2026-12-31T00:00:00Z"

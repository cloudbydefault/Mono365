"""adminRemove management-operation matrix."""

from unittest.mock import MagicMock, patch

from mono365.actions.access_package_management import AccessPackageRemoveAssignment
from mono365.actions.operations_access_package_management import (
    execute_remove_frozen_access_package,
)
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.access_packages import AccessPackageAssignmentInfo
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.mutation import GraphMutationResult

USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PKG = "package-1"
ASSIGNMENT = "frozen-assign-1"


class AdvancingClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=USER,
        display_name="User",
        user_principal_name="u@test",
        origin=ActionTargetOrigin.SNAPSHOT,
    )


def _frozen(*, object_id: str = USER, package_id: str = PKG) -> AccessPackageRemoveAssignment:
    return AccessPackageRemoveAssignment(
        object_id=object_id,
        access_package_id=package_id,
        package_display_name="Package",
        assignment_id=ASSIGNMENT,
        policy_id=None,
        policy_display_name=None,
    )


def _row(*, assignment_id: str = ASSIGNMENT, package_id: str = PKG) -> AccessPackageAssignmentInfo:
    return AccessPackageAssignmentInfo(
        assignment_id=assignment_id,
        access_package_id=package_id,
        package_display_name="Package",
        policy_id=None,
        policy_display_name=None,
        state="delivered",
    )


def _ok_remove() -> GraphMutationResult:
    return GraphMutationResult(
        success=True,
        status=201,
        request_id="http-rid",
        payload={"id": "rm-1"},
        retry_after=1.0,
    )


def _execute(mutation, frozen, *, delivered, verify=None, clock=None):
    clock = clock or AdvancingClock()
    with patch(
        "mono365.actions.operations_access_package_management.discover_delivered_assignments_for_user",
        side_effect=delivered,
    ), patch(
        "mono365.actions.operations_offboarding_advanced.discover_access_packages",
        side_effect=verify or delivered,
    ):
        return execute_remove_frozen_access_package(
            _target(),
            frozen,
            "Package",
            PKG,
            mutation,
            MagicMock(),
            sleep=clock.sleep,
            clock=clock,
        )


def test_remove_no_frozen_assignment_no_post() -> None:
    mutation = MagicMock()
    result = _execute(mutation, None, delivered=[])
    mutation.admin_remove_access_package.assert_not_called()
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE
    assert result.verification is VerificationState.NOT_APPLICABLE
    assert result.step_label == "Remove package: Package"
    assert PKG in (result.requested_change or "")


def test_remove_exact_assignment_already_gone() -> None:
    mutation = MagicMock()
    result = _execute(mutation, _frozen(), delivered=[((), True, None)])
    mutation.admin_remove_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_remove_delivered_read_incomplete_blocked() -> None:
    mutation = MagicMock()
    result = _execute(mutation, _frozen(), delivered=[((), False, "err")])
    mutation.admin_remove_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED


def test_remove_target_mismatch_blocked() -> None:
    mutation = MagicMock()
    result = _execute(
        mutation,
        _frozen(object_id="other-user"),
        delivered=[((_row(),), True, None)],
    )
    mutation.admin_remove_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED
    assert "user" in (result.safe_error or "").lower()


def test_remove_package_mismatch_blocked() -> None:
    mutation = MagicMock()
    result = _execute(
        mutation,
        _frozen(),
        delivered=[((_row(package_id="other-package"),), True, None)],
    )
    mutation.admin_remove_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED
    assert "package" in (result.safe_error or "").lower()


def test_remove_disappears_verified_success() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.return_value = _ok_remove()
    result = _execute(
        mutation,
        _frozen(),
        delivered=[((_row(),), True, None)],
        verify=[((), True, None)],
    )
    assert mutation.admin_remove_access_package.call_count == 1
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    assert result.request_id == "http-rid"
    assert ASSIGNMENT in (result.requested_change or "")
    assert result.step_label == "Remove package: Package"


def test_remove_accepted_still_present_delayed() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.return_value = _ok_remove()
    still = MagicMock()
    still.assignment_id = ASSIGNMENT
    result = _execute(
        mutation,
        _frozen(),
        delivered=[((_row(),), True, None)],
        verify=lambda *_a, **_k: ((still,), True, None),
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.ACKNOWLEDGED_DELAYED


def test_remove_permission_preserves_request_id() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.side_effect = GraphPermissionError(
        GraphErrorDetails(403, "denied", "nope", request_id="rm-403")
    )
    result = _execute(mutation, _frozen(), delivered=[((_row(),), True, None)])
    assert result.outcome is TargetOutcome.FAILED
    assert result.request_id == "rm-403"
    mutation.admin_add_access_package.assert_not_called()


def test_remove_request_error_preserves_request_id() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.side_effect = GraphRequestError(
        GraphErrorDetails(400, "bad", "invalid", request_id="rm-400")
    )
    result = _execute(mutation, _frozen(), delivered=[((_row(),), True, None)])
    assert result.outcome is TargetOutcome.FAILED
    assert result.request_id == "rm-400"
    assert result.safe_error == "invalid"


def test_remove_network_absent_verified_success() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down", request_id="net-1")
    )
    gone = MagicMock()
    gone.assignment_id = "other"
    result = _execute(
        mutation,
        _frozen(),
        delivered=[((_row(),), True, None)],
        verify=[((gone,), True, None)],
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    assert mutation.admin_remove_access_package.call_count == 1


def test_remove_network_still_present_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    still = MagicMock()
    still.assignment_id = ASSIGNMENT
    result = _execute(
        mutation,
        _frozen(),
        delivered=[((_row(),), True, None)],
        verify=[((still,), True, None)],
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert result.verification is VerificationState.UNCERTAIN


def test_remove_network_unreadable_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    result = _execute(
        mutation,
        _frozen(),
        delivered=[((_row(),), True, None)],
        verify=[((), False, "err")],
    )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_remove_never_calls_admin_add_or_retries() -> None:
    mutation = MagicMock()
    mutation.admin_remove_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    still = MagicMock()
    still.assignment_id = ASSIGNMENT
    _execute(
        mutation,
        _frozen(),
        delivered=[((_row(),), True, None)],
        verify=[((still,), True, None)],
    )
    mutation.admin_add_access_package.assert_not_called()
    assert mutation.admin_remove_access_package.call_count == 1

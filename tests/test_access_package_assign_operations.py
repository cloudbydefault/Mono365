"""adminAdd operation prechecks, polling, and ambiguity outcomes."""

from unittest.mock import MagicMock, patch

from mono365.actions.access_package_management import (
    AccessPackageAssignItem,
    AccessPackagePolicyKind,
)
from mono365.actions.operations_access_package_management import execute_assign_access_package
from mono365.actions.plan import TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.access_packages import AccessPackageAssignmentInfo, AccessPackageRequestInfo
from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationResult

USER = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PKG = "package-1"
POLICY = "policy-1"
UNKNOWN_STATE_DETAIL = (
    "Matching Access Package request state could not be interpreted safely."
)


class AdvancingClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class AfterPrecheck:
    def __init__(self, later, *, precheck=None) -> None:
        self.n = 0
        self.precheck = precheck if precheck is not None else ((), True, None)
        self.later = later

    def __call__(self, *_args, **_kwargs):
        self.n += 1
        if self.n == 1:
            return self.precheck
        if callable(self.later):
            return self.later()
        return self.later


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


def _delivered_row() -> AccessPackageAssignmentInfo:
    return AccessPackageAssignmentInfo(
        assignment_id="a1",
        access_package_id=PKG,
        package_display_name="Package",
        policy_id=POLICY,
        policy_display_name="Direct",
        state="delivered",
    )


def _request(request_id: str, state: str) -> AccessPackageRequestInfo:
    return AccessPackageRequestInfo(
        request_id=request_id,
        state=state,
        request_type="adminAdd",
        target_id=USER,
        access_package_id=PKG,
        assignment_policy_id=POLICY,
    )


def _ok_post(*, service_id: str = "svc-1") -> GraphMutationResult:
    return GraphMutationResult(
        success=True,
        status=201,
        request_id="http-rid",
        payload={"id": service_id},
        retry_after=1.0,
    )


def _run(mutation, *, delivered=None, requests=None, request_by_id=None, clock=None):
    clock = clock or AdvancingClock()
    if delivered is None:
        delivered_side = [((), True, None)]
    elif callable(delivered):
        delivered_side = delivered
    else:
        delivered_side = delivered
    if requests is None:
        request_side = [((), True, None)]
    elif callable(requests):
        request_side = requests
    else:
        request_side = requests
    if request_by_id is None:
        by_id_side = lambda *_a, **_k: (None, True, None)
    else:
        by_id_side = request_by_id
    with patch(
        "mono365.actions.operations_access_package_management.discover_delivered_assignments_for_user",
        side_effect=delivered_side,
    ), patch(
        "mono365.actions.operations_access_package_management.discover_matching_assignment_requests",
        side_effect=request_side,
    ), patch(
        "mono365.actions.operations_access_package_management.get_access_package_assignment_request",
        side_effect=by_id_side,
    ):
        return execute_assign_access_package(
            _target(),
            _item(),
            mutation,
            MagicMock(),
            sleep=clock.sleep,
            clock=clock,
        )


def test_assign_already_delivered_no_post() -> None:
    mutation = MagicMock()
    result = _run(mutation, delivered=[((_delivered_row(),), True, None)])
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE
    assert result.verification is VerificationState.NOT_APPLICABLE
    assert PKG in (result.requested_change or "")
    assert POLICY in (result.requested_change or "")
    assert result.step_label == "Assign package: Package"


def test_assign_active_submitted_no_post() -> None:
    mutation = MagicMock()
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((_request("old", "submitted"),), True, None)],
    )
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE
    assert result.safe_error == "Matching Access Package request is already in progress."


def test_assign_active_delivering_no_post() -> None:
    mutation = MagicMock()
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((_request("old", "delivering"),), True, None)],
    )
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.NO_CHANGE


def test_assign_unknown_request_state_blocked() -> None:
    mutation = MagicMock()
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((_request("old", "futureState"),), True, None)],
    )
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED
    assert result.safe_error == UNKNOWN_STATE_DETAIL


def test_assign_empty_request_state_blocked() -> None:
    mutation = MagicMock()
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((_request("old", ""),), True, None)],
    )
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED
    assert result.safe_error == UNKNOWN_STATE_DETAIL


def test_assign_request_discovery_incomplete_blocked() -> None:
    mutation = MagicMock()
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((), False, "err")],
    )
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED


def test_assign_delivered_discovery_incomplete_blocked() -> None:
    mutation = MagicMock()
    result = _run(mutation, delivered=[((), False, "err")])
    mutation.admin_add_access_package.assert_not_called()
    assert result.outcome is TargetOutcome.BLOCKED


def test_assign_post_delivered_during_poll() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=[
            ((), True, None),
            ((_delivered_row(),), True, None),
        ],
        requests=[((), True, None)],
    )
    assert mutation.admin_add_access_package.call_count == 1
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    assert result.request_id == "http-rid"


def test_assign_post_active_then_delivered() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=[
            ((), True, None),
            ((), True, None),
            ((_delivered_row(),), True, None),
        ],
        request_by_id=lambda *_a, **_k: (_request("svc-1", "submitted"), True, None),
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS


def test_assign_post_active_through_timeout_delayed() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        request_by_id=lambda *_a, **_k: (_request("svc-1", "submitted"), True, None),
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.ACKNOWLEDGED_DELAYED
    assert "still in progress" in (result.safe_error or "")


def test_assign_post_delivery_failed() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        request_by_id=lambda *_a, **_k: (_request("svc-1", "deliveryFailed"), True, None),
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.verification is VerificationState.VERIFICATION_FAILED
    assert "deliveryfailed" in (result.safe_error or "")


def test_assign_post_denied() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        request_by_id=lambda *_a, **_k: (_request("svc-1", "denied"), True, None),
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.verification is VerificationState.VERIFICATION_FAILED
    assert "denied" in (result.safe_error or "")


def test_assign_post_canceled() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        request_by_id=lambda *_a, **_k: (_request("svc-1", "canceled"), True, None),
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.verification is VerificationState.VERIFICATION_FAILED
    assert "canceled" in (result.safe_error or "")


def test_assign_permission_error_preserves_request_id() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphPermissionError(
        GraphErrorDetails(403, "denied", "nope", request_id="perm-1")
    )
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((), True, None)],
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.request_id == "perm-1"
    assert "Entitlement Management" in (result.safe_error or "")


def test_assign_request_error_preserves_request_id() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphRequestError(
        GraphErrorDetails(400, "bad", "invalid body", request_id="req-1")
    )
    result = _run(
        mutation,
        delivered=[((), True, None)],
        requests=[((), True, None)],
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.request_id == "req-1"
    assert result.safe_error == "invalid body"


def test_assign_network_ambiguity_delivered() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down", request_id="net-1")
    )
    result = _run(
        mutation,
        delivered=[
            ((), True, None),
            ((_delivered_row(),), True, None),
        ],
        requests=[((), True, None)],
    )
    assert mutation.admin_add_access_package.call_count == 1
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    assert result.request_id == "net-1"


def test_assign_network_new_active_then_timeout_delayed() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        requests=AfterPrecheck(((_request("new-1", "submitted"),), True, None)),
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.ACKNOWLEDGED_DELAYED


def test_assign_network_new_active_then_failed() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    later = iter(
        [
            ((_request("new-1", "submitted"),), True, None),
            ((_request("new-1", "deliveryFailed"),), True, None),
        ]
    )
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        requests=AfterPrecheck(
            lambda: next(later, ((_request("new-1", "deliveryFailed"),), True, None))
        ),
    )
    assert result.outcome is TargetOutcome.FAILED
    assert result.verification is VerificationState.VERIFICATION_FAILED


def test_assign_network_only_old_request_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    old = _request("old-1", "denied")
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        requests=AfterPrecheck(((old,), True, None), precheck=((old,), True, None)),
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert result.verification is VerificationState.UNCERTAIN


def test_assign_network_no_evidence_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    result = _run(
        mutation,
        delivered=lambda *_a, **_k: ((), True, None),
        requests=lambda *_a, **_k: ((), True, None),
    )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_assign_network_unreadable_verification_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    result = _run(
        mutation,
        delivered=[((), True, None), ((), False, "err")],
        requests=[((), True, None), ((), False, "err")],
    )
    assert result.outcome is TargetOutcome.UNCERTAIN


def test_assign_network_multiple_new_requests_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        requests=AfterPrecheck(
            (
                (_request("new-a", "submitted"), _request("new-b", "submitted")),
                True,
                None,
            )
        ),
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert mutation.admin_add_access_package.call_count == 1


def test_assign_post_never_retried_on_network() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "down")
    )
    _run(
        mutation,
        delivered=lambda *_a, **_k: ((), True, None),
        requests=lambda *_a, **_k: ((), True, None),
    )
    assert mutation.admin_add_access_package.call_count == 1


def test_assign_prefers_returned_service_request_id() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post(service_id="svc-ours")
    seen: list[str] = []

    def by_id(_client, rid, **_kwargs):
        seen.append(rid)
        return (_request(rid, "submitted"), True, None)

    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        request_by_id=by_id,
    )
    assert seen
    assert seen[0] == "svc-ours"
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.ACKNOWLEDGED_DELAYED


def test_assign_unreadable_assignment_without_request_is_uncertain() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post()
    result = _run(
        mutation,
        delivered=[((), True, None), ((), False, "err")],
        request_by_id=lambda *_a, **_k: (None, False, "err"),
    )
    assert result.outcome is TargetOutcome.UNCERTAIN
    assert mutation.admin_add_access_package.call_count == 1


def test_assign_post_submitted_then_delivering_then_delivered() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post(service_id="R1")
    states = iter(["submitted", "delivering"])

    def by_id(_client, rid, **_kwargs):
        assert rid == "R1"
        return (_request(rid, next(states)), True, None)

    result = _run(
        mutation,
        delivered=[
            ((), True, None),
            ((), True, None),
            ((), True, None),
            ((_delivered_row(),), True, None),
        ],
        request_by_id=by_id,
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.VERIFIED_SUCCESS
    assert result.request_id == "http-rid"


def test_assign_post_exact_request_delivering_through_timeout() -> None:
    mutation = MagicMock()
    mutation.admin_add_access_package.return_value = _ok_post(service_id="R1")
    result = _run(
        mutation,
        delivered=AfterPrecheck(((), True, None)),
        request_by_id=lambda *_a, **_k: (_request("R1", "delivering"), True, None),
    )
    assert result.outcome is TargetOutcome.SUCCEEDED
    assert result.verification is VerificationState.ACKNOWLEDGED_DELAYED

"""Access Package assignment request discovery."""

from unittest.mock import MagicMock, patch

from mono365.graph.access_packages import (
    AccessPackageRequestInfo,
    active_assignment_request_exists,
    discover_assignment_requests_for_package,
    discover_matching_assignment_requests,
    normalize_request_state,
    request_is_in_progress,
    request_state_is_unknown,
)

PKG = "package-1"
TARGET = "user-1"
POLICY = "policy-1"


def _request_graph_row(
    *,
    request_id: str = "req-1",
    state: str = "submitted",
    target_id: str = TARGET,
    policy_id: str = POLICY,
    package_id: str = PKG,
) -> dict[str, object]:
    return {
        "id": request_id,
        "state": state,
        "requestType": "adminAdd",
        "accessPackage": {"id": package_id},
        "assignment": {
            "targetId": target_id,
            "assignmentPolicyId": policy_id,
            "accessPackage": {"id": package_id},
        },
    }


def _request_info(
    *,
    request_id: str = "req-1",
    state: str = "submitted",
    target_id: str = TARGET,
    policy_id: str = POLICY,
    package_id: str = PKG,
) -> AccessPackageRequestInfo:
    return AccessPackageRequestInfo(
        request_id=request_id,
        state=state,
        request_type="adminAdd",
        target_id=target_id,
        access_package_id=package_id,
        assignment_policy_id=policy_id,
    )


def test_uses_package_scoped_filter() -> None:
    client = MagicMock()
    captured: dict = {}

    def fake_fetch(_client, path, *, params):
        captured["path"] = path
        captured["params"] = params
        return ((), True)

    with patch(
        "mono365.graph.access_packages.fetch_entitlement_collection",
        side_effect=fake_fetch,
    ):
        discover_assignment_requests_for_package(client, PKG)
    assert "assignmentRequests" in captured["path"]
    assert captured["params"]["$filter"] == f"accessPackage/id eq '{PKG}'"
    assert "assignment/targetId" not in captured["params"]["$filter"]


def test_expands_assignment_relationship() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.access_packages.fetch_entitlement_collection",
        return_value=((_request_graph_row(),), True),
    ) as fetcher:
        discover_assignment_requests_for_package(client, PKG)
    assert fetcher.call_args.kwargs["params"]["$expand"] == "accessPackage,assignment"


def test_local_target_match() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.access_packages.discover_assignment_requests_for_package",
        return_value=((_request_info(),), True, None),
    ):
        rows, complete, error = discover_matching_assignment_requests(
            client,
            target_id=TARGET,
            access_package_id=PKG,
            assignment_policy_id=POLICY,
        )
    assert error is None
    assert complete is True
    assert len(rows) == 1


def test_different_target_ignored() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.access_packages.discover_assignment_requests_for_package",
        return_value=((_request_info(target_id="other"),), True, None),
    ):
        rows, _, _ = discover_matching_assignment_requests(
            client,
            target_id=TARGET,
            access_package_id=PKG,
            assignment_policy_id=POLICY,
        )
    assert rows == ()


def test_in_progress_states() -> None:
    for state in (
        "submitted",
        "pendingApproval",
        "delivering",
        "scheduled",
        "partiallyDelivered",
    ):
        assert request_is_in_progress(state)


def test_terminal_states_not_in_progress() -> None:
    for state in ("denied", "canceled", "deliveryFailed"):
        assert not request_is_in_progress(state)


def test_unknown_state_conservative() -> None:
    assert request_state_is_unknown("unknownFutureValue")


def test_permission_failure_unreadable() -> None:
    from mono365.graph.errors import GraphErrorDetails, GraphPermissionError

    client = MagicMock()
    with patch(
        "mono365.graph.access_packages.discover_matching_assignment_requests",
        return_value=((), False, "denied"),
    ):
        exists, complete = active_assignment_request_exists(
            client,
            target_id=TARGET,
            access_package_id=PKG,
            assignment_policy_id=POLICY,
        )
    assert exists is None
    assert complete is False


def test_active_request_true() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.access_packages.discover_matching_assignment_requests",
        return_value=((_request_info(state="submitted"),), True, None),
    ):
        exists, complete = active_assignment_request_exists(
            client,
            target_id=TARGET,
            access_package_id=PKG,
            assignment_policy_id=POLICY,
        )
    assert exists is True
    assert complete is True


def test_normalize_request_state_casefold() -> None:
    assert normalize_request_state("PendingApproval") == "pendingapproval"

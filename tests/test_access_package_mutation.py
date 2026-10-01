"""Graph mutation boundary for Access Package assignment requests."""

import pytest

from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient
from tests.test_graph_mutation import FakeAuth, FakeHttp, FakeResponse


def test_admin_add_posts_fixed_endpoint() -> None:
    auth = FakeAuth()
    http = FakeHttp([FakeResponse(201, json_data={"id": "req-1"}, headers={"request-id": "rid"})])
    client = GraphMutationClient(auth, http=http)
    result = client.admin_add_access_package(
        target_id="user-1",
        assignment_policy_id="policy-1",
        access_package_id="package-1",
    )
    assert result.success
    url, kwargs = http.post_calls[0]
    assert url.endswith("/identityGovernance/entitlementManagement/assignmentRequests")
    assert kwargs["json"] == {
        "requestType": "adminAdd",
        "assignment": {
            "targetId": "user-1",
            "assignmentPolicyId": "policy-1",
            "accessPackageId": "package-1",
        },
    }
    assert auth.calls == [frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE})]


def test_admin_remove_body() -> None:
    auth = FakeAuth()
    http = FakeHttp([FakeResponse(201, json_data={}, headers={"request-id": "rid"})])
    client = GraphMutationClient(auth, http=http)
    client.admin_remove_access_package(assignment_id="assign-1")
    _, kwargs = http.post_calls[0]
    assert kwargs["json"] == {
        "requestType": "adminRemove",
        "assignment": {"id": "assign-1"},
    }


def test_admin_add_rejects_empty_ids() -> None:
    client = GraphMutationClient(FakeAuth(), http=FakeHttp([]))
    with pytest.raises(ValueError):
        client.admin_add_access_package(
            target_id="",
            assignment_policy_id="p",
            access_package_id="pkg",
        )


def test_admin_add_permission_preserves_request_id() -> None:
    auth = FakeAuth()
    http = FakeHttp(
        [
            FakeResponse(
                403,
                json_data={"error": {"code": "denied", "message": "nope"}},
                headers={"request-id": "req-403"},
            )
        ]
    )
    client = GraphMutationClient(auth, http=http)
    with pytest.raises(GraphPermissionError) as error:
        client.admin_add_access_package(
            target_id="u",
            assignment_policy_id="p",
            access_package_id="pkg",
        )
    assert error.value.details.request_id == "req-403"


def test_admin_add_network_does_not_retry() -> None:
    import requests

    from mono365.graph.errors import GraphNetworkError

    auth = FakeAuth()

    class FailingHttp:
        def __init__(self) -> None:
            self.post_calls: list[tuple[str, dict]] = []

        def post(self, url, **kwargs):
            self.post_calls.append((url, kwargs))
            raise requests.ConnectionError("down")

    http = FailingHttp()
    client = GraphMutationClient(auth, http=http)
    with pytest.raises(GraphNetworkError):
        client.admin_add_access_package(
            target_id="u",
            assignment_policy_id="p",
            access_package_id="pkg",
        )
    assert len(http.post_calls) == 1

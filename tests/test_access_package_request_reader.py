"""GET-by-id Access Package assignment request reader."""

from unittest.mock import MagicMock

import pytest

from mono365.graph.access_packages import get_access_package_assignment_request
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
)

PKG = "package-1"
TARGET = "user-1"
POLICY = "policy-1"
REQUEST = "request-1"
EXPAND = "accessPackage,assignment($expand=target,assignmentPolicy,accessPackage)"


def _nested_payload(*, state: str = "submitted") -> dict[str, object]:
    return {
        "id": REQUEST,
        "state": state,
        "requestType": "adminAdd",
        "accessPackage": {"id": PKG},
        "assignment": {
            "target": {"objectId": TARGET},
            "assignmentPolicy": {"id": POLICY},
            "accessPackage": {"id": PKG},
        },
    }


def test_get_uses_nested_expand_and_request_path() -> None:
    client = MagicMock()
    client.get.return_value = _nested_payload()
    parsed, complete, error = get_access_package_assignment_request(client, REQUEST)
    assert error is None
    assert complete is True
    assert parsed is not None
    assert parsed.request_id == REQUEST
    path, kwargs = client.get.call_args[0][0], client.get.call_args.kwargs
    assert path.endswith(f"/assignmentRequests/{REQUEST}")
    assert kwargs["params"]["$expand"] == EXPAND
    assert kwargs["capability"] is GraphCapability.ENTITLEMENT_MANAGEMENT_READ


@pytest.mark.parametrize(
    "state",
    (
        "submitted",
        "delivering",
        "delivered",
        "denied",
        "deliveryFailed",
        "canceled",
    ),
)
def test_get_parses_known_states(state: str) -> None:
    client = MagicMock()
    client.get.return_value = _nested_payload(state=state)
    parsed, complete, error = get_access_package_assignment_request(client, REQUEST)
    assert error is None
    assert complete is True
    assert parsed is not None
    assert parsed.state == state
    assert parsed.target_id == TARGET
    assert parsed.assignment_policy_id == POLICY
    assert parsed.access_package_id == PKG


def test_get_malformed_response_unreadable() -> None:
    client = MagicMock()
    client.get.return_value = {"id": REQUEST, "state": "submitted"}
    parsed, complete, error = get_access_package_assignment_request(client, REQUEST)
    assert parsed is None
    assert complete is False
    assert error is None


def test_get_permission_error() -> None:
    client = MagicMock()
    client.get.side_effect = GraphPermissionError(
        GraphErrorDetails(403, "denied", "nope", request_id="g-403")
    )
    parsed, complete, error = get_access_package_assignment_request(client, REQUEST)
    assert parsed is None
    assert complete is False
    assert error is not None
    assert "g-403" in error


def test_get_network_error() -> None:
    client = MagicMock()
    client.get.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "timeout")
    )
    parsed, complete, error = get_access_package_assignment_request(client, REQUEST)
    assert parsed is None
    assert complete is False
    assert error is not None


def test_get_not_found() -> None:
    client = MagicMock()
    client.get.side_effect = GraphNotFoundError(
        GraphErrorDetails(404, "NotFound", "gone")
    )
    parsed, complete, error = get_access_package_assignment_request(client, REQUEST)
    assert parsed is None
    assert complete is True
    assert error is None


def test_get_rejects_empty_id() -> None:
    with pytest.raises(ValueError):
        get_access_package_assignment_request(MagicMock(), "")

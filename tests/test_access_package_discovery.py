"""Access Package assignment discovery (v0.8)."""

from unittest.mock import MagicMock, patch

from mono365.graph.errors import GraphErrorDetails, GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.offboarding_advanced_read import discover_access_packages
from mono365.ui.offboarding_options_dialog import _access_packages_cleanup_gate
from mono365.actions.offboarding_inventory import OffboardingInventory, OffboardingUserInventory
from mono365.graph.capabilities import GraphCapability

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def test_access_package_filter_uses_delivered_casing() -> None:
    client = MagicMock()
    captured: dict = {}

    def fake_params(_client, path, *, params, capability):
        captured["params"] = params
        return ((), True)

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=fake_params,
    ):
        discover_access_packages(client, TARGET)
    assert "state eq 'Delivered'" in captured["params"]["$filter"]
    assert TARGET in captured["params"]["$filter"]
    assert captured["params"]["$expand"] == "target,accessPackage"


def test_access_package_accepts_delivered_state_variants() -> None:
    client = MagicMock()
    rows = (
        {
            "id": "a1",
            "state": "Delivered",
            "accessPackage": {"id": "p1", "displayName": "AP_TEST"},
        },
        {
            "id": "a2",
            "state": "delivered",
            "accessPackage": {"id": "p2", "displayName": "Other"},
        },
    )
    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        lambda *_a, **_k: (rows, True),
    ):
        items, complete, error = discover_access_packages(client, TARGET)
    assert complete is True
    assert error is None
    assert len(items) == 2
    assert items[0].state == "delivered"
    assert items[1].state == "delivered"
    assert items[0].display_name == "AP_TEST"


def test_access_package_permission_error_reason() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied", request_id="req-1")
        ),
    ):
        items, complete, error = discover_access_packages(client, TARGET)
    assert items == ()
    assert complete is False
    assert error is not None
    assert "delegated permission" in error
    assert "administrator role" in error
    assert "req-1" in error


def test_access_package_request_error_reason() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=GraphRequestError(
            GraphErrorDetails(400, "BadRequest", "Invalid filter", request_id="bad-1")
        ),
    ):
        _items, complete, error = discover_access_packages(client, TARGET)
    assert complete is False
    assert "Invalid filter" in (error or "")
    assert "bad-1" in (error or "")


def test_access_package_network_error_reason() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=GraphNetworkError(GraphErrorDetails(None, "network", "timeout")),
    ):
        _items, complete, error = discover_access_packages(client, TARGET)
    assert complete is False
    assert "could not be reached" in (error or "")


def test_ui_shows_access_package_discovery_error() -> None:
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="Adele",
                user_principal_name="adele@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(),
                access_packages_discovery_complete=False,
                access_packages_discovery_error=(
                    "Microsoft Graph denied Access Package discovery. "
                    "The delegated permission or signed-in administrator role may not permit "
                    "Entitlement Management assignment access."
                ),
            ),
        )
    )
    ok, reason = _access_packages_cleanup_gate(
        inventory,
        frozenset(
            {
                GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
                GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            }
        ),
    )
    assert ok is False
    assert reason.startswith("Access Package discovery failed:")
    assert "delegated permission" in reason

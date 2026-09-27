"""Access Package assignment discovery (v0.8)."""

from unittest.mock import MagicMock, patch

from mono365.actions.offboarding_config import (
    OffboardingOptions,
    offboarding_capabilities_for_options,
)
from mono365.actions.offboarding_inventory import OffboardingInventory, OffboardingUserInventory
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphNotConnectedError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.offboarding_advanced_read import (
    discover_access_packages,
    fetch_access_package_assignment_pages,
)
from mono365.ui.offboarding_options_dialog import (
    _access_packages_cleanup_gate,
    _entitlement_management_discovery_granted,
)

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

_LIVE_ROW = (
    {
        "id": "assignment-1",
        "state": "delivered",
        "accessPackage": {
            "id": "package-1",
            "displayName": "AP_TEST_MONO365",
        },
    },
)


def _empty_inventory() -> OffboardingInventory:
    return OffboardingInventory(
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
                access_packages_discovery_complete=True,
            ),
        )
    )


def test_access_package_filter_uses_delivered_casing() -> None:
    client = MagicMock()
    captured: dict = {}

    def fake_fetch(_client, path, params):
        captured["params"] = params
        return ((), True)

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_access_package_assignment_pages",
        side_effect=fake_fetch,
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
        "mono365.graph.offboarding_advanced_read.fetch_access_package_assignment_pages",
        lambda *_a, **_k: (rows, True),
    ):
        items, complete, error = discover_access_packages(client, TARGET)
    assert complete is True
    assert error is None
    assert len(items) == 2
    assert items[0].state == "delivered"
    assert items[1].state == "delivered"
    assert items[0].display_name == "AP_TEST"


def test_live_failure_read_token_fallback_readwrite() -> None:
    client = MagicMock()
    capabilities: list[GraphCapability] = []

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
    ) as inner:
        def side_effect(_client, path, *, params, capability):
            capabilities.append(capability)
            if capability is GraphCapability.ENTITLEMENT_MANAGEMENT_READ:
                raise GraphNotConnectedError("READ token unavailable")
            return (_LIVE_ROW, True)

        inner.side_effect = side_effect
        items, complete, error = discover_access_packages(client, TARGET)
    assert capabilities == [
        GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
    ]
    assert complete is True
    assert error is None
    assert len(items) == 1
    assert items[0].display_name == "AP_TEST_MONO365"


def test_fetch_read_only_used_when_available() -> None:
    client = MagicMock()
    used: list[GraphCapability] = []

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=lambda _c, _p, *, params, capability: (
            used.append(capability) or (_LIVE_ROW, True)
        ),
    ):
        fetch_access_package_assignment_pages(
            client,
            "/identityGovernance/entitlementManagement/assignments",
            {"$filter": "x"},
        )
    assert used == [GraphCapability.ENTITLEMENT_MANAGEMENT_READ]


def test_both_tokens_unavailable_safe_reason() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=GraphNotConnectedError("no token"),
    ):
        items, complete, error = discover_access_packages(client, TARGET)
    assert items == ()
    assert complete is False
    assert "Sign out and reconnect" in (error or "")
    assert "unexpected" not in (error or "").casefold()


def test_read_http_403_does_not_fallback() -> None:
    client = MagicMock()
    calls = {"n": 0}

    def side_effect(_c, _p, *, params, capability):
        calls["n"] += 1
        raise GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied")
        )

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=side_effect,
    ):
        _items, complete, error = discover_access_packages(client, TARGET)
    assert calls["n"] == 1
    assert complete is False
    assert "delegated permission" in (error or "")


def test_read_http_400_does_not_fallback() -> None:
    client = MagicMock()
    calls = {"n": 0}

    def side_effect(_c, _p, *, params, capability):
        calls["n"] += 1
        raise GraphRequestError(
            GraphErrorDetails(400, "BadRequest", "Invalid filter", request_id="x")
        )

    with patch(
        "mono365.graph.offboarding_advanced_read._fetch_collection_pages_with_params",
        side_effect=side_effect,
    ):
        discover_access_packages(client, TARGET)
    assert calls["n"] == 1


def test_access_package_permission_error_reason() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_access_package_assignment_pages",
        side_effect=GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied", request_id="req-1")
        ),
    ):
        items, complete, error = discover_access_packages(client, TARGET)
    assert items == ()
    assert complete is False
    assert error is not None
    assert "delegated permission" in error
    assert "req-1" in error


def test_access_package_network_error_reason() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_access_package_assignment_pages",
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
        frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}),
    )
    assert ok is False
    assert reason.startswith("Access Package discovery failed:")


def test_gate_readwrite_only_session_enabled() -> None:
    ok, reason = _access_packages_cleanup_gate(
        _empty_inventory(),
        frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE}),
    )
    assert ok is True
    assert reason == ""


def test_gate_read_only_discovery_but_removal_disabled() -> None:
    ok, reason = _access_packages_cleanup_gate(
        _empty_inventory(),
        frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READ}),
    )
    assert ok is False
    assert "removal permission" in reason


def test_gate_neither_scope_unavailable() -> None:
    ok, reason = _access_packages_cleanup_gate(
        _empty_inventory(),
        frozenset(),
    )
    assert ok is False
    assert "discovery permission" in reason


def test_discovery_granted_read_or_readwrite() -> None:
    assert _entitlement_management_discovery_granted(
        frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READ})
    )
    assert _entitlement_management_discovery_granted(
        frozenset({GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE})
    )
    assert not _entitlement_management_discovery_granted(frozenset())


def test_offboarding_remove_requires_readwrite_capability_only() -> None:
    caps = offboarding_capabilities_for_options(
        OffboardingOptions(remove_access_package_assignments=True),
        _empty_inventory(),
    )
    assert GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE in caps
    assert GraphCapability.ENTITLEMENT_MANAGEMENT_READ not in caps


def test_package_delivered_uses_same_fetch_helper() -> None:
    from mono365.actions.operations_offboarding_advanced import _package_delivered

    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_access_package_assignment_pages",
        return_value=(_LIVE_ROW, True),
    ) as fetcher:
        assert _package_delivered(client, TARGET, "assignment-1") is True
    fetcher.assert_called_once()

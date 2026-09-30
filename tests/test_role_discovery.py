"""Directory role and PIM eligibility discovery (v0.8)."""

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
    discover_direct_directory_roles,
    discover_eligible_directory_roles,
    fetch_directory_role_assignment_pages,
    fetch_role_eligibility_schedule_pages,
    resolve_role_definition_name,
)
from mono365.ui.offboarding_options_dialog import (
    _direct_roles_cleanup_gate,
    _directory_role_discovery_granted,
    _eligible_roles_cleanup_gate,
    _role_eligibility_discovery_granted,
)

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

_DIRECT_ROW = (
    {
        "id": "assignment-1",
        "principalId": TARGET,
        "roleDefinitionId": "groups-admin-role-id",
        "directoryScopeId": "/",
    },
)

_PIM_ROW = (
    {
        "id": "schedule-1",
        "principalId": TARGET,
        "roleDefinitionId": "ai-admin-role-id",
        "directoryScopeId": "/",
    },
)


def _inventory_complete() -> OffboardingInventory:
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
                direct_roles_discovery_complete=True,
                eligible_roles_discovery_complete=True,
            ),
        )
    )


def test_direct_role_live_read_fallback_readwrite() -> None:
    client = MagicMock()
    capabilities: list[GraphCapability] = []

    def side_effect(_client, path, *, capability, **kwargs):
        capabilities.append(capability)
        if capability is GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ:
            raise GraphNotConnectedError("READ token unavailable")
        return (tuple(_DIRECT_ROW), True)

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=side_effect,
    ):
        with patch(
            "mono365.graph.offboarding_advanced_read.resolve_role_definition_name",
            lambda *_a, **_k: "Groups Administrator",
        ):
            items, complete, error = discover_direct_directory_roles(client, TARGET)
    assert capabilities == [
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
    ]
    assert complete is True
    assert error is None
    assert len(items) == 1
    assert items[0].directory_scope_id == "/"


def test_pim_live_read_fallback_readwrite() -> None:
    client = MagicMock()
    capabilities: list[GraphCapability] = []

    def side_effect(_client, path, *, capability, **kwargs):
        capabilities.append(capability)
        if capability is GraphCapability.ROLE_ELIGIBILITY_READ:
            raise GraphNotConnectedError("READ token unavailable")
        return (tuple(_PIM_ROW), True)

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=side_effect,
    ):
        with patch(
            "mono365.graph.offboarding_advanced_read.resolve_role_definition_name",
            lambda *_a, **_k: "AI Administrator",
        ):
            items, complete, error = discover_eligible_directory_roles(client, TARGET)
    assert capabilities == [
        GraphCapability.ROLE_ELIGIBILITY_READ,
        GraphCapability.ROLE_ELIGIBILITY_READWRITE,
    ]
    assert complete is True
    assert error is None
    assert len(items) == 1
    assert items[0].role_definition_id == "ai-admin-role-id"
    assert items[0].directory_scope_id == "/"


def test_direct_fetch_read_only_when_available() -> None:
    client = MagicMock()
    used: list[GraphCapability] = []

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=lambda _c, _p, *, capability, **k: (
            used.append(capability) or ((), True)
        ),
    ):
        fetch_directory_role_assignment_pages(client, "/path")
    assert used == [GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ]


def test_direct_both_tokens_unavailable() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=GraphNotConnectedError("no token"),
    ):
        _items, complete, error = discover_direct_directory_roles(client, TARGET)
    assert complete is False
    assert "Sign out and reconnect" in (error or "")


def test_direct_403_no_fallback() -> None:
    client = MagicMock()
    calls = {"n": 0}

    def side_effect(_c, _p, *, capability, **k):
        calls["n"] += 1
        raise GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied")
        )

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=side_effect,
    ):
        _items, complete, error = discover_direct_directory_roles(client, TARGET)
    assert calls["n"] == 1
    assert "directory-role discovery" in (error or "")


def test_pim_403_no_fallback() -> None:
    client = MagicMock()
    calls = {"n": 0}

    def side_effect(_c, _p, *, capability, **k):
        calls["n"] += 1
        raise GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied")
        )

    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_collection_pages",
        side_effect=side_effect,
    ):
        discover_eligible_directory_roles(client, TARGET)
    assert calls["n"] == 1


def test_pim_friendly_name_failure_still_complete() -> None:
    client = MagicMock()
    with patch(
        "mono365.graph.offboarding_advanced_read.fetch_role_eligibility_schedule_pages",
        return_value=(_PIM_ROW, True),
    ):
        with patch(
            "mono365.graph.offboarding_advanced_read.resolve_role_definition_name",
            side_effect=GraphNotConnectedError("no role def token"),
        ):
            items, complete, error = discover_eligible_directory_roles(client, TARGET)
    assert complete is True
    assert error is None
    assert items[0].display_name == "ai-admin-role-id"


def test_resolve_role_definition_readwrite_fallback() -> None:
    client = MagicMock()
    used: list[GraphCapability] = []

    def get_side_effect(path, *, capability):
        used.append(capability)
        if capability is GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ:
            raise GraphNotConnectedError("no read")
        return {"displayName": "Groups Administrator"}

    client.get.side_effect = get_side_effect
    cache: dict[str, str] = {}
    name = resolve_role_definition_name(client, "role-id", cache)
    assert name == "Groups Administrator"
    assert used == [
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
    ]


def test_direct_gate_readwrite_only_enabled() -> None:
    ok, reason = _direct_roles_cleanup_gate(
        _inventory_complete(),
        frozenset({GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE}),
    )
    assert ok is True
    assert reason == ""


def test_direct_gate_read_only_removal_disabled() -> None:
    ok, reason = _direct_roles_cleanup_gate(
        _inventory_complete(),
        frozenset({GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ}),
    )
    assert ok is False
    assert "removal permission" in reason


def test_pim_gate_readwrite_only_enabled() -> None:
    ok, _reason = _eligible_roles_cleanup_gate(
        _inventory_complete(),
        frozenset({GraphCapability.ROLE_ELIGIBILITY_READWRITE}),
    )
    assert ok is True


def test_ui_direct_discovery_error_message() -> None:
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
                direct_roles_discovery_complete=False,
                direct_roles_discovery_error="Microsoft Graph denied directory-role discovery.",
            ),
        )
    )
    ok, reason = _direct_roles_cleanup_gate(
        inventory,
        frozenset({GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE}),
    )
    assert ok is False
    assert reason.startswith("Directory role discovery failed:")


def test_offboarding_remove_capabilities_readwrite_only() -> None:
    inv = _inventory_complete()
    direct = offboarding_capabilities_for_options(
        OffboardingOptions(remove_direct_directory_roles=True),
        inv,
    )
    pim = offboarding_capabilities_for_options(
        OffboardingOptions(remove_eligible_directory_roles=True),
        inv,
    )
    assert GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE in direct
    assert GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ not in direct
    assert GraphCapability.ROLE_ELIGIBILITY_READWRITE in pim
    assert GraphCapability.ROLE_ELIGIBILITY_READ not in pim


def test_discovery_granted_helpers() -> None:
    assert _directory_role_discovery_granted(
        frozenset({GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE})
    )
    assert _role_eligibility_discovery_granted(
        frozenset({GraphCapability.ROLE_ELIGIBILITY_READ})
    )


_INSTANCE_ROW = {
    "id": "instance-1",
    "principalId": TARGET,
    "roleDefinitionId": "ai-admin-role-id",
    "directoryScopeId": "/",
    "memberType": "Direct",
}

_SCHEDULE_ONLY_ROW = {
    "id": "future-schedule",
    "principalId": TARGET,
    "roleDefinitionId": "future-role-id",
    "directoryScopeId": "/",
}


def test_current_eligibility_instance_read_fallback_readwrite() -> None:
    from mono365.graph.role_compare_read import (
        fetch_role_eligibility_schedule_instance_pages,
    )

    client = MagicMock()
    capabilities: list[GraphCapability] = []

    def side_effect(_client, path, *, capability, **kwargs):
        capabilities.append(capability)
        if capability is GraphCapability.ROLE_ELIGIBILITY_READ:
            raise GraphNotConnectedError("READ token unavailable")
        return (tuple([_INSTANCE_ROW]), True)

    with patch(
        "mono365.graph.role_compare_read.fetch_collection_pages",
        side_effect=side_effect,
    ):
        rows, complete = fetch_role_eligibility_schedule_instance_pages(
            client,
            "/roleManagement/directory/roleEligibilityScheduleInstances",
        )
    assert complete is True
    assert len(rows) == 1
    assert capabilities == [
        GraphCapability.ROLE_ELIGIBILITY_READ,
        GraphCapability.ROLE_ELIGIBILITY_READWRITE,
    ]


def test_current_eligibility_permission_error_no_readwrite_fallback() -> None:
    from mono365.graph.role_compare_read import discover_current_eligible_directory_roles

    client = MagicMock()
    with patch(
        "mono365.graph.role_compare_read.fetch_role_eligibility_schedule_instance_pages",
        side_effect=GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied")
        ),
    ):
        items, complete, error = discover_current_eligible_directory_roles(
            client,
            TARGET,
        )
    assert items == ()
    assert complete is False
    assert error is not None


def test_current_eligibility_network_not_zero_instances() -> None:
    from mono365.graph.role_compare_read import discover_current_eligible_directory_roles

    client = MagicMock()
    with patch(
        "mono365.graph.role_compare_read.fetch_role_eligibility_schedule_instance_pages",
        side_effect=GraphNetworkError(
            GraphErrorDetails(None, "network", "offline")
        ),
    ):
        items, complete, error = discover_current_eligible_directory_roles(
            client,
            TARGET,
        )
    assert items == ()
    assert complete is False
    assert error is not None


def test_current_eligibility_direct_member_included() -> None:
    from mono365.graph.role_compare_read import discover_current_eligible_directory_roles

    client = MagicMock()
    with patch(
        "mono365.graph.role_compare_read.fetch_role_eligibility_schedule_instance_pages",
        return_value=(( _INSTANCE_ROW,), True),
    ), patch(
        "mono365.graph.role_compare_read.resolve_role_definition_name",
        return_value="AI Admin",
    ):
        items, complete, error = discover_current_eligible_directory_roles(
            client,
            TARGET,
        )
    assert complete is True
    assert error is None
    assert len(items) == 1
    assert items[0].role_definition_id == "ai-admin-role-id"


def test_current_eligibility_group_member_excluded() -> None:
    from mono365.graph.role_compare_read import discover_current_eligible_directory_roles

    client = MagicMock()
    row = {**_INSTANCE_ROW, "memberType": "Group"}
    with patch(
        "mono365.graph.role_compare_read.fetch_role_eligibility_schedule_instance_pages",
        return_value=((row,), True),
    ):
        items, complete, error = discover_current_eligible_directory_roles(
            client,
            TARGET,
        )
    assert complete is True
    assert items == ()


def test_current_eligibility_unknown_member_type_incomplete() -> None:
    from mono365.graph.role_compare_read import discover_current_eligible_directory_roles

    client = MagicMock()
    row = {**_INSTANCE_ROW, "memberType": "Partner"}
    with patch(
        "mono365.graph.role_compare_read.fetch_role_eligibility_schedule_instance_pages",
        return_value=((row,), True),
    ):
        items, complete, error = discover_current_eligible_directory_roles(
            client,
            TARGET,
        )
    assert items == ()
    assert complete is False
    assert error is not None


def test_current_eligibility_missing_role_definition_incomplete() -> None:
    from mono365.graph.role_compare_read import discover_current_eligible_directory_roles

    client = MagicMock()
    row = {**_INSTANCE_ROW, "roleDefinitionId": ""}
    with patch(
        "mono365.graph.role_compare_read.fetch_role_eligibility_schedule_instance_pages",
        return_value=((row,), True),
    ):
        items, complete, error = discover_current_eligible_directory_roles(
            client,
            TARGET,
        )
    assert items == ()
    assert complete is False
    assert "role definition" in (error or "").lower()


def test_compare_uses_instances_not_offboarding_schedules() -> None:
    from mono365.graph.models import LiveUser
    from mono365.tools.role_compare import discover_user_entra_roles

    live = LiveUser(
        id=TARGET,
        display_name="A",
        user_principal_name="a@x.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )
    client = MagicMock()
    with patch(
        "mono365.tools.role_compare.discover_direct_directory_roles",
        return_value=((), True, None),
    ), patch(
        "mono365.tools.role_compare.discover_current_eligible_directory_roles",
        return_value=((), True, None),
    ) as current_mock, patch(
        "mono365.graph.offboarding_advanced_read.discover_eligible_directory_roles",
    ) as schedule_mock:
        discover_user_entra_roles(client, live)
    current_mock.assert_called_once()
    schedule_mock.assert_not_called()

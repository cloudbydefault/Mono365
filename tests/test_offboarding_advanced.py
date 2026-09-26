"""v0.8 advanced offboarding tests (no live Graph)."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    AppAssignmentSource,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)
from mono365.actions.offboarding_config import (
    OffboardingOptions,
    offboarding_capabilities_for_options,
    offboarding_core_capabilities,
)
from mono365.actions.offboarding_execution import execute_offboard_user
from mono365.actions.offboarding_inventory import (
    LicenseAssignmentInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_preview import format_offboarding_confirmation_summary
from mono365.actions.plan import TargetOutcome
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.mutation import GraphMutationClient, GraphMutationResult

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _user(**kwargs) -> OffboardingUserInventory:
    defaults = {
        "object_id": TARGET,
        "display_name": "User",
        "user_principal_name": "user@example.test",
        "account_enabled": True,
        "user_type": "Member",
        "is_external": False,
        "groups": (),
        "licenses": (),
    }
    defaults.update(kwargs)
    return OffboardingUserInventory(**defaults)


def _inventory(user: OffboardingUserInventory | None = None) -> OffboardingInventory:
    return OffboardingInventory(users=(user or _user(),))


def _target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )


def test_v07_capabilities_when_advanced_off() -> None:
    inv = _inventory()
    caps = offboarding_capabilities_for_options(OffboardingOptions(), inv)
    assert GraphCapability.USER_MANAGER_READWRITE not in caps
    assert caps == offboarding_core_capabilities(inv)


def test_manager_option_adds_only_manager_capability() -> None:
    inv = _inventory()
    caps = offboarding_capabilities_for_options(
        OffboardingOptions(remove_manager=True), inv
    )
    assert GraphCapability.USER_MANAGER_READWRITE in caps
    assert GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE not in caps


def test_apps_option_adds_app_role_capability() -> None:
    inv = _inventory()
    caps = offboarding_capabilities_for_options(
        OffboardingOptions(remove_enterprise_app_assignments=True), inv
    )
    assert caps == offboarding_core_capabilities(inv) | {
        GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
    }


def test_delete_manager_reference_path_and_capability() -> None:
    client = GraphMutationClient(MagicMock())
    with pytest.raises(ValueError, match="manager"):
        client.delete_user_manager_reference(
            "/users/x/manager",
            capability=GraphCapability.USER_MANAGER_READWRITE,
        )
    with pytest.raises(ValueError, match="User.ReadWrite"):
        client.delete_user_manager_reference(
            f"/users/{TARGET}/manager/$ref",
            capability=GraphCapability.USERS_READ,
        )


def test_delete_app_role_assignment_rejects_wrong_path() -> None:
    client = GraphMutationClient(MagicMock())
    with pytest.raises(ValueError):
        client.delete_user_app_role_assignment(
            f"/users/{TARGET}/manager/$ref",
            capability=GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
        )


def test_manager_no_change_when_no_manager() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    user = _user(
        manager=ManagerInventory(has_manager=False),
        manager_discovery_complete=True,
    )
    with patch("mono365.actions.offboarding_execution.execute_disable_user") as disable:
        with patch("mono365.actions.offboarding_execution.execute_revoke_sessions") as revoke:
            disable.return_value = MagicMock(outcome=TargetOutcome.SUCCEEDED)
            revoke.return_value = MagicMock(outcome=TargetOutcome.SUCCEEDED)
            results = execute_offboard_user(
                _target(),
                mutation,
                MagicMock(),
                client,
                options=OffboardingOptions(remove_manager=True),
                inventory=user,
            )
    mutation.delete_user_manager_reference.assert_not_called()
    assert any(r.outcome is TargetOutcome.NO_CHANGE for r in results)


def test_execution_order_licenses_after_access_packages() -> None:
    mutation = MagicMock(spec=GraphMutationClient)
    client = MagicMock()
    user = _user(
        enterprise_apps=(
            EnterpriseAppAssignmentInventory(
                assignment_id="a1",
                resource_id="r1",
                display_name="App",
                principal_id=TARGET,
                assignment_source=AppAssignmentSource.DIRECT,
            ),
        ),
        access_packages=(
            AccessPackageAssignmentInventory("p1", "pkg1", "Finance", "delivered"),
        ),
        licenses=(
            LicenseAssignmentInventory("sku1", "E3", "Direct", "Remove if selected"),
        ),
        enterprise_apps_discovery_complete=True,
        access_packages_discovery_complete=True,
        licenses_discovery_complete=True,
    )
    order: list[str] = []

    def track_app(*_a, **_k):
        order.append("app")
        return MagicMock(outcome=TargetOutcome.SUCCEEDED)

    def track_pkg(*_a, **_k):
        order.append("package")
        return MagicMock(outcome=TargetOutcome.SUCCEEDED)

    def track_license(*_a, **_k):
        order.append("license")
        return MagicMock(outcome=TargetOutcome.SUCCEEDED)

    with patch("mono365.actions.offboarding_execution.execute_disable_user", return_value=MagicMock(outcome=TargetOutcome.SUCCEEDED)):
        with patch("mono365.actions.offboarding_execution.execute_revoke_sessions", return_value=MagicMock(outcome=TargetOutcome.SUCCEEDED)):
            with patch(
                "mono365.actions.offboarding_execution.execute_remove_enterprise_app",
                side_effect=track_app,
            ):
                with patch(
                    "mono365.actions.offboarding_execution.execute_remove_access_package",
                    side_effect=track_pkg,
                ):
                    with patch(
                        "mono365.actions.offboarding_execution.execute_remove_direct_licenses",
                        side_effect=track_license,
                    ):
                        execute_offboard_user(
                            _target(),
                            mutation,
                            MagicMock(),
                            client,
                            options=OffboardingOptions(
                                remove_enterprise_app_assignments=True,
                                remove_access_package_assignments=True,
                                remove_direct_licenses=True,
                            ),
                            inventory=user,
                        )
    assert order == ["app", "package", "license"]


def test_confirmation_includes_privileged_warning() -> None:
    text = format_offboarding_confirmation_summary(
        OffboardingOptions(remove_direct_directory_roles=True),
        _inventory(),
    )
    assert "administrative access immediately" in text


def test_preview_enterprise_apps_direct_vs_inherited() -> None:
    from mono365.actions.offboarding_preview import format_offboarding_preview_summary

    user = _user(
        enterprise_apps=(
            EnterpriseAppAssignmentInventory(
                assignment_id="a1",
                resource_id="r1",
                display_name="App1",
                principal_id=TARGET,
                assignment_source=AppAssignmentSource.DIRECT,
            ),
            EnterpriseAppAssignmentInventory(
                assignment_id="a2",
                resource_id="r2",
                display_name="App2",
                principal_id="gggggggg-gggg-4ggg-8ggg-gggggggggggg",
                assignment_source=AppAssignmentSource.GROUP_INHERITED,
                assigned_by_group_id="gggggggg-gggg-4ggg-8ggg-gggggggggggg",
            ),
        ),
    )
    inv = _inventory(user)
    selected = format_offboarding_preview_summary(
        OffboardingOptions(remove_enterprise_app_assignments=True),
        inv,
    )
    assert "Remove 1 direct Enterprise App" in selected
    assert "1 group-inherited" in selected
    unselected = format_offboarding_preview_summary(OffboardingOptions(), inv)
    assert "1 direct · 1 group-inherited" in unselected

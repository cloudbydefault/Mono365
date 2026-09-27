"""Offboarding options dialog master checkbox UX."""

from __future__ import annotations

import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt

from mono365.actions.definitions import ACTION_OFFBOARD_USERS, capabilities_for_action
from mono365.actions.models import RiskLevel
from mono365.actions.offboarding_advanced_inventory import (
    AccessPackageAssignmentInventory,
    AppAssignmentSource,
    DirectoryRoleAssignmentInventory,
    EligibleRoleAssignmentInventory,
    EnterpriseAppAssignmentInventory,
    ManagerInventory,
)
from mono365.actions.offboarding_config import OffboardingOptions
from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    GroupMembershipInventory,
    LicenseAssignmentInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.plan import ActionPlan, ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.ui.offboarding_options_dialog import OffboardingOptionsDialog

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 26, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _all_capabilities() -> frozenset[GraphCapability]:
    return frozenset(
        {
            GraphCapability.GROUP_MEMBERS_READ,
            GraphCapability.GROUPS_READ,
            GraphCapability.GROUP_MEMBERS_READWRITE,
            GraphCapability.LICENSE_ASSIGNMENT_READWRITE,
            GraphCapability.USER_MANAGER_READWRITE,
            GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
            GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
            GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
            GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
            GraphCapability.ROLE_ELIGIBILITY_READ,
            GraphCapability.ROLE_ELIGIBILITY_READWRITE,
        }
    )


def _session(granted: frozenset[GraphCapability] | None = None) -> GraphSession:
    return GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=granted or _all_capabilities(),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )


def _plan_target() -> ActionPlanTarget:
    return ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id=TARGET,
            display_name="User",
            user_principal_name="user@example.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
        ),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="",
        current_state="Enabled",
        planned_change="Offboard",
    )


def _rich_inventory() -> OffboardingInventory:
    groups = (
        GroupMembershipInventory("g1", "G1", GroupMembershipAction.REMOVABLE),
    )
    licenses = (
        LicenseAssignmentInventory("s1", "E3", "Direct", "Remove if selected"),
    )
    return OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="User",
                user_principal_name="user@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=groups,
                licenses=licenses,
                manager=ManagerInventory(
                    has_manager=True,
                    object_id="m1",
                    display_name="Manager",
                ),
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
                    AccessPackageAssignmentInventory("p1", "pkg", "Pkg", "delivered"),
                ),
                direct_directory_roles=(
                    DirectoryRoleAssignmentInventory("ra1", "role", "Role Admin"),
                ),
                eligible_directory_roles=(
                    EligibleRoleAssignmentInventory(
                        schedule_id="s1",
                        role_definition_id="role",
                        display_name="Eligible",
                        directory_scope_id="/",
                    ),
                ),
            ),
        )
    )


def _dialog(inventory: OffboardingInventory, session: GraphSession | None = None) -> OffboardingOptionsDialog:
    return OffboardingOptionsDialog((_plan_target(),), inventory, session or _session())


def test_standard_master_default_unchecked(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    assert dialog._standard_master.checkState() == Qt.CheckState.Unchecked


def test_standard_master_selects_actionable_children(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    dialog._standard_master.setCheckState(Qt.CheckState.Checked)
    assert dialog._groups.isChecked()
    assert dialog._licenses.isChecked()
    assert dialog._manager.isChecked()
    assert dialog._enterprise_apps.isChecked()
    assert dialog._access_packages.isChecked()
    assert not dialog._direct_roles.isChecked()
    assert not dialog._eligible_roles.isChecked()


def test_standard_master_uncheck_clears_children(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    dialog._groups.setChecked(True)
    dialog._standard_master.setCheckState(Qt.CheckState.Unchecked)
    assert not dialog._groups.isChecked()


def test_standard_master_partial_when_one_child_checked(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    dialog._groups.setChecked(True)
    assert dialog._standard_master.checkState() == Qt.CheckState.PartiallyChecked


def test_standard_master_checked_when_all_actionable_selected(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    for box in dialog._actionable_checkboxes(dialog._standard_cleanup_checkboxes()):
        box.setChecked(True)
    assert dialog._standard_master.checkState() == Qt.CheckState.Checked


def test_standard_master_disabled_when_nothing_actionable(qapp) -> None:
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="User",
                user_principal_name="user@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(),
                manager=ManagerInventory(has_manager=False),
                groups_membership_complete=True,
                groups_metadata_complete=True,
                licenses_discovery_complete=True,
                manager_discovery_complete=True,
                enterprise_apps_discovery_complete=True,
                access_packages_discovery_complete=True,
            ),
        )
    )
    dialog = _dialog(inventory)
    assert not dialog._standard_master.isEnabled()


def test_privileged_master_selects_roles_only(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    dialog._privileged_master.setCheckState(Qt.CheckState.Checked)
    assert dialog._direct_roles.isChecked()
    assert dialog._eligible_roles.isChecked()
    assert not dialog._groups.isChecked()


def test_zero_groups_disables_checkbox_with_reason(qapp) -> None:
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="User",
                user_principal_name="user@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(
                    LicenseAssignmentInventory("s1", "E3", "Direct", "Remove"),
                ),
                groups_membership_complete=True,
                groups_metadata_complete=True,
            ),
        )
    )
    dialog = _dialog(inventory)
    assert not dialog._groups.isEnabled()
    assert "No direct group memberships can be removed" in dialog._groups_reason.text()


def test_incomplete_discovery_shows_incomplete_not_zero_message(qapp) -> None:
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="User",
                user_principal_name="user@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(),
                groups_membership_complete=False,
                groups_metadata_complete=True,
            ),
        )
    )
    dialog = _dialog(inventory)
    assert "incomplete" in dialog._groups_reason.text().casefold()


def test_master_produces_explicit_offboarding_options(qapp) -> None:
    dialog = _dialog(_rich_inventory())
    dialog._standard_master.setCheckState(Qt.CheckState.Checked)
    dialog._privileged_master.setCheckState(Qt.CheckState.Checked)
    dialog._accept()
    assert dialog.options == OffboardingOptions(
        remove_direct_groups=True,
        remove_direct_licenses=True,
        remove_manager=True,
        remove_enterprise_app_assignments=True,
        remove_access_package_assignments=True,
        remove_direct_directory_roles=True,
        remove_eligible_directory_roles=True,
    )

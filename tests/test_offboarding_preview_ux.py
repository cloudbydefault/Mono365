"""Offboarding preview, confirmation scope, and Action Center status UX."""

from __future__ import annotations

import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.actions.definitions import ACTION_OFFBOARD_USERS, capabilities_for_action
from mono365.actions.models import RiskLevel
from mono365.actions.offboarding_config import OffboardingOptions, format_offboarding_preview_summary
from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    GroupMembershipInventory,
    LicenseAssignmentInventory,
    OffboardingInventory,
    OffboardingUserInventory,
)
from mono365.actions.offboarding_preview import format_offboarding_confirmation_summary
from mono365.actions.plan import (
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    TargetEligibility,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.models import OperatorIdentity
from mono365.ui.action_state import ActionFlowController
from mono365.ui.action_workflow import ActionConfirmDialog
from mono365.ui.offboarding_options_dialog import OffboardingOptionsDialog
from mono365.ui.views.action_center import ActionCenterView
from tests.test_action_flow_controller import FakeGraphService

TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TARGET2 = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 26, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _inventory(
    *,
    removable: int = 11,
    protected: int = 1,
    direct: int = 2,
    inherited: int = 0,
    users: tuple[OffboardingUserInventory, ...] | None = None,
) -> OffboardingInventory:
    if users is not None:
        return OffboardingInventory(users=users)
    group_removable = tuple(
        GroupMembershipInventory(
            group_id=f"g{i}",
            display_name=f"G{i}",
            action=GroupMembershipAction.REMOVABLE,
        )
        for i in range(removable)
    )
    group_protected = tuple(
        GroupMembershipInventory(
            group_id="p1",
            display_name="Protected",
            action=GroupMembershipAction.PROTECTED,
        )
        for _ in range(protected)
    )
    licenses = tuple(
        LicenseAssignmentInventory(
            sku_id=f"s{i}",
            display_name=f"SKU{i}",
            assignment="Direct",
            action="Remove if selected",
        )
        for i in range(direct)
    ) + tuple(
        LicenseAssignmentInventory(
            sku_id=f"i{i}",
            display_name=f"Inh{i}",
            assignment="Group inherited",
            action="Preserve",
        )
        for i in range(inherited)
    )
    return OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="Adele Vance",
                user_principal_name="adele@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=group_removable + group_protected,
                licenses=licenses,
            ),
        )
    )


def _plan() -> ActionPlan:
    return ActionPlan(
        operation_id="op-1",
        action_id=ACTION_OFFBOARD_USERS,
        action_label="Offboard users",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="user",
                    object_id=TARGET,
                    display_name="Adele Vance",
                    user_principal_name="adele@example.test",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="",
                current_state="Enabled",
                planned_change="Offboard user",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_OFFBOARD_USERS),
    )


def test_preparation_status_clears_after_show_plan(qapp) -> None:
    view = ActionCenterView()
    plan = _plan()
    preflight = ActionPreflight(True, None, frozenset())
    view.set_busy(True, message="Preparing preview… resolving live targets.")
    view.show_plan(plan, preflight, busy=False)
    assert view._status.text() == ""


def test_execution_status_clears_after_completion(qapp) -> None:
    view = ActionCenterView()
    plan = _plan().with_status(ActionStatus.SUCCEEDED)
    view.set_busy(True, message="Executing action…")
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), busy=False)
    assert view._status.text() == ""


def test_preview_selected_groups_shows_counts() -> None:
    summary = format_offboarding_preview_summary(
        OffboardingOptions(remove_direct_groups=True),
        _inventory(),
    )
    assert "Remove 11 removable direct group memberships" in summary
    assert "1 protected membership will be preserved" in summary
    assert "protected discovered" not in summary


def test_preview_unselected_groups_shows_discovered_counts() -> None:
    summary = format_offboarding_preview_summary(
        OffboardingOptions(),
        _inventory(),
    )
    assert "Direct group cleanup not selected" in summary
    assert "11 removable · 1 protected discovered" in summary


def test_preview_selected_licenses_shows_counts() -> None:
    summary = format_offboarding_preview_summary(
        OffboardingOptions(remove_direct_licenses=True),
        _inventory(),
    )
    assert "Remove 2 directly assigned licenses" in summary
    assert "0 group-inherited licenses will be preserved" in summary


def test_confirmation_contains_selected_steps_and_preserved() -> None:
    text = format_offboarding_confirmation_summary(
        OffboardingOptions(remove_direct_groups=True, remove_direct_licenses=True),
        _inventory(),
    )
    assert "Disable 1 account" in text
    assert "Remove 11 direct group memberships" in text
    assert "Remove 2 directly assigned licenses" in text
    assert "Preserved:" in text
    assert "1 protected group membership" in text
    assert "Microsoft 365 applications" in text


def test_confirmation_guest_revoke_skip() -> None:
    inventory = OffboardingInventory(
        users=(
            OffboardingUserInventory(
                object_id=TARGET,
                display_name="Member",
                user_principal_name="m@example.test",
                account_enabled=True,
                user_type="Member",
                is_external=False,
                groups=(),
                licenses=(),
            ),
            OffboardingUserInventory(
                object_id=TARGET2,
                display_name="Guest",
                user_principal_name="g@example.test",
                account_enabled=True,
                user_type="Guest",
                is_external=True,
                groups=(),
                licenses=(),
            ),
        )
    )
    text = format_offboarding_confirmation_summary(OffboardingOptions(), inventory)
    assert "1 Member target" in text
    assert "1 external target skipped" in text


def test_offboard_confirm_dialog_shows_scope(qapp) -> None:
    scope = format_offboarding_confirmation_summary(
        OffboardingOptions(remove_direct_groups=True),
        _inventory(),
    )
    dialog = ActionConfirmDialog(_plan(), offboarding_confirmation=scope)
    combined = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert "This will:" in combined
    assert "Remove 11 direct group memberships" in combined
    assert "Type OFFBOARD to confirm:" in combined
    assert dialog._typed is not None


def test_unchecked_cleanup_flags_in_preview() -> None:
    summary = format_offboarding_preview_summary(OffboardingOptions(), _inventory())
    assert "not selected" in summary
    assert "Remove 11 removable" not in summary
    assert "Remove 2 directly assigned" not in summary


def test_dialog_options_map_to_offboarding_options(qapp) -> None:
    from mono365.graph.auth_mode import AuthProvider
    from mono365.graph.capabilities import GraphCapability
    from mono365.graph.models import GraphSession

    inventory = _inventory()
    session = GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset(
            {
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
                GraphCapability.LICENSE_ASSIGNMENT_READWRITE,
            }
        ),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    dialog = OffboardingOptionsDialog((_plan().targets[0],), inventory, session)
    dialog._groups.setChecked(True)
    dialog._licenses.setChecked(True)
    dialog._accept()
    assert dialog.options == OffboardingOptions(
        remove_direct_groups=True,
        remove_direct_licenses=True,
    )


def test_configure_offboarding_preserves_options_in_preview(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _plan()
    inventory = _inventory()
    options = OffboardingOptions(remove_direct_groups=True, remove_direct_licenses=False)
    controller.configure_offboarding(options, inventory)
    assert controller.offboarding_options == options
    summary = controller.offboarding_preview_summary
    assert summary is not None
    assert "Remove 11 removable direct group memberships" in summary
    assert "Direct license cleanup not selected" in summary
    assert "2 direct · 0 group-inherited discovered" in summary


def test_both_selected_survive_preflight_recalculation(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _plan()
    inventory = _inventory()
    options = OffboardingOptions(remove_direct_groups=True, remove_direct_licenses=True)
    controller.configure_offboarding(options, inventory)
    assert controller.offboarding_options.remove_direct_groups
    assert controller.offboarding_options.remove_direct_licenses
    summary = controller.offboarding_preview_summary or ""
    assert "Remove 11 removable direct group memberships" in summary
    assert "Remove 2 directly assigned licenses" in summary

import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import (
    ACTION_COPY_GROUP_MEMBERSHIPS,
    ACTION_CREATE_TAP,
    ACTION_OFFBOARD_USERS,
    ACTION_RESET_PASSWORD,
    ACTION_REVOKE_SESSIONS,
    capabilities_for_action,
)
from mono365.actions.group_copy_preview import format_group_copy_preview_summary
from mono365.actions.group_membership_copy import (
    GroupMembershipCopyBackend,
    GroupMembershipCopyDirection,
    GroupMembershipCopyItem,
    GroupMembershipCopyScope,
)
from mono365.actions.models import RiskLevel
from mono365.actions.offboarding_config import OffboardingOptions, format_offboarding_preview_summary
from mono365.actions.password_reset_config import format_password_reset_preview_summary
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.tap_config import TapOptions, format_tap_preview_summary
from mono365.graph.models import OperatorIdentity
from mono365.ui.views.action_center import ActionCenterView
from tests.test_offboarding_preview_ux import _inventory, _plan as _offboard_plan

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 9, 26, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _simple_plan(action_id: str, label: str) -> ActionPlan:
    return ActionPlan(
        operation_id="op-1",
        action_id=action_id,
        action_label=label,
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
                    display_name="User",
                    user_principal_name="user@example.test",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="",
                current_state="Enabled",
                planned_change="Change",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(action_id),
    )


def test_action_center_tables_hide_vertical_row_headers(qapp) -> None:
    view = ActionCenterView()
    assert view._table.verticalHeader().isVisible() is False
    assert view._results.verticalHeader().isVisible() is False


def test_metadata_compact_operational_fields_only(qapp) -> None:
    view = ActionCenterView()
    summary = format_offboarding_preview_summary(
        OffboardingOptions(remove_direct_groups=True),
        _inventory(),
    )
    view.show_plan(
        _offboard_plan(),
        ActionPreflight(True, None, frozenset()),
        offboarding_summary=summary,
    )
    meta = view._meta.text()
    assert "Tenant:" in meta
    assert "Operator:" in meta
    assert "Targets:" in meta
    assert "Operation ID:" in meta
    assert "Core:" not in meta
    assert "Remove" not in meta


def test_offboarding_summary_in_scope_widget(qapp) -> None:
    view = ActionCenterView()
    summary = format_offboarding_preview_summary(
        OffboardingOptions(
            remove_direct_groups=True,
            remove_manager=True,
            remove_enterprise_app_assignments=True,
        ),
        _inventory(),
    )
    view.show_plan(
        _offboard_plan(),
        ActionPreflight(True, None, frozenset()),
        offboarding_summary=summary,
    )
    scope = view._scope_preview.toPlainText()
    assert "Core:" in scope
    assert not view._scope_box.isHidden()
    assert view._scope_preview.isReadOnly()


def test_scope_widget_hidden_without_summary(qapp) -> None:
    view = ActionCenterView()
    view.show_plan(
        _simple_plan(ACTION_REVOKE_SESSIONS, "Revoke user sessions"),
        ActionPreflight(True, None, frozenset()),
    )
    assert view._scope_box.isHidden()


def test_long_offboarding_summary_bounded_with_scroll(qapp) -> None:
    view = ActionCenterView()
    long_summary = format_offboarding_preview_summary(
        OffboardingOptions(
            remove_direct_groups=True,
            remove_direct_licenses=True,
            remove_manager=True,
            remove_enterprise_app_assignments=True,
            remove_access_package_assignments=True,
            remove_direct_directory_roles=True,
            remove_eligible_directory_roles=True,
        ),
        _inventory(),
    )
    view.show_plan(
        _offboard_plan(),
        ActionPreflight(True, None, frozenset()),
        offboarding_summary=long_summary,
    )
    assert view._scope_preview.maximumHeight() <= 280
    assert view._scope_preview.minimumHeight() >= 110
    view._scope_preview.document().setPlainText(long_summary * 3)
    qapp.processEvents()
    assert view._scope_preview.verticalScrollBar().maximum() > 0


def test_password_reset_summary_uses_scope_widget(qapp) -> None:
    from mono365.actions.password_reset_config import PasswordResetOptions

    view = ActionCenterView()
    options = PasswordResetOptions()
    summary = format_password_reset_preview_summary(options)
    view.show_plan(
        _simple_plan(ACTION_RESET_PASSWORD, "Reset password"),
        ActionPreflight(True, None, frozenset()),
        password_reset_summary=summary,
    )
    assert summary.splitlines()[0] in view._scope_preview.toPlainText()
    assert not view._scope_box.isHidden()


def test_tap_summary_uses_scope_widget(qapp) -> None:
    view = ActionCenterView()
    summary = format_tap_preview_summary(TapOptions(lifetime_minutes=60))
    view.show_plan(
        _simple_plan(ACTION_CREATE_TAP, "Create TAP"),
        ActionPreflight(True, None, frozenset()),
        tap_summary=summary,
    )
    assert "Lifetime:" in view._scope_preview.toPlainText()
    assert "Lifetime:" not in view._meta.text()


def test_results_hidden_before_execution(qapp) -> None:
    view = ActionCenterView()
    view.show_plan(_offboard_plan(), ActionPreflight(True, None, frozenset()))
    assert view._results.isHidden()
    assert view._results.rowCount() == 0


def test_pre_execution_preview_table_visible(qapp) -> None:
    from mono365.actions.definitions import ACTION_DELETE_USERS
    from mono365.actions.models import RiskLevel

    view = ActionCenterView()
    plan = ActionPlan(
        operation_id="op-del-pre",
        action_id=ACTION_DELETE_USERS,
        action_label="Delete users",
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
                    display_name="User",
                    user_principal_name="user@example.test",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()))
    assert view._original_targets_toggle.isHidden()
    assert not view._table.isHidden()
    assert view._table.rowCount() == 1


def test_results_visible_after_execution(qapp) -> None:
    view = ActionCenterView()
    plan = _offboard_plan()
    target = plan.targets[0].target
    execution = ActionExecutionResult(
        operation_id="op-1",
        action_id=ACTION_OFFBOARD_USERS,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="Disable user",
            ),
        ),
        completed_at=NOW,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    assert not view._results.isHidden()
    assert view._results.columnCount() == 7
    assert view._results.horizontalHeaderItem(2).text() == "Step"


def test_new_preview_hides_previous_results(qapp) -> None:
    view = ActionCenterView()
    plan = _offboard_plan()
    target = plan.targets[0].target
    execution = ActionExecutionResult(
        operation_id="op-1",
        action_id=ACTION_OFFBOARD_USERS,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
            ),
        ),
        completed_at=NOW,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    assert not view._results.isHidden()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=None)
    assert view._results.isHidden()


def test_terminal_result_shows_outcome_banner_and_primary_new_action(qapp) -> None:
    view = ActionCenterView()
    plan = _simple_plan(ACTION_REVOKE_SESSIONS, "Revoke user sessions").with_status(
        ActionStatus.UNCERTAIN
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()))
    assert not view._outcome_banner.isHidden()
    assert "Uncertain" in view._outcome_banner._title.text()
    assert "not" in view._outcome_banner._detail.text().casefold()
    assert view._new_action.objectName() == "PrimaryAction"
    assert not view._new_action.isHidden()
    succeeded = _simple_plan(ACTION_REVOKE_SESSIONS, "Revoke user sessions").with_status(
        ActionStatus.SUCCEEDED
    )
    view.show_plan(succeeded, ActionPreflight(True, None, frozenset()))
    assert "Succeeded" in view._outcome_banner._title.text()


def test_execute_button_visible_during_preview(qapp) -> None:
    view = ActionCenterView()
    view.show_plan(
        _offboard_plan(),
        ActionPreflight(True, None, frozenset()),
        offboarding_summary="Core:\n✓ Disable",
        offboarding_ready=True,
    )
    assert not view._execute.isHidden()
    assert view._execute.isEnabled()
    assert view._execute.text() == "Execute action"


def test_scope_preview_allows_copy_selection(qapp) -> None:
    view = ActionCenterView()
    view.show_plan(
        _offboard_plan(),
        ActionPreflight(True, None, frozenset()),
        offboarding_summary="Core:\n✓ Disable user account",
    )
    flags = view._scope_preview.textInteractionFlags()
    assert bool(flags & Qt.TextInteractionFlag.TextSelectableByMouse)


def test_group_copy_scope_preview_visible(qapp) -> None:
    view = ActionCenterView()
    scope = GroupMembershipCopyScope(
        tenant_id=TENANT,
        direction=GroupMembershipCopyDirection.USER1_TO_USER2,
        source_object_id=OPERATOR,
        source_display_name="Allan",
        source_user_principal_name="allan@c.com",
        target_object_id=TARGET,
        target_display_name="Alex",
        target_user_principal_name="alex@c.com",
        groups=(
            GroupMembershipCopyItem(
                group_id="11111111-1111-4111-8111-111111111101",
                display_name="Communications",
                status_label="Microsoft 365",
                copy_eligibility=__import__(
                    "mono365.tools.group_compare", fromlist=["GroupCopyEligibility"]
                ).GroupCopyEligibility.GRAPH_COPYABLE,
                backend=GroupMembershipCopyBackend.GRAPH,
            ),
        ),
    )
    summary = format_group_copy_preview_summary(scope)
    plan = _simple_plan(ACTION_COPY_GROUP_MEMBERSHIPS, "Copy group memberships")
    view.show_plan(
        plan,
        ActionPreflight(True, None, frozenset()),
        group_copy_summary=summary,
    )
    assert "Copy direct group memberships" in view._scope_preview.toPlainText()
    assert "Allan" in view._scope_preview.toPlainText()
    assert "Communications" in view._scope_preview.toPlainText()


def test_group_copy_results_show_step_column(qapp) -> None:
    view = ActionCenterView()
    plan = _simple_plan(ACTION_COPY_GROUP_MEMBERSHIPS, "Copy group memberships")
    target = plan.targets[0].target
    execution = ActionExecutionResult(
        operation_id="op-1",
        action_id=ACTION_COPY_GROUP_MEMBERSHIPS,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="Add group: Communications [gid]",
            ),
        ),
        completed_at=NOW,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    assert view._results.columnCount() == 7
    assert view._results.horizontalHeaderItem(2).text() == "Step"

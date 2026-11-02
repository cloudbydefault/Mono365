import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from mono365.actions.definitions import ACTION_DELETE_USERS, ACTION_OFFBOARD_USERS
from mono365.actions.models import RiskLevel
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
from mono365.actions.user_delete_policy import RECOVERY_GUIDANCE
from mono365.actions.definitions import (
    ACTION_DELETE_INTUNE_DEVICES,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
)
from mono365.graph.models import OperatorIdentity
from mono365.ui.views.action_center import ActionCenterView
from tests.test_offboarding_preview_ux import _plan as _offboard_plan

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
NOW = datetime(2026, 11, 2, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _delete_403_safe_error() -> str:
    return (
        "Deletion denied by Microsoft Graph (HTTP 403). This account may have a "
        "privileged administrator role, or your signed-in account may lack the "
        "permissions required to delete it. Check the target account under "
        "Microsoft Entra → Users → Assigned roles. This user was not deleted.\n"
        "Graph: Insufficient privileges to complete the operation.\n"
        "Request ID: req-deny"
    )


def _delete_plan_partial_execution() -> tuple[ActionPlan, ActionExecutionResult]:
    plan = ActionPlan(
        operation_id="op-del",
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
                    display_name="Deleted User",
                    user_principal_name="deleted@contoso.com",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="user",
                    object_id=OTHER,
                    display_name="Admin User",
                    user_principal_name="admin.user@contoso.com",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PARTIAL,
        required_capabilities=frozenset(),
    )
    execution = ActionExecutionResult(
        operation_id="op-del",
        action_id=ACTION_DELETE_USERS,
        status=ActionStatus.PARTIAL,
        target_results=(
            ActionTargetResult(
                target=plan.targets[0].target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="Delete user (recoverable)",
            ),
            ActionTargetResult(
                target=plan.targets[1].target,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.NOT_APPLICABLE,
                safe_error=_delete_403_safe_error(),
                request_id="req-deny",
                step_label="Deletion denied · HTTP 403",
                requested_change="Delete user (recoverable)",
            ),
        ),
        completed_at=NOW,
    )
    return plan, execution


def test_result_details_panel_hidden_before_execution(qapp) -> None:
    view = ActionCenterView()
    view.show_plan(_offboard_plan(), ActionPreflight(True, None, frozenset()))
    assert view._result_details_box.isHidden()


def test_partial_delete_auto_selects_failed_row_and_shows_403_guidance(qapp) -> None:
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    assert not view._result_details_box.isHidden()
    assert view._results.currentRow() == 1
    summary = view.findChild(QLabel, "ResultDetailsSummary")
    assert summary is not None
    assert not summary.isHidden()
    assert "Microsoft Graph refused deletion (HTTP 403)" in summary.text()
    assert "Possible causes" in summary.text()
    body = view._result_details.toPlainText()
    assert "Assigned roles" in body
    assert "Insufficient privileges to complete the operation." in body
    assert "req-deny" in body
    detail_cell = view._results.item(1, 5)
    assert detail_cell is not None
    assert detail_cell.text() == "Deletion denied · HTTP 403"
    step_cell = view._results.item(1, 2)
    assert step_cell is not None
    assert step_cell.text() == "Deletion denied · HTTP 403"
    assert "Insufficient privileges" in (detail_cell.toolTip() or "")


def test_selecting_success_row_updates_details_panel(qapp) -> None:
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    view._results.selectRow(0)
    summary = view.findChild(QLabel, "ResultDetailsSummary")
    assert summary is not None
    assert summary.isHidden()
    panel = view._result_details.toPlainText()
    assert "deleted@contoso.com" in panel
    assert "Outcome: succeeded" in panel


def test_long_error_message_readable_in_details_panel(qapp) -> None:
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    long_upn = (
        "very.long.user.name.for.testing.visibility@"
        "subdomain.example.contoso.onmicrosoft.com"
    )
    failed_target = ActionTarget(
        target_type="user",
        object_id=OTHER,
        display_name="Admin User",
        user_principal_name=long_upn,
        origin=ActionTargetOrigin.MANUAL_LIVE,
    )
    failed_result = ActionTargetResult(
        target=failed_target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=_delete_403_safe_error(),
        request_id="req-deny",
        step_label="Deletion denied · HTTP 403",
    )
    execution = ActionExecutionResult(
        operation_id=execution.operation_id,
        action_id=execution.action_id,
        status=execution.status,
        target_results=(execution.target_results[0], failed_result),
        completed_at=execution.completed_at,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    assert long_upn in view._result_details.toPlainText()
    assert view._result_details.lineWrapMode().name == "WidgetWidth"


def test_offboarding_results_layout_still_works(qapp) -> None:
    view = ActionCenterView()
    plan = _offboard_plan().with_status(ActionStatus.SUCCEEDED)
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
    assert view._results.columnCount() == 7
    assert not view._result_details_box.isHidden()
    assert "Outcome: succeeded" in view._result_details.toPlainText()
    assert view._results.horizontalHeaderItem(2).text() == "Step"


def test_delete_success_compact_step_and_full_recovery_in_panel(qapp) -> None:
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    success = ActionTargetResult(
        target=plan.targets[0].target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        step_label=RECOVERY_GUIDANCE,
        requested_change="Delete user (recoverable)",
    )
    failed = execution.target_results[1]
    execution = ActionExecutionResult(
        operation_id=execution.operation_id,
        action_id=execution.action_id,
        status=execution.status,
        target_results=(success, failed),
        completed_at=execution.completed_at,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    step_cell = view._results.item(0, 2)
    assert step_cell is not None
    assert step_cell.text() == "Recovery guidance"
    assert step_cell.toolTip() == RECOVERY_GUIDANCE
    view._results.selectRow(0)
    assert RECOVERY_GUIDANCE in view._result_details.toPlainText()


def test_intune_device_result_details_use_device_labels(qapp) -> None:
    from tests.intune_device_delete_fakes import live_managed

    view = ActionCenterView()
    live = live_managed()
    target = ActionTarget(
        target_type="device",
        object_id=live.id,
        display_name=live.device_name,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=live.serial_number,
        device_name=live.device_name,
        live_device=live,
    )
    plan = ActionPlan(
        operation_id="op-intune",
        action_id=ACTION_DELETE_INTUNE_DEVICES,
        action_label="Delete Intune managed devices",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.SUCCEEDED,
        required_capabilities=frozenset(),
    )
    execution = ActionExecutionResult(
        operation_id="op-intune",
        action_id=ACTION_DELETE_INTUNE_DEVICES,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                step_label="Delete Intune record",
            ),
        ),
        completed_at=NOW,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    panel = view._result_details.toPlainText()
    assert panel.startswith(f"Device: {live.device_name}")
    assert f"Serial: {live.serial_number}" in panel
    assert "User:" not in panel


def test_exchange_permission_result_details_labels(qapp) -> None:
    view = ActionCenterView()
    target = ActionTarget(
        target_type="exchange_permission",
        object_id=None,
        display_name="Support",
        user_principal_name="alex@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        exchange_delegate_display_name="Alex Wilber",
        exchange_permission_kind="full_access",
    )
    plan = ActionPlan(
        operation_id="op-ex",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        action_label="Manage shared mailbox permissions",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.SUCCEEDED,
        required_capabilities=frozenset(),
    )
    execution = ActionExecutionResult(
        operation_id="op-ex",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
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
    panel = view._result_details.toPlainText()
    assert "Shared mailbox: Support" in panel
    assert "Delegate: Alex Wilber" in panel
    assert "Permission: Full Access" in panel


def test_switching_result_rows_updates_details_panel(qapp) -> None:
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    summary = view.findChild(QLabel, "ResultDetailsSummary")
    assert summary is not None
    assert "Microsoft Graph refused deletion (HTTP 403)" in summary.text()
    view._results.selectRow(0)
    assert summary.isHidden()
    view._results.selectRow(1)
    assert not summary.isHidden()
    assert "Microsoft Graph refused deletion (HTTP 403)" in summary.text()


def test_failed_result_reason_in_always_visible_summary_widget(qapp) -> None:
    """Regression: HTTP 403 explanation must not require scrolling the details body."""
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    summary = view.findChild(QLabel, "ResultDetailsSummary")
    assert summary is not None
    assert summary.objectName() == "ResultDetailsSummary"
    assert not summary.isHidden()
    assert summary.text().strip()
    assert "HTTP 403" in summary.text()
    scroll = view._result_details
    assert summary.text() not in scroll.toPlainText().splitlines()[:4]


def test_action_center_tables_keep_two_rows_visible(qapp) -> None:
    """Completed actions must not collapse target/results tables to headers only."""
    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)

    for width, height in ((1024, 800), (820, 640), (680, 520)):
        view.resize(width, height)
        view.show()
        qapp.processEvents()
        for table in (view._table, view._results):
            assert table.rowCount() == 2
            row_pixels = table.rowHeight(0) + table.rowHeight(1)
            assert table.viewport().height() >= row_pixels, (
                f"{width}x{height}: {table.objectName()} collapsed below two data rows"
            )
        assert "HTTP 403" in view._result_details_summary.text()
    view.close()


def test_action_center_footer_stays_visible_when_content_scrolls(qapp) -> None:
    """The operator must retain access to New action at small window sizes."""
    from PyQt6.QtCore import QPoint

    view = ActionCenterView()
    plan, execution = _delete_plan_partial_execution()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    view.resize(680, 520)
    view.show()
    qapp.processEvents()

    assert view._content_scroll.verticalScrollBar().maximum() > 0
    assert view._new_action.isVisible()
    footer_bottom = view._new_action.mapTo(view, QPoint(0, 0)).y() + view._new_action.height()
    assert footer_bottom <= view.height()
    assert "HTTP 403" in view._result_details_summary.text()
    view.close()

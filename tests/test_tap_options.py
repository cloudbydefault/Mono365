import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox

from mono365.actions.definitions import ACTION_CREATE_TAP, capabilities_for_action
from mono365.actions.models import RiskLevel
from mono365.actions.plan import ActionPlan, ActionPlanTarget, ActionPreflight, ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.tap_config import TapOptions, format_tap_preview_summary
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.ui.action_state import ActionFlowController
from mono365.ui.tap_options_dialog import TapOptionsDialog
from mono365.ui.views.action_center import ActionCenterView
from tests.test_action_flow_controller import FakeGraphService, _session

SENTINEL = "SUPER_SECRET_MUST_NEVER_APPEAR"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 25, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _user() -> LiveUser:
    return LiveUser(
        id=TARGET,
        display_name="Alex Wilber",
        user_principal_name="AlexW@example.com",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _plan_target() -> ActionPlanTarget:
    return ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id=TARGET,
            display_name="Alex Wilber",
            user_principal_name="AlexW@example.com",
            origin=ActionTargetOrigin.MANUAL_LIVE,
            live_user=_user(),
        ),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="",
        current_state="Authentication credential state not modified yet",
        planned_change="Create Temporary Access Pass",
    )


def _tap_plan() -> ActionPlan:
    return ActionPlan(
        operation_id="op-tap",
        action_id=ACTION_CREATE_TAP,
        action_label="Temporary Access Pass",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(_plan_target(),),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_CREATE_TAP),
        confirmed=False,
    )


def test_tap_dialog_shows_selected_users(qapp) -> None:
    dialog = TapOptionsDialog((_plan_target(),))
    assert "Alex Wilber" in dialog._user_list.toPlainText()
    assert "AlexW@example.com" in dialog._user_list.toPlainText()


def test_tap_dialog_default_values(qapp) -> None:
    dialog = TapOptionsDialog((_plan_target(),))
    assert dialog._lifetime.value() == 60
    assert dialog._one_time.isChecked()
    assert not dialog._copy.isChecked()


def test_tap_dialog_layout_basics(qapp) -> None:
    dialog = TapOptionsDialog((_plan_target(),))
    assert dialog.windowTitle() == "Generate Temporary Access Pass"
    assert dialog.width() >= 880
    assert dialog.minimumHeight() >= 560
    assert dialog._lifetime.maximumWidth() <= 160
    assert dialog._scroll_area.objectName() == "SettingsScrollArea"
    box = dialog.findChild(QDialogButtonBox)
    assert box is not None
    assert box.button(QDialogButtonBox.StandardButton.Ok).text() == "Continue to preview"


def test_tap_dialog_continue_stores_options(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _tap_plan()
    dialog = TapOptionsDialog((_plan_target(),))
    dialog._lifetime.setValue(120)
    dialog._copy.setChecked(True)
    dialog._accept_options()
    assert dialog.options == TapOptions(
        lifetime_minutes=120,
        is_usable_once=True,
        copy_to_clipboard=True,
    )
    controller.configure_tap(dialog.options)
    assert controller.tap_configured
    summary = controller.tap_preview_summary
    assert summary is not None
    assert "Lifetime: 120 minutes" in summary
    assert SENTINEL not in summary


def test_tap_dialog_cancel_does_not_store_options(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _tap_plan()
    dialog = TapOptionsDialog((_plan_target(),))
    dialog.reject()
    assert dialog.options is None
    assert not controller.tap_configured


def test_action_center_shows_tap_summary_without_secret(qapp) -> None:
    options = TapOptions(lifetime_minutes=90, is_usable_once=False, copy_to_clipboard=True)
    summary = format_tap_preview_summary(options)
    assert SENTINEL not in summary
    assert "One-time use: No" in summary
    view = ActionCenterView()
    view.show_plan(
        _tap_plan(),
        ActionPreflight(True, None, frozenset()),
        tap_summary=summary,
        tap_ready=True,
    )
    assert "Lifetime: 90 minutes" in view._scope_preview.toPlainText()
    assert SENTINEL not in view._scope_preview.toPlainText()
    assert "Lifetime" not in view._meta.text()
    assert view._execute.isEnabled()


def test_tap_options_cleared_on_new_action(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _tap_plan()
    controller.configure_tap(TapOptions())
    controller.start_action(ACTION_CREATE_TAP)
    assert not controller.tap_configured


def test_tap_options_cleared_on_clear_plan(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _tap_plan()
    controller.configure_tap(TapOptions())
    controller.clear_plan()
    assert not controller.tap_configured


def test_execute_requires_tap_configuration(qapp) -> None:
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    plan = _tap_plan().with_status(ActionStatus.PREVIEW_READY)
    controller._plan = plan
    controller.confirm_plan()
    with pytest.raises(ValueError, match="Temporary Access Pass options"):
        controller.execute()

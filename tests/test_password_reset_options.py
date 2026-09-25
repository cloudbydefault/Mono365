import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox

from mono365.actions.credential_policy import (
    SYNCED_PASSWORD_WRITEBACK_WARNING,
    reset_password_block_reason,
)
from mono365.actions.execution_bundle import BoundActionExecution
from mono365.actions.password_reset_config import (
    PasswordResetExecutionInput,
    PasswordResetMode,
    PasswordResetOptions,
    format_password_reset_preview_summary,
    validate_password_reset_options,
)
from mono365.actions.password_reset_generator import (
    PasswordGeneratorError,
    generate_passwords_for_targets,
    generate_strong_password,
)
from mono365.actions.operations_credentials import execute_reset_password
from mono365.actions.plan import ActionPlan, ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.auth_operations import AuthOperationPollResult, AuthOperationStatus
from mono365.graph.errors import GraphNetworkError, GraphErrorDetails
from mono365.graph.models import LiveUser
from mono365.graph.mutation import GraphMutationResult
from mono365.ui.password_reset_dialog import PasswordResetOptionsDialog
from unittest.mock import MagicMock

SENTINEL = "SUPER_SECRET_MUST_NEVER_APPEAR"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 9, 25, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _user(**kwargs) -> LiveUser:
    defaults = {
        "id": TARGET,
        "display_name": "User",
        "user_principal_name": "user@example.test",
        "mail": None,
        "account_enabled": True,
        "user_type": "Member",
    }
    defaults.update(kwargs)
    return LiveUser(**defaults)


def _target(user: LiveUser | None = None) -> ActionTarget:
    live = user or _user()
    return ActionTarget(
        target_type="user",
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=live,
    )


def _preview_reset_plan() -> ActionPlan:
    from mono365.actions.models import RiskLevel
    from mono365.actions.plan import ActionStatus
    from mono365.actions.definitions import ACTION_RESET_PASSWORD, capabilities_for_action
    from tests.test_credential_actions import _executable_reset_plan

    base = _executable_reset_plan()
    return ActionPlan(
        operation_id=base.operation_id,
        action_id=ACTION_RESET_PASSWORD,
        action_label=base.action_label,
        tenant_id=base.tenant_id,
        operator=base.operator,
        created_at=base.created_at,
        targets=base.targets,
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(ACTION_RESET_PASSWORD),
        confirmed=True,
        execution_started=False,
    )


def _plan_target(user: LiveUser | None = None) -> ActionPlanTarget:
    return ActionPlanTarget(
        target=_target(user),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="",
        current_state="Cloud-managed account",
        planned_change="Reset password",
    )


def test_strong_generator_length_and_classes() -> None:
    options = PasswordResetOptions(length=16)
    password = generate_strong_password(options)
    assert len(password) == 16
    assert any(c.isupper() for c in password)
    assert any(c.islower() for c in password)
    assert any(c.isdigit() for c in password)
    assert any(c in "!@#$%^&*()-_=+[]{}?" for c in password)


def test_strong_generator_rejects_single_category() -> None:
    options = PasswordResetOptions(
        include_uppercase=True,
        include_lowercase=False,
        include_numbers=False,
        include_symbols=False,
    )
    with pytest.raises(PasswordGeneratorError):
        generate_strong_password(options)


def test_bulk_generates_unique_passwords() -> None:
    options = PasswordResetOptions()
    passwords = generate_passwords_for_targets(options, target_count=3)
    assert len(passwords) == 3
    assert len(set(passwords)) == 3


def test_manual_mode_requires_single_target() -> None:
    options = PasswordResetOptions(mode=PasswordResetMode.MANUAL)
    with pytest.raises(PasswordGeneratorError):
        generate_passwords_for_targets(
            options,
            target_count=2,
            manual_password=SENTINEL,
        )


def test_execution_input_repr_redacts_manual() -> None:
    item = PasswordResetExecutionInput(
        options=PasswordResetOptions(mode=PasswordResetMode.MANUAL),
        manual_password=SENTINEL,
    )
    assert SENTINEL not in repr(item)


def test_synced_user_not_blocked_but_cloud_eligible() -> None:
    assert reset_password_block_reason(
        _user(on_premises_sync_enabled=True),
        operator_object_id=OPERATOR,
        target_object_id=TARGET,
    ) is None
    assert SYNCED_PASSWORD_WRITEBACK_WARNING


def test_reset_posts_supplied_password_body() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="rid",
        payload=None,
        location=f"https://graph.microsoft.com/v1.0/users/{TARGET}/authentication/operations/op1",
    )
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.SUCCEEDED
    )
    execute_reset_password(
        _target(),
        mutation,
        auth_ops,
        operation_id="op-1",
        new_password=SENTINEL,
    )
    assert mutation.post.call_args.kwargs["json_body"] == {"newPassword": SENTINEL}


def test_post_network_ambiguity_retains_password_credential() -> None:
    mutation = MagicMock()
    mutation.post.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network_error", "offline")
    )
    outcome = execute_reset_password(
        _target(),
        mutation,
        MagicMock(),
        operation_id="op-1",
        new_password=SENTINEL,
    )
    assert outcome.credential is not None
    assert outcome.credential.secret_value == SENTINEL


def test_lro_failed_discards_password() -> None:
    mutation = MagicMock()
    mutation.post.return_value = GraphMutationResult(
        success=True,
        status=202,
        request_id="rid",
        payload=None,
        location=f"https://graph.microsoft.com/v1.0/users/{TARGET}/authentication/operations/op1",
    )
    auth_ops = MagicMock()
    auth_ops.poll_until_terminal.return_value = AuthOperationPollResult(
        AuthOperationStatus.FAILED,
        "Example failure reason",
    )
    outcome = execute_reset_password(
        _target(),
        mutation,
        auth_ops,
        operation_id="op-1",
        new_password=SENTINEL,
    )
    assert outcome.credential is None
    assert "Example failure reason" in (outcome.result.safe_error or "")


def test_password_reset_dialog_layout_defaults(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    assert dialog.minimumWidth() >= 880
    assert dialog.minimumHeight() >= 620
    assert dialog.width() >= 900
    assert dialog._user_list.maximumHeight() <= 110
    assert dialog._user_list.minimumHeight() >= 60
    assert dialog._length.maximumWidth() <= 160
    assert dialog._force_change_helper.wordWrap()
    assert dialog._scroll_area.objectName() == "SettingsScrollArea"
    assert dialog._scroll_area.widgetResizable()


def test_password_reset_dialog_strong_mode_stack(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    assert dialog._mode_stack.currentIndex() == 0
    assert dialog._mode_stack.currentWidget() is dialog._strong_page


def test_password_reset_dialog_manual_mode_stack(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    dialog._mode_manual.setChecked(True)
    dialog._update_mode_stack()
    assert dialog._mode_stack.currentIndex() == 1
    assert dialog._mode_stack.currentWidget() is dialog._manual_page


def test_password_reset_dialog_has_bottom_actions(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    box = dialog.findChild(QDialogButtonBox)
    assert box is not None
    assert box.button(QDialogButtonBox.StandardButton.Ok).text() == "Continue to preview"


def test_password_reset_dialog_force_change_disabled(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    assert dialog._force_change.isChecked()
    assert not dialog._force_change.isEnabled()
    assert dialog._mode_strong.isChecked()
    assert dialog._length.value() == 14
    assert not dialog._mode_passphrase.isEnabled()


def test_password_reset_dialog_bulk_disables_manual(qapp) -> None:
    targets = (_plan_target(), _plan_target(_user(id="cccccccc-cccc-4ccc-8ccc-cccccccccccc")))
    dialog = PasswordResetOptionsDialog(targets)
    assert not dialog._mode_manual.isEnabled()


def test_bound_action_execution_repr_redacts_password_map() -> None:
    from tests.test_action_flow_controller import _preview_plan, _session

    bound = BoundActionExecution(
        plan=_preview_plan(),
        session=_session(),
        graph_generation=1,
        mutation=MagicMock(),
        users=MagicMock(),
        auth_ops=MagicMock(),
        password_reset_by_target={TARGET: SENTINEL},
    )
    text = repr(bound)
    assert SENTINEL not in text
    assert "redacted" in text


def test_validate_strong_requires_two_categories() -> None:
    options = PasswordResetOptions(
        include_uppercase=True,
        include_lowercase=False,
        include_numbers=False,
        include_symbols=False,
    )
    with pytest.raises(ValueError, match="two character"):
        validate_password_reset_options(options, target_count=1)


def test_manual_summary_omits_unique_per_user() -> None:
    summary = format_password_reset_preview_summary(
        PasswordResetOptions(mode=PasswordResetMode.MANUAL)
    )
    assert "Unique per user" not in summary


def test_dialog_take_manual_password_clears_internal_copy(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    dialog._manual_password = SENTINEL
    assert dialog.take_manual_password() == SENTINEL
    assert dialog.take_manual_password() == ""
    assert dialog._manual_password == ""


def test_password_reset_dialog_unique_checkbox_disabled(qapp) -> None:
    dialog = PasswordResetOptionsDialog((_plan_target(),))
    assert dialog._unique.isChecked()
    assert not dialog._unique.isEnabled()


def test_password_execution_map_cleared_after_run(qapp) -> None:
    from mono365.actions.definitions import ACTION_RESET_PASSWORD
    from mono365.actions.execution_bundle import BoundActionExecution
    from mono365.actions.plan import ActionStatus
    from mono365.ui.action_state import ActionFlowController
    from tests.test_action_flow_controller import FakeGraphService, _preview_plan

    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    plan = _preview_plan()
    plan = plan.with_status(ActionStatus.PREVIEW_READY)
    controller._plan = plan
    password_map = {TARGET: SENTINEL}
    bound = BoundActionExecution(
        plan=plan.with_execution_started(),
        session=service.session,
        graph_generation=service.generation,
        mutation=service.mutation,
        users=service.users,
        auth_ops=MagicMock(),
        password_reset_by_target=password_map,
    )
    controller._engine.execute = MagicMock(
        return_value=(bound.plan, MagicMock(), ())
    )
    controller._run_execution(bound)
    assert password_map == {}


def test_controller_rejects_invalid_strong_options_before_graph(qapp) -> None:
    from mono365.actions.plan import ActionStatus
    from mono365.ui.action_state import ActionFlowController
    from tests.test_action_flow_controller import FakeGraphService
    service = FakeGraphService()
    controller = ActionFlowController(service, MagicMock())
    controller._plan = _preview_reset_plan()
    controller.configure_password_reset(
        PasswordResetOptions(
            include_uppercase=True,
            include_lowercase=False,
            include_numbers=False,
            include_symbols=False,
        )
    )
    with pytest.raises(ValueError, match="two character"):
        controller.execute()
    assert controller.plan.status is not ActionStatus.EXECUTING


def test_main_window_handles_execute_value_error(qapp) -> None:
    from unittest.mock import MagicMock, patch

    from mono365.ui.main_window import MainWindow

    window = MainWindow.__new__(MainWindow)
    window._action_flow = MagicMock()
    window._action_flow.plan = _preview_reset_plan()
    window._action_flow.password_reset_configured = True
    window._action_flow.preflight = MagicMock()
    window._action_flow.busy = False
    window._refresh_action_center = MagicMock()
    window._action_flow.execute.side_effect = ValueError(
        "Select at least two character categories."
    )
    with patch("mono365.ui.main_window.ActionConfirmDialog") as dialog_cls:
        dialog_cls.return_value.exec.return_value = (
            dialog_cls.return_value.DialogCode.Accepted
        )
        with patch("mono365.ui.main_window.inform_action_blocked") as inform:
            MainWindow._confirm_and_execute(window)
            inform.assert_called_once()
    window._action_flow.execute.assert_called_once()

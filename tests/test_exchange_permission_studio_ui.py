"""Exchange Permission Studio workflow UI."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from mono365.actions.definitions import (
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_REVOKE_SESSIONS,
)
from mono365.actions.execution_bundle import ActionExecutionOutcome
from mono365.actions.models import RiskLevel
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.shared_mailbox_delegation import (
    CONFIRMATION_TOKEN,
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.shared_mailbox_delegation_preview import plan_targets_for_scope
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.exchange.models import ExchangeDelegateSearchResult
from mono365.graph.models import OperatorIdentity
from mono365.ui.exchange_permission_studio import (
    STUDIO_PAGE_DELEGATES,
    STUDIO_PAGE_PERMISSIONS,
    STUDIO_PAGE_RESOURCES,
    STUDIO_PAGE_RESULTS,
    STUDIO_PAGE_REVIEW,
    ExchangePermissionStudio,
    _result_mark,
    _result_state_label,
    _verification_short,
)
from mono365.ui.main_window import MainWindow
from mono365.ui.views.exchange import ExchangeView
from tests.shared_mailbox_delegation_fakes import (
    GENERATION,
    TENANT,
    FakeExchange,
    FakeWorker,
    delegate,
    grant_changes,
    mailbox,
    pair_map,
    seed_standard,
)
from mono365.actions.shared_mailbox_delegation_prepare import (
    build_shared_mailbox_delegation_scope,
)

NOW = datetime(2026, 10, 1, 12, 0)
ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT_B = "22222222-2222-4222-8222-222222222222"
LONG_ERROR = (
    "Exchange Online refused the Send on Behalf change because the current "
    "GrantSendOnBehalfTo set could not be updated. " * 4
)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _smb():
    return mailbox(identity="SMB_TEST_MONO365", name="SMB_TEST_MONO365")


def _alex() -> ExchangeDelegateSearchResult:
    return ExchangeDelegateSearchResult(
        exchange_identity="Alex Wilber",
        display_name="Alex Wilber",
        primary_smtp_address="AlexW@contoso.com",
        user_principal_name=None,
        external_directory_object_id=ALEX_ID,
        recipient_type_details="UserMailbox",
        account_enabled=True,
        user_type="Member",
    )


def _seed_mailbox(studio: ExchangePermissionStudio):
    selected = _smb()
    studio._mailboxes = [selected]
    studio._selected_mailbox_keys = [selected.exchange_identity.casefold()]
    studio._refresh_mailbox_table()
    return selected


def _seed_delegate(studio: ExchangePermissionStudio) -> None:
    studio._delegate_selector._selected_order = [ALEX_ID]
    studio._delegate_selector._selected_users[ALEX_ID] = _alex()
    studio._on_delegate_selection_changed()


def _prepared_scope():
    worker = FakeWorker()
    seed_standard(worker)
    prepared = build_shared_mailbox_delegation_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        mailboxes=(mailbox(),),
        delegates=(delegate(),),
        requested_by_pair=pair_map(
            (mailbox(),),
            (delegate(),),
            grant_changes(
                send_as=ExchangePermissionOperation.GRANT,
                behalf=ExchangePermissionOperation.REMOVE,
            ),
        ),
    )
    assert prepared.scope is not None
    return prepared.scope


def _operator() -> OperatorIdentity:
    return OperatorIdentity(
        object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="Admin",
        user_principal_name="admin@example.test",
        mail=None,
    )


def _plan_for_scope(scope, *, status: ActionStatus = ActionStatus.PREVIEW_READY):
    return ActionPlan(
        operation_id="op-studio",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        action_label="Manage shared mailbox permissions",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=plan_targets_for_scope(scope),
        risk_level=RiskLevel.SENSITIVE,
        status=status,
        required_capabilities=frozenset(),
    )


_TERMINAL_PLAN_STATUSES = frozenset(
    {
        ActionStatus.SUCCEEDED,
        ActionStatus.PARTIAL,
        ActionStatus.FAILED,
        ActionStatus.UNCERTAIN,
    }
)


def _owned_plan(status: ActionStatus, operation_id: str = "op-studio") -> ActionPlan:
    plan = replace(
        _plan_for_scope(_prepared_scope(), status=status),
        operation_id=operation_id,
    )
    if status in _TERMINAL_PLAN_STATUSES:
        return plan.with_execution_started().with_status(status)
    return plan


def test_studio_starts_on_mailboxes(qapp) -> None:
    studio = ExchangePermissionStudio()
    assert studio.workflow_page == STUDIO_PAGE_RESOURCES
    assert not studio._mailbox_continue.isEnabled()
    labels = [widget.text() for widget in studio.findChildren(QPushButton)]
    assert "Resolve unresolved users…" not in labels


def test_shared_mailbox_resource_page_has_back_to_exchange(qapp) -> None:
    studio = ExchangePermissionStudio()
    labels = [widget.text() for widget in studio.findChildren(QPushButton)]
    assert "← Back to Exchange" in labels
    assert "Show all" in labels
    assert studio._resources_back.isEnabled()


def test_mailbox_continue_requires_selection(qapp) -> None:
    studio = ExchangePermissionStudio()
    _seed_mailbox(studio)
    assert studio._mailbox_continue.isEnabled()
    studio._mailbox_continue.click()
    assert studio.workflow_page == STUDIO_PAGE_DELEGATES
    assert "SMB_TEST_MONO365" in studio._delegate_mailbox_names.text()


def test_delegates_default_to_live_search_only(qapp) -> None:
    studio = ExchangePermissionStudio()
    _seed_mailbox(studio)
    studio.show_delegates_page()
    selector = studio._delegate_selector
    assert selector.delegate_mode == 0
    assert selector._mode_stack.currentIndex() == 0
    assert selector._paste_toggle.isHidden() or selector._mode_stack.currentIndex() == 0
    assert not selector._bulk_selector.isVisibleTo(studio)


def test_paste_opens_separate_dialog(qapp) -> None:
    studio = ExchangePermissionStudio()
    selector = studio._delegate_selector
    selector.bind_services(MagicMock(), MagicMock())
    selector.set_graph_policy(
        connected=True,
        users_read=True,
        graph_generation=1,
        tenant_id=TENANT,
    )
    selector.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=1)
    dialog = selector.create_paste_dialog()
    assert dialog is not None
    assert dialog.windowTitle() == "Paste multiple users"
    assert selector._mode_stack.currentIndex() == 0
    dialog.close()


def test_apply_paste_returns_to_search(qapp) -> None:
    studio = ExchangePermissionStudio()
    from mono365.targets.models import TargetIdentity, TargetType
    from datetime import timezone
    from pathlib import Path

    identity = TargetIdentity(
        target_type=TargetType.USER,
        stable_identifier=ALEX_ID,
        display_label="Alex Wilber",
        primary_identifier="AlexW@contoso.com",
        source_family="test",
        source_snapshot=Path("/"),
        captured_at=datetime.now(timezone.utc),
    )
    studio._delegate_selector._users_read = True
    studio._delegate_selector.apply_paste_identities((identity,))
    assert studio._delegate_selector.has_confirmed_delegates()
    assert studio._delegate_selector.delegate_mode == 0


def test_delegate_continue_and_preservation(qapp) -> None:
    studio = ExchangePermissionStudio()
    _seed_mailbox(studio)
    studio.show_delegates_page()
    assert not studio._delegate_continue.isEnabled()
    _seed_delegate(studio)
    assert studio._delegate_continue.isEnabled()
    studio._full_access.setCurrentIndex(1)
    studio._delegate_continue.click()
    assert studio.workflow_page == STUDIO_PAGE_PERMISSIONS
    studio._permissions_back.click()
    assert studio.workflow_page == STUDIO_PAGE_DELEGATES
    assert studio._delegate_selector.has_confirmed_delegates()
    studio._delegate_continue.click()
    assert studio._full_access.currentData() is ExchangePermissionOperation.GRANT


def test_permissions_review_requires_change(qapp) -> None:
    studio = ExchangePermissionStudio()
    _seed_mailbox(studio)
    _seed_delegate(studio)
    studio.show_permissions_page()
    assert not studio._review_continue.isEnabled()
    studio._send_as.setCurrentIndex(1)
    assert studio._review_continue.isEnabled()


def test_specialized_review_not_action_center(qapp) -> None:
    studio = ExchangePermissionStudio()
    navigated: list[str] = []
    studio.review_requested.connect(lambda _req: navigated.append("review"))
    _seed_mailbox(studio)
    _seed_delegate(studio)
    studio._full_access.setCurrentIndex(1)
    studio._emit_review()
    assert navigated == ["review"]
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    studio.present_review(plan, ActionPreflight(True, None, frozenset()), scope)
    assert studio.workflow_page == STUDIO_PAGE_REVIEW
    html = studio._review_browser.toHtml()
    assert "Alex" in html
    labels = " ".join(widget.text() for widget in studio.findChildren(QLabel))
    assert f"Type {CONFIRMATION_TOKEN}" in labels
    studio._confirm.setText(CONFIRMATION_TOKEN)
    assert studio.confirmation_token_matches()
    assert studio._apply.isEnabled()


def test_results_group_and_wrap_long_error(qapp) -> None:
    studio = ExchangePermissionStudio()
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    target = plan.targets[0].target
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.PARTIAL,
        completed_at=NOW,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.UNCERTAIN,
                safe_error=LONG_ERROR,
                request_id="req-1",
                pre_state="Not granted",
                requested_change="Grant Full Access",
            ),
        ),
    )
    studio.present_results(execution)
    assert studio.workflow_page == STUDIO_PAGE_RESULTS
    text = studio._results_browser.toPlainText()
    assert LONG_ERROR.strip() in text
    assert "Failed" in studio._results_summary.text() or "Partial" in studio._results_overall.text()


def test_disconnect_blocks_execution(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=1)
    _seed_mailbox(studio)
    _seed_delegate(studio)
    studio._full_access.setCurrentIndex(1)
    scope = _prepared_scope()
    studio.present_review(
        _plan_for_scope(scope),
        ActionPreflight(True, None, frozenset()),
        scope,
    )
    studio._confirm.setText(CONFIRMATION_TOKEN)
    studio.set_exchange_policy(connected=False, tenant_id=TENANT, exchange_epoch=1)
    assert not studio._apply.isEnabled()
    assert studio.workflow_page == STUDIO_PAGE_RESOURCES


def test_smb_invalidation_mentions_shared_mailboxes(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=1)
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=2)
    assert "Shared mailbox selections were cleared." in studio._banner.text()
    assert "Distribution list selections were cleared." not in studio._banner.text()


def test_hub_open_requests_studio(qapp) -> None:
    view = ExchangeView()
    seen: list[int] = []
    view.studio_requested.connect(lambda: seen.append(1))
    open_btn = next(
        widget
        for widget in view._hub.findChildren(QPushButton)
        if widget.text() == "Open"
    )
    open_btn.click()
    assert seen == [1]


def test_main_window_open_launches_studio(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._open_exchange_permission_studio()
    assert window._exchange_studio.isVisible()
    assert window._exchange_studio.workflow_page == STUDIO_PAGE_RESOURCES
    window._exchange_studio.close()
    window.close()


def _partial_main_window() -> MainWindow:
    window = MainWindow.__new__(MainWindow)
    window._exchange_studio_prepare_pending = False
    window._exchange_studio_operation_id = None
    window._assisted_apply_pending = False
    window._assisted_dialog = None
    window._action_center_view = MagicMock()
    window._activity_view = MagicMock()
    window._action_flow = MagicMock()
    window._action_flow.plan = None
    window._action_flow.busy = False
    window._action_flow.last_execution = None
    window._action_flow.shared_mailbox_delegation_scope = None
    window._refresh_action_center = MagicMock()
    window._exchange_studio = MagicMock()
    window._exchange_studio.isVisible = MagicMock(return_value=True)
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    return window


def test_studio_is_window_modal(qapp) -> None:
    parent = QWidget()
    studio = ExchangePermissionStudio(parent=parent)
    assert studio.windowModality() == Qt.WindowModality.WindowModal


def test_studio_window_modal_owned_by_parent(qapp) -> None:
    parent = QWidget()
    studio = ExchangePermissionStudio(parent=parent)
    assert studio.parentWidget() is parent
    assert studio.windowModality() == Qt.WindowModality.WindowModal


def test_studio_review_sets_prepare_pending(qapp) -> None:
    window = _partial_main_window()
    window._action_flow.prepare_shared_mailbox_permissions = MagicMock()
    window._studio_review_shared_mailbox_permissions(object())
    assert window._exchange_studio_prepare_pending is True
    window._action_flow.prepare_shared_mailbox_permissions.assert_called_once()


def test_legacy_review_does_not_set_prepare_pending(qapp) -> None:
    window = _partial_main_window()
    window._action_flow.prepare_shared_mailbox_permissions = MagicMock()
    window._review_shared_mailbox_permissions(object())
    assert window._exchange_studio_prepare_pending is False


def test_unrelated_preparation_does_not_touch_studio(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_prepare_pending = False
    window._action_preparation_started()
    window._exchange_studio.set_preparing.assert_not_called()
    window._exchange_studio.show_review_page.assert_not_called()


def test_studio_preparation_started_updates_studio(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_prepare_pending = True
    window._action_preparation_started()
    window._exchange_studio.set_preparing.assert_called_once_with(True)
    window._exchange_studio.show_review_page.assert_called_once()


def test_unrelated_preparation_failure_uses_normal_routing(
    qapp, monkeypatch
) -> None:
    blocked: list[str] = []
    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda _w, msg: blocked.append(msg),
    )
    window = _partial_main_window()
    window._exchange_studio_prepare_pending = False
    window._action_preparation_failed("boom")
    window._exchange_studio.show_prepare_error.assert_not_called()
    assert blocked == ["boom"]


def test_studio_preparation_failure_clears_pending(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_prepare_pending = True
    window._action_preparation_failed("studio boom")
    assert window._exchange_studio_prepare_pending is False
    window._exchange_studio.set_preparing.assert_called_with(False)
    window._exchange_studio.show_prepare_error.assert_called_once_with("studio boom")


def test_studio_preflight_presents_review(qapp) -> None:
    window = _partial_main_window()
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    window._exchange_studio_prepare_pending = True
    window._action_flow.plan = plan
    window._action_flow.shared_mailbox_delegation_scope = scope
    preflight = ActionPreflight(True, None, frozenset())
    window._action_preflight_changed(preflight)
    assert window._exchange_studio_prepare_pending is False
    assert window._exchange_studio_operation_id == "op-studio"
    window._exchange_studio.set_operation_id.assert_called_once_with("op-studio")
    window._exchange_studio.present_review.assert_called_once()


def test_legacy_preflight_does_not_present_in_studio(qapp) -> None:
    window = _partial_main_window()
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    window._exchange_studio_prepare_pending = False
    window._action_flow.plan = plan
    preflight = ActionPreflight(True, None, frozenset())
    window._action_preflight_changed(preflight)
    window._exchange_studio.present_review.assert_not_called()


def test_unrelated_execution_does_not_populate_studio(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_operation_id = "owned-op"
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    plan = replace(plan, operation_id="other-op")
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        target_results=(),
        completed_at=NOW,
    )
    outcome = ActionExecutionOutcome(plan=plan, execution=execution)
    window._action_execution_done(outcome)
    window._exchange_studio.present_results.assert_not_called()


def test_studio_execution_populates_results(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_operation_id = "op-studio"
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        target_results=(),
        completed_at=NOW,
    )
    window._action_flow.last_execution = execution
    outcome = ActionExecutionOutcome(plan=plan, execution=execution)
    window._action_execution_done(outcome)
    window._exchange_studio.present_results.assert_called_once_with(execution)


def test_studio_owns_operation_helpers(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.set_operation_id("op-1")
    assert studio.owns_operation("op-1")
    assert not studio.owns_operation("op-2")
    studio.clear_operation_ownership()
    assert studio.operation_id is None


def test_busy_actionflow_blocks_studio_open(tmp_path: Path, qapp, monkeypatch) -> None:
    blocked: list[str] = []
    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda _w, msg: blocked.append(msg),
    )
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._action_flow._busy = True
    window._open_exchange_permission_studio()
    assert not window._exchange_studio.isVisible()
    assert blocked
    assert "currently running" in blocked[0].lower()
    window.close()


def test_staged_non_studio_action_blocks_studio_open(qapp, monkeypatch) -> None:
    blocked: list[str] = []
    monkeypatch.setattr(
        "mono365.ui.main_window.inform_action_blocked",
        lambda _w, msg: blocked.append(msg),
    )
    window = _partial_main_window()
    window._exchange_view = MagicMock()
    window._exchange_view._show_hub = MagicMock()
    window.navigate_to = MagicMock()
    window._action_flow.plan = ActionPlan(
        operation_id="revoke-op",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    window._exchange_studio.isVisible = MagicMock(return_value=False)
    window._open_exchange_permission_studio()
    window._exchange_studio.open_clean.assert_not_called()
    assert blocked
    assert "staged" in blocked[0].lower()


def test_open_focuses_existing_executing_studio(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    studio = window._exchange_studio
    studio.show()
    studio._executing = True
    open_clean = MagicMock()
    studio.open_clean = open_clean
    raised = MagicMock()
    studio.raise_ = raised
    window._open_exchange_permission_studio()
    open_clean.assert_not_called()
    raised.assert_called()
    studio._executing = False
    studio.close()
    window.close()


def test_workflow_closed_clears_ownership(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_prepare_pending = False
    window._exchange_studio_operation_id = "op-studio"
    window._action_flow.plan = _owned_plan(ActionStatus.SUCCEEDED)
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    window._action_flow.clear_plan.assert_called_once()
    assert window._exchange_studio_operation_id is None
    window._exchange_studio.clear_operation_ownership.assert_called_once()


@pytest.mark.parametrize(
    "status",
    [
        ActionStatus.SUCCEEDED,
        ActionStatus.PARTIAL,
        ActionStatus.UNCERTAIN,
        ActionStatus.FAILED,
        ActionStatus.PREVIEW_READY,
    ],
)
def test_studio_owned_finished_plan_cleared_on_close(qapp, status: ActionStatus) -> None:
    window = _partial_main_window()
    plan = _owned_plan(status)
    window._exchange_studio_operation_id = plan.operation_id
    window._action_flow.plan = plan
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    window._action_flow.clear_plan.assert_called_once()
    assert window._exchange_studio_operation_id is None


def test_executing_studio_close_blocked_no_workflow_release(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio._executing = True
    emitted: list[int] = []
    studio.workflow_closed.connect(lambda: emitted.append(1))
    event = QCloseEvent()
    studio.closeEvent(event)
    assert not event.isAccepted()
    assert emitted == []


def test_busy_actionflow_skips_plan_release_on_studio_close(qapp) -> None:
    window = _partial_main_window()
    plan = _owned_plan(ActionStatus.SUCCEEDED)
    window._exchange_studio_operation_id = plan.operation_id
    window._action_flow.plan = plan
    window._action_flow.busy = True
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    window._action_flow.clear_plan.assert_not_called()


def test_unrelated_staged_plan_not_cleared_on_studio_close(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_operation_id = None
    window._action_flow.plan = ActionPlan(
        operation_id="revoke-op",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=(),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    window._action_flow.clear_plan.assert_not_called()


def test_stale_operation_id_does_not_clear_mismatched_plan(qapp) -> None:
    window = _partial_main_window()
    window._exchange_studio_operation_id = "stale-op"
    window._action_flow.plan = _owned_plan(ActionStatus.SUCCEEDED, operation_id="live-op")
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    window._action_flow.clear_plan.assert_not_called()
    assert window._exchange_studio_operation_id is None


def test_reopen_after_results_close_opens_clean(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    plan = _owned_plan(ActionStatus.SUCCEEDED)
    assert plan.execution_started is True
    window._exchange_studio_operation_id = plan.operation_id
    window._exchange_studio.set_operation_id(plan.operation_id)
    window._action_flow._plan = plan
    window._on_exchange_studio_workflow_closed()
    assert window._action_flow.plan is None
    assert window._exchange_studio_operation_id is None
    blocked: list[str] = []
    original = window._exchange_studio.open_clean

    def open_clean() -> None:
        original()

    window._exchange_studio.open_clean = MagicMock(side_effect=open_clean)
    window._open_exchange_permission_studio()
    window._exchange_studio.open_clean.assert_called_once()
    window._exchange_studio.close()
    window.close()


def test_workflow_closed_does_not_touch_audit_store(qapp) -> None:
    window = _partial_main_window()
    audit = MagicMock()
    window._audit_store = audit
    plan = _owned_plan(ActionStatus.SUCCEEDED)
    window._exchange_studio_operation_id = plan.operation_id
    window._action_flow.plan = plan
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    audit.assert_not_called()


def test_studio_workflow_closed_clears_real_terminal_plan(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    for status in (
        ActionStatus.SUCCEEDED,
        ActionStatus.PARTIAL,
        ActionStatus.FAILED,
        ActionStatus.UNCERTAIN,
    ):
        plan = _owned_plan(status)
        assert plan.execution_started is True
        window._exchange_studio_operation_id = plan.operation_id
        window._action_flow._plan = plan
        window._on_exchange_studio_workflow_closed()
        assert window._action_flow.plan is None
        assert window._exchange_studio_operation_id is None
    window.close()


def test_studio_clear_plan_value_error_is_logged_not_raised(
    qapp, caplog
) -> None:
    import logging

    window = _partial_main_window()
    plan = _owned_plan(ActionStatus.SUCCEEDED)
    window._exchange_studio_operation_id = plan.operation_id
    window._action_flow.plan = plan
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._action_flow.clear_plan = MagicMock(
        side_effect=ValueError("An action is currently executing and cannot be cleared.")
    )
    with caplog.at_level(logging.WARNING):
        window._on_exchange_studio_workflow_closed()
    assert window._action_flow.plan is plan
    assert any(
        "Could not release Studio-owned ActionFlow plan" in record.message
        for record in caplog.records
    )


def _result_target(
    *,
    permission_kind: ExchangePermissionKind = ExchangePermissionKind.SEND_ON_BEHALF,
):
    scope = _prepared_scope()
    plan = _plan_for_scope(scope)
    return replace(
        plan.targets[0].target,
        exchange_permission_kind=permission_kind.value,
    )


def _result_item(
    outcome: TargetOutcome,
    *,
    verification: VerificationState,
    requested_change: str = "Grant Full Access",
    permission_kind: ExchangePermissionKind = ExchangePermissionKind.SEND_ON_BEHALF,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=_result_target(permission_kind=permission_kind),
        outcome=outcome,
        verification=verification,
        requested_change=requested_change,
    )


def _studio_results_text(item: ActionTargetResult) -> str:
    studio = ExchangePermissionStudio()
    plan = _plan_for_scope(_prepared_scope())
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        completed_at=NOW,
        target_results=(item,),
    )
    studio.present_results(execution)
    return studio._results_browser.toPlainText()


def test_no_change_result_mark_is_neutral(qapp) -> None:
    item = _result_item(
        TargetOutcome.NO_CHANGE,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change="No change",
    )
    assert _result_mark(item) == "–"


def test_no_change_result_state_label(qapp) -> None:
    item = _result_item(
        TargetOutcome.NO_CHANGE,
        verification=VerificationState.NOT_APPLICABLE,
    )
    assert _result_state_label(item) == "No change"


def test_no_change_result_not_failure_mark(qapp) -> None:
    item = _result_item(
        TargetOutcome.NO_CHANGE,
        verification=VerificationState.NOT_APPLICABLE,
    )
    assert _result_mark(item) != "✕"
    text = _studio_results_text(item)
    assert "✕" not in text
    assert "no_change" not in text
    assert "No change" in text


def test_acknowledged_delayed_does_not_count_as_successful(qapp) -> None:
    item = _result_item(
        TargetOutcome.UNCERTAIN,
        verification=VerificationState.ACKNOWLEDGED_DELAYED,
        requested_change="Grant Send As",
        permission_kind=ExchangePermissionKind.SEND_AS,
    )
    assert _result_mark(item) != "✓"
    assert "Successful: 0" in _studio_results_summary_text(item)


def _studio_results_summary_text(item: ActionTargetResult) -> str:
    studio = ExchangePermissionStudio()
    plan = _plan_for_scope(_prepared_scope())
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        completed_at=NOW,
        target_results=(item,),
    )
    studio.present_results(execution)
    return studio._results_summary.text()


def test_succeeded_grant_result_rendering(qapp) -> None:
    item = _result_item(
        TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        requested_change="Grant Full Access",
        permission_kind=ExchangePermissionKind.FULL_ACCESS,
    )
    assert _result_mark(item) == "✓"
    assert _result_state_label(item) == "Added"
    text = _studio_results_text(item)
    assert "✓" in text
    assert "Added" in text
    assert "Verified" in text


def test_succeeded_remove_result_rendering(qapp) -> None:
    item = _result_item(
        TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFIED_SUCCESS,
        requested_change="Remove Send As",
        permission_kind=ExchangePermissionKind.SEND_AS,
    )
    assert _result_state_label(item) == "Removed"
    text = _studio_results_text(item)
    assert "Removed" in text
    assert "Verified" in text


def test_failed_result_still_shows_failure_mark(qapp) -> None:
    item = _result_item(
        TargetOutcome.FAILED,
        verification=VerificationState.UNCERTAIN,
    )
    assert _result_mark(item) == "✕"
    assert "Failed" in _studio_results_text(item)


def test_uncertain_result_still_shows_question_mark(qapp) -> None:
    item = _result_item(
        TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
    )
    assert _result_mark(item) == "?"
    assert "?" in _studio_results_text(item)


def test_skipped_result_still_shows_dash_mark(qapp) -> None:
    item = _result_item(
        TargetOutcome.SKIPPED,
        verification=VerificationState.NOT_APPLICABLE,
    )
    assert _result_mark(item) == "–"
    assert _verification_short(item) == "Skipped"

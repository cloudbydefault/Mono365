"""Exchange Permission Studio workflow UI."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.actions.definitions import ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS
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


def _plan_for_scope(scope):
    return ActionPlan(
        operation_id="op-studio",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        action_label="Manage shared mailbox permissions",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=plan_targets_for_scope(scope),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )


def test_studio_starts_on_mailboxes(qapp) -> None:
    studio = ExchangePermissionStudio()
    assert studio.workflow_page == STUDIO_PAGE_RESOURCES
    assert not studio._mailbox_continue.isEnabled()
    labels = [widget.text() for widget in studio.findChildren(QPushButton)]
    assert "Resolve unresolved users…" not in labels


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

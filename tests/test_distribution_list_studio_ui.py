"""Distribution List mode of Exchange Permission Studio."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.actions.definitions import ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS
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
    ExchangeDelegationResourceKind,
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.distribution_group_delegation import DYNAMIC_GROUP_UNSUPPORTED
from mono365.actions.distribution_group_delegation_preview import plan_targets_for_dl_scope
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.exchange.models import (
    ExchangeDelegateSearchResult,
    ExchangeDistributionGroupSearchResult,
)
from mono365.graph.models import OperatorIdentity
from mono365.ui.exchange_distribution_group_search_state import (
    LIVE_DISTRIBUTION_GROUP_SEARCH_DEBOUNCE_MS,
    ExchangeDistributionGroupSearchPayload,
)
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
from tests.distribution_group_delegation_fakes import (
    DL_OID,
    DL_SMTP,
    MESG_OID,
    MESG_SMTP,
    dl_changes,
    dl_pair_map,
    group,
    seed_distribution_groups,
)
from tests.shared_mailbox_delegation_fakes import (
    EPOCH,
    GENERATION,
    TENANT,
    FakeExchange,
    FakeWorker,
    delegate,
)

NOW = datetime(2026, 10, 1, 12, 0)
ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _operator() -> OperatorIdentity:
    return OperatorIdentity(
        object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        display_name="Admin",
        user_principal_name="admin@example.test",
        mail=None,
    )


def _alex() -> ExchangeDelegateSearchResult:
    return ExchangeDelegateSearchResult(
        exchange_identity="Allan Deyoung",
        display_name="Allan Deyoung",
        primary_smtp_address="Allan@contoso.com",
        user_principal_name=None,
        external_directory_object_id=ALEX_ID,
        recipient_type_details="UserMailbox",
        account_enabled=True,
        user_type="Member",
    )


def _dl_hit(
    *,
    identity: str = "DL_TEST_MONO365",
    name: str = "DL_TEST_MONO365",
    smtp: str = DL_SMTP,
    object_id: str = DL_OID,
    recipient_type: str = "MailUniversalDistributionGroup",
    alias: str = "dl_test",
    is_dynamic: bool = False,
) -> ExchangeDistributionGroupSearchResult:
    return ExchangeDistributionGroupSearchResult(
        exchange_identity=identity,
        display_name=name,
        alias=alias,
        primary_smtp_address=smtp,
        external_directory_object_id=object_id,
        recipient_type_details=recipient_type,
        is_dir_synced=False,
        is_dynamic=is_dynamic,
    )


def _seed_group_hits(studio: ExchangePermissionStudio, hits) -> None:
    payload = ExchangeDistributionGroupSearchPayload(
        candidates=tuple(hits),
        query="dl",
        tenant_id=TENANT,
        exchange_epoch=EPOCH,
        search_token=1,
    )
    studio._on_group_search_completed(payload)


def _check_group(studio: ExchangePermissionStudio, row: int) -> None:
    item = studio._group_table.item(row, 0)
    item.setCheckState(Qt.CheckState.Checked)


def _seed_delegate(studio: ExchangePermissionStudio) -> None:
    studio._delegate_selector._selected_order = [ALEX_ID]
    studio._delegate_selector._selected_users[ALEX_ID] = _alex()
    studio._on_delegate_selection_changed()


def _prepared_dl_scope():
    worker = FakeWorker()
    seed_distribution_groups(worker)
    worker.send_on_behalf[group().exchange_identity.casefold()] = [
        delegate().exchange_identity
    ]
    prepared = build_distribution_group_delegation_scope(
        FakeExchange(worker),
        tenant_id=TENANT,
        graph_generation=GENERATION,
        groups=(group(),),
        delegates=(delegate(name="Allan Deyoung"),),
        requested_by_pair=dl_pair_map(
            (group(),),
            (delegate(),),
            dl_changes(
                send_as=ExchangePermissionOperation.GRANT,
                behalf=ExchangePermissionOperation.REMOVE,
            ),
        ),
    )
    assert prepared.scope is not None
    return prepared.scope


def _plan_for_scope(scope, *, status: ActionStatus = ActionStatus.PREVIEW_READY):
    return ActionPlan(
        operation_id="op-dl-studio",
        action_id=ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
        action_label="Manage distribution list permissions",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=plan_targets_for_dl_scope(scope),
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


def _owned_plan(status: ActionStatus, operation_id: str = "op-dl-studio") -> ActionPlan:
    plan = replace(
        _plan_for_scope(_prepared_dl_scope(), status=status),
        operation_id=operation_id,
    )
    if status in _TERMINAL_PLAN_STATUSES:
        return plan.with_execution_started().with_status(status)
    return plan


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
    window._action_flow.distribution_group_delegation_scope = None
    window._refresh_action_center = MagicMock()
    window._exchange_studio = MagicMock()
    window._exchange_studio.isVisible = MagicMock(return_value=True)
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    return window


def test_dl_card_opens_studio(qapp) -> None:
    view = ExchangeView()
    seen: list[int] = []
    view.distribution_list_studio_requested.connect(lambda: seen.append(1))
    buttons = [
        widget
        for widget in view._hub.findChildren(QPushButton)
        if widget.text() == "Open"
    ]
    assert len(buttons) == 2
    buttons[1].click()
    assert seen == [1]


def test_main_window_dl_open_launches_studio(tmp_path: Path, qapp) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window._open_distribution_list_permission_studio()
    assert window._exchange_studio.isVisible()
    assert (
        window._exchange_studio.resource_kind
        is ExchangeDelegationResourceKind.DISTRIBUTION_LIST
    )
    assert window._exchange_studio.windowTitle() == "Distribution List permissions"
    assert "Distribution List permissions" in window._exchange_studio._subtitle.text()
    window._exchange_studio.close()
    window.close()


def _resource_button(studio: ExchangePermissionStudio, text: str) -> QPushButton:
    for button in studio.findChildren(QPushButton):
        if button.text() == text:
            return button
    raise AssertionError(f"Button {text!r} not found")


def test_resource_page_has_back_search_show_all_continue(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    assert _resource_button(studio, "← Back to Exchange") is not None
    assert studio._group_show_all_button.text() == "Show all"
    assert studio._mailbox_continue.text() == "Continue →"
    assert "Show all" in studio._mailbox_status.text()


def test_back_to_exchange_closes_idle_studio(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.show()
    closed: list[int] = []
    studio.workflow_closed.connect(lambda: closed.append(1))
    _resource_button(studio, "← Back to Exchange").click()
    assert not studio.isVisible()
    assert closed == [1]


def test_show_all_loads_table_and_status(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=EPOCH)
    studio.set_exchange_executable(True)
    payload = ExchangeDistributionGroupSearchPayload(
        candidates=(
            _dl_hit(),
            _dl_hit(
                identity="MESG_TEST_MONO365",
                name="MESG_TEST_MONO365",
                smtp=MESG_SMTP,
                object_id=MESG_OID,
                recipient_type="MailUniversalSecurityGroup",
            ),
        ),
        query="",
        tenant_id=TENANT,
        exchange_epoch=EPOCH,
        search_token=1,
        list_all=True,
    )
    search = MagicMock()
    search.load_all_groups.side_effect = lambda: studio._on_group_search_completed(
        payload
    )
    studio._group_search = search
    studio._on_show_all_groups()
    assert studio._group_table.rowCount() == 2
    assert "2 distribution lists loaded." in studio._mailbox_status.text()
    assert studio._group_show_all_button.isEnabled()


def test_show_all_preserves_selected_group_keys(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    _seed_group_hits(
        studio,
        (
            _dl_hit(),
            _dl_hit(
                identity="MESG_TEST_MONO365",
                name="MESG_TEST_MONO365",
                smtp=MESG_SMTP,
                object_id=MESG_OID,
                recipient_type="MailUniversalSecurityGroup",
            ),
        ),
    )
    _check_group(studio, 0)
    selected = list(studio._selected_group_keys)
    all_payload = ExchangeDistributionGroupSearchPayload(
        candidates=(
            _dl_hit(),
            _dl_hit(
                identity="MESG_TEST_MONO365",
                name="MESG_TEST_MONO365",
                smtp=MESG_SMTP,
                object_id=MESG_OID,
                recipient_type="MailUniversalSecurityGroup",
            ),
        ),
        query="",
        tenant_id=TENANT,
        exchange_epoch=EPOCH,
        search_token=2,
        list_all=True,
    )
    studio._on_group_search_completed(all_payload)
    assert studio._selected_group_keys == selected
    assert (
        studio._group_table.item(0, 0).checkState() is Qt.CheckState.Checked
    )


def test_live_search_after_show_all_keeps_selection(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    mesg = _dl_hit(
        identity="MESG_TEST_MONO365",
        name="MESG_TEST_MONO365",
        smtp=MESG_SMTP,
        object_id=MESG_OID,
        recipient_type="MailUniversalSecurityGroup",
    )
    studio._on_group_search_completed(
        ExchangeDistributionGroupSearchPayload(
            candidates=(_dl_hit(), mesg),
            query="",
            tenant_id=TENANT,
            exchange_epoch=EPOCH,
            search_token=1,
            list_all=True,
        )
    )
    _check_group(studio, 1)
    selected = list(studio._selected_group_keys)
    studio._on_group_search_completed(
        ExchangeDistributionGroupSearchPayload(
            candidates=(_dl_hit(),),
            query="dl",
            tenant_id=TENANT,
            exchange_epoch=EPOCH,
            search_token=2,
        )
    )
    assert studio._selected_group_keys == selected
    studio._on_group_search_completed(
        ExchangeDistributionGroupSearchPayload(
            candidates=(_dl_hit(), mesg),
            query="",
            tenant_id=TENANT,
            exchange_epoch=EPOCH,
            search_token=3,
            list_all=True,
        )
    )
    assert (
        studio._group_table.item(1, 0).checkState() is Qt.CheckState.Checked
    )


def test_show_all_button_disabled_while_loading(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=EPOCH)
    studio.set_exchange_executable(True)
    search = MagicMock()

    def hang() -> None:
        assert not studio._group_show_all_button.isEnabled()

    search.load_all_groups.side_effect = hang
    studio._group_search = search
    studio._on_show_all_groups()
    assert "Loading distribution lists" in studio._mailbox_status.text()


def test_show_all_failure_restores_button(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=EPOCH)
    studio.set_exchange_executable(True)
    studio._group_list_all_loading = True
    studio._on_group_search_failed("Exchange Online refused the request.")
    assert studio._group_show_all_button.isEnabled()
    assert "refused" in studio._mailbox_status.text()


def test_escape_closes_idle_studio(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.show()
    closed: list[int] = []
    studio.workflow_closed.connect(lambda: closed.append(1))
    QTest.keyClick(studio, Qt.Key.Key_Escape)
    assert not studio.isVisible()
    assert closed == [1]


def test_resource_page_searches_groups(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    assert studio._group_search_box.placeholderText() == (
        "Search distribution lists by name, alias, or email…"
    )
    assert studio._group_search_timer.interval() == LIVE_DISTRIBUTION_GROUP_SEARCH_DEBOUNCE_MS
    _seed_group_hits(
        studio,
        (
            _dl_hit(),
            _dl_hit(
                identity="MESG_TEST_MONO365",
                name="MESG_TEST_MONO365",
                smtp=MESG_SMTP,
                object_id=MESG_OID,
                recipient_type="MailUniversalSecurityGroup",
                alias="mesg_test",
            ),
        ),
    )
    assert studio._group_table.rowCount() == 2
    types = {
        studio._group_table.item(0, 2).text(),
        studio._group_table.item(1, 2).text(),
    }
    assert "Distribution List" in types
    assert "Mail-enabled Security Group" in types


def test_multi_select_groups_and_summary(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    _seed_group_hits(
        studio,
        (
            _dl_hit(),
            _dl_hit(
                identity="MESG_TEST_MONO365",
                name="MESG_TEST_MONO365",
                smtp=MESG_SMTP,
                object_id=MESG_OID,
                recipient_type="MailUniversalSecurityGroup",
            ),
        ),
    )
    _check_group(studio, 0)
    _check_group(studio, 1)
    summary = studio._group_selected_summary.text()
    assert "2 distribution lists selected" in summary
    assert "DL_TEST_MONO365" in summary
    assert studio._mailbox_continue.isEnabled()


def test_dynamic_group_not_selectable(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    payload = ExchangeDistributionGroupSearchPayload(
        candidates=(
            _dl_hit(
                identity="DYN_TEST_MONO365",
                name="DYN_TEST_MONO365",
                smtp="dyn_test@contoso.com",
                object_id="dyn-guid",
                recipient_type="DynamicDistributionGroup",
                is_dynamic=True,
            ),
        ),
        query="dyn_test@contoso.com",
        tenant_id=TENANT,
        exchange_epoch=EPOCH,
        search_token=1,
    )
    studio._on_group_search_completed(payload)
    check = studio._group_table.item(0, 0)
    assert not (check.flags() & Qt.ItemFlag.ItemIsUserCheckable)
    assert DYNAMIC_GROUP_UNSUPPORTED in studio._mailbox_status.text() or (
        studio._group_table.item(0, 1).toolTip() == DYNAMIC_GROUP_UNSUPPORTED
    )


def test_delegates_page_reused(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    _seed_group_hits(studio, (_dl_hit(),))
    _check_group(studio, 0)
    studio._mailbox_continue.click()
    assert studio.workflow_page == STUDIO_PAGE_DELEGATES
    assert "1 distribution list selected" in studio._delegate_mailbox_count.text()
    labels = [widget.text() for widget in studio.findChildren(QPushButton)]
    assert "Paste multiple users…" in labels or any(
        "Paste" in text for text in labels
    )


def test_permission_page_only_send_as_and_behalf(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    _seed_group_hits(studio, (_dl_hit(),))
    _check_group(studio, 0)
    studio._mailbox_continue.click()
    _seed_delegate(studio)
    studio._delegate_continue.click()
    assert studio.workflow_page == STUDIO_PAGE_PERMISSIONS
    assert studio._full_access_row.isHidden()
    assert studio._auto_mapping.isHidden()
    assert studio._auto_help.isHidden()
    labels = [widget.text() for widget in studio.findChildren(QLabel)]
    assert "Send As" in labels
    assert "Send on Behalf" in labels
    assert not studio._review_continue.isEnabled()
    studio._send_as.setCurrentIndex(1)
    assert studio._review_continue.isEnabled()


def test_back_forward_preserves_group_and_delegate_selection(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    _seed_group_hits(studio, (_dl_hit(), _dl_hit(
        identity="MESG_TEST_MONO365",
        name="MESG_TEST_MONO365",
        smtp=MESG_SMTP,
        object_id=MESG_OID,
        recipient_type="MailUniversalSecurityGroup",
    )))
    _check_group(studio, 0)
    _check_group(studio, 1)
    selected = list(studio._selected_group_keys)
    studio._mailbox_continue.click()
    _seed_delegate(studio)
    studio._delegates_back.click()
    assert studio.workflow_page == STUDIO_PAGE_RESOURCES
    assert studio._selected_group_keys == selected
    studio._mailbox_continue.click()
    assert studio._delegate_selector.has_confirmed_delegates()
    studio._delegate_continue.click()
    studio._permissions_back.click()
    assert studio.workflow_page == STUDIO_PAGE_DELEGATES
    assert studio._delegate_selector.has_confirmed_delegates()


def test_grouped_review_and_confirmation(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    scope = _prepared_dl_scope()
    studio.present_review(
        _plan_for_scope(scope),
        ActionPreflight(True, None, frozenset()),
        scope,
    )
    assert studio.workflow_page == STUDIO_PAGE_REVIEW
    assert studio._review_heading.text() == "Distribution List permissions"
    text = studio._review_browser.toPlainText()
    assert "DL_TEST_MONO365" in text
    assert "Allan Deyoung" in text or "Alex Wilber" in text
    assert "Send As" in text
    assert "Send on Behalf" in text
    assert "Full Access" not in text
    assert studio._apply.text() == "Apply Exchange permissions"
    assert not studio._apply.isEnabled()
    studio._confirm.setText(CONFIRMATION_TOKEN)
    assert studio.confirmation_token_matches()
    assert studio._apply.isEnabled()


def test_grouped_results(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    scope = _prepared_dl_scope()
    plan = _plan_for_scope(scope)
    send_as = next(
        item
        for item in plan.targets
        if item.target.exchange_permission_kind == ExchangePermissionKind.SEND_AS.value
    )
    behalf = next(
        item
        for item in plan.targets
        if item.target.exchange_permission_kind
        == ExchangePermissionKind.SEND_ON_BEHALF.value
    )
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        completed_at=NOW,
        target_results=(
            ActionTargetResult(
                target=send_as.target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                requested_change="Grant Send As",
            ),
            ActionTargetResult(
                target=behalf.target,
                outcome=TargetOutcome.NO_CHANGE,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change="No change",
            ),
        ),
    )
    studio.present_results(execution)
    assert studio.workflow_page == STUDIO_PAGE_RESULTS
    text = studio._results_browser.toPlainText()
    assert "DL_TEST_MONO365" in text
    assert "Send As" in text
    assert "Added" in text or "Verified" in text
    assert "No change" in text
    assert "Full Access" not in text


def test_dl_terminal_plan_clears_on_close_without_crash(tmp_path: Path, qapp) -> None:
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
    window._open_distribution_list_permission_studio()
    assert window._exchange_studio.isVisible()
    assert window._exchange_studio.workflow_page == STUDIO_PAGE_RESOURCES
    window._exchange_studio.close()
    window.close()


def test_dl_owned_finished_plan_cleared_on_close(qapp) -> None:
    window = _partial_main_window()
    plan = _owned_plan(ActionStatus.SUCCEEDED)
    window._exchange_studio_operation_id = plan.operation_id
    window._action_flow.plan = plan
    window._exchange_studio.is_executing = MagicMock(return_value=False)
    window._on_exchange_studio_workflow_closed()
    window._action_flow.clear_plan.assert_called_once()
    assert window._exchange_studio_operation_id is None


def test_shared_mailbox_mode_remains_unchanged(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.configure(ExchangeDelegationResourceKind.SHARED_MAILBOX)
    assert studio.resource_kind is ExchangeDelegationResourceKind.SHARED_MAILBOX
    assert studio.windowTitle() == "Shared mailbox permissions"
    assert not studio._full_access_row.isHidden()
    studio.show_permissions_page()
    studio._full_access.setCurrentIndex(1)
    studio._sync_automapping()
    assert studio._auto_mapping.isEnabled()
    assert not studio._auto_mapping.isHidden()
    labels = [widget.text() for widget in studio.findChildren(QLabel)]
    assert "Full Access" in labels
    assert studio._review_heading.text() == "Shared mailbox permissions"


def test_dl_invalidation_mentions_distribution_lists(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=1)
    studio.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=2)
    assert "Distribution list selections were cleared." in studio._banner.text()
    assert "Shared mailbox selections were cleared." not in studio._banner.text()

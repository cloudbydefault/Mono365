"""Exchange hub and Action Center columns for shared mailbox delegation."""

from __future__ import annotations

import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.actions.definitions import (
    ACTION_DEREGISTER_AUTOPILOT_DEVICES,
    ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
    ACTION_REVOKE_SESSIONS,
)
from mono365.actions.models import RiskLevel
from mono365.actions.plan import (
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    TargetEligibility,
)
from mono365.actions.shared_mailbox_delegation import (
    AUTOMAP_HELP,
    ExchangePermissionKind,
    ExchangePermissionOperation,
)
from mono365.actions.shared_mailbox_delegation_preview import plan_targets_for_scope
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.models import ExchangeDelegateSearchResult
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.ui.views.action_center import ActionCenterView
from mono365.ui.views.exchange import ExchangeView
from mono365.ui.views.shared_mailbox_permissions import (
    WORKFLOW_PAGE_DELEGATES,
    WORKFLOW_PAGE_MAILBOXES,
    WORKFLOW_PAGE_PERMISSIONS,
    SharedMailboxPermissionsView,
)
from tests.autopilot_deregistration_fakes import live_autopilot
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
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ALEX_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT_B = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _operator() -> OperatorIdentity:
    return OperatorIdentity(
        object_id=OPERATOR,
        display_name="Admin",
        user_principal_name="admin@example.test",
        mail=None,
    )


def test_exchange_hub_cards(qapp) -> None:
    view = ExchangeView()
    labels = [widget.text() for widget in view.findChildren(QLabel)]
    buttons = [widget.text() for widget in view.findChildren(QPushButton)]
    assert "Shared mailbox permissions" in labels
    assert "Distribution List permissions" in labels
    assert "Open" in buttons
    assert "Planned" in buttons
    planned = next(
        widget for widget in view.findChildren(QPushButton) if widget.text() == "Planned"
    )
    assert planned.isEnabled() is False


def test_automapping_only_for_new_full_access_grant(qapp) -> None:
    view = SharedMailboxPermissionsView()
    assert "new Full Access grants only" in AUTOMAP_HELP
    view._full_access.setCurrentIndex(1)
    view._sync_automapping()
    assert view._auto_mapping.isEnabled() is True
    assert view._auto_mapping.isChecked() is True
    view._full_access.setCurrentIndex(2)
    view._sync_automapping()
    assert view._auto_mapping.isEnabled() is False
    assert view._full_access.itemText(1) == "Add"
    assert view._full_access.itemText(2) == "Remove"


def _smb() -> object:
    return mailbox(identity="SMB_TEST_MONO365", name="SMB_TEST_MONO365")


def _alex_result() -> ExchangeDelegateSearchResult:
    return ExchangeDelegateSearchResult(
        exchange_identity="Alex Wilber",
        display_name="Alex Wilber",
        primary_smtp_address="AlexW@contoso.com",
        user_principal_name="AlexW@contoso.com",
        external_directory_object_id=ALEX_ID,
        recipient_type_details="UserMailbox",
        account_enabled=True,
        user_type="Member",
    )


def _seed_mailbox(view: SharedMailboxPermissionsView):
    selected = _smb()
    view._mailboxes = [selected]
    view._selected_mailbox_keys = [selected.exchange_identity.casefold()]
    view._refresh_mailbox_table()
    return selected


def _seed_delegate(view: SharedMailboxPermissionsView) -> None:
    view._delegate_selector._selected_order = [ALEX_ID]
    view._delegate_selector._selected_users[ALEX_ID] = _alex_result()
    view._on_delegate_selection_changed()


def _step_label(view: SharedMailboxPermissionsView, index: int) -> QLabel:
    return view._step_indicator._labels[index]


def test_workflow_starts_on_mailboxes_page(qapp) -> None:
    view = SharedMailboxPermissionsView()
    assert view.workflow_page == WORKFLOW_PAGE_MAILBOXES
    assert _step_label(view, 0).objectName() == "WorkflowStepActive"
    assert _step_label(view, 1).objectName() == "WorkflowStepInactive"
    assert not view._mailbox_continue.isEnabled()


def test_mailbox_continue_enabled_after_selection(qapp) -> None:
    view = SharedMailboxPermissionsView()
    _seed_mailbox(view)
    assert view._mailbox_continue.isEnabled()
    view._mailbox_continue.click()
    assert view.workflow_page == WORKFLOW_PAGE_DELEGATES
    assert "1 shared mailbox selected" in view._delegate_mailbox_count.text()
    assert "SMB_TEST_MONO365" in view._delegate_mailbox_names.text()
    assert not view._delegate_continue.isEnabled()


def test_delegate_continue_requires_confirmed_delegate(qapp) -> None:
    view = SharedMailboxPermissionsView()
    _seed_mailbox(view)
    view.show_delegates_page()
    assert not view._delegate_continue.isEnabled()
    _seed_delegate(view)
    assert view._delegate_continue.isEnabled()
    assert "1 mailbox · 1 delegate" in view._delegate_footer_summary.text()


def test_permissions_page_summaries_and_review(qapp) -> None:
    view = SharedMailboxPermissionsView()
    reviews: list[object] = []
    view.review_requested.connect(reviews.append)
    _seed_mailbox(view)
    _seed_delegate(view)
    view._delegate_continue.click()
    assert view.workflow_page == WORKFLOW_PAGE_PERMISSIONS
    assert _step_label(view, 2).objectName() == "WorkflowStepActive"
    assert "SMB_TEST_MONO365" in view._permissions_mailbox_names.text()
    assert "Alex Wilber" in view._permissions_delegate_names.text()
    assert view._permissions_footer_summary.text() == "No permission changes selected"
    view._full_access.setCurrentIndex(1)
    assert "Add Full Access" in view._permissions_footer_summary.text()
    view._review.click()
    assert len(reviews) == 1
    request = reviews[0]
    assert request.full_access.operation is ExchangePermissionOperation.GRANT
    assert request.delegate_identities[0].stable_identifier == ALEX_ID


def test_back_and_forth_preserves_selections(qapp) -> None:
    view = SharedMailboxPermissionsView()
    _seed_mailbox(view)
    _seed_delegate(view)
    view._full_access.setCurrentIndex(1)
    view._send_as.setCurrentIndex(2)
    view.show_permissions_page()
    view._permissions_back.click()
    assert view.workflow_page == WORKFLOW_PAGE_DELEGATES
    assert view._delegate_selector.has_confirmed_delegates()
    assert ALEX_ID in view._delegate_selector._selected_order
    view._delegates_back.click()
    assert view.workflow_page == WORKFLOW_PAGE_MAILBOXES
    assert view._selected_mailbox_keys == ["smb_test_mono365"]
    view._mailbox_continue.click()
    view._delegate_continue.click()
    assert view.workflow_page == WORKFLOW_PAGE_PERMISSIONS
    assert view._full_access.currentData() is ExchangePermissionOperation.GRANT
    assert view._send_as.currentData() is ExchangePermissionOperation.REMOVE
    assert view._delegate_selector.has_confirmed_delegates()


def test_exchange_disconnect_resets_workflow(qapp) -> None:
    view = SharedMailboxPermissionsView()
    view.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=1)
    _seed_mailbox(view)
    _seed_delegate(view)
    view.show_permissions_page()
    view.set_exchange_executable(False)
    assert view.workflow_page == WORKFLOW_PAGE_MAILBOXES
    assert view._selected_mailbox_keys == []
    assert not view._delegate_selector.has_confirmed_delegates()
    assert view._full_access.currentData() is ExchangePermissionOperation.NO_CHANGE


def test_tenant_change_resets_workflow(qapp) -> None:
    view = SharedMailboxPermissionsView()
    view.set_exchange_policy(connected=True, tenant_id=TENANT, exchange_epoch=1)
    _seed_mailbox(view)
    _seed_delegate(view)
    view.show_delegates_page()
    view.set_exchange_policy(connected=True, tenant_id=TENANT_B, exchange_epoch=1)
    assert view.workflow_page == WORKFLOW_PAGE_MAILBOXES
    assert view._selected_mailbox_keys == []
    assert not view._delegate_selector.has_confirmed_delegates()


def test_delegate_page_defaults_to_live_search(qapp) -> None:
    view = SharedMailboxPermissionsView()
    _seed_mailbox(view)
    view.show_delegates_page()
    selector = view._delegate_selector
    assert selector.delegate_mode == 0
    assert selector._mode_stack.currentIndex() == 0
    assert selector._paste_toggle.text() == "Paste multiple users…"


def test_action_center_shared_mailbox_columns(qapp) -> None:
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
                send_as=ExchangePermissionOperation.NO_CHANGE,
                behalf=ExchangePermissionOperation.NO_CHANGE,
            ),
        ),
    )
    assert prepared.scope is not None
    plan = ActionPlan(
        operation_id="op-ex",
        action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        action_label="Manage shared mailbox permissions",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=plan_targets_for_scope(prepared.scope),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    view = ActionCenterView()
    view.show_plan(
        plan,
        ActionPreflight(True, None, frozenset()),
        shared_mailbox_delegation_summary="SHARED MAILBOX PERMISSIONS",
    )
    headers = [
        view._table.horizontalHeaderItem(index).text()
        for index in range(view._table.columnCount())
    ]
    assert headers == [
        "Shared mailbox",
        "Delegate",
        "Permission",
        "Current",
        "Planned",
        "Eligibility",
        "Warnings",
    ]
    assert view._table.item(0, 0).text() == "Support"
    assert view._table.item(0, 1).text() == "Alex Wilber"
    assert view._table.item(0, 2).text() == "Full Access"
    assert view._resolve_unresolved.isHidden()


def test_user_action_columns_unchanged(qapp) -> None:
    plan = ActionPlan(
        operation_id="op-1",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke user sessions",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="user",
                    object_id="user-1",
                    display_name="User",
                    user_principal_name="user@example.test",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                    live_user=LiveUser(
                        id="user-1",
                        display_name="User",
                        user_principal_name="user@example.test",
                        mail=None,
                        account_enabled=True,
                        user_type=None,
                    ),
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Sessions active",
                planned_change="Revoke",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    view = ActionCenterView()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()))
    headers = [
        view._table.horizontalHeaderItem(index).text()
        for index in range(view._table.columnCount())
    ]
    assert headers[:2] == ["User", "UPN"]


def test_device_action_columns_unchanged(qapp) -> None:
    live = live_autopilot()
    plan = ActionPlan(
        operation_id="op-dev",
        action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        action_label="Deregister Autopilot devices",
        tenant_id=TENANT,
        operator=_operator(),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="device",
                    object_id=live.id,
                    display_name=live.model,
                    user_principal_name=None,
                    origin=ActionTargetOrigin.TOOL_LIVE,
                    serial_number=live.serial_number,
                    live_device=live,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Registered",
                planned_change="Deregister",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    view = ActionCenterView()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()))
    headers = [
        view._table.horizontalHeaderItem(index).text()
        for index in range(view._table.columnCount())
    ]
    assert headers[:2] == ["Device", "Serial"]

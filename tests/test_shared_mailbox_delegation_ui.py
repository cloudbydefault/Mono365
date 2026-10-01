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
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.ui.views.action_center import ActionCenterView
from mono365.ui.views.exchange import ExchangeView
from mono365.ui.views.shared_mailbox_permissions import SharedMailboxPermissionsView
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

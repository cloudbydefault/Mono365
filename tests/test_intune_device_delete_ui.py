"""Intune delete Action Center and cleanup Review wiring."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.actions.definitions import ACTION_DELETE_INTUNE_DEVICES
from mono365.actions.intune_cleanup import IntuneCleanupEligibility, IntuneDeleteEffect
from mono365.actions.intune_device_delete import BITLOCKER_WARNING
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
from mono365.graph.models import OperatorIdentity
from mono365.ui.intune_cleanup_state import IntuneCleanupPayload
from mono365.ui.views.action_center import ActionCenterView
from mono365.ui.views.intune_cleanup import IntuneCleanupView
from tests.intune_device_delete_fakes import candidate, live_managed, wipe_candidate
from tests.test_intune_cleanup_ui import _candidate as cleanup_candidate

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 10, 1, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _device_target(*, wipe: bool = False) -> ActionTarget:
    live = live_managed() if not wipe else live_managed(
        "md-wipe",
        serial="AND001",
        name="PIXEL",
        os_name="Android",
        enrollment="androidEnterpriseFullyManaged",
    )
    return ActionTarget(
        target_type="device",
        object_id=live.id,
        display_name=live.device_name,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=live.serial_number,
        device_name=live.device_name,
        live_device=live,
    )


def _plan(*, wipe: bool = False, warnings: tuple[str, ...] = ()) -> ActionPlan:
    target = _device_target(wipe=wipe)
    return ActionPlan(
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
        targets=(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Managed in Intune",
                planned_change="Delete Intune managed-device record",
                warnings=warnings,
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )


def test_intune_action_center_uses_device_serial(qapp) -> None:
    view = ActionCenterView()
    plan = _plan(warnings=(BITLOCKER_WARNING,))
    execution = ActionExecutionResult(
        operation_id="op-intune",
        action_id=ACTION_DELETE_INTUNE_DEVICES,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=_device_target(),
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                step_label="Delete Intune record",
                safe_error="Intune record removed server-side. Retire was initiated; client completion is not verified.",
            ),
        ),
        completed_at=NOW,
    )
    view.show_plan(
        plan,
        ActionPreflight(True, None, frozenset()),
        execution=execution,
        intune_device_delete_ready=True,
        intune_device_delete_summary="INTUNE DEVICE DELETE\nDevices: 1",
    )
    preview = [
        view._table.horizontalHeaderItem(index).text()
        for index in range(view._table.columnCount())
    ]
    results = [
        view._results.horizontalHeaderItem(index).text()
        for index in range(view._results.columnCount())
    ]
    assert preview[:2] == ["Device", "Serial"]
    assert results[:3] == ["Device", "Serial", "Step"]
    assert view._execute.text() == "Delete Intune devices"
    assert BITLOCKER_WARNING in view._table.item(0, 6).text()
    detail_cell = view._results.item(0, 5)
    assert detail_cell is not None
    assert detail_cell.text() == "Delete Intune record"
    assert "client completion is not verified" in (detail_cell.toolTip() or "")
    assert "client completion is not verified" in view._result_details.toPlainText()


def test_wipe_execute_button_label(qapp) -> None:
    view = ActionCenterView()
    view.show_plan(
        _plan(wipe=True),
        ActionPreflight(True, None, frozenset()),
        intune_device_delete_ready=True,
        intune_device_delete_wipe=True,
    )
    assert view._execute.text() == "Delete Intune device · WIPE"


def test_review_enables_for_eligible_retire(qapp) -> None:
    view = IntuneCleanupView()
    view.set_graph_policy(
        connected=True, intune_read=True, graph_generation=1, tenant_id=TENANT
    )
    view._show_all.setChecked(True)
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(cleanup_candidate(),),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    assert not view._review.isEnabled()
    view._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert view._review.isEnabled()
    assert "Retire" in view._selection_warning.text()


def test_wipe_warning_shown_before_review(qapp) -> None:
    view = IntuneCleanupView()
    view.set_graph_policy(
        connected=True, intune_read=True, graph_generation=1, tenant_id=TENANT
    )
    view._show_all.setChecked(True)
    row = cleanup_candidate(
        managed_device_id="md-wipe",
        serial_number="AND001",
        device_name="PIXEL",
        operating_system="Android",
        enrollment_type="androidEnterpriseFullyManaged",
        effect=IntuneDeleteEffect.WIPE,
    )
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(row,),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    view._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert view._review.isEnabled()
    assert "FACTORY RESET" in view._selection_warning.text()
    assert view._selection_warning.objectName() == "DestructiveWarning"


def test_missing_serial_not_selectable(qapp) -> None:
    view = IntuneCleanupView()
    view.set_graph_policy(
        connected=True, intune_read=True, graph_generation=1, tenant_id=TENANT
    )
    view._show_all.setChecked(True)
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(
                cleanup_candidate(
                    serial_number=None,
                    eligibility=IntuneCleanupEligibility.BLOCKED_MISSING_SERIAL,
                ),
            ),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    assert view._table.item(0, 0).text() == "—"
    assert not view._review.isEnabled()


def test_mixed_effects_disable_review(qapp) -> None:
    view = IntuneCleanupView()
    view.set_graph_policy(
        connected=True, intune_read=True, graph_generation=1, tenant_id=TENANT
    )
    view._show_all.setChecked(True)
    view._inventory_completed(
        IntuneCleanupPayload(
            candidates=(cleanup_candidate(), cleanup_candidate(
                managed_device_id="md-wipe",
                serial_number="AND001",
                effect=IntuneDeleteEffect.WIPE,
                operating_system="Android",
                enrollment_type="androidEnterpriseFullyManaged",
            )),
            tenant_id=TENANT,
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        )
    )
    view._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    view._table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert not view._review.isEnabled()
    assert "separately" in view._selection_warning.text()


def test_no_select_all_or_delete_now_command() -> None:
    text = Path("mono365/ui/main_window.py").read_text(encoding="utf-8")
    assert 'command_id="devices.intune_cleanup"' in text
    assert "delete now" not in text.casefold()
    assert "wipe now" not in text.casefold()
    assert "bulk delete now" not in text.casefold()
    view_text = Path("mono365/ui/views/intune_cleanup.py").read_text(encoding="utf-8")
    assert "Select All" not in view_text
    _ = candidate
    _ = wipe_candidate
    _ = QLabel
    _ = QPushButton

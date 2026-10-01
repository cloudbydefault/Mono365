"""ActionTarget user/device resolution and Action Center column labels."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import ActionAuditStore, AuditRecord
from mono365.actions.definitions import ACTION_DEREGISTER_AUTOPILOT_DEVICES, ACTION_REVOKE_SESSIONS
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
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.ui.views.action_center import ActionCenterView
from tests.autopilot_deregistration_fakes import live_autopilot

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 10, 1, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _user_target() -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            id=TARGET,
            display_name="User",
            user_principal_name="user@example.test",
            mail=None,
            account_enabled=True,
            user_type=None,
            on_premises_sync_enabled=None,
        ),
    )


def _device_target() -> ActionTarget:
    live = live_autopilot()
    return ActionTarget(
        target_type="device",
        object_id=live.id,
        display_name=live.model,
        user_principal_name=None,
        origin=ActionTargetOrigin.TOOL_LIVE,
        serial_number=live.serial_number,
        device_name=live.model,
        live_device=live,
    )


def test_user_action_target_unchanged() -> None:
    target = _user_target()
    assert target.is_resolved
    assert target.serial_number is None
    assert target.live_device is None
    assert target.user_principal_name == "user@example.test"


def test_device_action_target_resolves() -> None:
    target = _device_target()
    assert target.target_type == "device"
    assert target.is_resolved
    assert target.live_user is None
    assert target.user_principal_name is None


def test_device_target_stores_serial() -> None:
    target = _device_target()
    assert target.serial_number == "SN001"
    assert target.object_id == "ap-1"


def test_user_action_tables_remain_user_upn(qapp) -> None:
    view = ActionCenterView()
    plan = ActionPlan(
        operation_id="op-1",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke user sessions",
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
                target=_user_target(),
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
    view.show_plan(plan, ActionPreflight(True, None, frozenset()))
    headers = [
        view._table.horizontalHeaderItem(index).text()
        for index in range(view._table.columnCount())
    ]
    assert headers[0] == "User"
    assert headers[1] == "UPN"


def test_device_action_tables_become_device_serial(qapp) -> None:
    view = ActionCenterView()
    plan = ActionPlan(
        operation_id="op-2",
        action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        action_label="Deregister Autopilot devices",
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
                target=_device_target(),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="No assigned Autopilot user",
                planned_change="Deregister Autopilot",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    execution = ActionExecutionResult(
        operation_id="op-2",
        action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=_device_target(),
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                step_label="Deregister Autopilot",
            ),
        ),
        completed_at=NOW,
    )
    view.show_plan(
        plan,
        ActionPreflight(True, None, frozenset()),
        execution=execution,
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
    assert view._execute.text() == "Deregister Autopilot devices"


def test_audit_old_jsonl_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    old = {
        "operation_id": "op-old",
        "action_id": ACTION_REVOKE_SESSIONS,
        "action_label": "Revoke user sessions",
        "tenant_id": TENANT,
        "operator_object_id": OPERATOR,
        "operator_upn": "admin@example.test",
        "started_at": NOW.isoformat(),
        "completed_at": NOW.isoformat(),
        "target_object_id": TARGET,
        "target_upn": "user@example.test",
        "target_display_name": "User",
        "origin": "manual_live",
        "pre_state": "active",
        "requested_change": "revoke",
        "outcome": "succeeded",
        "verification": "verified_success",
        "safe_error": None,
        "request_id": "rid",
        "input_token": None,
    }
    path.write_text(json.dumps(old) + "\n", encoding="utf-8")
    store = ActionAuditStore(path)
    rows = store.recent()
    assert len(rows) == 1
    assert rows[0].target_type is None
    assert rows[0].target_serial_number is None
    assert rows[0].service is None
    assert rows[0].target_upn == "user@example.test"


def test_device_audit_fields_serialize(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    store = ActionAuditStore(path)
    target = _device_target()
    plan = ActionPlan(
        operation_id="op-dev",
        action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        action_label="Deregister Autopilot devices",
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
                current_state="No assigned Autopilot user",
                planned_change="Deregister Autopilot",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.SUCCEEDED,
        required_capabilities=frozenset(),
    )
    execution = ActionExecutionResult(
        operation_id="op-dev",
        action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        status=ActionStatus.SUCCEEDED,
        target_results=(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                pre_state="serial=SN001; Intune correlation = absent",
                requested_change="Deregister Autopilot",
                request_id="req-del",
            ),
        ),
        completed_at=NOW,
    )
    store.append_execution(plan, execution)
    rows = store.recent()
    assert rows[0].target_type == "device"
    assert rows[0].target_serial_number == "SN001"
    assert rows[0].service == "windows_autopilot"
    assert rows[0].target_upn is None
    payload = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert payload["target_serial_number"] == "SN001"
    assert isinstance(rows[0], AuditRecord)


def test_intune_delete_audit_fields_serialize(tmp_path: Path) -> None:
    from mono365.actions.definitions import ACTION_DELETE_INTUNE_DEVICES
    from tests.intune_device_delete_fakes import live_managed

    path = tmp_path / "audit.jsonl"
    store = ActionAuditStore(path)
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
        targets=(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Managed in Intune",
                planned_change="Delete Intune managed-device record",
            ),
        ),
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
                pre_state="device=LAPTOP; serial=SN001; OS=Windows; enrollment=windowsAzureADJoin; last_sync=2020-01-01T00:00:00Z; management_state=managed; expected_effect=retire; autopilot=No Autopilot match",
                requested_change="Delete Intune managed-device record · expected effect RETIRE",
                request_id="req-del",
            ),
        ),
        completed_at=NOW,
    )
    store.append_execution(plan, execution)
    rows = store.recent()
    assert rows[0].target_type == "device"
    assert rows[0].target_serial_number == "SN001"
    assert rows[0].service == "intune_managed_device"
    assert rows[0].target_object_id == "md-1"
    assert "expected effect RETIRE" in (rows[0].requested_change or "")
    assert rows[0].target_upn is None

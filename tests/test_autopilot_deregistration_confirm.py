"""Typed DELETE AUTOPILOT confirmation."""

from __future__ import annotations

import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QLineEdit, QPushButton

from mono365.actions.definitions import ACTION_DEREGISTER_AUTOPILOT_DEVICES, ACTION_DISABLE_USERS
from mono365.actions.models import RiskLevel
from mono365.actions.plan import (
    ActionPlan,
    ActionPlanTarget,
    ActionStatus,
    TargetEligibility,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.models import OperatorIdentity
from mono365.ui.action_workflow import ActionConfirmDialog
from tests.autopilot_deregistration_fakes import live_autopilot

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 10, 1, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _device_plan(count: int = 2) -> ActionPlan:
    live = live_autopilot()
    targets = []
    for index in range(count):
        targets.append(
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="device",
                    object_id=f"ap-{index}",
                    display_name="Latitude",
                    user_principal_name=None,
                    origin=ActionTargetOrigin.TOOL_LIVE,
                    serial_number=f"SN00{index}",
                    live_device=live,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="No assigned Autopilot user",
                planned_change="Deregister Autopilot",
            )
        )
    return ActionPlan(
        operation_id="op-1",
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
        targets=tuple(targets),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )


def _yes(dialog: ActionConfirmDialog) -> QPushButton:
    box = dialog.findChild(QDialogButtonBox)
    return box.button(QDialogButtonBox.StandardButton.Yes)


def test_destructive_text_and_count_visible(qapp) -> None:
    dialog = ActionConfirmDialog(
        _device_plan(3),
        autopilot_deregistration_confirmation="AUTOPILOT DEREGISTRATION\nDevices: 3",
    )
    labels = [widget.text() for widget in dialog.findChildren(QLabel)]
    joined = "\n".join(labels)
    assert "AUTOPILOT DEREGISTRATION" in joined
    assert "3 registrations will be removed." in joined
    assert "does not delete Intune or Entra records." in joined
    assert "Microsoft Intune correlation was rechecked" in joined
    assert "Devices: 3" in joined


def test_empty_and_wrong_text_cannot_execute(qapp) -> None:
    dialog = ActionConfirmDialog(_device_plan())
    execute = _yes(dialog)
    assert execute.isEnabled() is False
    typed = dialog.findChild(QLineEdit)
    typed.setText("")
    assert execute.isEnabled() is False
    typed.setText("delete autopilot")
    assert execute.isEnabled() is False
    typed.setText("DELETE AUTOPILOT ")
    assert execute.isEnabled() is False
    typed.setText("DELETE AUTOPILOT")
    assert execute.isEnabled() is True


def test_disable_still_uses_uppercase_token(qapp) -> None:
    plan = ActionPlan(
        operation_id="op-d",
        action_id=ACTION_DISABLE_USERS,
        action_label="Disable users",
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
                    object_id="u1",
                    display_name="User",
                    user_principal_name="user@example.test",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Disable",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )
    dialog = ActionConfirmDialog(plan)
    typed = dialog.findChild(QLineEdit)
    typed.setText("disable")
    assert _yes(dialog).isEnabled() is True

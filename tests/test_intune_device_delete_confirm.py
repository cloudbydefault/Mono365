"""Typed DELETE INTUNE / WIPE AND DELETE INTUNE confirmation."""

from __future__ import annotations

import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QLineEdit, QPushButton

from mono365.actions.definitions import ACTION_DELETE_INTUNE_DEVICES
from mono365.actions.intune_cleanup import IntuneDeleteEffect
from mono365.actions.intune_device_delete import IntuneDeviceDeleteScope
from mono365.actions.intune_device_delete_preview import (
    format_intune_device_delete_confirmation_lines,
)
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
from tests.intune_device_delete_fakes import frozen_device, frozen_wipe, live_managed

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 10, 1, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _plan(count: int = 2, *, wipe: bool = False) -> ActionPlan:
    live = live_managed()
    targets = []
    for index in range(count):
        targets.append(
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="device",
                    object_id=f"md-{index}",
                    display_name="LAPTOP" if not wipe else "PIXEL",
                    user_principal_name=None,
                    origin=ActionTargetOrigin.TOOL_LIVE,
                    serial_number=f"SN00{index}" if not wipe else "AND001",
                    live_device=live,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Managed in Intune",
                planned_change="Delete Intune managed-device record",
            )
        )
    return ActionPlan(
        operation_id="op-1",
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
        targets=tuple(targets),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
    )


def _yes(dialog: ActionConfirmDialog) -> QPushButton:
    box = dialog.findChild(QDialogButtonBox)
    return box.button(QDialogButtonBox.StandardButton.Yes)


def test_retire_phrase_and_consequences(qapp) -> None:
    scope = IntuneDeviceDeleteScope(
        tenant_id=TENANT,
        graph_generation=1,
        effect=IntuneDeleteEffect.RETIRE,
        devices=(frozen_device("md-0"), frozen_device("md-1", serial="SN002")),
    )
    dialog = ActionConfirmDialog(
        _plan(2),
        intune_device_delete_wipe=False,
        intune_device_delete_lines=format_intune_device_delete_confirmation_lines(scope),
        intune_device_delete_confirmation="INTUNE DEVICE DELETE\nDevices: 2",
    )
    labels = [widget.text() for widget in dialog.findChildren(QLabel)]
    joined = "\n".join(labels)
    assert "INTUNE DEVICE DELETE" in joined
    assert "2 Intune managed-device records will be deleted." in joined
    assert "Expected client effect: RETIRE" in joined
    assert "Client completion cannot be verified here." in joined
    execute = _yes(dialog)
    typed = dialog.findChild(QLineEdit)
    assert execute.isEnabled() is False
    typed.setText("")
    assert execute.isEnabled() is False
    typed.setText("delete intune")
    assert execute.isEnabled() is False
    typed.setText("DELETE INTUNE ")
    assert execute.isEnabled() is False
    typed.setText("DELETE INTUNE")
    assert execute.isEnabled() is True


def test_wipe_phrase_rejects_delete_intune(qapp) -> None:
    scope = IntuneDeviceDeleteScope(
        tenant_id=TENANT,
        graph_generation=1,
        effect=IntuneDeleteEffect.WIPE,
        devices=(frozen_wipe(),),
    )
    dialog = ActionConfirmDialog(
        _plan(1, wipe=True),
        intune_device_delete_wipe=True,
        intune_device_delete_lines=format_intune_device_delete_confirmation_lines(scope),
    )
    labels = [widget.text() for widget in dialog.findChildren(QLabel)]
    joined = "\n".join(labels)
    assert "WARNING — THIS IS EXPECTED TO FACTORY RESET THE DEVICE" in joined
    assert "PIXEL" in joined
    assert "AND001" in joined
    execute = _yes(dialog)
    typed = dialog.findChild(QLineEdit)
    typed.setText("DELETE INTUNE")
    assert execute.isEnabled() is False
    typed.setText("WIPE AND DELETE INTUNE")
    assert execute.isEnabled() is True

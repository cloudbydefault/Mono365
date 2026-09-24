import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import ACTION_REVOKE_SESSIONS
from mono365.actions.models import RiskLevel
from mono365.actions.plan import ActionPlan, ActionPlanTarget, ActionPreflight, ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.ui.main_window import MainWindow
from mono365.ui.views.action_center import ActionCenterView

TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 24, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_action_center_shows_preview_warnings(qapp) -> None:
    view = ActionCenterView()
    operator = OperatorIdentity("op-id", "Admin", "admin@example.test", None)
    target = ActionTarget(
        target_type="user",
        object_id="op-id",
        display_name="Admin",
        user_principal_name="admin@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser("op-id", "Admin", "admin@example.test", None, True, "Member"),
    )
    plan = ActionPlan(
        operation_id="op",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke user sessions",
        tenant_id=TENANT,
        operator=operator,
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Sessions active",
                planned_change="Revoke sign-in sessions",
                warnings=(
                    "This target is the signed-in operator; the current Mono365 session "
                    "may be affected.",
                ),
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=frozenset(),
        confirmed=False,
    )
    view.show_plan(plan, ActionPreflight(True, None, frozenset()))
    assert view._table.columnCount() == 7
    warning_cell = view._table.item(0, 6)
    assert warning_cell is not None
    assert "Mono365 session" in warning_cell.text()

"""Access Package audit identity vs compact Action Center Step."""

import os
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.actions.audit import ActionAuditStore
from mono365.actions.definitions import ACTION_MANAGE_ACCESS_PACKAGES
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
from mono365.ui.views.action_center import ActionCenterView

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NOW = datetime(2026, 9, 26, 12, 0)
PKG = "package-id-1"
POLICY = "policy-id-1"
ASSIGNMENT = "frozen-assign-9"
TOKEN = "SECRET_TOKEN_SHOULD_NOT_APPEAR"
BODY = '{"raw":"response-body"}'


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _plan() -> ActionPlan:
    return ActionPlan(
        operation_id="op-ap",
        action_id=ACTION_MANAGE_ACCESS_PACKAGES,
        action_label="Manage access packages",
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
                    object_id=TARGET,
                    display_name="Adele Vance",
                    user_principal_name="adele@example.test",
                    origin=ActionTargetOrigin.SNAPSHOT,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Assign: 1 missing",
                planned_change="Assign 1 packages · Remove 1 packages",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.SUCCEEDED,
        required_capabilities=frozenset(),
        confirmed=True,
        execution_started=True,
    )


def _results() -> tuple[ActionTargetResult, ...]:
    target = _plan().targets[0].target
    return (
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            requested_change=(
                f"Assign Access Package: PA_RM_FLOA [{PKG}] via Initial Policy [{POLICY}]"
            ),
            step_label="Assign package: PA_RM_FLOA",
            request_id="graph-rid-add",
        ),
        ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.ACKNOWLEDGED_DELAYED,
            requested_change=(
                f"Remove Access Package: PA_OLD [{PKG}] assignment [{ASSIGNMENT}]"
            ),
            step_label="Remove package: PA_OLD",
            request_id="graph-rid-remove",
        ),
    )


def test_audit_requested_change_contains_package_policy_and_assignment_ids(
    tmp_path,
) -> None:
    plan = _plan()
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        target_results=_results(),
        completed_at=NOW,
    )
    store = ActionAuditStore(tmp_path / "activity_audit.jsonl")
    store.append_execution(plan, execution)
    text = store.path.read_text(encoding="utf-8")
    assert PKG in text
    assert POLICY in text
    assert ASSIGNMENT in text
    assert "Assign Access Package: PA_RM_FLOA" in text
    assert "Remove Access Package: PA_OLD" in text
    assert TOKEN not in text
    assert BODY not in text
    records = store.recent()
    assert records[0].request_id in {"graph-rid-add", "graph-rid-remove"}
    assert all(record.requested_change and "[" in record.requested_change for record in records)


def test_action_center_step_stays_compact(qapp) -> None:
    plan = _plan()
    execution = ActionExecutionResult(
        operation_id=plan.operation_id,
        action_id=plan.action_id,
        status=ActionStatus.SUCCEEDED,
        target_results=_results(),
        completed_at=NOW,
    )
    view = ActionCenterView()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    assert view._results.columnCount() == 7
    assert view._results.horizontalHeaderItem(2).text() == "Step"
    steps = {
        view._results.item(row, 2).text()
        for row in range(view._results.rowCount())
    }
    assert steps == {"Assign package: PA_RM_FLOA", "Remove package: PA_OLD"}
    table = " ".join(
        view._results.item(row, col).text()
        for row in range(view._results.rowCount())
        for col in range(view._results.columnCount())
        if view._results.item(row, col) is not None
    )
    assert TOKEN not in table
    assert BODY not in table

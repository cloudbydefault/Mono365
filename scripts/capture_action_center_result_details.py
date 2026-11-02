#!/usr/bin/env python3
"""Capture Action Center result-details panel at review window sizes."""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from mono365.actions.definitions import ACTION_DELETE_USERS  # noqa: E402
from mono365.actions.models import RiskLevel  # noqa: E402
from mono365.actions.plan import (  # noqa: E402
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
from mono365.actions.targets import ActionTarget, ActionTargetOrigin  # noqa: E402
from mono365.actions.user_delete_policy import RECOVERY_GUIDANCE  # noqa: E402
from mono365.graph.models import OperatorIdentity  # noqa: E402
from mono365.ui.views.action_center import ActionCenterView  # noqa: E402

OUT = ROOT / "docs" / "feature" / "action-center-result-details"
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
NOW = datetime(2026, 11, 2, 12, 0)


def _partial_delete_view() -> ActionCenterView:
    plan = ActionPlan(
        operation_id="op-del-cap",
        action_id=ACTION_DELETE_USERS,
        action_label="Delete users",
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
                    display_name="Deleted User",
                    user_principal_name="deleted@contoso.com",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="user",
                    object_id=OTHER,
                    display_name="Admin User",
                    user_principal_name="admin.user@contoso.com",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Enabled",
                planned_change="Delete user (recoverable)",
            ),
        ),
        risk_level=RiskLevel.DESTRUCTIVE,
        status=ActionStatus.PARTIAL,
        required_capabilities=frozenset(),
    )
    safe_error = (
        "Deletion denied by Microsoft Graph (HTTP 403). This account may have a "
        "privileged administrator role, or your signed-in account may lack the "
        "permissions required to delete it. Check the target account under "
        "Microsoft Entra → Users → Assigned roles. This user was not deleted.\n"
        "Graph: Insufficient privileges to complete the operation.\n"
        "Request ID: req-deny"
    )
    execution = ActionExecutionResult(
        operation_id="op-del-cap",
        action_id=ACTION_DELETE_USERS,
        status=ActionStatus.PARTIAL,
        target_results=(
            ActionTargetResult(
                target=plan.targets[0].target,
                outcome=TargetOutcome.SUCCEEDED,
                verification=VerificationState.VERIFIED_SUCCESS,
                step_label=RECOVERY_GUIDANCE,
                requested_change="Delete user (recoverable)",
            ),
            ActionTargetResult(
                target=plan.targets[1].target,
                outcome=TargetOutcome.FAILED,
                verification=VerificationState.NOT_APPLICABLE,
                safe_error=safe_error,
                request_id="req-deny",
                step_label="Deletion denied · HTTP 403",
            ),
        ),
        completed_at=NOW,
    )
    view = ActionCenterView()
    view.show_plan(plan, ActionPreflight(True, None, frozenset()), execution=execution)
    return view


def _grab(view: ActionCenterView, app: QApplication, name: str) -> None:
    app.processEvents()
    if not view._table.isHidden():
        raise RuntimeError("capture expects original targets collapsed by default")
    if view._original_targets_toggle.isHidden():
        raise RuntimeError("original targets toggle must be visible")
    summary = view.findChild(type(view._result_details_summary), "ResultDetailsSummary")
    if summary is None or summary.isHidden():
        raise RuntimeError("ResultDetailsSummary must be visible before capture")
    if "HTTP 403" not in summary.text():
        raise RuntimeError("summary must include HTTP 403 explanation")
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / name
    view.grab().save(str(target), "PNG")
    print(f"wrote {target} (summary={summary.text()[:60]}…)")


def main() -> int:
    app = QApplication([])
    view = _partial_delete_view()
    for width, height, suffix in (
        (820, 640, "820x640"),
        (680, 520, "680x520"),
    ):
        view.resize(width, height)
        view.show()
        _grab(view, app, f"action-center-partial-delete-{suffix}.png")
    view._original_targets_toggle.click()
    app.processEvents()
    view.resize(820, 640)
    view.show()
    OUT.mkdir(parents=True, exist_ok=True)
    expanded = OUT / "action-center-partial-delete-original-targets-expanded-820x640.png"
    view.grab().save(str(expanded), "PNG")
    print(f"wrote {expanded}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

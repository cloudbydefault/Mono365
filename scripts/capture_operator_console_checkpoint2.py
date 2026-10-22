#!/usr/bin/env python3
"""Capture genuine PyQt6 screenshots for Operator Console Checkpoint 2."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import ACTION_REVOKE_SESSIONS, capabilities_for_action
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
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.actions.access_package_policy import AccessPackagePolicyKind
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.tools.upn_resolver import UpnResolutionBatch, UpnResolutionStatus, row_from_live_user
from mono365.ui.access_package_management_state import AccessPackageAssignSearchRow
from mono365.ui.group_management_state import GroupSearchRow
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import apply_theme
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "operator-console-checkpoint-2"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 22, 12, 0)


def _grab(window, application, name: str) -> None:
    application.processEvents()
    focused = application.focusWidget()
    if focused is not None and focused.objectName() != "NavigationButton":
        focused.clearFocus()
        application.processEvents()
    pixmap = window.grab()
    target = OUT / name
    pixmap.save(str(target), "PNG")
    print(f"{target.name} {pixmap.width()}x{pixmap.height()}")


def _inject_users(view, names: tuple[str, ...]) -> None:
    rows = []
    for index, name in enumerate(names):
        user = LiveUser(
            id=f"{index:08x}-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name=name,
            user_principal_name=f"{name.lower().replace(' ', '.')}@contoso.test",
            mail=None,
            account_enabled=True,
            user_type="Member",
        )
        rows.append(
            row_from_live_user(f"r{index}", name, user, status=UpnResolutionStatus.EXACT)
        )
    view._user_selector._resolve_done(
        UpnResolveCompletedPayload(
            batch=UpnResolutionBatch("capture", TENANT, 1, tuple(rows)),
            resolve_token=1,
        )
    )


def _plan(status: ActionStatus) -> ActionPlan:
    return ActionPlan(
        operation_id="op-capture",
        action_id=ACTION_REVOKE_SESSIONS,
        action_label="Revoke user sessions",
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Operator",
            user_principal_name="operator@contoso.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=ActionTarget(
                    target_type="user",
                    object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                    display_name="Adele Vance",
                    user_principal_name="adele.vance@contoso.test",
                    origin=ActionTargetOrigin.MANUAL_LIVE,
                ),
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Enabled",
                current_state="Sessions active",
                planned_change="Revoke refresh tokens",
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=status,
        required_capabilities=capabilities_for_action(ACTION_REVOKE_SESSIONS),
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    application = QApplication.instance() or QApplication(sys.argv)
    application.setApplicationName("Mono365")
    configure_application_icon(application)
    apply_theme(application)
    (OUT / "capture-platform.txt").write_text(
        f"{application.platformName()}\n", encoding="utf-8"
    )

    with tempfile.TemporaryDirectory() as tmp:
        paths = AppPaths(Path(tmp) / "app")
        paths.ensure_directories()
        window = MainWindow(paths, SettingsStore(paths.settings_file))
        window.show()
        application.processEvents()

        window.resize(1440, 900)
        window._open_manage_group_memberships()
        mgm = window._access_view.manage_group_memberships_view
        mgm.set_graph_policy(
            connected=True,
            users_read=True,
            graph_generation=1,
            tenant_id=TENANT,
        )
        _inject_users(mgm, ("Adele Vance", "Lee Gu"))
        application.processEvents()
        mgm._continue_users.click()
        mgm._add_panel.populate_rows(
            (
                GroupSearchRow(
                    group_id="g-sales",
                    display_name="Sales Team",
                    status_label="Static",
                    eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                    supported=True,
                    executable_now=True,
                    classification_label="Graph copyable",
                ),
                GroupSearchRow(
                    group_id="g-all",
                    display_name="All Company",
                    status_label="Static",
                    eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                    supported=True,
                    executable_now=True,
                    classification_label="Graph copyable",
                ),
            ),
            complete=True,
        )
        mgm._add_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        _grab(window, application, "mgm-1440x900.png")

        window.resize(1050, 700)
        _grab(window, application, "mgm-1050x700.png")

        window.resize(1440, 900)
        window._open_manage_access_packages()
        packages = window._access_view.manage_access_packages_view
        packages.set_graph_policy(
            connected=True,
            users_read=True,
            graph_generation=1,
            tenant_id=TENANT,
        )
        _inject_users(packages, ("Adele Vance",))
        application.processEvents()
        packages._continue_users.click()
        packages._assign_panel.populate_rows(
            (
                AccessPackageAssignSearchRow(
                    access_package_id="pkg-1",
                    package_display_name="Standard Workstation",
                    policy_id="pol-1",
                    policy_display_name="Direct",
                    policy_kind=AccessPackagePolicyKind.DIRECT_ASSIGNMENT,
                    policy_type_label="Direct assignment",
                    expiration_summary=None,
                    is_hidden=False,
                    selectable=True,
                    assigned_user_count=0,
                    selected_user_count=1,
                ),
            ),
            complete=True,
        )
        packages._assign_panel._table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        _grab(window, application, "access-packages-1440x900.png")

        window.navigate_to("action_center")
        _grab(window, application, "action-center-empty-1440x900.png")

        target = _plan(ActionStatus.SUCCEEDED).targets[0].target
        window._action_center_view.show_plan(
            _plan(ActionStatus.SUCCEEDED),
            ActionPreflight(True, None, frozenset()),
            execution=ActionExecutionResult(
                operation_id="op-capture",
                action_id=ACTION_REVOKE_SESSIONS,
                status=ActionStatus.SUCCEEDED,
                target_results=(
                    ActionTargetResult(
                        target=target,
                        outcome=TargetOutcome.SUCCEEDED,
                        verification=VerificationState.VERIFIED_SUCCESS,
                        requested_change="Revoke refresh tokens",
                        request_id="req-capture-ok",
                    ),
                ),
                completed_at=NOW,
            ),
        )
        _grab(window, application, "action-center-succeeded-1440x900.png")

        window._action_center_view.show_plan(
            _plan(ActionStatus.UNCERTAIN),
            ActionPreflight(True, None, frozenset()),
            execution=ActionExecutionResult(
                operation_id="op-capture",
                action_id=ACTION_REVOKE_SESSIONS,
                status=ActionStatus.UNCERTAIN,
                target_results=(
                    ActionTargetResult(
                        target=target,
                        outcome=TargetOutcome.UNCERTAIN,
                        verification=VerificationState.UNCERTAIN,
                        requested_change="Revoke refresh tokens",
                        request_id="req-capture-uncertain",
                        safe_error="Microsoft did not confirm the session revoke.",
                    ),
                ),
                completed_at=NOW,
            ),
        )
        _grab(window, application, "action-center-uncertain-1440x900.png")

        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

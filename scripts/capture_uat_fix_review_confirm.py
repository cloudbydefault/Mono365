#!/usr/bin/env python3
"""Screenshots for UAT fix: review prepare + confirm dialog."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import (
    ACTION_MANAGE_GROUP_MEMBERSHIPS,
    capabilities_for_action,
)
from mono365.actions.models import RiskLevel
from mono365.actions.plan import ActionPlan, ActionStatus
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.tools.upn_resolver import UpnResolutionStatus, row_from_live_user
from mono365.ui.action_workflow import ActionConfirmDialog, apply_confirm_dialog_geometry
from mono365.ui.group_management_state import GroupSearchRow
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import apply_theme
from mono365.ui.upn_resolver_state import UpnResolveCompletedPayload

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "uat-fix-review-confirm"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 22, 12, 0)


def _grab(widget, application, name: str) -> None:
    application.processEvents()
    pixmap = widget.grab()
    target = OUT / name
    pixmap.save(str(target), "PNG")
    print(f"{target.name} {pixmap.width()}x{pixmap.height()}")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    application = QApplication.instance() or QApplication(sys.argv)
    application.setApplicationName("Mono365")
    configure_application_icon(application)
    apply_theme(application)

    with tempfile.TemporaryDirectory() as tmp:
        paths = AppPaths(Path(tmp) / "app")
        paths.ensure_directories()
        window = MainWindow(paths, SettingsStore(paths.settings_file))
        window.resize(1440, 900)
        window.show()
        application.processEvents()
        window._open_manage_group_memberships()
        mgm = window._access_view.manage_group_memberships_view
        mgm.set_graph_policy(
            connected=True,
            users_read=True,
            graph_generation=1,
            tenant_id=TENANT,
        )
        user = LiveUser(
            id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Adele Vance",
            user_principal_name="adele.vance@contoso.com",
            mail=None,
            account_enabled=True,
            user_type="Member",
        )
        mgm._user_selector._resolve_done(
            UpnResolveCompletedPayload(
                batch=__import__(
                    "mono365.tools.upn_resolver",
                    fromlist=["UpnResolutionBatch"],
                ).UpnResolutionBatch(
                    "capture",
                    TENANT,
                    1,
                    (
                        row_from_live_user(
                            "r0",
                            "Adele Vance",
                            user,
                            status=UpnResolutionStatus.EXACT,
                        ),
                    ),
                ),
                resolve_token=1,
            )
        )
        application.processEvents()
        mgm._continue_users.click()
        rows = tuple(
            GroupSearchRow(
                group_id=f"g-{index}",
                display_name=f"Sales Team {index:03d}",
                status_label="Static",
                eligibility=GroupCopyEligibility.GRAPH_COPYABLE,
                supported=True,
                executable_now=True,
                classification_label="Graph copyable",
            )
            for index in range(27)
        )
        mgm._add_panel.populate_rows(rows, complete=True)
        for row_index in range(mgm._add_panel._table.rowCount()):
            item = mgm._add_panel._table.item(row_index, 0)
            if item is not None and item.flags() & item.flags().ItemIsUserCheckable:
                item.setCheckState(__import__("PyQt6.QtCore", fromlist=["Qt"]).Qt.CheckState.Checked)
        mgm._review_prepare.begin()
        application.processEvents()
        _grab(window, application, "memberships-preparing-review-1440x900.png")

        plan = ActionPlan(
            operation_id="op-capture",
            action_id=ACTION_MANAGE_GROUP_MEMBERSHIPS,
            action_label="Manage group memberships",
            tenant_id=TENANT,
            operator=OperatorIdentity(
                object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                display_name="Operator",
                user_principal_name="operator@contoso.com",
                mail=None,
            ),
            created_at=NOW,
            targets=(),
            risk_level=RiskLevel.SENSITIVE,
            status=ActionStatus.PREVIEW_READY,
            required_capabilities=capabilities_for_action(ACTION_MANAGE_GROUP_MEMBERSHIPS),
        )
        summary = "\n".join(
            f"Add Adele Vance → Sales Team {index:03d}" for index in range(27)
        )
        dialog = ActionConfirmDialog(
            plan,
            parent=window,
            group_management_confirmation=summary,
        )
        apply_confirm_dialog_geometry(dialog)
        dialog.show()
        application.processEvents()
        _grab(dialog, application, "confirm-dialog-27-groups-1440x900.png")
        dialog.resize(700, 520)
        application.processEvents()
        _grab(dialog, application, "confirm-dialog-27-groups-700x520.png")
        dialog.close()
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

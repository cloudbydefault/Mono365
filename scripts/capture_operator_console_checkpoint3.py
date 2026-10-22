#!/usr/bin/env python3
"""Capture genuine PyQt6 screenshots for Operator Console Checkpoint 3."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from mono365.actions.definitions import ACTION_REVOKE_SESSIONS, capabilities_for_action
from mono365.actions.models import RiskLevel
from mono365.actions.plan import ActionPlan, ActionPlanTarget, ActionStatus, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.asset_handover.service import AssetHandoverService
from mono365.asset_handover.store import AssetHandoverStore
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.graph.models import LiveUser, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.ui.action_workflow import ActionConfirmDialog, ActionTargetChooserDialog
from mono365.ui.asset_handover_studio import AssetHandoverStudio
from mono365.ui.main_window import MainWindow
from mono365.ui.password_reset_dialog import PasswordResetOptionsDialog
from mono365.ui.tap_options_dialog import TapOptionsDialog
from mono365.ui.theme import apply_theme

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "operator-console-checkpoint-3"
WIDE = (1440, 900)
COMPACT = (1050, 700)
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


def _page(window, application, section: str, name: str, size: tuple[int, int] = WIDE) -> None:
    window.resize(*size)
    window.navigate_to(section)
    _grab(window, application, name)


def _user() -> LiveUser:
    return LiveUser(
        id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        display_name="Alex Wilber",
        user_principal_name="AlexW@contoso.test",
        mail=None,
        account_enabled=True,
        user_type="Member",
    )


def _plan_target() -> ActionPlanTarget:
    return ActionPlanTarget(
        target=ActionTarget(
            target_type="user",
            object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            display_name="Alex Wilber",
            user_principal_name="AlexW@contoso.test",
            origin=ActionTargetOrigin.MANUAL_LIVE,
            live_user=_user(),
        ),
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="Enabled",
        current_state="Sessions active",
        planned_change="Revoke refresh tokens",
    )


def _revoke_plan() -> ActionPlan:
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
        targets=(_plan_target(),),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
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

        _page(window, application, "identities", "identity-1440x900.png")
        _page(window, application, "identities", "identity-1050x700.png", COMPACT)
        _page(window, application, "exchange", "exchange-1440x900.png")
        _page(window, application, "exchange", "exchange-1050x700.png", COMPACT)
        _page(window, application, "tools", "tools-1440x900.png")
        _page(window, application, "tools", "tools-1050x700.png", COMPACT)

        window.resize(*WIDE)
        window.navigate_to("tools")
        window._tools_view.open_resolve_upns()
        _grab(window, application, "resolve-upns-1440x900.png")
        window._tools_view.open_compare_groups()
        _grab(window, application, "compare-groups-1440x900.png")
        window._tools_view.open_compare_entra_roles()
        _grab(window, application, "compare-roles-1440x900.png")
        window._tools_view.open_resolve_devices()
        _grab(window, application, "resolve-devices-1440x900.png")

        window.navigate_to("devices")
        window._devices_view.open_device_inventory()
        _grab(window, application, "device-inventory-1440x900.png")
        window._open_autopilot_assignment()
        _grab(window, application, "autopilot-assignment-1440x900.png")
        window._open_autopilot_cleanup()
        _grab(window, application, "autopilot-cleanup-1440x900.png")
        window._open_intune_cleanup()
        _grab(window, application, "intune-cleanup-1440x900.png")

        window.navigate_to("exchange")
        window._exchange_view._stack.setCurrentWidget(
            window._exchange_view.shared_mailbox_permissions_view
        )
        window._exchange_view.nested_context_changed.emit()
        application.processEvents()
        _grab(window, application, "shared-mailbox-stacked-1440x900.png")

        _page(window, application, "activity", "activity-1440x900.png")
        _page(window, application, "groups", "groups-1440x900.png")
        _page(window, application, "settings", "settings-1440x900.png")
        _page(window, application, "settings", "settings-1050x700.png", COMPACT)

        window.resize(*WIDE)
        window._palette.show()
        application.processEvents()
        _grab(window._palette, application, "command-palette.png")
        window._palette.hide()

        handover = AssetHandoverStudio(
            AssetHandoverService(
                AssetHandoverStore(paths.asset_handover_database),
                paths.asset_handover_dir / "pdfs",
            ),
            handover_dir=paths.asset_handover_dir,
            parent=window,
        )
        handover.resize(1100, 760)
        handover.show()
        application.processEvents()
        pixmap = handover.grab()
        pixmap.save(str(OUT / "asset-handover-1440x900.png"), "PNG")
        print(f"asset-handover-1440x900.png {pixmap.width()}x{pixmap.height()}")
        handover.close()

        studio = window._exchange_studio
        studio.show()
        application.processEvents()
        pixmap = studio.grab()
        pixmap.save(str(OUT / "exchange-studio-1440x900.png"), "PNG")
        print(f"exchange-studio-1440x900.png {pixmap.width()}x{pixmap.height()}")
        studio.hide()

        dl = window._dl_membership_studio
        dl.show()
        application.processEvents()
        pixmap = dl.grab()
        pixmap.save(str(OUT / "dl-membership-1440x900.png"), "PNG")
        print(f"dl-membership-1440x900.png {pixmap.width()}x{pixmap.height()}")
        dl.hide()

        chooser = ActionTargetChooserDialog("Revoke user sessions", window._targets, window)
        chooser.show()
        application.processEvents()
        _grab(chooser, application, "target-chooser.png")
        chooser.close()

        tap = TapOptionsDialog((_plan_target(),), window)
        tap.show()
        application.processEvents()
        _grab(tap, application, "tap-options.png")
        tap.close()

        password = PasswordResetOptionsDialog((_plan_target(),), window)
        password.show()
        application.processEvents()
        _grab(password, application, "password-reset-options.png")
        password.close()

        confirm = ActionConfirmDialog(_revoke_plan(), window)
        confirm.show()
        application.processEvents()
        _grab(confirm, application, "confirm-revoke.png")
        confirm.close()

        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

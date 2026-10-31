#!/usr/bin/env python3
"""Screenshot synthetic Teams Adaptive Card confirmation dialog (Checkpoint D)."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "feature" / "teams-tap-sharing-checkpoint-d"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.ui.theme import apply_theme
from mono365.ui.teams_card_test_confirm_dialog import TeamsCardTestConfirmDialog


def _session() -> GraphSession:
    return GraphSession(
        "11111111-1111-4111-8111-111111111111",
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.USERS_READ,
                GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
                GraphCapability.TEAMS_CHAT_READ_BASIC,
            }
        ),
        datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc),
        OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Adele Vance",
            user_principal_name="adele.vance@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _destination(*, long_upn: bool = False) -> TeamsDestination:
    upn = (
        "it.helper.with.a.very.long.user.principal.name@subsidiary.contoso.com"
        if long_upn
        else "it.helper@contoso.com"
    )
    return TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id="11111111-1111-4111-8111-111111111111",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="Verified coworker one-to-one chat",
        verification_summary="Synthetic screenshot state",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name=upn,
        peer_display_name="IT Helper",
    )


def _capture(dialog: TeamsCardTestConfirmDialog, app: QApplication, target: Path) -> None:
    dialog.setMinimumWidth(560)
    dialog.show()
    app.processEvents()
    dialog._fit_upn_displays()
    app.processEvents()
    dialog.adjustSize()
    dialog.resize(560, max(dialog.sizeHint().height(), dialog.height()))
    app.processEvents()
    dialog._fit_upn_displays()
    app.processEvents()
    for field in (dialog._operator_upn_field, dialog._recipient_upn_field):
        if not field.renders_readable_upn():
            raise RuntimeError(
                f"UPN field does not render readable text: {field.upn_text()!r}"
            )
        if not field.upn_visible_in_dialog_grab(dialog):
            raise RuntimeError(
                f"UPN not visible in dialog snapshot: {field.upn_text()!r}"
            )
    pixmap = dialog.grab()
    pixmap.save(str(target), "PNG")
    print(f"{target.name} {pixmap.width()}x{pixmap.height()}")
    dialog.close()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Mono365")
    configure_application_icon(app)
    apply_theme(app)

    _capture(
        TeamsCardTestConfirmDialog(
            session=_session(),
            destination=_destination(long_upn=False),
        ),
        app,
        OUT / "teams-card-test-confirm-dialog-560x320.png",
    )
    _capture(
        TeamsCardTestConfirmDialog(
            session=_session(),
            destination=_destination(long_upn=True),
        ),
        app,
        OUT / "teams-card-test-confirm-dialog-560x320-long-upn.png",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

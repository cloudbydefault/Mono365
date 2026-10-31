#!/usr/bin/env python3
"""Screenshot TAP share dialog (synthetic credentials only). Checkpoint B + D layouts."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
OUT_B = ROOT / "docs" / "feature" / "teams-tap-sharing-checkpoint-b"
OUT_D = ROOT / "docs" / "feature" / "teams-tap-sharing-checkpoint-d"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.teams.tap_card import build_tap_adaptive_card, synthetic_tap_card_test_credentials
from mono365.ui.theme import apply_theme
from mono365.ui.teams_tap_share_state import TapShareSendState
from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog

SYNTHETIC_TAP_A = "SYNTH-0000-0000-0001"
SYNTHETIC_TAP_B = "SYNTH-0000-0000-0002"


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


def _credentials() -> tuple[EphemeralCredential, ...]:
    expires = datetime(2026, 10, 30, 18, 0, tzinfo=timezone.utc)
    return (
        EphemeralCredential(
            operation_id="synthetic-op-1",
            target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            target_upn="new.hire@contoso.com",
            target_display_name="New Hire",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTHETIC_TAP_A,
            expires_at=expires,
            is_usable_once=True,
            lifetime_minutes=360,
        ),
        EphemeralCredential(
            operation_id="synthetic-op-2",
            target_object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            target_upn="contractor.with.a.very.long.upn@subsidiary.contoso.com",
            target_display_name="Contractor",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTHETIC_TAP_B,
            expires_at=expires,
            is_usable_once=False,
            lifetime_minutes=360,
        ),
    )


def _prepare_dialog(service, session, *, format_index: int = 0) -> TeamsTapShareDialog:
    dialog = TeamsTapShareDialog(_credentials(), service, session)
    dialog._coworker_upn.setText("it.helper@contoso.com")
    dialog._destination.setText(
        "Destination: Verified coworker one-to-one chat\n"
        "Synthetic screenshot state — TAP values remain masked until deliberately revealed."
    )
    dialog._controller._set_send_state(TapShareSendState.READY)
    dialog._format_selector.setCurrentIndex(format_index)
    dialog._status.setText(
        "Coworker chat verified. Review every recipient, then send with explicit confirmation."
    )
    dialog._sync_action_buttons()
    return dialog


def _grab(dialog: TeamsTapShareDialog, app: QApplication, target: Path) -> None:
    dialog.show()
    app.processEvents()
    pixmap = dialog.grab()
    pixmap.save(str(target), "PNG")
    print(f"{target.name} {pixmap.width()}x{pixmap.height()}")
    dialog.close()


def _write_adaptive_card_mockup(out_dir: Path) -> None:
    card = build_tap_adaptive_card(synthetic_tap_card_test_credentials())
    mockup = out_dir / "adaptive-card-mockup.json"
    mockup.write_text(
        json.dumps(
            {
                "_mockup_notice": (
                    "Local JSON preview only — not proof of Microsoft Teams rendering."
                ),
                "adaptiveCard": card,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(mockup.name)


def main() -> int:
    OUT_B.mkdir(parents=True, exist_ok=True)
    OUT_D.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Mono365")
    configure_application_icon(app)
    apply_theme(app)
    session = _session()
    service = MagicMock()
    service.generation = 1
    service.session = session
    service._auth = MagicMock()

    _write_adaptive_card_mockup(OUT_D)

    for width, height, suffix in (
        (820, 640, "820x640"),
        (1050, 700, "1050x700"),
    ):
        dialog = _prepare_dialog(service, session, format_index=0)
        dialog.resize(width, height)
        _grab(dialog, app, OUT_B / f"teams-tap-share-dialog-{suffix}.png")

        dialog_d = _prepare_dialog(service, session, format_index=0)
        dialog_d.resize(width, height)
        _grab(
            dialog_d,
            app,
            OUT_D / f"teams-tap-share-dialog-standard-{suffix}.png",
        )

        dialog_rich = _prepare_dialog(service, session, format_index=1)
        dialog_rich.resize(width, height)
        _grab(
            dialog_rich,
            app,
            OUT_D / f"teams-tap-share-dialog-rich-card-{suffix}.png",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

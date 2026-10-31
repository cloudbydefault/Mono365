#!/usr/bin/env python3
"""Screenshot Checkpoint C TAP share dialog cleanup status (synthetic data)."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "feature" / "teams-tap-sharing-checkpoint-c"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.ui.theme import apply_theme
from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog
from mono365.ui.teams_tap_share_state import TapShareSendState

SYNTHETIC_TAP = "SYNTH-0000-CLEANUP-01"
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CHAT_ID = "19:screenshot@thread.v2"
MESSAGE_ID = "1700000000001"


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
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
            object_id=OPERATOR,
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
            operation_id="synthetic-op-cleanup",
            target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            target_upn="new.hire@contoso.com",
            target_display_name="New Hire",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTHETIC_TAP,
            expires_at=expires,
            is_usable_once=True,
            lifetime_minutes=360,
        ),
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Mono365")
    configure_application_icon(app)
    apply_theme(app)
    session = _session()
    service = MagicMock()
    service.generation = 1
    service.session = session
    service._auth = MagicMock()

    store_path = Path(tempfile.mkstemp(suffix="-cleanup.json")[1])
    try:
        store = TapMessageCleanupStore(store_path)
        due_at = datetime(2026, 10, 30, 18, 0, tzinfo=timezone.utc)
        record = TapMessageCleanupRecord(
            record_id=str(uuid4()),
            tenant_id=TENANT,
            sender_object_id=OPERATOR,
            chat_id=CHAT_ID,
            message_id=MESSAGE_ID,
            cleanup_due_at=due_at,
            status=TapCleanupStatus.SCHEDULED,
        )
        store.save_records((record,))

        dialog = TeamsTapShareDialog(
            _credentials(),
            service,
            session,
            cleanup_store=store,
        )
        dialog._coworker_upn.setText("it.helper@contoso.com")
        dialog._destination.setText(
            "Destination: Verified coworker one-to-one chat\nSynthetic screenshot — send completed."
        )
        dialog._controller._set_send_state(TapShareSendState.SENT)
        dialog._cleanup_record = record
        dialog._remove_after_expiry.setChecked(True)
        dialog._remove_after_expiry.setEnabled(False)
        dialog._refresh_cleanup_ui()
        dialog._success_receipt.setText(
            "Message accepted · HTTP 201 · 1 TAP\n"
            "Standard Teams message · it.helper@contoso.com\n"
            "HTTP acceptance means the message was queued for delivery, not that "
            "the recipient has read it."
        )
        dialog._success_receipt.show()
        dialog._set_preview_section_visible(False)
        dialog._status.setText("")
        dialog._sync_action_buttons()
        dialog.resize(820, 720)
        dialog.show()
        app.processEvents()
        target = OUT / "teams-tap-share-cleanup-status-820x720.png"
        dialog.grab().save(str(target), "PNG")
        print(f"{target.name} saved")
        dialog.close()
    finally:
        store_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

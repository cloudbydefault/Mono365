#!/usr/bin/env python3
"""Capture Settings Teams TAP sharing authorization states (synthetic)."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from mono365.core.deployment import DeploymentConfig  # noqa: E402
from mono365.graph.auth_mode import AuthProvider, GraphAuthMode  # noqa: E402
from mono365.graph.capabilities import GraphCapability  # noqa: E402
from mono365.graph.models import (  # noqa: E402
    GraphConnection,
    GraphConnectionState,
    GraphSession,
    OperatorIdentity,
)
from mono365.resources import configure_application_icon  # noqa: E402
from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStore  # noqa: E402
from mono365.ui.theme import apply_theme  # noqa: E402
from mono365.ui.teams_tap_sharing_settings_panel import (
    TeamsTapSharingSettingsPanel,
    _ENABLE_CONFIRMATION,
)

OUT = ROOT / "docs" / "feature" / "teams-tap-persistent-authorization"
TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)


def _deployment() -> DeploymentConfig:
    return DeploymentConfig(
        tenant_id=TENANT,
        client_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        organization_name="Contoso Ltd",
    )


def _connection() -> GraphConnection:
    session = GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.SIGN_IN, GraphCapability.TEAMS_CHAT_MESSAGE_SEND}),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Adele Vance",
            user_principal_name="adele.vance@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )
    return GraphConnection(
        state=GraphConnectionState.CONNECTED,
        configured_tenant_id=TENANT,
        session=session,
        auth_mode=GraphAuthMode.DEPLOYMENT,
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    configure_application_icon(app)
    apply_theme(app)

    store_path = OUT / "capture_auth.json"
    if store_path.exists():
        store_path.unlink()
    store = TapSharingAuthorizationStore(store_path)
    panel = TeamsTapSharingSettingsPanel(store)
    panel.set_graph_connection(_connection(), _deployment())
    panel.resize(760, 360)
    panel.show()
    app.processEvents()
    panel.grab().save(str(OUT / "settings-teams-tap-sharing-disabled.png"), "PNG")

    confirm = QMessageBox(panel)
    confirm.setWindowTitle("Enable Teams TAP sharing")
    confirm.setText(
        f"{_ENABLE_CONFIRMATION}\n\n"
        f"Tenant: {TENANT}\n"
        "Organization: Contoso Ltd\n\n"
        "This acknowledgement records your local decision only. It is not "
        "independent proof of Security approval."
    )
    confirm.setStandardButtons(
        QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
    )
    confirm.resize(560, 320)
    confirm.show()
    app.processEvents()
    confirm.grab().save(str(OUT / "settings-teams-tap-sharing-confirmation.png"), "PNG")
    confirm.close()

    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Ok):
        panel._toggle.setChecked(True)
    app.processEvents()
    panel.grab().save(str(OUT / "settings-teams-tap-sharing-enabled.png"), "PNG")

    panel2 = TeamsTapSharingSettingsPanel(store)
    panel2.set_graph_connection(_connection(), _deployment())
    panel2.resize(760, 360)
    panel2.show()
    app.processEvents()
    panel2.grab().save(str(OUT / "settings-teams-tap-sharing-enabled-refreshed.png"), "PNG")

    with patch.object(
        QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Cancel,
    ):
        panel2._toggle.setChecked(False)
        panel2._toggle.setChecked(True)
    app.processEvents()
    panel2.grab().save(
        str(OUT / "settings-teams-tap-sharing-enable-cancelled.png"),
        "PNG",
    )
    print(f"wrote screenshots under {OUT}")

    from unittest.mock import MagicMock

    from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
    from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog
    from mono365.ui.teams_tap_share_state import TapShareSendState
    from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind

    service = MagicMock()
    service.generation = 1
    service.session = _connection().session
    service._auth = MagicMock()
    credentials = (
        EphemeralCredential(
            operation_id="cap-op",
            target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            target_upn="new.hire@contoso.com",
            target_display_name="New Hire",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value="SYNTH-0000-0000-0001",
            expires_at=NOW.replace(hour=18),
            is_usable_once=True,
        ),
    )
    import mono365.teams.tap_sharing_policy as tap_sharing_policy

    original_factory = tap_sharing_policy.default_tap_sharing_authorization_store
    tap_sharing_policy.default_tap_sharing_authorization_store = lambda: store
    try:
        dialog = TeamsTapShareDialog(credentials, service, _connection().session)
        dialog._refresh_policy_text()
        dialog._coworker_upn.setText("it.helper@contoso.com")
        dialog._destination.setText(
            "Destination: Verified 1:1 chat with it.helper@contoso.com"
        )
        dialog._controller._destination = TeamsDestination(
            kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
            chat_id="19:peer@thread.v2",
            tenant_id=TENANT,
            operator_object_id=OPERATOR,
            label="1:1",
            verification_summary="verified",
            peer_object_id="dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            peer_user_principal_name="it.helper@contoso.com",
        )
        dialog._controller._set_send_state(TapShareSendState.READY)
        dialog._status.setText(
            "Coworker chat verified. Review recipients, then send with confirmation."
        )
        dialog._sync_action_buttons()
        dialog.resize(720, 560)
        dialog.show()
        app.processEvents()
        dialog.grab().save(
            str(OUT / "teams-tap-share-ready-recipient-verification-720x560.png"),
            "PNG",
        )
        dialog.close()
    finally:
        tap_sharing_policy.default_tap_sharing_authorization_store = original_factory

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

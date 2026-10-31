#!/usr/bin/env python3
"""Screenshot Checkpoint A Teams integration test dialog (dummy content only)."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "feature" / "teams-tap-sharing-checkpoint-a"
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.resources import configure_application_icon
from mono365.ui.theme import apply_theme
from mono365.ui.teams_integration_state import TeamsIntegrationController
from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Mono365")
    configure_application_icon(app)
    apply_theme(app)
    session = GraphSession(
        "11111111-1111-4111-8111-111111111111",
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
                GraphCapability.TEAMS_CHAT_READ_BASIC,
            }
        ),
        datetime(2026, 10, 28, 12, 0),
        OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Adele Vance",
            user_principal_name="adele.vance@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )
    service = MagicMock()
    service.generation = 1
    service.session = session
    service._auth = MagicMock()
    dialog = TeamsIntegrationTestDialog(TeamsIntegrationController(service), session)
    dialog.resize(720, 520)
    dialog.show()
    app.processEvents()
    pixmap = dialog.grab()
    target = OUT / "teams-integration-test-dialog-720x520.png"
    pixmap.save(str(target), "PNG")
    print(f"{target.name} {pixmap.width()}x{pixmap.height()}")
    dialog.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

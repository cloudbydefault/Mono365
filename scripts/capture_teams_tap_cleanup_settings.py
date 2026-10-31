#!/usr/bin/env python3
"""Screenshot Settings Teams TAP cleanup panel (synthetic records)."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "feature" / "teams-tap-sharing-checkpoint-c"
sys.path.insert(0, str(ROOT))

import tempfile

from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.resources import configure_application_icon
from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.ui.theme import apply_theme
from mono365.ui.teams_tap_cleanup_panel import (
    TapCleanupManagementController,
    TeamsTapCleanupPanel,
)
from mono365.ui.views.settings import SettingsView

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Mono365")
    configure_application_icon(app)
    apply_theme(app)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        key_path = tmp_path / "signing.key"
        import mono365.teams.tap_cleanup_integrity as integrity

        original = integrity.cleanup_signing_key_path
        integrity.cleanup_signing_key_path = lambda: key_path
        store = TapMessageCleanupStore(tmp_path / "cleanup.json")
        due = datetime(2026, 10, 30, 18, 0, tzinfo=timezone.utc)
        store.save_records(
            (
                TapMessageCleanupRecord(
                    record_id=str(uuid4()),
                    tenant_id=TENANT,
                    sender_object_id=OPERATOR,
                    chat_id="19:screenshot@thread.v2",
                    message_id="1700000000001",
                    cleanup_due_at=due,
                    status=TapCleanupStatus.SCHEDULED,
                ),
                TapMessageCleanupRecord(
                    record_id=str(uuid4()),
                    tenant_id=TENANT,
                    sender_object_id=OPERATOR,
                    chat_id="19:screenshot@thread.v2",
                    message_id="1700000000002",
                    cleanup_due_at=due,
                    status=TapCleanupStatus.PENDING_AUTHORIZATION,
                    attempt_count=1,
                ),
            )
        )
        service = MagicMock()
        service.generation = 1
        controller = TapCleanupManagementController(service, store=store)
        panel = TeamsTapCleanupPanel(controller)
        panel.set_graph_connected(True)
        controller.refresh_records()
        paths = AppPaths(tmp_path)
        settings = AppSettings(
            report_source_mode=ReportSourceMode.LOCAL,
            external_report_source=None,
            confirm_destructive_actions=True,
        )
        view = SettingsView(paths, settings, teams_cleanup_panel=panel)
        view.resize(920, 780)
        view.show()
        app.processEvents()
        target = OUT / "teams-tap-cleanup-settings-920x780.png"
        view.grab().save(str(target), "PNG")
        print(f"{target.name} saved")
        integrity.cleanup_signing_key_path = original
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

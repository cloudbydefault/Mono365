"""Capture synthetic UI screenshots for Teams Chat Export (developer workstation)."""

from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QDate
from PyQt6.QtWidgets import QApplication

from mono365.core.deployment import DeploymentConfig
from mono365.core.teams_export_deployment import TeamsExportDeploymentConfig
from mono365.deployment.models import ReadinessState, TeamsExportReadiness
from mono365.graph.models import LiveUser
from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.models import ExportDateRangeKind, TeamsExportDateSpec
from mono365.ui.teams_chat_export_review_dialog import TeamsChatExportReviewDialog
from mono365.ui.teams_chat_export_state import TeamsExportReadinessPayload
from mono365.ui.theme import apply_theme
from mono365.ui.views.tools import ToolsView

SYNTHETIC_TENANT = "11111111-1111-4111-8111-111111111111"
SYNTHETIC_USER = LiveUser(
    id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    display_name="Alex Example",
    user_principal_name="alex@example.test",
    mail="alex@example.test",
    account_enabled=True,
    user_type="Member",
)


def main() -> int:
    out = Path(__file__).resolve().parents[1] / "docs" / "feature" / "teams-chat-export" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    apply_theme(app)

    tools = ToolsView()
    tools.resize(1100, 820)
    tools.show()
    tools._stack.setCurrentWidget(tools._hub)
    tools.grab().save(str(out / "01-tools-hub.png"))

    export = tools.teams_chat_export_view
    deployment = DeploymentConfig(
        tenant_id=SYNTHETIC_TENANT,
        client_id="22222222-2222-4222-8222-222222222222",
    )
    export_config = TeamsExportDeploymentConfig(
        enabled=True,
        application_client_id="33333333-3333-4333-8333-333333333333",
    )
    export.set_deployment_context(deployment, export_config)
    export._on_readiness(
        TeamsExportReadinessPayload(
            readiness=TeamsExportReadiness(
                state=ReadinessState.READY,
                enabled=True,
                expected_tenant_id=SYNTHETIC_TENANT,
                export_client_id=export_config.application_client_id,
                authenticated_tenant_id=SYNTHETIC_TENANT,
                account="admin@example.test",
                app_found=True,
                app_display_name="Synthetic Teams Export App",
                application_object_id="44444444-4444-4444-8444-444444444444",
                service_principal_present=True,
                tenant_matches=True,
                missing_app_roles=(),
                missing_app_role_consent=(),
                operator_message="Synthetic readiness for documentation.",
            ),
            session_generation=1,
            readiness_token=1,
            config_fingerprint=export._config_fingerprint,
        )
    )
    export.grab().save(str(out / "02-export-setup.png"))

    export._apply_verified_user(SYNTHETIC_USER)
    export.grab().save(str(out / "03-resolved-user.png"))

    export._date_kind.setCurrentIndex(export._date_kind.findData(ExportDateRangeKind.CUSTOM_DATES))
    export._start_date.setDate(QDate(2024, 1, 1))
    export._end_date.setDate(QDate(2024, 1, 31))
    export._on_date_controls_changed()
    export.grab().save(str(out / "04-custom-dates.png"))

    window = freeze_export_window(
        TeamsExportDateSpec(
            kind=ExportDateRangeKind.CUSTOM_DATES,
            custom_start=date(2024, 1, 1),
            custom_end=date(2024, 1, 31),
        ),
        frozen_at=datetime(2024, 2, 1, tzinfo=timezone.utc),
        local_tz="UTC",
    )
    review_body = (
        "Operator: Admin Example (admin@example.test)\n"
        f"Target: {SYNTHETIC_USER.display_name} ({SYNTHETIC_USER.user_principal_name})\n"
        f"Frozen window: {window.created_start_utc} -> {window.created_end_exclusive_utc}\n"
        "Formats: summary_json, messages_csv\n"
        "Destination: ~/Documents/TeamsExports\n"
    )
    review = TeamsChatExportReviewDialog(review_body=review_body)
    review.resize(620, 480)
    review.grab().save(str(out / "05-review-dialog.png"))

    export._show_running()
    export._phase_label.setText("Retrieving messages…")
    export._run_stats.setText("Pages: 2 | Examined: 120 | Selected: 98 | Skipped: 22")
    export._run_elapsed.setText("Elapsed: 14.3s")
    export.grab().save(str(out / "06-export-in-progress.png"))

    export._result_headline.setText("Export complete")
    export._result_body.setText(
        "User: alex@example.test\n"
        "Date window: 2024-01-01T00:00:00+00:00 → 2024-02-01T00:00:00+00:00 (UTC)\n"
        "Formats: summary_json, messages_csv\n"
        "Messages kept: 98\n"
        "Messages skipped: 22\n"
        "Elapsed: 18.7s\n"
        "Location: /Users/example/Documents/TeamsExports/synthetic-export\n"
    )
    export._show_results()
    export.grab().save(str(out / "07-export-results.png"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
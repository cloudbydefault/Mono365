"""Milestone C — Tools workflow, dates, formats, and navigation."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from mono365.teams.export.date_range import freeze_export_window
from mono365.teams.export.frozen_window import frozen_window_fingerprint
from mono365.teams.export.models import ExportDateRangeKind, ExportOutputFormat, TeamsExportDateSpec
from mono365.teams.export.ui_formats import backend_formats_from_ui
from mono365.ui.commands import Command, CommandRegistry
from mono365.ui.views.tools import ToolsHubPage


@pytest.mark.parametrize(
    "kind",
    list(ExportDateRangeKind),
)
def test_every_date_range_freezes(kind: ExportDateRangeKind) -> None:
    spec = TeamsExportDateSpec(kind=kind)
    if kind is ExportDateRangeKind.CUSTOM_DAYS:
        spec = TeamsExportDateSpec(kind=kind, custom_day_count=14)
    if kind is ExportDateRangeKind.CUSTOM_DATES:
        from datetime import date

        spec = TeamsExportDateSpec(
            kind=kind,
            custom_start=date(2024, 1, 1),
            custom_end=date(2024, 1, 31),
        )
    window = freeze_export_window(spec, frozen_at=datetime(2024, 2, 1, tzinfo=timezone.utc), local_tz="UTC")
    assert frozen_window_fingerprint(window)


def test_ui_format_mapping_requires_selection() -> None:
    with pytest.raises(ValueError):
        backend_formats_from_ui(include_html=False, include_csv=False, include_json=False)
    formats = backend_formats_from_ui(include_html=True, include_csv=True, include_json=True)
    assert ExportOutputFormat.SUMMARY_JSON in formats
    assert ExportOutputFormat.INDEX_HTML in formats
    assert ExportOutputFormat.MESSAGES_CSV in formats
    assert ExportOutputFormat.RAW_JSON in formats


def test_tools_hub_has_export_card(qtbot) -> None:
    hub = ToolsHubPage()
    qtbot.addWidget(hub)
    assert hasattr(hub, "export_teams_chats_card")


def test_readiness_requires_feature_enabled() -> None:
    from mono365.deployment.models import ReadinessState, TeamsExportReadiness

    readiness = TeamsExportReadiness(
        state=ReadinessState.READY,
        enabled=False,
        expected_tenant_id="t",
        export_client_id="c",
        authenticated_tenant_id="t",
        account=None,
        app_found=True,
        app_display_name=None,
        application_object_id=None,
        service_principal_present=True,
        tenant_matches=True,
        missing_app_roles=(),
        missing_app_role_consent=(),
        operator_message="",
    )
    assert not readiness.is_ready


def test_command_palette_registers_export_teams_chats() -> None:
    registry = CommandRegistry()
    seen: list[str] = []

    registry.register(
        Command(
            command_id="tools.export_teams_chats",
            label="Export Teams Chats",
            handler=lambda: seen.append("ok"),
            keywords=("teams", "export", "chats"),
        )
    )
    match = registry.search("export teams")[0]
    assert match.command_id == "tools.export_teams_chats"
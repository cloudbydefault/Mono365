import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.current_data.users import CurrentUserRepository
from mono365.reports.models import ReportSnapshot
from mono365.reports.table import CurrentReportRow, CurrentReportTable
from mono365.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _repository() -> CurrentUserRepository:
    snapshot = ReportSnapshot(
        Path("/reports/Entra_Users_Properties_20260923-100000.csv"),
        "Entra_Users_Properties",
        datetime(2026, 9, 23, 10, 0),
    )
    table = CurrentReportTable(
        snapshot,
        ("Id", "DisplayName", "UserPrincipalName"),
        (
            CurrentReportRow.from_values(
                2,
                {
                    "Id": "1",
                    "DisplayName": "Stephen Duthil",
                    "UserPrincipalName": "s@example.com",
                },
            ),
            CurrentReportRow.from_values(
                3,
                {
                    "Id": "2",
                    "DisplayName": "Jane Dupont",
                    "UserPrincipalName": "j@example.com",
                },
            ),
        ),
        "utf-8",
        ",",
    )
    return CurrentUserRepository(table)


def test_identity_status_shows_multi_search_summary(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    view = window._identities_view
    view.set_repository(_repository())
    view.search_input.setText("duthil, dupont")
    view._filter()
    assert view.status.text() == "Multi-search · 2 terms · 2 matching users"


def test_identity_status_shows_single_search_count(qapp, tmp_path: Path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    view = window._identities_view
    view.set_repository(_repository())
    view.search_input.setText("Jonathan")
    view._filter()
    assert view.status.text() == "0 matching users"

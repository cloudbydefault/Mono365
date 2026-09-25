"""v0.4.2 Graph authentication UX finalization."""

from datetime import datetime
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QScrollArea

from mono365.core.deployment import compact_tenant_id, tenant_header_label
from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, SettingsStore
from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.graph.session import GraphSessionService
from mono365.ui.main_window import MainWindow
from mono365.ui.theme import COLORS, apply_theme
from mono365.ui.views.settings import SettingsView
from tests.test_powershell_test_auth import TENANT, _runner


LONG_TENANT = "647e39e3-7a64-4278-9b2d-7d123b8fabcd"


def test_compact_tenant_id_shortens_long_guids() -> None:
    assert compact_tenant_id(LONG_TENANT) == "647e39e3…abcd"
    assert tenant_header_label(
        None,
        session_tenant_id=LONG_TENANT,
        powershell_test=True,
    ) == "647e39e3…abcd"


def test_settings_view_uses_scroll_area(qapp: QApplication, tmp_path: Path) -> None:
    apply_theme(qapp)
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    view = SettingsView(paths, AppSettings())
    scroll_areas = view.findChildren(QScrollArea)
    assert len(scroll_areas) == 1
    assert scroll_areas[0].widgetResizable()
    assert view._scroll_area is scroll_areas[0]
    assert view._scroll_area.autoFillBackground() is True
    assert view.objectName() == "SettingsPage"
    assert view._scroll_area.objectName() == "SettingsScrollArea"
    content = view._scroll_area.widget()
    assert content is not None
    assert content.objectName() == "PageScrollContent"
    sheet = qapp.styleSheet()
    assert "QWidget#SettingsPage" in sheet
    assert "QWidget#PageScrollContent" in sheet
    assert "QScrollArea QAbstractScrollArea::viewport" in sheet
    assert COLORS["background"] in sheet


def test_graph_controls_reachable_at_reduced_window_height(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    window.show()
    window.resize(1100, 420)
    window.navigate_to("settings")
    content = window._settings_view._scroll_area.widget()
    assert content is not None
    content.setMinimumHeight(1600)
    qapp.processEvents()
    scroll = window._settings_view._scroll_area
    bar = scroll.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum())
    qapp.processEvents()
    assert bar.value() == bar.maximum()
    assert window._settings_view.graph_connect_button.isEnabled()
    window.close()


def test_header_uses_compact_tenant_powershell_test(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    service = GraphSessionService(None, powershell_runner=_runner())
    service.connect()
    window = MainWindow(
        paths,
        SettingsStore(paths.settings_file),
        graph_service=service,
    )
    connection = service.connection
    window._update_graph_connection(connection)
    header = window._tenant_status.text()
    assert TENANT not in header
    assert "11111111" in header
    assert "…" in header
    window.close()


def test_settings_shows_full_tenant_and_connected_state(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    service = GraphSessionService(None, powershell_runner=_runner())
    connection = service.connect()
    view = SettingsView(paths, AppSettings())
    view.update_graph_connection(connection, None)
    text = view.graph_status.text()
    assert TENANT in text
    assert "Connection: Connected" in text
    assert "PowerShell test sign-in" in text

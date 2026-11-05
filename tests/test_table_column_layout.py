"""Tests for resizable table column layout helper."""

from __future__ import annotations

import os
from pathlib import Path

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QHeaderView, QTableWidget, QTableWidgetItem

from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
    get_table_layout_settings,
    reset_table_layout_settings_cache,
    uniform_data_columns,
)


@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def layout_settings(tmp_path, monkeypatch):
    reset_table_layout_settings_cache()
    ini_path = tmp_path / "table_columns.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)

    def _settings() -> QSettings:
        return settings

    monkeypatch.setattr(
        "mono365.ui.table_column_layout.get_table_layout_settings",
        _settings,
    )
    return settings


def test_interactive_columns_allow_manual_resize(qapp, layout_settings) -> None:
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(["A", "B", "C"])
    attach_table_column_layout(
        table,
        settings_key="tests.manual_resize",
        columns=uniform_data_columns(3, default_width=100),
        settings=layout_settings,
    )
    header = table.horizontalHeader()
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Interactive
    assert header.stretchLastSection() is False
    header.resizeSection(1, 220)
    assert header.sectionSize(1) == 220
    table.close()


def test_horizontal_scroll_when_columns_exceed_viewport(qapp, layout_settings) -> None:
    table = QTableWidget(1, 4)
    table.setHorizontalHeaderLabels(["One", "Two", "Three", "Four"])
    table.setFixedWidth(240)
    attach_table_column_layout(
        table,
        settings_key="tests.scroll",
        columns=uniform_data_columns(4, default_width=160),
        settings=layout_settings,
    )
    table.show()
    qapp.processEvents()
    assert table.horizontalScrollBar().maximum() > 0
    table.close()


def test_persist_and_restore_column_widths(qapp, layout_settings) -> None:
    key = "tests.persist"
    columns = uniform_data_columns(2, default_width=90)

    first = QTableWidget(0, 2)
    first.setHorizontalHeaderLabels(["X", "Y"])
    handle = attach_table_column_layout(
        first,
        settings_key=key,
        columns=columns,
        settings=layout_settings,
    )
    first.horizontalHeader().resizeSection(0, 175)
    handle.save_now()
    first.close()

    second = QTableWidget(0, 2)
    second.setHorizontalHeaderLabels(["X", "Y"])
    attach_table_column_layout(
        second,
        settings_key=key,
        columns=columns,
        settings=layout_settings,
    )
    assert second.horizontalHeader().sectionSize(0) == 175
    second.close()


def test_independent_preferences_between_tables(qapp, layout_settings) -> None:
    cols = uniform_data_columns(2, default_width=80)
    alpha = QTableWidget(0, 2)
    alpha.setHorizontalHeaderLabels(["A", "B"])
    alpha_handle = attach_table_column_layout(
        alpha,
        settings_key="tests.alpha",
        columns=cols,
        settings=layout_settings,
    )
    alpha.horizontalHeader().resizeSection(0, 140)
    alpha_handle.save_now()
    alpha.close()

    beta = QTableWidget(0, 2)
    beta.setHorizontalHeaderLabels(["A", "B"])
    attach_table_column_layout(
        beta,
        settings_key="tests.beta",
        columns=cols,
        settings=layout_settings,
    )
    assert beta.horizontalHeader().sectionSize(0) == 80
    beta.close()


def test_reset_to_defaults_updates_saved_state(qapp, layout_settings) -> None:
    table = QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["A", "B"])
    columns = uniform_data_columns(2, default_width=100)
    handle = attach_table_column_layout(
        table,
        settings_key="tests.reset",
        columns=columns,
        settings=layout_settings,
    )
    header = table.horizontalHeader()
    header.resizeSection(0, 260)
    handle.save_now()
    handle.reset_to_defaults()
    assert header.sectionSize(0) == 100

    reloaded = QTableWidget(0, 2)
    reloaded.setHorizontalHeaderLabels(["A", "B"])
    attach_table_column_layout(
        reloaded,
        settings_key="tests.reset",
        columns=columns,
        settings=layout_settings,
    )
    assert reloaded.horizontalHeader().sectionSize(0) == 100
    table.close()
    reloaded.close()


def test_schema_change_ignores_invalid_saved_state(qapp, layout_settings) -> None:
    prefix = "tables/tests.schema"
    layout_settings.setValue(f"{prefix}/version", 1)
    layout_settings.setValue(f"{prefix}/column_count", 99)
    layout_settings.setValue(f"{prefix}/state", "not-valid-base64!!!")
    layout_settings.sync()

    table = QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["A", "B"])
    attach_table_column_layout(
        table,
        settings_key="tests.schema",
        columns=uniform_data_columns(2, default_width=110),
        settings=layout_settings,
    )
    assert table.horizontalHeader().sectionSize(0) == 110
    table.close()


def test_sorting_and_selection_unchanged(qapp, layout_settings) -> None:
    table = QTableWidget(2, 2)
    table.setHorizontalHeaderLabels(["Name", "Value"])
    table.setSortingEnabled(True)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
    attach_table_column_layout(
        table,
        settings_key="tests.selection",
        columns=uniform_data_columns(2),
        settings=layout_settings,
    )
    assert table.isSortingEnabled()
    assert table.selectionMode() == QTableWidget.SelectionMode.ExtendedSelection
    table.selectRow(0)
    assert table.currentRow() == 0
    table.close()


def test_refresh_population_does_not_reset_custom_width(qapp, layout_settings) -> None:
    table = QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["A", "B"])
    handle = attach_table_column_layout(
        table,
        settings_key="tests.refresh",
        columns=uniform_data_columns(2, default_width=90),
        settings=layout_settings,
    )
    header = table.horizontalHeader()
    header.resizeSection(1, 240)
    table.setRowCount(1)
    table.setItem(0, 0, QTableWidgetItem("row"))
    table.setItem(0, 1, QTableWidgetItem("data"))
    qapp.processEvents()
    assert header.sectionSize(1) == 240
    handle.save_now()
    table.close()


def test_header_reset_restores_defaults(qapp, layout_settings) -> None:
    table = QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["A", "B"])
    columns = uniform_data_columns(2, default_width=100)
    handle = attach_table_column_layout(
        table,
        settings_key="tests.menu_reset",
        columns=columns,
        settings=layout_settings,
    )
    table.horizontalHeader().resizeSection(0, 250)
    handle.reset_to_defaults()
    assert table.horizontalHeader().sectionSize(0) == 100
    table.close()


def test_teams_cleanup_table_screenshot_resized_columns(qapp, layout_settings) -> None:
    """Operational TAP cleanup table — same column UX as TAP Management (PR #68)."""
    from pathlib import Path

    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QPixmap

    from mono365.ui.teams_tap_cleanup_panel import TeamsTapCleanupPanel
    from mono365.ui.teams_tap_cleanup_panel import TapCleanupManagementController

    controller = TapCleanupManagementController(MagicMock())
    panel = TeamsTapCleanupPanel(controller)
    panel._table.setRowCount(2)
    for row, status in enumerate(("Scheduled", "Due")):
        for col, text in enumerate((status, "2026-11-05T12:00:00+00:00", "19:chat", "msg-id", "0")):
            panel._table.setItem(row, col, QTableWidgetItem(text))
    default_dir = Path(__file__).resolve().parents[1] / "docs/feature/resizable-table-columns"
    default_dir.mkdir(parents=True, exist_ok=True)
    panel.resize(920, 280)
    panel.show()
    qapp.processEvents()
    before = QPixmap(QSize(920, 280))
    panel.render(before)
    assert before.save(str(default_dir / "screenshot-tap-cleanup-before.png"), "PNG")

    header = panel._table.horizontalHeader()
    header.resizeSection(0, 180)
    header.resizeSection(2, 320)
    header.resizeSection(3, 360)
    qapp.processEvents()
    after = QPixmap(QSize(920, 280))
    panel.render(after)
    assert after.save(str(default_dir / "screenshot-tap-cleanup-after-resized.png"), "PNG")
    panel.close()


def test_fixed_checkbox_column_stays_narrow(qapp, layout_settings) -> None:
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(["", "User", "UPN"])
    attach_table_column_layout(
        table,
        settings_key="tests.checkbox",
        columns=(
            checkbox_column(width=36),
            TableColumnSpec(default_width=160),
            TableColumnSpec(default_width=200),
        ),
        settings=layout_settings,
    )
    header = table.horizontalHeader()
    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Fixed
    assert header.sectionSize(0) == 36
    table.close()

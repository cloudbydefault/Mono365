"""Tests for resizable table column layout helper."""

from __future__ import annotations

import os
from pathlib import Path

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QPoint, QSettings, Qt
from PyQt6.QtGui import QAction, QContextMenuEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QHeaderView, QMenu, QTableWidget, QTableWidgetItem

from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnLayoutHandle,
    TableColumnSpec,
    _active_layout_controller,
    attach_table_column_layout,
    checkbox_column,
    get_table_layout_settings,
    reconfigure_table_column_layout,
    reset_table_layout_settings_cache,
    retire_table_column_layout,
    uniform_data_columns,
)
from mono365.ui.views.action_center import (
    _action_center_results_column_specs,
    _action_center_results_header_labels,
    _action_center_results_schema,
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


def _transition_action_center_results_schema(
    table: QTableWidget,
    schema: str,
    *,
    layout_settings: QSettings,
    active_schema: list[str | None],
) -> TableColumnLayoutHandle | None:
    if schema == active_schema[0]:
        return None
    retire_table_column_layout(table, flush=True)
    labels = _action_center_results_header_labels(schema)
    table.setColumnCount(len(labels))
    table.setHorizontalHeaderLabels(labels)
    handle = attach_table_column_layout(
        table,
        settings_key=f"views.action_center.results.{schema}",
        columns=_action_center_results_column_specs(schema),
        schema_id=schema,
        settings=layout_settings,
    )
    active_schema[0] = schema
    return handle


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


def test_schema_id_prevents_cross_schema_restore(qapp, layout_settings) -> None:
    """Same column count but different schema_id must not share persisted widths."""
    columns = uniform_data_columns(7, default_width=100)
    key = "tests.seven_col_a"
    first = QTableWidget(0, 7)
    first.setHorizontalHeaderLabels([f"C{i}" for i in range(7)])
    handle = attach_table_column_layout(
        first,
        settings_key=key,
        columns=columns,
        schema_id="schema_a",
        settings=layout_settings,
    )
    first.horizontalHeader().resizeSection(0, 310)
    handle.save_now()
    first.close()

    second = QTableWidget(0, 7)
    second.setHorizontalHeaderLabels([f"C{i}" for i in range(7)])
    attach_table_column_layout(
        second,
        settings_key=key,
        columns=columns,
        schema_id="schema_b",
        settings=layout_settings,
    )
    assert second.horizontalHeader().sectionSize(0) == 100
    second.close()

    third = QTableWidget(0, 7)
    third.setHorizontalHeaderLabels([f"C{i}" for i in range(7)])
    attach_table_column_layout(
        third,
        settings_key=key,
        columns=columns,
        schema_id="schema_a",
        settings=layout_settings,
    )
    assert third.horizontalHeader().sectionSize(0) == 310
    third.close()


def test_manage_group_memberships_add_remove_independent(qapp, layout_settings) -> None:
    cols = (
        checkbox_column(),
        TableColumnSpec(default_width=200),
        TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=72),
        TableColumnSpec(default_width=140),
    )
    add_table = QTableWidget(0, 4)
    add_table.setHorizontalHeaderLabels(["Select", "Group", "Type", "Manage status"])
    add_handle = attach_table_column_layout(
        add_table,
        settings_key="views.manage_group_memberships.add",
        columns=cols,
        settings=layout_settings,
    )
    add_table.horizontalHeader().resizeSection(1, 280)
    add_handle.save_now()
    add_table.close()

    remove_table = QTableWidget(0, 4)
    remove_table.setHorizontalHeaderLabels(["Select", "Group", "Type", "Manage status"])
    attach_table_column_layout(
        remove_table,
        settings_key="views.manage_group_memberships.remove",
        columns=cols,
        settings=layout_settings,
    )
    assert remove_table.horizontalHeader().sectionSize(1) == 200
    remove_table.close()


def test_action_center_seven_column_schema_transitions(qapp, layout_settings) -> None:
    """User, device, and exchange result tables share width count but not preferences."""
    table = QTableWidget(0, 6)
    table.setHorizontalHeaderLabels(list(_action_center_results_header_labels("user_6")))
    active: list[str | None] = [None]

    handle = _transition_action_center_results_schema(
        table, "user_7", layout_settings=layout_settings, active_schema=active
    )
    assert handle is not None
    table.horizontalHeader().resizeSection(0, 265)
    handle.save_now()

    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    assert table.horizontalHeader().sectionSize(0) == 128

    handle = _transition_action_center_results_schema(
        table, "exchange", layout_settings=layout_settings, active_schema=active
    )
    assert handle is not None
    table.horizontalHeader().resizeSection(0, 195)
    handle.save_now()

    _transition_action_center_results_schema(
        table, "user_7", layout_settings=layout_settings, active_schema=active
    )
    assert table.horizontalHeader().sectionSize(0) == 265

    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    assert table.horizontalHeader().sectionSize(0) == 128
    table.close()


def test_action_center_results_user_six_to_device_to_user_six(qapp, layout_settings) -> None:
    table = QTableWidget(0, 6)
    active: list[str | None] = [None]
    handle = _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    assert handle is not None
    table.horizontalHeader().resizeSection(0, 210)
    handle.save_now()

    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    assert table.columnCount() == 7
    table.horizontalHeader().resizeSection(0, 160)
    controller = _active_layout_controller(table.horizontalHeader())
    assert controller is not None
    controller.flush_now()

    _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    assert table.columnCount() == 6
    assert table.horizontalHeader().sectionSize(0) == 210

    reloaded = QTableWidget(0, 6)
    _transition_action_center_results_schema(
        reloaded, "device", layout_settings=layout_settings, active_schema=[None]
    )
    assert reloaded.horizontalHeader().sectionSize(0) == 160
    table.close()
    reloaded.close()


def test_action_center_results_device_to_exchange_seven_columns(qapp, layout_settings) -> None:
    table = QTableWidget(0, 7)
    active: list[str | None] = [None]
    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    table.horizontalHeader().resizeSection(1, 240)
    controller = _active_layout_controller(table.horizontalHeader())
    assert controller is not None
    controller.flush_now()

    _transition_action_center_results_schema(
        table, "exchange", layout_settings=layout_settings, active_schema=active
    )
    assert table.horizontalHeader().sectionSize(1) == 128

    table.horizontalHeader().resizeSection(1, 275)
    controller = _active_layout_controller(table.horizontalHeader())
    assert controller is not None
    controller.flush_now()

    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    assert table.horizontalHeader().sectionSize(1) == 240
    table.close()


def test_action_center_results_user_six_to_user_seven_step(qapp, layout_settings) -> None:
    table = QTableWidget(0, 6)
    active: list[str | None] = [None]
    handle = _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    assert handle is not None
    table.horizontalHeader().resizeSection(2, 190)
    handle.save_now()

    _transition_action_center_results_schema(
        table, "user_7", layout_settings=layout_settings, active_schema=active
    )
    assert table.columnCount() == 7
    assert table.horizontalHeader().sectionSize(2) == 128

    handle = _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    assert handle is not None
    assert table.horizontalHeader().sectionSize(2) == 190
    table.close()


def test_action_center_results_resize_before_column_count_change(qapp, layout_settings) -> None:
    """Debounced resize must not corrupt the previous schema when column count changes."""
    table = QTableWidget(0, 6)
    active: list[str | None] = [None]
    _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    table.horizontalHeader().resizeSection(0, 222)
    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    table.horizontalHeader().resizeSection(0, 140)
    _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    assert table.horizontalHeader().sectionSize(0) == 222
    table.close()


def test_action_center_results_schema_mapping() -> None:
    assert (
        _action_center_results_schema(
            exchange_permission_plan=False,
            device_plan=False,
            show_step_column=False,
        )
        == "user_6"
    )
    assert (
        _action_center_results_schema(
            exchange_permission_plan=False,
            device_plan=False,
            show_step_column=True,
        )
        == "user_7"
    )
    assert (
        _action_center_results_schema(
            exchange_permission_plan=False,
            device_plan=True,
            show_step_column=True,
        )
        == "device"
    )
    assert (
        _action_center_results_schema(
            exchange_permission_plan=True,
            device_plan=True,
            show_step_column=True,
        )
        == "exchange"
    )


def test_teams_tap_preview_tap_column_is_interactive(qapp, layout_settings) -> None:
    table = QTableWidget(0, 4)
    table.setHorizontalHeaderLabels(("Name", "UPN", "TAP", "Expiration"))
    attach_table_column_layout(
        table,
        settings_key="dialogs.teams_tap_share.preview",
        columns=(
            TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
            TableColumnSpec(default_width=180),
            TableColumnSpec(default_width=160),
            TableColumnSpec(default_width=140),
        ),
        settings=layout_settings,
    )
    header = table.horizontalHeader()
    assert header.sectionResizeMode(2) == QHeaderView.ResizeMode.Interactive
    assert header.sectionSize(2) == 160
    header.resizeSection(2, 220)
    assert header.sectionSize(2) == 220
    table.close()


def test_debounced_save_persisted_on_schema_switch_before_timer(qapp, layout_settings) -> None:
    """Resize, reconfigure before 250 ms debounce, restore original schema widths."""
    table = QTableWidget(0, 7)
    table.setHorizontalHeaderLabels([f"C{i}" for i in range(7)])
    columns = uniform_data_columns(7, default_width=100)

    def apply_schema(schema: str):
        return reconfigure_table_column_layout(
            table,
            settings_key=f"tests.debounce.{schema}",
            columns=columns,
            schema_id=schema,
            settings=layout_settings,
        )

    apply_schema("alpha")
    table.horizontalHeader().resizeSection(0, 292)
    apply_schema("beta")
    assert table.horizontalHeader().sectionSize(0) == 100
    table.horizontalHeader().resizeSection(0, 155)
    apply_schema("alpha")
    assert table.horizontalHeader().sectionSize(0) == 292
    table.close()


def test_stale_debounce_timer_does_not_overwrite_other_schema(qapp, layout_settings) -> None:
    table = QTableWidget(0, 7)
    table.setHorizontalHeaderLabels([f"C{i}" for i in range(7)])
    columns = uniform_data_columns(7, default_width=100)

    reconfigure_table_column_layout(
        table,
        settings_key="tests.stale.alpha",
        columns=columns,
        schema_id="alpha",
        settings=layout_settings,
    )
    table.horizontalHeader().resizeSection(0, 280)
    reconfigure_table_column_layout(
        table,
        settings_key="tests.stale.beta",
        columns=columns,
        schema_id="beta",
        settings=layout_settings,
    )
    table.horizontalHeader().resizeSection(0, 120)
    handle = reconfigure_table_column_layout(
        table,
        settings_key="tests.stale.alpha",
        columns=columns,
        schema_id="alpha",
        settings=layout_settings,
    )
    assert table.horizontalHeader().sectionSize(0) == 280
    qapp.processEvents()
    QTest.qWait(300)
    qapp.processEvents()
    assert table.horizontalHeader().sectionSize(0) == 280
    handle.save_now()
    reloaded = QTableWidget(0, 7)
    reloaded.setHorizontalHeaderLabels([f"C{i}" for i in range(7)])
    attach_table_column_layout(
        reloaded,
        settings_key="tests.stale.beta",
        columns=columns,
        schema_id="beta",
        settings=layout_settings,
    )
    assert reloaded.horizontalHeader().sectionSize(0) == 120
    table.close()
    reloaded.close()


def _dispatch_header_context_menu_via_viewport_event(
    qapp,
    qtbot,
    header,
    *,
    local: QPoint | None = None,
) -> QAction:
    """Dispatch a real QContextMenuEvent to the header viewport (native path)."""
    vp = header.viewport()
    table = header.parentWidget()
    assert table is not None
    table.show()
    qtbot.addWidget(table)
    pos = local if local is not None else QPoint(10, max(2, vp.height() // 2))
    global_pos = vp.mapToGlobal(pos)
    QApplication.sendEvent(
        vp,
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, global_pos),
    )
    qapp.processEvents()
    menu = qapp.activePopupWidget()
    assert isinstance(menu, QMenu), "expected header context menu after context menu event"
    actions = [a for a in menu.actions() if a.text()]
    reset = next((a for a in actions if a.text() == "Reset column widths"), None)
    assert reset is not None, f"menu had {[a.text() for a in actions]}"
    return reset


def _open_header_reset_menu_via_signal_emit(qapp, qtbot, header) -> QAction:
    """Supplemental: emit header.customContextMenuRequested (header coordinates)."""
    vp = header.viewport()
    table = header.parentWidget()
    assert table is not None
    table.show()
    qtbot.addWidget(table)
    local = QPoint(10, max(2, vp.height() // 2))
    header.customContextMenuRequested.emit(local)
    qapp.processEvents()
    menu = qapp.activePopupWidget()
    assert isinstance(menu, QMenu)
    reset = next(
        (a for a in menu.actions() if a.text() == "Reset column widths"), None
    )
    assert reset is not None
    return reset


def test_header_context_menu_event_opens_reset_menu(qapp, qtbot, layout_settings) -> None:
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(["A", "B", "C"])
    attach_table_column_layout(
        table,
        settings_key="tests.menu.open",
        columns=uniform_data_columns(3, default_width=100),
        settings=layout_settings,
    )
    reset = _dispatch_header_context_menu_via_viewport_event(
        qapp, qtbot, table.horizontalHeader()
    )
    menu = qapp.activePopupWidget()
    assert isinstance(menu, QMenu)
    menu.close()
    table.close()


def test_header_custom_context_menu_signal_still_opens_menu(qapp, qtbot, layout_settings) -> None:
    """Extra coverage: direct signal emit (viewport/header coordinates)."""
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(["A", "B", "C"])
    attach_table_column_layout(
        table,
        settings_key="tests.menu.signal",
        columns=uniform_data_columns(3, default_width=100),
        settings=layout_settings,
    )
    reset = _open_header_reset_menu_via_signal_emit(qapp, qtbot, table.horizontalHeader())
    menu = qapp.activePopupWidget()
    assert isinstance(menu, QMenu)
    menu.close()
    table.close()


def test_context_menu_reset_restores_defaults_and_persists(qapp, qtbot, layout_settings) -> None:
    key = "tests.menu.ctxt_persist"
    cols = uniform_data_columns(2, default_width=100)

    first = QTableWidget(0, 2)
    first.setHorizontalHeaderLabels(["X", "Y"])
    attach_table_column_layout(
        first,
        settings_key=key,
        columns=cols,
        settings=layout_settings,
    )
    first.horizontalHeader().resizeSection(0, 260)
    reset = _dispatch_header_context_menu_via_viewport_event(
        qapp, qtbot, first.horizontalHeader()
    )
    reset.trigger()
    qapp.processEvents()
    assert first.horizontalHeader().sectionSize(0) == 100
    first.close()

    second = QTableWidget(0, 2)
    second.setHorizontalHeaderLabels(["X", "Y"])
    attach_table_column_layout(
        second,
        settings_key=key,
        columns=cols,
        settings=layout_settings,
    )
    assert second.horizontalHeader().sectionSize(0) == 100
    second.close()


def test_context_menu_reset_after_action_center_schema_switch(qapp, qtbot, layout_settings) -> None:
    table = QTableWidget(0, 6)
    active: list[str | None] = [None]
    _transition_action_center_results_schema(
        table, "user_6", layout_settings=layout_settings, active_schema=active
    )
    table.horizontalHeader().resizeSection(0, 240)
    _transition_action_center_results_schema(
        table, "device", layout_settings=layout_settings, active_schema=active
    )
    table.horizontalHeader().resizeSection(0, 175)
    reset = _dispatch_header_context_menu_via_viewport_event(
        qapp, qtbot, table.horizontalHeader()
    )
    reset.trigger()
    qapp.processEvents()
    assert table.horizontalHeader().sectionSize(0) == 128
    table.close()

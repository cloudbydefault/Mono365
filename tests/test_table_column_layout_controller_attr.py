"""Controller reference must survive QVariant/property round-trips (Py 3.11 CI)."""

from __future__ import annotations

import gc
import os

import pytest
from PyQt6.QtWidgets import QApplication, QTableWidget

from mono365.ui.table_column_layout import (
    _HEADER_ACTIVE_CONTROLLER_ATTR,
    _TABLE_COLUMN_LAYOUT_HANDLE_ATTR,
    _active_layout_controller,
    attach_table_column_layout,
    uniform_data_columns,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_active_controller_stored_on_header_object(qapp, tmp_path) -> None:
    table = QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["A", "B"])
    attach_table_column_layout(
        table,
        settings_key="tests.controller_attr",
        columns=uniform_data_columns(2, default_width=80),
    )
    header = table.horizontalHeader()
    ctrl = getattr(header, _HEADER_ACTIVE_CONTROLLER_ATTR, None)
    assert ctrl is not None
    assert getattr(ctrl, "_retired") is False
    table.close()


def test_active_controller_survives_gc_and_header_wrapper_churn(qapp, tmp_path) -> None:
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(["A", "B", "C"])
    attach_table_column_layout(
        table,
        settings_key="tests.controller_gc",
        columns=uniform_data_columns(3, default_width=90),
    )
    assert getattr(table, _TABLE_COLUMN_LAYOUT_HANDLE_ATTR, None) is not None
    for _ in range(4):
        gc.collect()
        header = table.horizontalHeader()
        controller = _active_layout_controller(header)
        assert controller is not None
        header.resizeSection(1, 120 + _)

    table.close()

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QSizePolicy

from mono365.ui.views.action_center import ActionCenterView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_action_center_tables_hide_vertical_row_headers(qapp) -> None:
    view = ActionCenterView()
    assert view._table.verticalHeader().isVisible() is False
    assert view._results.verticalHeader().isVisible() is False

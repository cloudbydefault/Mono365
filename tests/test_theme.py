import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.ui.theme import apply_theme


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_stylesheet_includes_dark_tab_selectors(qapp) -> None:
    apply_theme(qapp)
    sheet = qapp.styleSheet()
    assert "QTabWidget::pane" in sheet
    assert "QTabBar::tab" in sheet
    assert "QTabBar::tab:selected" in sheet

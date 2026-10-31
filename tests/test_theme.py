import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.ui.theme import COLORS, apply_theme, mix_hex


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


def test_stylesheet_includes_disabled_pushbutton_selectors(qapp) -> None:
    apply_theme(qapp)
    sheet = qapp.styleSheet()
    assert "QPushButton:disabled" in sheet
    assert "QPushButton:disabled:hover" in sheet
    assert COLORS["muted"] in sheet
    assert "QPushButton#NavigationButton" in sheet


def test_mix_hex_blends_toward_foreground() -> None:
    assert mix_hex("#ffffff", "#000000", 0.0) == "#000000"
    assert mix_hex("#ffffff", "#000000", 1.0) == "#ffffff"
    assert mix_hex("#87ACEC", "#0D121A", 0.22).startswith("#")


def test_stylesheet_includes_operator_console_selectors(qapp) -> None:
    apply_theme(qapp)
    sheet = qapp.styleSheet()
    assert "QPushButton#ActionCard" in sheet
    assert "QFrame#StatusChip" in sheet
    assert "QPushButton#HeaderButton" in sheet
    assert "QLabel#NavSectionLabel" in sheet
    assert COLORS["sidebar"] in sheet
    assert "QPushButton#PrimaryAction" in sheet
    assert COLORS["accent_fill"] in sheet
    assert "QGroupBox {" in sheet
    assert "QDialog {" in sheet
    assert "QScrollBar:vertical" in sheet
    assert "QScrollBar:horizontal" in sheet
    assert "QFrame#UpnReadonlyField" in sheet


def test_stylesheet_includes_dark_combobox_selectors(qapp) -> None:
    apply_theme(qapp)
    sheet = qapp.styleSheet()
    assert "QComboBox {" in sheet
    assert "QComboBox:hover" in sheet
    assert "QComboBox:focus" in sheet
    assert "QComboBox:disabled" in sheet
    assert "QComboBox::drop-down" in sheet
    assert "QComboBox QAbstractItemView" in sheet
    assert "QComboBox QAbstractItemView::item" in sheet
    assert "QComboBox QAbstractItemView::item:selected" in sheet
    assert "QComboBox QAbstractItemView::item:hover" in sheet

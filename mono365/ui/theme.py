"""Central design tokens and application stylesheet."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication


COLORS = {
    "background": "#11151b",
    "surface": "#181e27",
    "surface_raised": "#202834",
    "border": "#303b49",
    "text": "#e8edf3",
    "muted": "#8f9bab",
    "accent": "#5aa7ff",
    "accent_muted": "#203d5c",
    "success": "#59c894",
    "warning": "#e1b35b",
    "danger": "#d46a73",
}


def apply_theme(application: QApplication) -> None:
    """Apply the dark system-administration visual language."""

    application.setStyle("Fusion")
    palette = application.palette()
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(COLORS["muted"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(COLORS["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(COLORS["surface"]))
    palette.setColor(QPalette.ColorRole.Window, QColor(COLORS["background"]))
    application.setPalette(palette)
    application.setStyleSheet(
        f"""
        * {{
            color: {COLORS["text"]};
            font-family: "Inter", "Segoe UI", "SF Pro Text", sans-serif;
            font-size: 13px;
        }}
        QMainWindow, QDialog, QWidget#AppRoot, QWidget#SettingsPage,
        QWidget#PageScrollContent {{
            background: {COLORS["background"]};
        }}
        QScrollArea, QScrollArea#SettingsScrollArea {{
            background: {COLORS["background"]};
            border: none;
        }}
        QScrollArea QAbstractScrollArea::viewport {{
            background: {COLORS["background"]};
        }}
        QWidget#Sidebar {{
            background: {COLORS["surface"]};
            border-right: 1px solid {COLORS["border"]};
        }}
        QLabel#Brand {{
            font-size: 18px;
            font-weight: 700;
        }}
        QLabel#PageTitle {{
            font-size: 20px;
            font-weight: 650;
        }}
        QLabel#Muted, QLabel#StatusText {{
            color: {COLORS["muted"]};
        }}
        QPushButton {{
            background: {COLORS["surface_raised"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 5px;
            padding: 7px 10px;
            text-align: left;
        }}
        QPushButton:hover {{
            border-color: {COLORS["accent"]};
        }}
        QPushButton:disabled {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
        }}
        QPushButton:disabled:hover {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
        }}
        QPushButton#PrimaryAction {{
            border-color: {COLORS["accent_muted"]};
        }}
        QPushButton#PrimaryAction:hover {{
            background: {COLORS["accent_muted"]};
            border-color: {COLORS["accent"]};
        }}
        QPushButton#PrimaryAction:disabled {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
        }}
        QPushButton#PrimaryAction:disabled:hover {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
        }}
        QPushButton#NavigationButton {{
            background: transparent;
            border: none;
            padding: 9px 12px;
        }}
        QPushButton#NavigationButton:hover {{
            background: {COLORS["surface_raised"]};
        }}
        QPushButton#NavigationButton:checked {{
            background: {COLORS["accent_muted"]};
            color: {COLORS["accent"]};
            border-left: 2px solid {COLORS["accent"]};
        }}
        QFrame#Panel {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 7px;
        }}
        QLabel#PanelTitle {{
            color: {COLORS["muted"]};
            font-size: 12px;
            font-weight: 600;
        }}
        QLabel#PanelValue {{
            font-size: 16px;
            font-weight: 600;
        }}
        QLineEdit, QListWidget, QPlainTextEdit, QTextEdit, QTableWidget {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 5px;
            padding: 8px;
            selection-background-color: {COLORS["accent_muted"]};
            selection-color: {COLORS["text"]};
        }}
        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
            border-color: {COLORS["accent"]};
        }}
        QComboBox {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 5px;
            padding: 7px 10px;
            padding-right: 28px;
            min-height: 1em;
        }}
        QComboBox:hover {{
            border-color: {COLORS["accent"]};
        }}
        QComboBox:focus {{
            border-color: {COLORS["accent"]};
        }}
        QComboBox:disabled {{
            color: {COLORS["muted"]};
            background: {COLORS["surface_raised"]};
            border-color: {COLORS["border"]};
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 24px;
            border-left: 1px solid {COLORS["border"]};
            border-top-right-radius: 5px;
            border-bottom-right-radius: 5px;
            background: {COLORS["surface_raised"]};
        }}
        QComboBox QAbstractItemView {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
            border: 1px solid {COLORS["border"]};
            selection-background-color: {COLORS["accent_muted"]};
            selection-color: {COLORS["text"]};
            outline: 0;
        }}
        QComboBox QAbstractItemView::item {{
            min-height: 28px;
            padding: 6px 10px;
        }}
        QComboBox QAbstractItemView::item:selected {{
            background: {COLORS["accent_muted"]};
            color: {COLORS["text"]};
        }}
        QComboBox QAbstractItemView::item:hover {{
            background: {COLORS["surface_raised"]};
            color: {COLORS["accent"]};
        }}
        QPlainTextEdit QAbstractScrollArea::viewport,
        QTextEdit QAbstractScrollArea::viewport {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
        }}
        QHeaderView::section {{
            background: {COLORS["surface_raised"]};
            color: {COLORS["muted"]};
            border: none;
            border-right: 1px solid {COLORS["border"]};
            border-bottom: 1px solid {COLORS["border"]};
            padding: 7px;
            font-weight: 600;
        }}
        QTableCornerButton::section {{
            background: {COLORS["surface_raised"]};
            border: none;
            border-right: 1px solid {COLORS["border"]};
            border-bottom: 1px solid {COLORS["border"]};
        }}
        QListWidget::item {{
            padding: 8px;
        }}
        QFrame#Header {{
            border-bottom: 1px solid {COLORS["border"]};
        }}
        QFrame#NavSeparator {{
            background: {COLORS["border"]};
            max-height: 1px;
        }}
        QTabWidget {{
            background: {COLORS["background"]};
        }}
        QTabWidget::pane {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 0 5px 5px 5px;
            top: -1px;
        }}
        QTabBar {{
            background: {COLORS["background"]};
        }}
        QTabBar::tab {{
            background: {COLORS["surface_raised"]};
            color: {COLORS["muted"]};
            border: 1px solid {COLORS["border"]};
            border-bottom: none;
            border-top-left-radius: 5px;
            border-top-right-radius: 5px;
            padding: 8px 16px;
            margin-right: 2px;
        }}
        QTabBar::tab:selected {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
            border-color: {COLORS["border"]};
            border-bottom: 2px solid {COLORS["accent"]};
        }}
        QTabBar::tab:hover {{
            background: {COLORS["surface_raised"]};
            color: {COLORS["accent"]};
        }}
        QTabBar::tab:!selected {{
            background: {COLORS["surface_raised"]};
            color: {COLORS["muted"]};
            margin-top: 2px;
        }}
        QTabBar::tab:!selected:hover {{
            background: {COLORS["surface_raised"]};
            color: {COLORS["accent"]};
        }}
        QLabel#WorkflowStepActive {{
            color: {COLORS["text"]};
            border-bottom: 2px solid {COLORS["accent"]};
            padding-bottom: 4px;
        }}
        QLabel#WorkflowStepInactive {{
            color: {COLORS["muted"]};
            padding-bottom: 6px;
        }}
        QLabel#DestructiveWarning {{
            color: {COLORS["text"]};
            background: #3a1f24;
            border: 1px solid {COLORS["danger"]};
            border-radius: 6px;
            padding: 10px 12px;
        }}
        QPushButton#DestructiveAction {{
            background: #5c2a30;
            color: {COLORS["text"]};
            border: 1px solid {COLORS["danger"]};
        }}
        QPushButton#DestructiveAction:disabled {{
            background: #2a1b1e;
            color: {COLORS["muted"]};
            border: 1px solid #5c2a30;
        }}
        """
    )

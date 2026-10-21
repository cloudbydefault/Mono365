"""Central design tokens and application stylesheet."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

# Mono365 operator console — restrained slate/navy with semantic accents.
COLORS = {
    "background": "#0e1218",
    "surface": "#151b24",
    "surface_raised": "#1c2430",
    "surface_selected": "#252d3d",
    "border": "#2d3848",
    "border_subtle": "#232c3a",
    "text": "#e6ecf4",
    "muted": "#8b98a8",
    "accent": "#4d9bff",
    "accent_muted": "#1a3352",
    "accent_secondary": "#9b87b8",
    "accent_secondary_muted": "#2a2438",
    "teal": "#4db89a",
    "teal_muted": "#1a3330",
    "success": "#52b88a",
    "warning": "#d4a24c",
    "danger": "#c96b74",
}

SPACING = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 24,
}

TYPOGRAPHY = {
    "font_family": '"Inter", "Segoe UI", "SF Pro Text", sans-serif',
    "size_body": "13px",
    "size_title": "20px",
    "size_section": "12px",
}


def apply_theme(application: QApplication) -> None:
    """Apply the Mono365 operator console visual language."""

    application.setStyle("Fusion")
    palette = application.palette()
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(COLORS["muted"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(COLORS["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(COLORS["surface"]))
    palette.setColor(QPalette.ColorRole.Window, QColor(COLORS["background"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(COLORS["accent_muted"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(COLORS["text"]))
    application.setPalette(palette)
    application.setStyleSheet(
        f"""
        * {{
            color: {COLORS["text"]};
            font-family: {TYPOGRAPHY["font_family"]};
            font-size: {TYPOGRAPHY["size_body"]};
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
            border-right: 1px solid {COLORS["border_subtle"]};
        }}
        QLabel#Brand {{
            font-size: 18px;
            font-weight: 700;
            letter-spacing: 0.02em;
        }}
        QLabel#PageTitle {{
            font-size: {TYPOGRAPHY["size_title"]};
            font-weight: 650;
        }}
        QLabel#SectionTitle {{
            font-size: {TYPOGRAPHY["size_section"]};
            font-weight: 600;
            color: {COLORS["muted"]};
            text-transform: uppercase;
            letter-spacing: 0.06em;
        }}
        QLabel#Muted, QLabel#StatusText {{
            color: {COLORS["muted"]};
        }}
        QPushButton {{
            background: {COLORS["surface_raised"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 6px;
            padding: 8px 12px;
            text-align: left;
        }}
        QPushButton:hover {{
            border-color: {COLORS["accent"]};
            background: {COLORS["surface_selected"]};
        }}
        QPushButton:focus {{
            border-color: {COLORS["accent"]};
            outline: none;
        }}
        QPushButton:disabled {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border_subtle"]};
        }}
        QPushButton:disabled:hover {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border_subtle"]};
        }}
        QPushButton#PrimaryAction {{
            background: {COLORS["accent_muted"]};
            border-color: {COLORS["accent"]};
            color: {COLORS["text"]};
            font-weight: 600;
        }}
        QPushButton#PrimaryAction:hover {{
            background: #22466b;
            border-color: {COLORS["accent"]};
        }}
        QPushButton#PrimaryAction:disabled {{
            color: {COLORS["muted"]};
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
        }}
        QPushButton#SecondaryAction {{
            background: transparent;
            border: 1px solid {COLORS["border"]};
            color: {COLORS["text"]};
        }}
        QPushButton#SecondaryAction:hover {{
            border-color: {COLORS["accent_secondary"]};
            color: {COLORS["accent_secondary"]};
        }}
        QPushButton#NavigationButton {{
            background: transparent;
            border: none;
            border-radius: 0;
            padding: 10px 14px;
            margin: 1px 8px;
        }}
        QPushButton#NavigationButton:hover {{
            background: {COLORS["surface_raised"]};
        }}
        QPushButton#NavigationButton:checked {{
            background: {COLORS["accent_secondary_muted"]};
            color: {COLORS["accent_secondary"]};
            border-left: 3px solid {COLORS["accent_secondary"]};
            font-weight: 600;
        }}
        QPushButton#NavigationButton:focus {{
            border: 1px solid {COLORS["accent"]};
        }}
        QFrame#Panel, QFrame#CategoryCard {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 8px;
        }}
        QFrame#CategoryCard:hover {{
            border-color: {COLORS["border"]};
            background: {COLORS["surface_raised"]};
        }}
        QFrame#WorkflowCompletedBanner {{
            background: {COLORS["teal_muted"]};
            border: 1px solid {COLORS["teal"]};
            border-radius: 8px;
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
        QGroupBox#AddGroupsPanel, QGroupBox#AssignPackagesPanel {{
            border: 1px solid {COLORS["border"]};
            border-left: 3px solid {COLORS["teal"]};
            border-radius: 8px;
            margin-top: 12px;
            padding-top: 8px;
            font-weight: 600;
        }}
        QGroupBox#RemoveGroupsPanel, QGroupBox#RemovePackagesPanel {{
            border: 1px solid {COLORS["border"]};
            border-left: 3px solid {COLORS["warning"]};
            border-radius: 8px;
            margin-top: 12px;
            padding-top: 8px;
            font-weight: 600;
        }}
        QGroupBox#AddGroupsPanel::title, QGroupBox#AssignPackagesPanel::title {{
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 6px;
            color: {COLORS["teal"]};
        }}
        QGroupBox#RemoveGroupsPanel::title, QGroupBox#RemovePackagesPanel::title {{
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 6px;
            color: {COLORS["warning"]};
        }}
        QLineEdit, QListWidget, QPlainTextEdit, QTextEdit, QTableWidget {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 6px;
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
            border-radius: 6px;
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
            border-top-right-radius: 6px;
            border-bottom-right-radius: 6px;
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
            padding: 8px;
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
            border-bottom: 1px solid {COLORS["border_subtle"]};
            background: {COLORS["surface"]};
        }}
        QFrame#NavSeparator {{
            background: {COLORS["border_subtle"]};
            max-height: 1px;
        }}
        QTabWidget {{
            background: {COLORS["background"]};
        }}
        QTabWidget::pane {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 0 6px 6px 6px;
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
            border-top-left-radius: 6px;
            border-top-right-radius: 6px;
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
            font-weight: 600;
            border-bottom: 2px solid {COLORS["accent"]};
            padding-bottom: 4px;
        }}
        QLabel#WorkflowStepInactive {{
            color: {COLORS["muted"]};
            padding-bottom: 6px;
        }}
        QLabel#DestructiveWarning {{
            color: {COLORS["text"]};
            background: #3a2228;
            border: 1px solid {COLORS["danger"]};
            border-radius: 8px;
            padding: 10px 12px;
        }}
        QPushButton#DestructiveAction {{
            background: #4a2830;
            color: {COLORS["text"]};
            border: 1px solid {COLORS["danger"]};
            font-weight: 600;
        }}
        QPushButton#DestructiveAction:hover {{
            background: #5c323c;
        }}
        QPushButton#DestructiveAction:disabled {{
            background: #2a1b1e;
            color: {COLORS["muted"]};
            border: 1px solid #5c2a30;
        }}
        """
    )

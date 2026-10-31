"""Central design tokens and application stylesheet."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

def mix_hex(foreground: str, background: str, amount: float) -> str:
    """Blend `foreground` onto `background` by `amount` (0–1)."""

    def _rgb(value: str) -> tuple[int, int, int]:
        raw = value.removeprefix("#")
        return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)

    fr, fg, fb = _rgb(foreground)
    br, bg, bb = _rgb(background)
    amount = max(0.0, min(1.0, amount))
    red = round(br + (fr - br) * amount)
    green = round(bg + (fg - bg) * amount)
    blue = round(bb + (fb - bb) * amount)
    return f"#{red:02x}{green:02x}{blue:02x}"


# Mono365 Operator Console — approved v0.27 tokens.
COLORS = {
    "background": "#0D121A",
    "sidebar": "#151D29",
    "surface": "#1E2937",
    "surface_raised": "#28374A",
    "surface_selected": "#2A3A4E",
    "border": "#2A3A4E",
    "border_subtle": "#232C3A",
    "text": "#E9EFF7",
    "muted": "#A3B1C5",
    "accent": "#87ACEC",
    "accent_fill": "#3E6FBF",
    "accent_muted": mix_hex("#87ACEC", "#0D121A", 0.22),
    "accent_secondary": "#C4A1D0",
    "accent_secondary_muted": mix_hex("#C4A1D0", "#0D121A", 0.18),
    "teal": "#7BCDB8",
    "teal_muted": mix_hex("#7BCDB8", "#0D121A", 0.16),
    "success": "#7BCDB8",
    "warning": "#DBB878",
    "danger": "#D97983",
}

SPACING = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 24,
}

TYPOGRAPHY = {
    "font_family": '"Helvetica Neue", "Segoe UI Variable", "Segoe UI", sans-serif',
    "size_body": "13px",
    "size_title": "22px",
    "size_section": "11px",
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
            background: {COLORS["sidebar"]};
            border-right: 1px solid {COLORS["border_subtle"]};
        }}
        QLabel#Brand {{
            font-size: 16px;
            font-weight: 700;
            letter-spacing: 0.01em;
        }}
        QLabel#BrandSubtitle, QLabel#NavSectionLabel {{
            font-size: 11px;
            font-weight: 500;
            color: {COLORS["muted"]};
        }}
        QLabel#NavSectionLabel {{
            font-weight: 600;
            letter-spacing: 0.06em;
            padding: 6px 10px 4px 10px;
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
            border-radius: 8px;
            padding: 7px 12px;
            text-align: center;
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
            background: {COLORS["accent_fill"]};
            border-color: {COLORS["accent"]};
            color: {COLORS["text"]};
            font-weight: 600;
        }}
        QPushButton#PrimaryAction:hover {{
            background: {mix_hex(COLORS["accent"], COLORS["accent_fill"], 0.28)};
            border-color: {COLORS["accent"]};
        }}
        QPushButton#PrimaryAction:disabled {{
            color: {COLORS["muted"]};
            background: {mix_hex(COLORS["accent_fill"], COLORS["surface"], 0.42)};
            border: 1px solid {mix_hex(COLORS["accent"], COLORS["border"], 0.45)};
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
            border: 2px solid transparent;
            border-radius: 8px;
            padding: 6px 10px;
            margin: 1px 4px;
            text-align: left;
        }}
        QPushButton#NavigationButton:hover {{
            background: {COLORS["surface"]};
            border: 2px solid transparent;
        }}
        QPushButton#NavigationButton:checked {{
            background: rgba(135, 172, 236, 41);
            color: {COLORS["text"]};
            border: 2px solid transparent;
            border-left: 3px solid {COLORS["accent"]};
            padding-left: 9px;
            font-weight: 600;
        }}
        QPushButton#NavigationButton:focus {{
            border: 1px solid {COLORS["accent"]};
        }}
        QPushButton#NavigationButton:checked:focus {{
            background: rgba(135, 172, 236, 41);
            border: 2px solid transparent;
            border-left: 3px solid {COLORS["accent"]};
        }}
        QPushButton#HeaderButton {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 8px;
            padding: 4px 10px;
            min-height: 28px;
        }}
        QPushButton#ActionCard {{
            text-align: left;
            padding: 0px;
            border-radius: 10px;
        }}
        QPushButton#ActionCard:focus {{
            border: 2px solid {COLORS["accent"]};
        }}
        QLabel#ActionCardTitle {{
            font-size: 15px;
            font-weight: 650;
        }}
        QLabel#ActionCardBody {{
            color: {COLORS["muted"]};
            font-size: 12.5px;
        }}
        QFrame#StatusChip {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 14px;
        }}
        QLabel#StatusChipText {{
            color: {COLORS["muted"]};
        }}
        QDialog {{
            background: {COLORS["background"]};
        }}
        QGroupBox {{
            background: {COLORS["surface"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 8px;
            margin-top: 14px;
            padding: 10px 8px 8px 8px;
            font-weight: 600;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            left: 10px;
            padding: 0 6px;
            color: {COLORS["muted"]};
        }}
        QSpinBox, QDoubleSpinBox {{
            background: {COLORS["surface"]};
            color: {COLORS["text"]};
            border: 1px solid {COLORS["border"]};
            border-radius: 6px;
            padding: 4px 8px;
            min-height: 1em;
        }}
        QSpinBox:focus, QDoubleSpinBox:focus {{
            border-color: {COLORS["accent"]};
        }}
        QCheckBox, QRadioButton {{
            spacing: 8px;
        }}
        QCheckBox::indicator, QRadioButton::indicator {{
            width: 14px;
            height: 14px;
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
        QPlainTextEdit#UpnReadonlyField {{
            padding: 0px;
            border: none;
            border-radius: 0px;
            background: {COLORS["background"]};
            color: {COLORS["muted"]};
        }}
        QPlainTextEdit#UpnReadonlyField:focus {{
            border: none;
        }}
        QPlainTextEdit#UpnReadonlyField QAbstractScrollArea::viewport {{
            background: {COLORS["background"]};
            color: {COLORS["muted"]};
        }}
        QFrame#UpnReadonlyField {{
            padding: 0px;
            border: none;
            background: {COLORS["background"]};
            color: {COLORS["muted"]};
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
            background: {COLORS["sidebar"]};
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
        QScrollBar:vertical {{
            background: {COLORS["surface"]};
            width: 10px;
            margin: 0px;
            border: none;
        }}
        QScrollBar::handle:vertical {{
            background: {COLORS["border"]};
            min-height: 24px;
            border-radius: 5px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {COLORS["muted"]};
        }}
        QScrollBar:horizontal {{
            background: {COLORS["surface"]};
            height: 10px;
            margin: 0px;
            border: none;
        }}
        QScrollBar::handle:horizontal {{
            background: {COLORS["border"]};
            min-width: 24px;
            border-radius: 5px;
        }}
        QScrollBar::handle:horizontal:hover {{
            background: {COLORS["muted"]};
        }}
        QScrollBar::add-line, QScrollBar::sub-line {{
            width: 0px;
            height: 0px;
            background: none;
            border: none;
        }}
        QScrollBar::add-page, QScrollBar::sub-page {{
            background: none;
        }}
        """
    )

"""Sidebar navigation row with icon and selected indicator."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import QPushButton, QWidget

from mono365.ui.qt_labels import escape_ampersand_for_button
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry


class NavItem(QPushButton):
    def __init__(
        self,
        label: str,
        *,
        icon_name: str,
        icon_color: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(escape_ampersand_for_button(label), parent)
        self._plain_label = label
        self._icon_name = icon_name
        self._icon_color = icon_color
        self.setObjectName("NavigationButton")
        self.setCheckable(True)
        self.setAutoExclusive(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setIconSize(QSize(18, 18))
        self.setMinimumHeight(34)
        self.toggled.connect(self._sync_icon)
        self._sync_icon(False)

    def plain_label(self) -> str:
        return self._plain_label

    def _sync_icon(self, checked: bool) -> None:
        color = COLORS["accent"] if checked else self._icon_color
        self.setIcon(icon_registry().icon(self._icon_name, color, 18))

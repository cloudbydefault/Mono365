"""Compact selected-user/group chip."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from mono365.ui.theme import COLORS


class SelectionChip(QFrame):
    def __init__(
        self,
        label: str,
        *,
        tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SelectionChip")
        self.setStyleSheet(
            f"""
            QFrame#SelectionChip {{
                background: {COLORS["surface_raised"]};
                border: 1px solid {COLORS["border"]};
                border-radius: 14px;
            }}
            """
        )
        text = QLabel(label)
        text.setMaximumWidth(200)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.addWidget(text)
        if tooltip:
            self.setToolTip(tooltip)
            text.setToolTip(tooltip)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

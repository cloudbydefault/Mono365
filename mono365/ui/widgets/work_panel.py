"""Accented split work surface (Add/Remove)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from mono365.ui.theme import COLORS, mix_hex
from mono365.ui.widgets.icons import icon_registry


class WorkPanel(QFrame):
    def __init__(
        self,
        title: str,
        *,
        accent: str,
        icon_name: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("WorkPanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        fill = mix_hex(accent, COLORS["surface"], 0.12)
        border = mix_hex(accent, COLORS["border"], 0.4)
        self.setStyleSheet(
            f"""
            QFrame {{
                background: {fill};
                border: 1px solid {border};
                border-left: 3px solid {accent};
                border-radius: 10px;
            }}
            """
        )
        heading = QLabel(title)
        heading.setStyleSheet(
            f"color: {accent}; font-weight: 650; background: transparent; border: none;"
        )
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        if icon_name:
            glyph = QLabel()
            glyph.setPixmap(icon_registry().pixmap(icon_name, accent, 16))
            glyph.setStyleSheet("background: transparent; border: none;")
            header.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(heading, 1)
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(12, 12, 12, 12)
        self._body.setSpacing(8)
        self._body.addLayout(header)

    def body(self) -> QVBoxLayout:
        return self._body

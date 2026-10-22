"""Accented split work surface (Add/Remove). Unused until later checkpoints."""

from __future__ import annotations

from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from mono365.ui.theme import COLORS, mix_hex


class WorkPanel(QFrame):
    def __init__(
        self,
        title: str,
        *,
        accent: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("WorkPanel")
        fill = mix_hex(accent, COLORS["surface"], 0.22)
        border = mix_hex(accent, COLORS["border"], 0.45)
        self.setStyleSheet(
            f"""
            QFrame#WorkPanel {{
                background: {fill};
                border: 1px solid {border};
                border-left: 3px solid {accent};
                border-radius: 10px;
            }}
            """
        )
        heading = QLabel(title)
        heading.setStyleSheet(f"color: {accent}; font-weight: 650;")
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(12, 12, 12, 12)
        self._body.setSpacing(8)
        self._body.addWidget(heading)

    def body(self) -> QVBoxLayout:
        return self._body

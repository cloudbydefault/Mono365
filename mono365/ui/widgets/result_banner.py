"""Verified / partial / failed result banner."""

from __future__ import annotations

from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from mono365.ui.theme import COLORS, mix_hex

_TONES = {
    "ok": COLORS["teal"],
    "warn": COLORS["warning"],
    "bad": COLORS["danger"],
    "info": COLORS["accent"],
}


class ResultBanner(QFrame):
    def __init__(
        self,
        title: str,
        detail: str = "",
        *,
        tone: str = "info",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ResultBanner")
        accent = _TONES.get(tone, COLORS["accent"])
        fill = mix_hex(accent, COLORS["surface"], 0.14)
        self.setStyleSheet(
            f"""
            QFrame#ResultBanner {{
                background: {fill};
                border: 1px solid {accent};
                border-radius: 10px;
            }}
            """
        )
        title_label = QLabel(title)
        title_label.setStyleSheet("font-weight: 650;")
        detail_label = QLabel(detail)
        detail_label.setObjectName("Muted")
        detail_label.setWordWrap(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.addWidget(title_label)
        if detail:
            layout.addWidget(detail_label, 1)

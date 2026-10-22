"""Verified / partial / failed / uncertain result banner."""

from __future__ import annotations

from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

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
        trailing: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ResultBanner")
        self._title = QLabel(title)
        self._title.setStyleSheet("font-weight: 650; background: transparent; border: none;")
        self._detail = QLabel(detail)
        self._detail.setObjectName("Muted")
        self._detail.setWordWrap(True)
        self._detail.setStyleSheet("background: transparent; border: none;")
        copy = QVBoxLayout()
        copy.setContentsMargins(0, 0, 0, 0)
        copy.setSpacing(2)
        copy.addWidget(self._title)
        copy.addWidget(self._detail)
        self._detail.setVisible(bool(detail))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.addLayout(copy, 1)
        if trailing is not None:
            layout.addWidget(trailing, 0)
        self.set_tone(tone)

    def set_message(self, title: str, detail: str = "", *, tone: str = "info") -> None:
        self._title.setText(title)
        self._detail.setText(detail)
        self._detail.setVisible(bool(detail))
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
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

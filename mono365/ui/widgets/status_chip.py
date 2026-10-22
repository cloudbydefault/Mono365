"""Compact header status chip with optional tone dot."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from mono365.ui.theme import COLORS

_DOT = {
    "ok": COLORS["teal"],
    "warn": COLORS["warning"],
    "bad": COLORS["danger"],
    "idle": "#5B6B80",
}


class StatusChip(QFrame):
    def __init__(
        self,
        text: str = "",
        *,
        tone: str = "idle",
        max_width: int = 200,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StatusChip")
        self._full_text = text
        self._tone = tone
        self.setMaximumWidth(max_width)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setToolTip(text)

        self._dot = QLabel()
        self._dot.setFixedSize(7, 7)
        self._label = QLabel(text)
        self._label.setObjectName("StatusChipText")
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(7)
        layout.addWidget(self._dot, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self._label)
        self.set_tone(tone)
        self.setText(text)

    def text(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        self.setToolTip(text)
        self._elide()

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        self._tone = tone if tone in _DOT else "idle"
        color = _DOT[self._tone]
        self._dot.setStyleSheet(f"background: {color}; border-radius: 4px;")

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self._label.font())
        width = metrics.horizontalAdvance(self._full_text) + 32
        return QSize(min(self.maximumWidth(), max(80, width)), 28)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(72, 28)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        metrics = QFontMetrics(self._label.font())
        width = self.width() if self.width() > 0 else self.sizeHint().width()
        available = max(40, width - 32)
        self._label.setText(
            metrics.elidedText(self._full_text, Qt.TextElideMode.ElideRight, available)
        )

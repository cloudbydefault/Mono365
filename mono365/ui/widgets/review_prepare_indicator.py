"""Visible busy state while an action preview is prepared."""

from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget


class ReviewPrepareIndicator(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._message = QLabel()
        self._message.setWordWrap(True)
        self._message.setObjectName("Muted")
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(6)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(6)
        layout.addWidget(self._progress)
        layout.addWidget(self._message)
        self.hide()

    def show_preparing(self, message: str) -> None:
        self._message.setText(message)
        self.show()

    def hide_preparing(self) -> None:
        self.hide()

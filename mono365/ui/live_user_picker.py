"""Single live-user selection control for Tools utilities."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.models import LiveUser


class LiveUserPicker(QWidget):
    resolve_requested = pyqtSignal(str)
    assisted_requested = pyqtSignal(str)

    def __init__(self, label: str, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._live: LiveUser | None = None
        self._input_token = ""
        title = QLabel(label)
        title.setObjectName("SectionTitle")
        self._summary = QLabel("No user selected")
        self._summary.setObjectName("Muted")
        self._summary.setWordWrap(True)
        self._input = QLineEdit()
        self._input.setPlaceholderText("UPN, email, display name, or object ID")
        self._resolve = QPushButton("Resolve")
        self._resolve.clicked.connect(self._emit_resolve)
        self._assisted = QPushButton("Search live users…")
        self._assisted.clicked.connect(self._emit_assisted)
        row = QHBoxLayout()
        row.addWidget(self._input, 1)
        row.addWidget(self._resolve)
        row.addWidget(self._assisted)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title)
        layout.addLayout(row)
        layout.addWidget(self._summary)

    def input_text(self) -> str:
        return self._input.text().strip()

    def set_busy(self, busy: bool) -> None:
        self._resolve.setEnabled(not busy)
        self._assisted.setEnabled(not busy)
        self._input.setEnabled(not busy)

    def set_resolved(self, live: LiveUser, *, input_token: str) -> None:
        self._live = live
        self._input_token = input_token
        enabled = "Enabled" if live.account_enabled else "Disabled"
        if live.account_enabled is None:
            enabled = "Unknown"
        self._summary.setText(
            f"{live.display_name or '—'}\n{live.user_principal_name or '—'} · {enabled}"
        )

    def set_unresolved(self, message: str) -> None:
        self._live = None
        self._summary.setText(message)

    def clear_selection(self) -> None:
        self._live = None
        self._input_token = ""
        self._summary.setText("No user selected")

    def live_user(self) -> LiveUser | None:
        return self._live

    def input_token(self) -> str:
        return self._input_token or self.input_text()

    def _emit_resolve(self) -> None:
        text = self.input_text()
        if text:
            self.resolve_requested.emit(text)

    def _emit_assisted(self) -> None:
        text = self.input_text()
        if text:
            self.assisted_requested.emit(text)

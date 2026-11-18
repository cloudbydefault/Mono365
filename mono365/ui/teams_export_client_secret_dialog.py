"""Masked client secret entry for Teams Export authentication tests."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

SECRET_PLACEHOLDER = "Paste client secret (not stored)"


class TeamsExportClientSecretDialog(QDialog):
    def __init__(self, *, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teams Export client secret")
        self.resize(420, 160)
        intro = QLabel(
            "Enter the client secret for the dedicated Teams Export application. "
            "Mono365 does not save this value."
        )
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret.setPlaceholderText(SECRET_PLACEHOLDER)
        form = QFormLayout()
        form.addRow("Client secret", self.secret)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self._value: str | None = None

    @property
    def client_secret(self) -> str | None:
        return self._value

    def _accept(self) -> None:
        text = self.secret.text().strip()
        if not text:
            return
        self._value = text
        self.secret.clear()
        self.accept()
"""Typed confirmation review for Deployment Assistant mutations."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)


class DeploymentReviewDialog(QDialog):
    def __init__(
        self,
        *,
        title: str,
        headline: str,
        body: str,
        confirmation_token: str,
        parent=None,
        warning: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 480)
        self._token = confirmation_token
        layout = QVBoxLayout(self)
        intro = QLabel(headline)
        intro.setWordWrap(True)
        if warning:
            intro.setObjectName("DangerText")
        layout.addWidget(intro)
        detail = QPlainTextEdit()
        detail.setReadOnly(True)
        detail.setPlainText(body)
        layout.addWidget(detail, 1)
        help_label = QLabel(f"Type {confirmation_token} to confirm:")
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        self._confirm = QLineEdit()
        self._confirm.setPlaceholderText(confirmation_token)
        layout.addWidget(self._confirm)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("Continue")
        self._ok.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._confirm.textChanged.connect(self._update_ok)

    def _update_ok(self, text: str) -> None:
        self._ok.setEnabled(text.strip() == self._token)

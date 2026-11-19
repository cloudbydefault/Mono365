"""Explicit operator authorization review for Teams Chat Export."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
)

CONFIRMATION_TOKEN = "AUTHORIZE"


class TeamsChatExportReviewDialog(QDialog):
    def __init__(
        self,
        *,
        review_body: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Authorize Teams Chat Export")
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "This operation uses application permissions (Chat.Read.All) to read Teams chat "
            "messages for the verified target user. Confirm only with organizational authorization "
            "for this specific export."
        )
        intro.setWordWrap(True)
        intro.setObjectName("DangerText")
        layout.addWidget(intro)
        detail = QPlainTextEdit()
        detail.setReadOnly(True)
        detail.setPlainText(review_body)
        layout.addWidget(detail, 1)
        self._ack = QCheckBox(
            "I confirm organizational authorization for this export and understand the "
            "confidential data handling implications."
        )
        layout.addWidget(self._ack)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("Authorize export")
        self._ok.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._ack.toggled.connect(self._ok.setEnabled)

    @property
    def confirmed(self) -> bool:
        return self._ack.isChecked()
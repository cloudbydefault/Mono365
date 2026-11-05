"""Confirmation before early Teams TAP message soft-delete."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from mono365.teams.tap_cleanup_early import TapEarlyCleanupReview
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry


class TapEarlyCleanupConfirmDialog(QDialog):
    def __init__(
        self,
        *,
        review: TapEarlyCleanupReview,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Remove Teams TAP message")
        self.setModal(True)
        self.setMinimumWidth(520)
        record = review.record
        self._submitted = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 14)
        outer.setSpacing(12)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(icon_registry().pixmap("broom", COLORS["warning"], 28))
        header.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        title = QLabel("Remove associated Teams message")
        title.setObjectName("SectionHeading")
        subtitle = QLabel(
            "This soft-deletes the Teams chat message that contained the revoked "
            "Temporary Access Pass. It does not roll back TAP revocation and does "
            "not guarantee permanent erasure from Microsoft 365 retention or "
            "eDiscovery holds."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        text.addWidget(title)
        text.addWidget(subtitle)
        header.addLayout(text, stretch=1)
        outer.addLayout(header)

        meta = QLabel(
            f"Cleanup record ID: {record.record_id}\n"
            f"Teams chat ID: {record.chat_id}\n"
            f"Message ID: {record.message_id}\n"
            f"Original sender object ID: {record.sender_object_id}\n"
            f"TAPs represented: {review.tap_count}\n"
            f"Eligibility: {review.summary}"
        )
        meta.setWordWrap(True)
        meta.setTextFormat(Qt.TextFormat.PlainText)
        outer.addWidget(meta)

        if review.detail:
            detail = QLabel(review.detail)
            detail.setObjectName("Muted")
            detail.setWordWrap(True)
            outer.addWidget(detail)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self._confirm = QPushButton("Soft-delete message")
        self._confirm.setObjectName("PrimaryAction")
        self._confirm.setEnabled(review.eligible)
        self._confirm.clicked.connect(self._confirm_action)
        footer.addWidget(cancel)
        footer.addWidget(self._confirm)
        outer.addLayout(footer)

    def _confirm_action(self) -> None:
        if self._submitted:
            return
        self._submitted = True
        self.accept()

    @staticmethod
    def confirm(*, review: TapEarlyCleanupReview, parent=None) -> bool:
        dialog = TapEarlyCleanupConfirmDialog(review=review, parent=parent)
        return dialog.exec() == QDialog.DialogCode.Accepted

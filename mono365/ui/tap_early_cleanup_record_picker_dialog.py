"""Choose which Teams TAP cleanup record to remove when several match."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from mono365.teams.tap_cleanup_early import TapEarlyCleanupReview
from mono365.ui.theme import COLORS
from mono365.ui.widgets.icons import icon_registry


class TapEarlyCleanupRecordPickerDialog(QDialog):
    def __init__(
        self,
        *,
        reviews: tuple[TapEarlyCleanupReview, ...],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Select Teams message")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._selected: TapEarlyCleanupReview | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(icon_registry().pixmap("list-bullets", COLORS["accent"], 28))
        header.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        title = QLabel("Multiple Teams messages contain this TAP")
        title.setObjectName("SectionHeading")
        subtitle = QLabel(
            "Choose the cleanup record for the message you intend to soft-delete. "
            "Each row shows the bound message ID and eligibility for early removal."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        text.addWidget(title)
        text.addWidget(subtitle)
        header.addLayout(text, stretch=1)
        layout.addLayout(header)

        self._list = QListWidget()
        for review in reviews:
            record = review.record
            label = (
                f"Message {record.message_id} · chat {record.chat_id}\n"
                f"Record {record.record_id} · {review.summary}"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, review)
            self._list.addItem(item)
        self._list.itemDoubleClicked.connect(self._accept_selection)
        layout.addWidget(self._list)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        choose = QPushButton("Use selected message")
        choose.setObjectName("PrimaryAction")
        choose.clicked.connect(self._accept_selection)
        footer.addWidget(cancel)
        footer.addWidget(choose)
        layout.addLayout(footer)

    def _accept_selection(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        review = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(review, TapEarlyCleanupReview):
            return
        self._selected = review
        self.accept()

    @property
    def selected_review(self) -> TapEarlyCleanupReview | None:
        return self._selected

    @staticmethod
    def pick(
        *,
        reviews: tuple[TapEarlyCleanupReview, ...],
        parent=None,
    ) -> TapEarlyCleanupReview | None:
        if not reviews:
            return None
        if len(reviews) == 1:
            return reviews[0]
        dialog = TapEarlyCleanupRecordPickerDialog(reviews=reviews, parent=parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.selected_review

"""Read-only inspector for a signed TAP cleanup record."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
)

from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord, cleanup_status_display
from mono365.teams.tap_cleanup_slots import TapCleanupTapSlot


def _format_tap_slot_summary(slots: tuple[TapCleanupTapSlot, ...]) -> str:
    if not slots:
        return ""
    lines: list[str] = []
    for slot in slots:
        method = slot.authentication_method_id or "—"
        lines.append(f"{slot.user_object_id} · method {method}")
    return "\n".join(lines)


class TapCleanupRecordInspectDialog(QDialog):
    def __init__(
        self,
        record: TapMessageCleanupRecord,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teams cleanup record")
        intro = QLabel(
            "Locally tracked cleanup metadata for messages this operator scheduled. "
            "This is not a tenant-wide Teams audit."
        )
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        for label, value in (
            ("Record ID", record.record_id),
            ("Status", cleanup_status_display(record.status)),
            ("Due (UTC)", record.cleanup_due_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")),
            ("Attempts", str(record.attempt_count)),
            ("Last error", record.last_error_category.value),
            ("Chat ID", record.chat_id),
            ("Message ID", record.message_id),
            ("Sender object ID", record.sender_object_id),
            ("TAP slots", _format_tap_slot_summary(record.tap_slots) or "None (legacy record)"),
        ):
            field = QLabel(value)
            field.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            field.setWordWrap(True)
            form.addRow(f"{label}:", field)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.resize(520, 420)

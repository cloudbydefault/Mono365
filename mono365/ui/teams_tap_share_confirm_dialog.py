"""Explicit confirmation dialog for Teams TAP sharing."""

from __future__ import annotations

from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
)

from mono365.teams.tap_message import confirmation_recipient_lines
from mono365.teams.tap_presentation import TapTeamsPresentationFormat


class TeamsTapShareConfirmDialog(QDialog):
    def __init__(
        self,
        *,
        destination_label: str,
        participant_summary: str,
        recipient_lines: tuple[str, ...],
        presentation_format: TapTeamsPresentationFormat = TapTeamsPresentationFormat.STANDARD_MESSAGE,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Confirm Teams TAP sharing")
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        heading = QLabel(
            f"Send {len(recipient_lines)} Temporary Access Pass(es) to Teams?"
        )
        heading.setWordWrap(True)
        layout.addWidget(heading)
        destination = QLabel(f"Destination: {destination_label}\n{participant_summary}")
        destination.setWordWrap(True)
        layout.addWidget(destination)
        format_label = QLabel(
            f"Message format: {presentation_format.confirmation_label()}"
        )
        format_label.setWordWrap(True)
        layout.addWidget(format_label)
        layout.addWidget(
            QLabel(
                "Review every recipient below. The Teams message will include exact TAP "
                "values for each listed user."
            )
        )
        self._recipients = QPlainTextEdit()
        self._recipients.setReadOnly(True)
        self._recipients.setPlainText("\n".join(recipient_lines))
        self._recipients.setMinimumHeight(220)
        layout.addWidget(self._recipients, stretch=1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Send TAPs to Teams")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _scrub_recipient_preview(self) -> None:
        self._recipients.clear()
        self._recipients.setPlainText("")

    def done(self, result: int) -> None:
        self._scrub_recipient_preview()
        super().done(result)

    def reject(self) -> None:
        self._scrub_recipient_preview()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._scrub_recipient_preview()
        super().closeEvent(event)

    @staticmethod
    def confirm(
        *,
        parent,
        destination_label: str,
        participant_summary: str,
        credentials,
        reveal_exact_taps: bool,
        presentation_format: TapTeamsPresentationFormat = TapTeamsPresentationFormat.STANDARD_MESSAGE,
    ) -> bool:
        dialog = TeamsTapShareConfirmDialog(
            destination_label=destination_label,
            participant_summary=participant_summary,
            recipient_lines=confirmation_recipient_lines(
                credentials,
                reveal_exact_taps=reveal_exact_taps,
            ),
            presentation_format=presentation_format,
            parent=parent,
        )
        try:
            return dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            dialog._scrub_recipient_preview()
